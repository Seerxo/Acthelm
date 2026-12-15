"""G3: safe auto-close of a production-closed delivery, on both hosts. No new authority: production's founder still sets DONE
or CANCELLED (the status route), and the signed withdrawal (stage_c_handoff.closed / withdraw_import) is what ends the
import; this module only finishes the job without a person watching, in a fixed order.

Stage C (receiver) worker tick, per withdrawn import:
  1. RECONCILE FIRST. Never close over an unresolved external write: a run still going, a merge outcome UNKNOWN (the C6
     executor's call timed out), a merge GitHub made that was never recorded (MERGE_NOT_RECORDED), or a publication whose
     result is unknown (PR_FAILED). Where GitHub can say, the PR is read and the facts are recorded
     (`handoff.close_pr_observed`); that read is what resolves an unknown. "Still open" resolves an unknown merge only
     MERGE_SETTLE after the attempt: a call that timed out here can still complete on GitHub. Until resolved the import is
     CLOSE_WAITING_RECONCILE with the reason, visible on Stage C's Desk and in the report production reads.
  2. Then close: the import record is CLOSED (it was withdrawn: no grant, no claim, no run), and the Stage C task status
     follows the facts: DONE when its pipeline recorded MERGED, else CANCELLED. The facts (PR, merge commit, the
     MERGE_AFTER_AUTHORITY flag, PR open at close) are stored with the close.
  3. Idempotent and bounded: every state is persisted (`handoff-close:<id>`), retried with backoff (30 s doubling to
     15 min), at most MAX_ATTEMPTS, then CLOSE_BLOCKED, stated explicitly until the founder runs close-retry.

Production (sender) worker tick: after its own close is applied it reads Stage C's report once more WITHOUT an "open"
statement (a closed task is never polled again otherwise) and stores it, so the Desk shows the closed delivery with the merge
facts; it keeps reading, bounded, until Stage C reports the import CLOSED, then states STAGE_C_CLOSE_PENDING if it never does.
"""
import logging
from datetime import datetime, timedelta, timezone

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import approval_identity, audit, enums, models, stage_c_ci, stage_c_handoff as h

log = logging.getLogger("company.stage_c_close")

KEY_PREFIX = "handoff-close:"
MAX_ATTEMPTS = 12
MAX_PER_TICK = 3
FINAL_FETCH_ATTEMPTS = 20
# How old a merge attempt must be before "the PR is open" means it did not merge. The executor's own bounds end its merge
# call within about 4 minutes of the attempt's audit row (reads, token, re-check, then the 37 s call), and its token is
# revoked right after. The rest is margin for GitHub finishing a request it already accepted. We know no hard bound for
# that, so this is a residual limit: a merge it completes even later is NOT noticed, and the closed task keeps
# merged=false with pr_open_at_close=true. The backoff below passes this age by the 6th of MAX_ATTEMPTS.
MERGE_SETTLE = timedelta(minutes=10)
ACTOR = "stage-c-close"
WAITING, BLOCKED, CLOSED = "CLOSE_WAITING_RECONCILE", "CLOSE_BLOCKED", "CLOSED"


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _row(db: Session, hid: str, lock: bool = False) -> models.ControlState | None:
    q = select(models.ControlState).where(models.ControlState.key == KEY_PREFIX + hid)
    return db.scalar(q.with_for_update().execution_options(populate_existing=True) if lock else q)


def closure_view(db: Session, hid: str) -> dict | None:
    """What Stage C's report says about the close (display only): None until a withdrawal made it relevant."""
    row = _row(db, hid)
    v = row.value if row is not None and isinstance(row.value, dict) else None
    if v is None:
        return None
    facts = v.get("facts") if isinstance(v.get("facts"), dict) else {}
    return {"state": v.get("state"), "reason": v.get("reason"), "outcome": v.get("outcome"),
            "merged": facts.get("merged"), "merge_commit": facts.get("merge_commit"),
            "merge_after_authority": bool(facts.get("merge_after_authority")),
            "pr_open_at_close": facts.get("pr_open_at_close")}


def open_closures(db: Session) -> list[dict]:
    """Founder-visible: closes that are not finished (waiting for a reconcile, or blocked)."""
    out = []
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(KEY_PREFIX + "%"))):
        v = row.value if isinstance(row.value, dict) else {}
        if v.get("state") in (WAITING, BLOCKED):
            out.append({"task": v.get("task_key"), "state": v["state"], "reason": v.get("reason"),
                        "attempts": v.get("attempts")})
    return sorted(out, key=lambda x: str(x["task"]))


