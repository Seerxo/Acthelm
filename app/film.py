"""Progress of a film that is produced outside the worker: its runner reports and never decides.

    the film runner's journal  ->  relay on the youtube-auto host  ->  POST /webhooks/youtube-film

One film is one task and its stages are not tasks: REVIEW and every closed state are the founder's, so a chain of tasks
would stop at each link. The first report opens the task, already IN_PROGRESS, without an agent and without `autonomous`,
so the worker neither claims nor assigns it. The run has its own provider: worker.recover_stale ends only worker
providers' runs, and a film draws for hours.

This token can never move a task to REVIEW, DONE, CANCELLED or FAILED, and never touches a closed task. It takes back only its
own stop: a block or any other status somebody else set stands (own_block). READY is the exception: a person gave the film back to
its runner with it, so the next report goes on from there, also when that report is a stop.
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
MAX_AGE = timedelta(days=366)
MAX_AHEAD = timedelta(minutes=5)      # a report from a wrong clock would make every later one look old
CLOSED = (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED, enums.TaskStatus.FAILED)
REPORTED = "task.film-report"
ENDS = {"ready": 1, "stopped": 2}       # of reports with the same time the highest counts, in any order: a stop is never lost
# notice -> the event in the Desk's activity: the start, the stop and the finished film, not every stage.
EVENTS = {"started": ("TASK_STARTED", enums.Severity.INFO), "ready": ("TASK_COMPLETED", enums.Severity.INFO),
          "stopped": ("TASK_BLOCKED", enums.Severity.MEDIUM)}
STARTED, SUCCEEDED, FAILED = (enums.AgentRunStatus.STARTED, enums.AgentRunStatus.SUCCEEDED, enums.AgentRunStatus.FAILED)


class BadReport(ValueError):
    """Nothing was changed."""


def newest_task(db: Session, key: str) -> models.Task | None:
    """The newest task of this film, open or closed, locked. dedupe_key is unique among open tasks only."""
    return db.scalar(select(models.Task).where(models.Task.dedupe_key == key).order_by(models.Task.id.desc()).limit(1)
                     .with_for_update().execution_options(populate_existing=True))


def own_block(db: Session, task: models.Task) -> bool:
    """Is the task BLOCKED by our own report, and has nobody else changed it since? The audit log is the proof: every route
    writes a row, also for a second BLOCKED that changes no column. The caller holds the task's row lock."""
    if task.status != enums.TaskStatus.BLOCKED:
        return False
    log = models.AuditLog
    about = or_(log.task_id == task.id, and_(log.entity_type == "task", log.entity_key == task.key))
    newest = db.scalar(select(log).where(about).order_by(log.id.desc()).limit(1))
    return (newest is not None and newest.actor == ACTOR and newest.action == REPORTED
            and (newest.after or {}).get("status") == enums.TaskStatus.BLOCKED.value)


def _open(db: Session, film: str, title: str | None) -> models.Task:
    unit = db.scalar(select(models.BusinessUnit).where(models.BusinessUnit.key == "youtube"))
    task = models.Task(
        title=f"YouTube film: {redact(title or film)}"[:300],
        objective="Produce this film to its quality gate, then watch it in full and publish it.",
        success_criteria="The film passed its quality gate, was watched in full, and is public with its subtitles.",
        status=enums.TaskStatus.IN_PROGRESS, priority=enums.Priority.P1, risk_level=enums.RiskLevel.LOW,
        business_unit_id=unit.id if unit else None, created_by=ACTOR, dedupe_key=f"film:{film}",
        started_at=datetime.now(timezone.utc), context={"scope": "youtube-film", "film": film})
    keys.add_with_key(db, task, "TASK")
    audit.record(db, actor=ACTOR, action="task.create", entity_type="task", entity_key=task.key,
                 reason="first progress report of this film", after=audit.snapshot(task), task_id=task.id)
    return task


def _text(value: str) -> str:
    """Text that the database can store: no NUL, and no lone surrogate."""
    return value.replace("\x00", "").encode("utf-8", "replace").decode()


