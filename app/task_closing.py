"""Whether a task may be closed (DONE, CANCELLED or FAILED through POST /tasks/{key}/status).

`check` sorts what is unfinished into two kinds:

- hold: something is going on, and it ends by itself or by a step the founder can take. Never closed over.
- confirm: something stopped, cannot be read, or has no settled record. The verified founder closes over it with a written
  reason and by naming exactly these statements (`acknowledged`): one that is new or changed refuses.

An open worker run holds a code task only. Other work can be closed over it, as before: the worker drops an answer whose
task was taken from it (tests/test_worker_ownership_postgres.py).

The route asks under the task row lock, which a claim, the start of a run, a merge grant, an authorization and every
reconcile write of the same task take too. A claim alone holds nothing: a run starts only while that claim still owns the
task (worker.owns_claim), so closing it first means no run. The task detail reports the same answer, and the Desk has no
rule of its own. This only reads and takes no lock. tests/test_task_closing_reconcile.py compares it with the real
reconcile pass."""
from dataclasses import dataclass, field
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import control, enums, models, stage_c, stage_c_ci, stage_c_merge_grant, stage_c_runner, stage_c_worker, worker
from app.redact import redact

CLOSED = (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED)
CLOSING = (*CLOSED, enums.TaskStatus.FAILED)


@dataclass
class Check:
    hold: str | None = None
    confirm: list[str] = field(default_factory=list)


def _is_code(task: models.Task) -> bool:
    ctx = {} if task.context is None else task.context
    return not isinstance(ctx, dict) or ctx.get("write") is True or any(ctx.get(k) is not None for k in ("stage_c", "improvement"))


def _state(db: Session, key: str):
    """The stored value, read again from the database; None when there is no row."""
    row = db.get(models.ControlState, key, populate_existing=True)
    return None if row is None else row.value


def _runs(db: Session, task: models.Task, out: Check) -> None:
    for run_id, provider in db.execute(select(models.AgentRun.id, models.AgentRun.provider).where(
            models.AgentRun.task_id == task.id, models.AgentRun.status == enums.AgentRunStatus.STARTED).order_by(models.AgentRun.id)):
        if provider in worker.WORKER_PROVIDERS and _is_code(task):      # it may push or open a pull request; recover_stale ends a dead one
            out.hold = out.hold or "an agent run for it is still open"
        elif provider in worker.WORKER_PROVIDERS:        # closing takes the task from it, so its answer is discarded (worker.holds_attempt)
            out.confirm.append(f"Agent run {run_id} is not recorded as ended. Once the task is closed, the worker does not use its answer.")
        else:
            out.confirm.append(f"Run {run_id}, started outside the worker, has not reported its end.")


def _film(task: models.Task, out: Check) -> None:
    """A film made outside the worker (app/film.py). Its runner's stop can arrive after the founder read "ready"."""
    state = task.context.get("film_state") if isinstance(task.context, dict) else None
    if state is not None and state != "ready":
        out.confirm.append("Its film's runner stopped, and the film is not ready." if state == "stopped" else "Its film is not finished.")


def _merge(db: Session, task: models.Task, out: Check) -> None:
    value = _state(db, stage_c_merge_grant.KEY_PREFIX + task.key)
    attempt = value.get("attempt") if isinstance(value, dict) else value
    if attempt is None:
        return
    state = attempt.get("state") if isinstance(attempt, dict) else None
    if state in stage_c_merge_grant.ATTEMPT_OPEN:
        # Retired by the founder after its PR was closed: over for the task, and Needs you keeps watching it.
        if not (attempt.get("retired_at") and attempt.get("pr_state") == "closed" and not attempt.get("merged_on_github")):
            out.hold = out.hold or "an earlier merge of it is not settled; see its Merge panel"
    elif state == "MERGED_UNRECORDED":
        out.confirm.append("GitHub shows an earlier merge of it as made, and that merge is not recorded here. Its code may be on main.")
    elif state not in ("MERGED", "NOT_MERGED"):
        out.confirm.append("The record of an earlier merge attempt cannot be read.")


def _authorization(db: Session, task: models.Task, now: datetime, out: Check) -> None:
    value = _state(db, control.PILOT_AUTHORIZATION)
    if value is None or isinstance(value, dict) and (value.get("task_key") != task.key or value.get("consumed_at") is not None):
        return
    expires = control._utc(value.get("expires_at")) if isinstance(value, dict) else None
    if expires is None:
        out.confirm.append("The one-task Stage C authorization cannot be read.")
    elif now < expires:
        out.hold = out.hold or "it has a live Stage C authorization; revoke it under Automation, or wait until it expires"