# ---------------------------------------------------------------- Stage C: reconcile first, then close
def _pr_number(task: models.Task) -> int | None:
    pr = (stage_c_ci.publication(task) or {}).get("pr") or ""
    tail = pr.rsplit("/", 1)[-1]
    return int(tail) if "/pull/" in pr and tail.isdigit() else None


def _stage(task: models.Task) -> str | None:
    return ((task.context or {}).get("improvement") or {}).get("stage")


def _merge_unresolved(db: Session, task: models.Task) -> datetime | None:
    """When the C6 executor last started a merge (or timed out) that no completion followed; None when there is none."""
    rows = list(db.scalars(select(models.AuditLog).where(
        models.AuditLog.entity_key == task.key, models.AuditLog.action.in_((
            "improvement.merge_executor.started", "improvement.merge_executor.unknown", "improvement.merge_completed")))
        .order_by(models.AuditLog.id)))
    last = next((r for r in reversed(rows)), None)
    if last is None or last.action == "improvement.merge_completed" or _stage(task) == "MERGED":
        return None
    return last.occurred_at if last.occurred_at.tzinfo else last.occurred_at.replace(tzinfo=timezone.utc)


def _observe(db: Session, task: models.Task, facts_fn, now: datetime) -> dict | None:
    """Read the PR once and record what GitHub says (an audit row). None when GitHub cannot say (the unknown stays)."""
    number = _pr_number(task)
    if number is None or facts_fn is None:
        return None
    try:
        facts = facts_fn(number)
    except Exception:  # noqa: BLE001 - an unreadable PR is an unresolved write, not a close
        return None
    seen = {"pr_number": number, "state": facts.get("state"), "merged": bool(facts.get("merged")),
            "head_sha": facts.get("head_sha"), "merge_commit": facts.get("merge_commit"),
            "merged_by": facts.get("merged_by")}
    audit.record(db, actor=ACTOR, action="handoff.close_pr_observed", entity_type="task", entity_key=task.key,
                 task_id=task.id, reason="PR state read before closing the import", after=seen)
    return seen


def unresolved(db: Session, task: models.Task, *, facts_fn=None, lookup_fn=None, now: datetime) -> tuple[str | None, dict]:
    """(reason, facts). A reason means an external write is not resolved and nothing may be closed over it."""
    facts: dict = {}
    if db.scalar(select(models.AgentRun.id).where(models.AgentRun.task_id == task.id,
                                                  models.AgentRun.status == enums.AgentRunStatus.STARTED).limit(1)):
        return "run_in_progress", facts
    error = task.error or ""
    attempted = _merge_unresolved(db, task)
    if error.startswith(stage_c_ci.MERGE_NOT_RECORDED) or attempted:
        seen = _observe(db, task, facts_fn, now)
        if seen is None:
            return ("merge_not_recorded" if error.startswith(stage_c_ci.MERGE_NOT_RECORDED) else "merge_unknown"), facts
        if attempted and not seen["merged"] and seen["state"] != "closed" and (
                seen["state"] != "open" or now - attempted < MERGE_SETTLE):
            return "merge_unknown", facts           # open this soon is not an answer (a closed PR can no longer merge)
        facts.update(seen)
        if seen["merged"] and _stage(task) != "MERGED":
            return "merge_not_recorded", facts      # GitHub merged it, the pipeline has not recorded it yet: reconcile first
    if error == "PR_FAILED":
        branch = f"task/{task.key}"
        found = lookup_fn(branch) if lookup_fn is not None else None
        if found is None:
            return "publication_unknown", facts
        facts.update(found)
    return None, facts


def _facts_at_close(task: models.Task, observed: dict) -> dict:
    stage = _stage(task)
    merged_ev = stage_c_ci._evidence(task, "MERGED") if stage == "MERGED" else {}
    pub = stage_c_ci.publication(task) or {}
    return {"stage": stage, "merged": stage == "MERGED", "pr": pub.get("pr"), "pr_head": pub.get("commit"),
            "merge_commit": merged_ev.get("merge_commit") or observed.get("merge_commit"),
            "merge_after_authority": (task.error or "").startswith(stage_c_ci.MERGE_AFTER_AUTHORITY),
            "pr_open_at_close": bool(pub) and stage != "MERGED" and observed.get("state") in (None, "open"),
            **({"observed": observed} if observed else {})}


