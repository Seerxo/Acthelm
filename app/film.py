"""Progress of a film that is produced outside the worker (docs/AGENT_EXECUTION.md: outside runs report, they never decide).

    the film runner's journal  ->  relay on the youtube-auto host  ->  POST /webhooks/youtube-film

One film is one task and its stages are not tasks: REVIEW and every closed state are the founder's, so a chain of tasks
would stop at each link. The first report opens the task, already IN_PROGRESS, without an agent and without `autonomous`,
so the worker neither claims nor assigns it. The run has its own provider: worker.recover_stale ends only worker
providers' runs, and a film draws for hours.

This token can never move a task to REVIEW, DONE, CANCELLED or FAILED, and never touches a closed task. It takes back only its
own stop: once anybody else has changed the task since, their decision stands (own_block).
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app import audit, enums, keys, models
from app.redact import redact

PROVIDER = "film-runner"
ACTOR = "youtube-auto"
MAX_AHEAD = timedelta(minutes=5)      # a report from a wrong clock would make every later one look old
CLOSED = (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED, enums.TaskStatus.FAILED)
REPORTED = "task.film-report"
# The worker's bookkeeping of a run: no decision about the task, so it does not end our own block.
BOOKKEEPING = ("task.autonomous-run", "task.autonomous-run.superseded")
# notice -> the event the founder sees: the start, the stop and the finished film, not every stage.
EVENTS = {"started": ("TASK_STARTED", enums.Severity.INFO), "ready": ("TASK_COMPLETED", enums.Severity.INFO),
          "stopped": ("TASK_BLOCKED", enums.Severity.MEDIUM)}
STARTED, SUCCEEDED, FAILED = (enums.AgentRunStatus.STARTED, enums.AgentRunStatus.SUCCEEDED, enums.AgentRunStatus.FAILED)


class BadTime(ValueError):
    pass


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def newest_task(db: Session, key: str) -> models.Task | None:
    """The newest task of this film, open or closed, locked. dedupe_key is unique among open tasks only."""
    return db.scalar(select(models.Task).where(models.Task.dedupe_key == key).order_by(models.Task.id.desc()).limit(1)
                     .with_for_update().execution_options(populate_existing=True))


def own_block(db: Session, task: models.Task, action: str) -> bool:
    """Is the task BLOCKED by our own `action`, and has nobody else changed it since? The audit log is the proof: every route
    writes a row, also for a second BLOCKED that changes no column. The caller holds the task's row lock."""
    if task.status != enums.TaskStatus.BLOCKED:
        return False
    log = models.AuditLog
    about = or_(log.task_id == task.id, and_(log.entity_type == "task", log.entity_key == task.key))
    newest = db.scalar(select(log).where(about, ~and_(log.actor == "company-worker", log.action.in_(BOOKKEEPING)))
                       .order_by(log.id.desc()).limit(1))
    return (newest is not None and newest.actor in (ACTOR, "company-worker") and newest.action == action
            and (newest.after or {}).get("status") == enums.TaskStatus.BLOCKED.value)


def between_steps(task: models.Task) -> bool:
    """No agent step of this film is queued or running: it waits for the next request or for the film runner. A person who gives a
    film back sets WAITING_EXTERNAL, or READY in the Desk; READY only counts here when the worker has nothing left to run. A READY
    film without any step is its runner's (report)."""
    step = (task.context or {}).get("film_step")
    if task.status == enums.TaskStatus.READY:
        return isinstance(step, dict) and (step.get("finished") is True or task.retry_count >= task.max_attempts)
    return task.status == enums.TaskStatus.WAITING_EXTERNAL


def open_task(db: Session, film: str, title: str | None, *, status: enums.TaskStatus, reason: str,
              business_unit_id: int | None, project_id: int | None = None) -> models.Task:
    task = models.Task(
        title=f"YouTube film: {redact(title or film)}"[:300],
        objective="Produce this film to its quality gate, then watch it in full and publish it.",
        success_criteria="The film passed its quality gate, was watched in full, and is public with its subtitles.",
        status=status, priority=enums.Priority.P1, risk_level=enums.RiskLevel.LOW,
        business_unit_id=business_unit_id, project_id=project_id, created_by=ACTOR, dedupe_key=f"film:{film}",
        started_at=datetime.now(timezone.utc) if status == enums.TaskStatus.IN_PROGRESS else None, context={"scope": "youtube-film", "film": film})
    keys.add_with_key(db, task, "TASK")
    audit.record(db, actor=ACTOR, action="task.create", entity_type="task", entity_key=task.key,
                 reason=reason, after=audit.snapshot(task), task_id=task.id)
    return task


