"""Progress of a film that is produced outside the worker (docs/AGENT_EXECUTION.md: outside runs report, they never decide).

    the film runner's journal  ->  relay on the youtube-auto host  ->  POST /webhooks/youtube-film

One film is one task and its stages are not tasks: REVIEW and every closed state are the founder's, so a chain of tasks
would stop at each link. The first report opens the task, already IN_PROGRESS, without an agent and without `autonomous`,
so the worker neither claims nor assigns it. The run has its own provider: worker.recover_stale ends only worker
providers' runs, and a film draws for hours.

This token can never move a task to REVIEW, DONE, CANCELLED or FAILED, and never touches a closed task.
"""
import hashlib
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import audit, enums, keys, models
from app.redact import redact

PROVIDER = "film-runner"
ACTOR = "youtube-auto"
MAX_AHEAD = timedelta(minutes=5)      # a report from a wrong clock would make every later one look old
CLOSED = (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED, enums.TaskStatus.FAILED)
STARTED, SUCCEEDED, FAILED = (enums.AgentRunStatus.STARTED, enums.AgentRunStatus.SUCCEEDED, enums.AgentRunStatus.FAILED)


class BadTime(ValueError):
    pass


def _aware(at: datetime) -> datetime:
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def _task(db: Session, key: str) -> models.Task | None:
    """The newest task of this film, open or closed, locked. dedupe_key is unique among open tasks only."""
    return db.scalar(select(models.Task).where(models.Task.dedupe_key == key).order_by(models.Task.id.desc()).limit(1)
                     .with_for_update().execution_options(populate_existing=True))


def _open(db: Session, key: str, film: str, title: str | None) -> models.Task:
    unit = db.scalar(select(models.BusinessUnit).where(models.BusinessUnit.key == "youtube"))
    task = models.Task(
        title=f"YouTube film: {redact(title or film)}"[:300],
        objective="Produce this film from its narration to the quality gate, then watch it in full and publish it.",
        success_criteria="The film passed its quality gate, was watched in full, and is public with its subtitles.",
        status=enums.TaskStatus.IN_PROGRESS, priority=enums.Priority.P1, risk_level=enums.RiskLevel.LOW,
        business_unit_id=unit.id if unit else None, created_by=ACTOR, dedupe_key=key,
        started_at=datetime.now(timezone.utc), context={"scope": "youtube-film", "film": film})
    keys.add_with_key(db, task, "TASK")
    audit.record(db, actor=ACTOR, action="task.create", entity_type="task", entity_key=task.key,
                 reason="first progress report of this film", after=audit.snapshot(task), task_id=task.id)
    return task


def report(db: Session, *, film: str, stage: str, state: str, at: datetime, detail: str = "",
           title: str | None = None) -> dict:
    """Apply one report. Returns the task key, what happened, and whether the founder should hear of it."""
    if at.tzinfo is None:
        raise BadTime("`at` needs a time zone")
    if at > datetime.now(timezone.utc) + MAX_AHEAD:
        raise BadTime("`at` is in the future; check the clock of the reporting host")
    at, key = at.astimezone(timezone.utc), f"film:{film}"
    created = False
    task = _task(db, key)
    if task is None:
        try:
            task, created = _open(db, key, film, title), True
        except keys.DuplicateOpenWork:      # a concurrent first report won
            db.rollback()
            task = _task(db, key)
    if task.status in CLOSED:
        out = {"task": task.key, "ignored": "closed"}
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
    if state != "stopped" and was_stopped and task.status == enums.TaskStatus.BLOCKED:
        task.status, task.error = enums.TaskStatus.IN_PROGRESS, None
    if task.status.value != before["status"] and not created:
        audit.record(db, actor=ACTOR, action="task.film-report", entity_type="task", entity_key=task.key, reason=line,
                     before=before, after=audit.snapshot(task), task_id=task.id)
    db.commit()
    return {"task": task.key, "ignored": None, "status": task.status.value,
            "notice": "started" if created else state if state in ("stopped", "ready") else None, "line": line}