def _backoff(attempts: int) -> timedelta:
    return min(timedelta(seconds=30 * 2 ** min(max(attempts - 1, 0), 10)), h.MAX_BACKOFF)


def _attempt(db: Session, hid: str, v: dict, *, facts_fn, lookup_fn, now: datetime) -> dict:
    task = db.scalar(select(models.Task).where(models.Task.key == v["task_key"]).with_for_update()
                     .execution_options(populate_existing=True))
    row = _row(db, hid, lock=True)
    value = dict(row.value) if row is not None else dict(v)
    if value.get("state") == CLOSED or task is None:
        db.commit()
        return {"task": v["task_key"], "outcome": "ALREADY_CLOSED"}
    reason, facts = unresolved(db, task, facts_fn=facts_fn, lookup_fn=lookup_fn, now=now)
    attempts = int(value.get("attempts") or 0) + 1
    if reason is not None:
        state = BLOCKED if attempts >= MAX_ATTEMPTS else WAITING
        new = {**value, "state": state, "reason": reason, "attempts": attempts, "since": value.get("since") or now.isoformat(),
               "next_check_at": (now + _backoff(attempts)).isoformat(), "facts": {**(value.get("facts") or {}), **facts}}
        if (value.get("state"), value.get("reason")) != (state, reason):     # one audit row per change, never per tick
            audit.record(db, actor=ACTOR, action="handoff.close_waiting" if state == WAITING else "handoff.close_blocked",
                         entity_type="task", entity_key=task.key, task_id=task.id,
                         reason=f"{state}: {reason}", after={"state": state, "reason": reason, "attempts": attempts})
        _save(db, hid, row, new)
        db.commit()
        return {"task": task.key, "outcome": state, "reason": reason}
    closed_facts = _facts_at_close(task, facts)
    previous = task.status
    if task.status not in (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED):
        task.status = enums.TaskStatus.DONE if closed_facts["merged"] else enums.TaskStatus.CANCELLED
        task.completed_at = now
    new = {**value, "state": CLOSED, "reason": None, "attempts": attempts, "closed_at": now.isoformat(),
           "outcome": task.status.value, "facts": {**(value.get("facts") or {}), **closed_facts}, "next_check_at": None}
    _save(db, hid, row, new)
    audit.record(db, actor=ACTOR, action="handoff.import_closed", entity_type="task", entity_key=task.key, task_id=task.id,
                 reason="withdrawn import closed after its external writes were resolved",
                 before={"status": previous.value}, after={"status": task.status.value, **{
                     k: closed_facts[k] for k in ("stage", "merged", "pr", "merge_commit", "merge_after_authority",
                                                  "pr_open_at_close")}})
    db.commit()
    return {"task": task.key, "outcome": CLOSED, "status": task.status.value}


def _save(db: Session, hid: str, row: models.ControlState | None, value: dict) -> None:
    if row is None:
        db.add(models.ControlState(key=KEY_PREFIX + hid, value=value, updated_by=ACTOR))
    else:
        row.value, row.updated_by = value, ACTOR


def _withdrawn(db: Session) -> list[tuple[str, dict]]:
    out = []
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(h.KEY_PREFIX + "%"))):
        v = row.value if isinstance(row.value, dict) else {}
        if v.get("withdrawn_at") and v.get("task_key"):
            out.append((row.key[len(h.KEY_PREFIX):], v))
    return sorted(out)


def tick(db: Session, *, facts_fn=None, lookup_fn=None, now: datetime | None = None) -> list[dict]:
    """Stage C worker tick: at most MAX_PER_TICK withdrawn imports advance. Nothing unless this is a receiver."""
    if not h.receiver_enabled():
        return []
    now, out = _now(now), []
    for hid, v in _withdrawn(db):
        state = _row(db, hid)
        sv = state.value if state is not None and isinstance(state.value, dict) else {}
        if sv.get("state") in (CLOSED, BLOCKED):
            continue
        due = h._utc(sv.get("next_check_at"))
        if due is not None and due > now:
            continue
        try:
            out.append(_attempt(db, hid, v, facts_fn=facts_fn, lookup_fn=lookup_fn, now=now))
        except Exception:  # noqa: BLE001 - one import never stops the tick; only the class is logged
            db.rollback()
            log.error("close failed for import %s", hid[:8])
        if len(out) >= MAX_PER_TICK:
            break
    return out