def hand_over(db: Session, task: models.Task) -> bool:
    """The film runner's first report on a prepared film: the agent steps are over and the task is the runner's. False while a
    step runs or is blocked. A film that never had steps is always the runner's."""
    if "film_step" not in (task.context or {}):
        return True
    if not between_steps(task):
        return False
    before = audit.snapshot(task)
    task.context = {k: v for k, v in task.context.items() if k != "film_step"}
    task.status, task.assigned_agent_id = enums.TaskStatus.IN_PROGRESS, None
    task.started_at = task.started_at or datetime.now(timezone.utc)
    audit.record(db, actor=ACTOR, action="task.film-hand-over", entity_type="task", entity_key=task.key,
                 reason="agent steps finished; the film runner reports from here", before=before,
                 after=audit.snapshot(task), task_id=task.id)
    return True


def report(db: Session, *, film: str, stage: str, state: str, at: datetime, detail: str = "",
           title: str | None = None) -> dict:
    """Apply one report. Returns the task key, what happened, and whether the founder should hear of it."""
    if at.tzinfo is None:
        raise BadTime("`at` needs a time zone")
    if at > datetime.now(timezone.utc) + MAX_AHEAD:
        raise BadTime("`at` is in the future; check the clock of the reporting host")
    at, key = at.astimezone(timezone.utc), f"film:{film}"
    created = False
    task = newest_task(db, key)
    if task is None:
        unit = db.scalar(select(models.BusinessUnit).where(models.BusinessUnit.key == "youtube"))
        try:
            task, created = open_task(db, film, title, status=enums.TaskStatus.IN_PROGRESS, business_unit_id=unit.id if unit else None,
                                      reason="first progress report of this film"), True
        except keys.DuplicateOpenWork:      # a concurrent first report won
            db.rollback()
            task = newest_task(db, key)
    if task.status in CLOSED:
        out = {"task": task.key, "ignored": "closed"}
        db.rollback()
        return out
    if not hand_over(db, task):      # an agent step still runs or is blocked: not the runner's turn
        out = {"task": task.key, "ignored": "preparing"}
        db.rollback()
        return out

    run = db.scalar(select(models.AgentRun).where(models.AgentRun.task_id == task.id, models.AgentRun.provider == PROVIDER)
                    .order_by(models.AgentRun.id.desc()).limit(1).with_for_update())
    detail = redact(detail)[:600]
    digest = hashlib.sha256(json.dumps([stage, state, detail]).encode()).hexdigest()[:16]
    seen = []       # reports already applied at exactly the newest time: two stages may end within one millisecond
    if run is not None:
        last = datetime.fromisoformat(run.tool_calls["at"])
        seen = run.tool_calls["seen"] if at == last else []
        if at < last or digest in seen:
            out = {"task": task.key, "ignored": "stale" if at < last else "duplicate"}
            db.rollback()
            return out

    before = audit.snapshot(task)
    if task.status == enums.TaskStatus.READY:      # a person marked the runner's film READY: this report is it going on
        task.status, task.error = enums.TaskStatus.IN_PROGRESS, None
    was_stopped = run is not None and run.status == FAILED
    if run is None or was_stopped or (run.status == SUCCEEDED and state != "ready"):
        run = models.AgentRun(task_id=task.id, provider=PROVIDER, status=STARTED, started_at=at)
        db.add(run)
    # The Desk offers "Accept result" on an open film only while this says so (desk/src/lib/close-task.ts).
    task.context = {**(task.context or {}), "film_state": state}
    line = f"{stage}: {state}" + (f" ({detail})" if detail else "")
    run.supervisor_notes = line
    run.tool_calls = {"film": film, "stage": stage, "state": state, "at": at.isoformat(), "seen": [*seen, digest]}
    if state == "stopped":
        run.status, run.ended_at, run.error = FAILED, at, line
        if task.status == enums.TaskStatus.IN_PROGRESS:
            task.status, task.error = enums.TaskStatus.BLOCKED, line
    elif state == "ready":
        run.status, run.ended_at = SUCCEEDED, at      # the film still has to be watched and published: the task stays open
    # Only our own stop is taken back. A task somebody else blocked or moved stays where they put it.
    if state != "stopped" and was_stopped and own_block(db, task, REPORTED):
        task.status, task.error = enums.TaskStatus.IN_PROGRESS, None
    if task.status.value != before["status"]:
        audit.record(db, actor=ACTOR, action=REPORTED, entity_type="task", entity_key=task.key, reason=line,
                     before=before, after=audit.snapshot(task), task_id=task.id)
    # A film's first report can be its stop: the founder hears of both.
    notices = [n for n, said in (("started", created), (state, state in ("stopped", "ready"))) if said]
    for notice in notices:
        # In the report's own transaction: a repeated report is a duplicate and could not make up for a lost event.
        event_type, severity = EVENTS[notice]
        db.add(models.Event(event_type=event_type, source=ACTOR, severity=severity, task_id=task.id,
                            payload={"title": f"Film {film}: {notice}", "detail": line},
                            dedupe_key=f"film:{film}:{notice}:{at.isoformat()}"))
    db.commit()
    return {"task": task.key, "ignored": None, "status": task.status.value, "notice": notices[0] if notices else None, "line": line}