def report(db: Session, *, film: str, stage: str, state: str, at: datetime, detail: str = "",
           title: str | None = None) -> dict:
    """Apply one report. Returns the task key, what happened, and the notice it left."""
    if at.tzinfo is None:
        raise BadReport("`at` needs a time zone")
    now = datetime.now(timezone.utc)
    if not now - MAX_AGE < at:
        raise BadReport("`at` is too old; check the clock of the reporting host")
    if at > now + MAX_AHEAD:
        raise BadReport("`at` is in the future; check the clock of the reporting host")
    if redact(film) != film or redact(stage) != stage:
        raise BadReport("the film or stage name looks like a secret")
    detail, title = redact(_text(detail))[:600], _text(title or "") or None
    at, key = at.astimezone(timezone.utc), f"film:{film}"
    created = False
    task = newest_task(db, key)
    if task is None:
        try:
            task, created = _open(db, film, title), True
        except keys.DuplicateOpenWork:      # a concurrent first report won
            db.rollback()
            task = newest_task(db, key)
    if task.status in CLOSED:
        out = {"task": task.key, "ignored": "closed"}
        db.rollback()
        return out

    run = db.scalar(select(models.AgentRun).where(models.AgentRun.task_id == task.id, models.AgentRun.provider == PROVIDER)
                    .order_by(models.AgentRun.id.desc()).limit(1).with_for_update())
    digest = hashlib.sha256(json.dumps([stage, state, detail]).encode()).hexdigest()[:16]
    seen = []       # reports already applied at exactly the newest time: two stages may end within one millisecond
    if run is not None:
        last = datetime.fromisoformat(run.tool_calls["at"])
        seen = run.tool_calls["seen"] if at == last else []
        # At the same time only a higher end follows an end: nothing may come later that would correct the film's state.
        end = ENDS.get(run.tool_calls["state"], 0)
        ended = at == last and end > 0 and ENDS.get(state, 0) <= end
        if at < last or digest in seen or ended:
            out = {"task": task.key, "ignored": "duplicate" if digest in seen else "stale"}
            db.rollback()
            return out

    before = audit.snapshot(task)
    # The film is its runner's while it is IN_PROGRESS, after the runner's own stop, and once a person gave it back with READY.
    ours = task.status in (enums.TaskStatus.IN_PROGRESS, enums.TaskStatus.READY) or own_block(db, task)
    if run is None or run.status == FAILED or (run.status == SUCCEEDED and state != "ready"):
        run = models.AgentRun(task_id=task.id, provider=PROVIDER, status=STARTED, started_at=at)
        db.add(run)
    # The Desk offers "Accept result" only while this says "ready" (desk/src/lib/close-task.ts).
    task.context = {**(task.context or {}), "film_state": state}
    line = f"{stage}: {state}" + (f" ({detail})" if detail else "")
    run.supervisor_notes = line
    run.tool_calls = {"film": film, "stage": stage, "state": state, "at": at.isoformat(), "seen": [*seen, digest]}
    if state == "stopped":
        run.status, run.ended_at, run.error = FAILED, at, line
    elif state == "ready":
        run.status, run.ended_at = SUCCEEDED, at      # the film still has to be watched and published: the task stays open
    if ours:
        task.status, task.error = (enums.TaskStatus.BLOCKED, line) if state == "stopped" else (enums.TaskStatus.IN_PROGRESS, None)
    if task.status.value != before["status"]:
        audit.record(db, actor=ACTOR, action=REPORTED, entity_type="task", entity_key=task.key, reason=line,
                     before=before, after=audit.snapshot(task), task_id=task.id)
    # A film's first report can be its stop: the Desk's activity shows both.
    notices = [n for n, said in (("started", created), (state, state in ("stopped", "ready"))) if said]
    for notice in notices:
        # In the report's own transaction: a repeated report is a duplicate and could not make up for a lost event.
        event_type, severity = EVENTS[notice]
        db.add(models.Event(event_type=event_type, source=ACTOR, severity=severity, task_id=task.id,
                            payload={"title": f"Film {film}: {notice}", "detail": line},
                            dedupe_key=f"film:{film}:{notice}:{at.isoformat()}"))
    db.commit()
    return {"task": task.key, "ignored": None, "status": task.status.value, "notice": notices[0] if notices else None, "line": line}