def _lease(db: Session, task: models.Task, now: datetime, out: Check) -> None:
    """The repository lease a coding attempt of this task took and did not give back: its job may still be running."""
    value = _state(db, stage_c.lease_key(stage_c_worker.REPOSITORY))
    if not isinstance(value, dict) or value.get("holder") != f"{stage_c_runner.HOLDER}:{task.key}":
        return
    expires = control._utc(value.get("expires_at"))
    if expires is None:
        out.confirm.append("The expiry of its repository lease cannot be read.")
    elif now < expires:
        out.hold = out.hold or "its coding attempt still holds the repository; that ends by itself when its lease expires"


def _followed(db: Session, task: models.Task, stage) -> bool:
    """stage_c_worker.reconcile reads this task's pull request on GitHub and records its end."""
    if stage_c_worker.published_pr_number(task) is None:
        return False
    if task.status == enums.TaskStatus.REVIEW:
        merging = stage == "READY_TO_MERGE" and stage_c_worker._merge_attempt_open(db, task.key)     # the merge host's to settle
        return (stage in ("PR_OPEN", "CI", "READY_TO_MERGE") and not merging and bool(stage_c_worker.published_pr(task).get("commit"))
                and not stage_c_worker.admission(db, task))
    return (task.status == enums.TaskStatus.READY or stage_c_worker.blocked_repair(db, task)
            or stage_c_worker.blocked_published(db, task))


def _pull_request(db: Session, task: models.Task, out: Check) -> None:
    error = task.error or ""
    if stage_c_worker._publication_run(db, task, while_paused=True) is not None:
        out.hold = out.hold or "the worker is still asking GitHub for its pull request; that ends after a few tries"
        return
    published = stage_c_worker.published_pr(task)
    imp = task.context.get("improvement") if isinstance(task.context, dict) else None
    stage = imp.get("stage") if isinstance(imp, dict) else None
    if published is not None and not published.get("pr"):
        out.confirm.append("Its pull request record cannot be read.")
    elif stage in ("MERGED", "VERIFYING"):
        out.confirm.append("Its pull request is merged and that code stays on main. The checks after the merge are not finished; closing ends them.")
    elif error.startswith(stage_c_ci.MERGE_NOT_RECORDED):
        # Not a hold, even while the worker reads it: it records only a merge it can prove, which may never come.
        reads = stage_c_ci.merge_recovery_block(db, task) is not None or _followed(db, task, stage)
        out.confirm.append("GitHub showed its pull request as merged, so its code may be on main. "
                           + ("The worker may still record what became of it; closing ends this." if reads else "The worker does not record that merge."))
    elif published is None:
        return
    elif _followed(db, task, stage):
        out.hold = out.hold or "its pull request is not recorded as ended; close it on GitHub, or let it be merged, and the worker then records that"
    elif stage not in ("MEASURED", "ABANDONED") and not error.startswith(stage_c_worker.PR_CLOSED):
        out.confirm.append("Its pull request is not recorded as ended, and the worker does not follow it in this state. Check it on GitHub.")


def check(db: Session, task: models.Task, now: datetime | None = None) -> Check:
    out, now = Check(), now or datetime.now(timezone.utc)
    _runs(db, task, out)
    _film(task, out)
    paused = control.agents_paused(db)
    if out.hold and paused:
        out.hold += ". Agents are paused: if its worker has stopped, that is recorded only after Resume"
    if _is_code(task):
        _merge(db, task, out)
        _authorization(db, task, now, out)
        _lease(db, task, now, out)
        before = out.hold
        try:
            _pull_request(db, task, out)
        except (TypeError, ValueError, KeyError, AttributeError, IndexError):          # malformed history
            out.confirm.append("Its record of the code change cannot be read completely.")
        if out.hold != before and paused:
            out.hold += ". Agents are paused: the worker reads GitHub again only after Resume"
        # Which errors leave a job, a branch or a merge behind is not guessed: the founder sees whichever is recorded.
        if task.error and not task.error.startswith(stage_c_worker.PR_CLOSED):
            out.confirm.append(f"The last recorded error, possibly from an earlier attempt: {redact(task.error)}")
    return out


def refusal(found: Check, acknowledged: list[str] | None, reason: str | None) -> str | None:
    """Why this request must not close the task, or None. The route has proven the founder."""
    if found.hold:
        return found.hold
    if sorted(acknowledged or []) != sorted(found.confirm):
        return ("what must be acknowledged is not what this request names; read it again: " + " ".join(found.confirm)
                if found.confirm else "this request acknowledges something that is no longer so; read the task again")
    if found.confirm and not (reason or "").strip():
        return "closing it over unfinished work needs a written reason"
    return None