def retry(db: Session, task: models.Task, *, actor: str) -> bool:
    """The founder re-opens a CLOSE_BLOCKED close for another bounded series of attempts."""
    if not approval_identity.is_founder_id(actor):
        raise PermissionError("only the verified founder may retry a blocked close")
    rec = h.import_record(db, task)
    row = _row(db, rec[0], lock=True) if rec else None
    if row is None or not isinstance(row.value, dict) or row.value.get("state") != BLOCKED:
        return False
    row.value, row.updated_by = {**row.value, "state": WAITING, "attempts": 0, "next_check_at": None}, actor
    audit.record(db, actor=actor, action="handoff.close_retry", entity_type="task", entity_key=task.key, task_id=task.id,
                 reason="founder re-opened a blocked close")
    db.commit()
    return True


# ---------------------------------------------------------------- production: one final read after the close
def final_fetch(db: Session, transport: h.Transport | None = None, *, now: datetime | None = None) -> list[dict]:
    """Production worker tick: for closed releases, read Stage C's report (no "open" statement) until it says CLOSED, so the
    Desk shows the closed delivery with the merge facts; bounded, then STAGE_C_CLOSE_PENDING is stated, never silent."""
    if not h.sender_enabled() or h._signing_key() is None or not h.access_credentials():
        return []
    at, out = _now(now), []
    tasks = db.scalars(select(models.Task).where(
        models.Task.context["remote_stage_c"]["close_state"].as_string() == "CLOSED").order_by(models.Task.id)).all()
    for task in tasks:
        remote = h._remote(db, task)
        fin = (remote or {}).get("final_fetch") if isinstance((remote or {}).get("final_fetch"), dict) else {}
        due = h._utc(fin.get("next_at"))
        if remote is None or fin.get("state") in ("DONE", "STAGE_C_CLOSE_PENDING") or (due is not None and due > at):
            continue
        out.append(_fetch_one(db, task.id, transport or h.http_transport, at))
        if len(out) >= h.REQUESTS_PER_TICK:
            break
    return out


def _fetch_one(db: Session, task_id: int, transport, at: datetime) -> dict:
    task = h._locked(db, task_id)
    remote = h._remote(db, task) if task is not None else None
    if remote is None:
        db.commit()
        return {"task_id": task_id, "outcome": "SKIPPED"}
    path = h.API_PREFIX + remote["id"]
    db.commit()
    status, reply, sig, bound = h._send(transport, "GET", path, None, None)
    task = h._locked(db, task_id)
    remote = h._remote(db, task)
    fin = dict(remote.get("final_fetch") or {})
    attempts = int(fin.get("attempts") or 0) + 1
    snap, code = None, None
    data = h._verified("GET", path, status, bound, reply, sig) if status == 200 else None
    if status != 200:
        code = h._transport_code(status)
    elif data is None:
        code = "BAD_MAC"
    else:
        try:
            snap = h.Snapshot.model_validate(data)
        except ValidationError:
            code = "BAD_RESPONSE"
        else:
            if snap.id != remote["id"] or snap.payload_sha256 != remote["payload_sha256"] \
                    or snap.task_key != remote.get("remote_task_key"):
                snap, code = None, "BINDING_MISMATCH"
    closed = snap is not None and snap.closure is not None and snap.closure.state == CLOSED
    if snap is not None:
        task.artifacts = {**(task.artifacts or {}), "remote_stage_c": {
            "observed_at": at.isoformat(), "generated_at": snap.generated_at.isoformat(), "snapshot": snap.model_dump(mode="json")}}
    state = "DONE" if closed else "STAGE_C_CLOSE_PENDING" if attempts >= FINAL_FETCH_ATTEMPTS else "READING"
    h._transition(db, task, **({"final_fetch": {"state": state, "attempts": attempts, "last_error_code": code,
                                                "next_at": (at + h._backoff(attempts)).isoformat(),
                                                "closure": (snap.closure.state if snap is not None and snap.closure else None)}}))
    if state != fin.get("state") and state in ("DONE", "STAGE_C_CLOSE_PENDING"):
        audit.record(db, actor=ACTOR, action="handoff.final_fetch", entity_type="task", entity_key=task.key, task_id=task.id,
                     reason=f"final read of Stage C's report: {state}", after={"state": state, "attempts": attempts})
    db.commit()
    return {"task": task.key, "outcome": state, **({"code": code} if code else {})}
