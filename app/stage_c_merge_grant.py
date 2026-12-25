"""The founder's merge authorization for one exact head (a merge grant): issue it, withdraw it, and say why one does not count.

The founder gives and withdraws it in the Desk (POST /tasks/{key}/merge and /merge/revoke); the merge executor uses it
(app/stage_c_merge_executor.py).

A grant names one task, PR and head; it is short-lived (at most 30 minutes), audited, and spent once. It is its own
control_state row (KEY_PREFIX), never the coding or publication grant, so it can never start a coder. Every service shares the
database credential, so the row and its audit row prove nothing alone. Three things do:
  - a signature over every field the founder authorized (SIGNED), with a key only the API and the merge host hold;
  - the merge authority ledger, which says whether it was issued, withdrawn or used (merge_authority.denial);
  - the merge host's own review of that head by both reviewers (merge_review.denial).
issue_grant and revoke_grant follow the caller contract of app/merge_authority.py: the ledger's lock, then the row locks, and
every withdrawal in the ledger before it waits for a lock.

A spent grant (consumed_at) carries its merge attempt: {"state", "head", "no_call", "pr_state", "merged_on_github", ...}, which
the merge executor writes. The rules here refuse a new grant beside any attempt that does not prove that no merge call was made,
and let the founder give up on one whose PR is closed (_retire).
"""
import hashlib
import hmac
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app import approval_identity, audit, enums, merge_authority, merge_review, models, stage_c, stage_c_merge_gate, stage_c_merge_reader
from app.stage_c_merge_reader import _SHA, _now, _number, _rollback, _utc, ready_head

log = logging.getLogger("company.stage_c_merge_grant")

GRANT_KEY_ENV, GRANT_KEY_MIN = "STAGE_C_MERGE_GRANT_KEY", 32
SIGNED = ("task_key", "action", "pr_number", "head_sha", "issued_at", "expires_at", "issued_by", "release")
KEY_PREFIX = "stage-c-merge-grant:"
ACTION = "stage_c.merge"
GRANT_MAX_TTL = timedelta(minutes=30)
_KEY = re.compile(r"^TASK-\d{1,6}$")
SIGNATURE_INVALID = "merge_grant_signature_invalid"
OTHER_RELEASE = "merge_host_other_release"
INVALID = "merge_grant_invalid"
ATTEMPT_OPEN = ("IN_FLIGHT", "UNRESOLVED")            # a merge call may have been made and its outcome is not known


def _mac(*fields) -> str | None:
    """HMAC-SHA256 with the key the worker does not hold, or None without a usable key. Never logged."""
    key = os.environ.get(GRANT_KEY_ENV, "")
    if len(key) < GRANT_KEY_MIN:
        return None
    return hmac.new(key.encode(), json.dumps(fields).encode(), hashlib.sha256).hexdigest()


def _signature(v: dict) -> str | None:
    """Over everything the founder authorized (SIGNED)."""
    return _mac("acthelm-stage-c-merge-grant-v1", stage_c_merge_gate.REPOSITORY, *(v.get(k) for k in SIGNED))


def _release() -> str | None:
    """The release this process runs, as the deploy names it (COMPANY_OS_GIT_SHA), or None when that is not a full commit."""
    sha = os.environ.get("COMPANY_OS_GIT_SHA", "")
    return sha if _SHA.fullmatch(sha) else None


def _signed(v: dict, number: int | None) -> bool:
    """The grant is exactly what was signed when it was issued, for this PR."""
    want, got = _signature(v), v.get("signature")
    return (want is not None and isinstance(got, str) and hmac.compare_digest(want.encode(), got.encode())
            and number is not None and v.get("pr_number") == number)


def _bound_locks(db: Session) -> None:
    """A row lock another session holds is waited for a bounded time in this transaction, then OperationalError: a
    compromised worker holding one cannot keep a revocation or a grant waiting."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.set_config("lock_timeout", stage_c_merge_reader.ROW_LOCK_WAIT, True)))


def _value(row) -> dict:
    """The row's content; {} for one that is gone or malformed (any service can delete or rewrite it)."""
    return row.value if row is not None and isinstance(row.value, dict) else {}


def _grant_row(db: Session, task_key: str, *, lock: bool = False):
    """With lock: the task row first, then the grant row: the order of issue_grant, for every caller. An audit
    row naming the task needs a key-share lock on it, so the grant lock is not
    held without the task lock while one is written."""
    q = select(models.ControlState).where(models.ControlState.key == KEY_PREFIX + task_key)
    if lock:
        _bound_locks(db)
        db.execute(select(models.Task.id).where(models.Task.key == task_key).with_for_update())
        q = q.with_for_update()
    return db.scalar(q.execution_options(populate_existing=True))


def attempt_of(db: Session, task_key: str) -> dict | None:
    """The merge attempt recorded on this task's spent grant, or None."""
    row = _grant_row(db, task_key)
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    a = v.get("attempt")
    return a if isinstance(a, dict) and v.get("consumed_at") is not None else None


_REVOKED: dict[str, float] = {}      # task key -> time.monotonic() of its last revocation. One process issues and revokes
_ALL = "*"
_MEANWHILE = ("the merge authorization of this task was revoked, or agents were paused or resumed, while this request waited; "
              "nothing was authorized. Authorize it again if you still want the merge")


def _revoked_since(task_key: str, received: float) -> bool:
    return any(_REVOKED.get(k, received - 1) >= received for k in (task_key, _ALL))


def agents_switched() -> None:
    """Agents are being paused or resumed: an authorization that arrived before this is refused, also after a later resume."""
    _REVOKED[_ALL] = time.monotonic()


def issue_grant(db: Session, task: models.Task, head: str, typed: str, *, founder: str, ttl: timedelta = timedelta(minutes=15),
                now: datetime | None = None, received: float | None = None) -> dict:
    """The verified founder's merge authority for exactly `head`. `typed` is the head the founder typed (as
    for scripts/merge-pr); it must equal `head` and the head the task is READY_TO_MERGE for. `received`: when the founder's request
    arrived (time.monotonic()). It can wait long for the database or the lock: a revocation meanwhile refuses it, and its time
    limit runs from its arrival. Raises ValueError when refused."""
    received = time.monotonic() if received is None else received
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may issue a merge grant")
    try:
        with merge_authority.lock():                  # before the row locks, held until the commit
            if _revoked_since(task.key, received):
                raise ValueError(_MEANWHILE)
            waited = timedelta(seconds=time.monotonic() - received)
            if waited >= ttl:
                raise ValueError("this request waited longer than its time limit; nothing was authorized, try again")
            return _issue_row(db, task, head, typed, founder=founder, ttl=ttl, now=_now(now) - waited, received=received)
    except OperationalError:
        db.rollback()
        raise ValueError("the task is locked by another operation; nothing was authorized, try again") from None
    except merge_authority.Unavailable as exc:
        raise ValueError(f"the merge authorization cannot be recorded: {exc}") from None


def _issue_row(db: Session, task: models.Task, head: str, typed: str, *, founder: str, ttl: timedelta, now: datetime,
               received: float) -> dict:
    if not _KEY.fullmatch(task.key or "") or not _SHA.fullmatch(head or "") or typed != head \
            or not timedelta(0) < ttl <= GRANT_MAX_TTL:
        raise ValueError("a merge grant needs the exact 40-hex head typed again, and a ttl up to 30 minutes")
    from app import control
    if control.agents_paused(db):                     # read under the ledger's lock
        raise ValueError("agents are paused; nothing was authorized. Resume agents first, then authorize again")
    asked = task.key                                  # the task the founder named
    _bound_locks(db)
    db.refresh(task, with_for_update=True)
    if task.key != asked:                             # a database value: a grant under another key would survive the revocation of this one
        raise ValueError("the task changed while this request waited; nothing was authorized")
    if task.status != enums.TaskStatus.REVIEW or ready_head(task) != head:
        raise ValueError("the task is not READY_TO_MERGE for that exact head")
    key = KEY_PREFIX + task.key
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update()
                    .execution_options(populate_existing=True))
    before = dict(row.value) if row is not None and isinstance(row.value, dict) else None
    # A spent grant is replaced only when it is proven that no merge call was made under it. Every other state, known or
    # not (open, retired, merged, unrecorded, unreadable), refuses: a request GitHub received may still complete.
    if (before or {}).get("consumed_at") is not None and not _no_call(before.get("attempt")):
        raise ValueError("an earlier merge of this task has no settled outcome that proves no merge call was made; no new "
                         "grant is accepted (merge the PR yourself, or close it and continue in a new task)")
    value = {"task_key": task.key, "action": ACTION, "head_sha": head, "issued_at": now.isoformat(),
             "expires_at": (now + ttl).isoformat(), "issued_by": founder, "consumed_at": None, "revoked_at": None,
             "pr_number": _number(task), "release": _release()}
    if value["release"] is None:
        raise ValueError("the merge authorization cannot name its release: COMPANY_OS_GIT_SHA is not set in this process")
    value["signature"] = _signature(value)
    if value["signature"] is None or value["pr_number"] is None:
        raise ValueError(f"the merge authorization cannot be signed: {GRANT_KEY_ENV} is not set in this process, or the task "
                         "has no PR of this repository")
    if (denial := merge_review.denial(task, value["pr_number"], head)) is not None:
        raise ValueError(f"the merge host has no approving review of this head by both reviewers ({denial})")
    if any(kind == "called" for _, kind in merge_authority.records(task.key)):
        raise ValueError("a merge call may already have been made for this task (the ledger holds its record), whatever the "
                         "database says; no new grant is accepted (close the PR and continue in a new task)")
    if (value["pr_number"], head) in merge_authority.calls():
        raise ValueError("a merge call may already have been made for this PR at this head (the ledger holds its record); no "
                         "new grant is accepted for this head (close the PR and continue in a new task)")
    task_key = task.key
    merge_authority.withdraw(task_key)                # a newer grant replaces every older one, in the ledger too
    try:
        merge_authority.record_issued(task_key, value["signature"])
        if row is None:
            db.add(models.ControlState(key=key, value=value, updated_by=founder))
        else:
            row.value, row.updated_by = value, founder
        audit.record(db, actor=founder, action="stage-c.merge-grant.issue", entity_type="control_state", entity_key=key,
                     reason=f"{task_key} @ {head[:7]}", before=before, after=value, task_id=task.id)
        db.commit()
        # Last, still under the ledger's lock: a revocation that gave up waiting for it during a stall above found no grant
        # to withdraw. One that is noted after this finds the grant in the ledger.
        if _revoked_since(task_key, received):
            raise ValueError("revoked")
    except Exception as exc:  # noqa: BLE001 - the commit may have reached the database: only the ledger can take it back
        log.error("merge grant of %s not completed (%s)", task_key, type(exc).__name__)
        try:
            merge_authority.withdraw(task_key)
        except merge_authority.Unavailable:
            raise ValueError("it is unknown whether this merge is authorized: recording it failed, and so did taking it back. "
                             "Revoke the merge authorization now, until that is confirmed") from None
        finally:
            _rollback(db)
        raise ValueError(_MEANWHILE if _revoked_since(task_key, received) else "the merge authorization could not be completed "
                         "and was withdrawn; nothing is authorized, try again") from None
    return value


def _no_call(attempt) -> bool:
    """A spent grant that reached no merge call, as its attempt says. A database claim:
    _issue_row also asks the ledger, where the record of a call precedes the call."""
    return isinstance(attempt, dict) and attempt.get("state") == "NOT_MERGED" and attempt.get("no_call") is True


def _is_ready(task) -> bool:
    try:
        return ready_head(task) is not None
    except (TypeError, ValueError, AttributeError, KeyError):      # a malformed task retires nothing; the revocation itself goes on
        return False


def _retire(db: Session, task_key: str, *, actor: str, reason: str) -> bool:
    """The founder gives up on an attempt whose PR was last seen closed: the task becomes ABANDONED. This claims
    nothing about the merge: the attempt stays open, and the abandoned task accepts no grant."""
    row = _grant_row(db, task_key, lock=True)
    a = (row.value or {}).get("attempt") or {} if row is not None else {}
    task = db.scalar(select(models.Task).where(models.Task.key == task_key).execution_options(populate_existing=True))
    if (task is None or a.get("state") not in ATTEMPT_OPEN or a.get("pr_state") != "closed" or a.get("merged_on_github")
            or a.get("retired_at") or not _is_ready(task)):
        db.rollback()
        return False
    now = _now(None).isoformat()
    before = dict(row.value)
    row.value = {**before, "revoked_at": before.get("revoked_at") or now, "attempt": {**a, "retired_at": now}}
    audit.record(db, actor=actor, action="stage-c.merge-attempt.retired", entity_type="control_state", entity_key=row.key,
                 reason=reason, before=before, after=row.value, task_id=task.id)
    stage_c.advance(db, task, "ABANDONED", actor, {"commit": a.get("head"), "reason": "PR closed; the founder retired its "
                                                   "unresolved merge attempt"})
    db.commit()
    return True


def revoke_grant(db: Session, task_key: str, *, actor: str, reason: str = "revoked") -> bool:
    """The withdrawal is recorded in the merge authority ledger first (the worker cannot undo it there), then in the
    database. It is written before waiting for any lock, so whoever is about to use the grant and still waits for a lock sees it
    at the last check, and again under the ledger's lock, for a grant issued meanwhile. If the ledger cannot be written or locked,
    or the row stays locked, Unavailable is raised (after the database was updated, in the first case)."""
    if not isinstance(actor, str) or not (approval_identity.is_founder_id(actor) or actor.startswith("operator:")):
        raise PermissionError("revocation needs a verified founder or operator identity")
    try:
        try:
            _REVOKED[task_key] = time.monotonic()      # an authorization that still waits is refused (issue_grant)
            early = merge_authority.withdraw(task_key)
            with merge_authority.lock():
                _REVOKED[task_key] = time.monotonic()
                withdrawn = merge_authority.withdraw(task_key) or early
                return _revoke_row(db, task_key, actor=actor, reason=reason) or withdrawn
        except merge_authority.Unavailable:
            _revoke_row(db, task_key, actor=actor, reason=reason)
            raise
    except (OperationalError, PoolTimeout):
        db.rollback()
        raise merge_authority.Unavailable("the database is busy or the task is locked by another operation in it") from None


def _revoke_row(db: Session, task_key: str, *, actor: str, reason: str) -> bool:
    """Withdrawing authority is the safe direction (founder or host operator), as for the coding grant. For an unresolved
    attempt whose PR is closed, the founder's revocation also retires it (_retire)."""
    if not isinstance(actor, str) or not (approval_identity.is_founder_id(actor) or actor.startswith("operator:")):
        raise PermissionError("revocation needs a verified founder or operator identity")
    key = KEY_PREFIX + task_key
    _bound_locks(db)
    if (attempt_of(db, task_key) or {}).get("pr_state") == "closed" and approval_identity.is_founder_id(actor) \
            and _retire(db, task_key, actor=actor, reason=reason):
        return True
    _bound_locks(db)                                   # again: _retire may have ended the transaction it was set for
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update()
                    .execution_options(populate_existing=True))
    if row is None or not isinstance(row.value, dict):
        return False
    a = row.value.get("attempt") if isinstance(row.value.get("attempt"), dict) else {}
    if a.get("state") in ATTEMPT_OPEN and a.get("merged_on_github") and approval_identity.is_founder_id(actor):
        # GitHub shows the merge but recording it was refused: only the founder hands it to the founder-only merge review
        # (the Stage C worker then holds the task as MERGE_NOT_RECORDED, the existing recovery path).
        before = dict(row.value)
        row.value = {**before, "revoked_at": before.get("revoked_at") or _now(None).isoformat(),
                     "attempt": {**a, "state": "MERGED_UNRECORDED", "settled_at": _now(None).isoformat(),
                                 "reason": "handed to the founder's merge review"}}
        audit.record(db, actor=actor, action="stage-c.merge-attempt.merged_unrecorded", entity_type="control_state",
                     entity_key=key, reason=reason, before=before, after=row.value)
        db.commit()
        return True
    if row.value.get("revoked_at"):
        return False
    before = dict(row.value)
    row.value = {**before, "revoked_at": _now(None).isoformat()}
    audit.record(db, actor=actor, action="stage-c.merge-grant.revoke", entity_type="control_state", entity_key=key,
                 reason=reason, before=before, after=row.value)
    db.commit()
    return True


def authorized_until(db: Session, task: models.Task, head: str | None) -> str | None:
    """When the live grant for this head ends; None without one that a merge could use now. For display: the merge host asks again."""
    if head is None or grant_denial(db, task, head) is not None:
        return None
    return _value(_grant_row(db, task.key)).get("expires_at")


def grant_denial(db: Session, task: models.Task, head: str, now: datetime | None = None, *, lock: bool = False) -> str | None:
    """None when a live founder merge grant names this task and exactly this head."""
    key = KEY_PREFIX + task.key
    q = select(models.ControlState).where(models.ControlState.key == key)
    row = db.scalar(q.with_for_update().execution_options(populate_existing=True) if lock else q)
    if row is None:
        return "merge_grant_missing"
    v = row.value if isinstance(row.value, dict) else {}
    issued, expires, now = _utc(v.get("issued_at")), _utc(v.get("expires_at")), now
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "stage-c.merge-grant.issue", models.AuditLog.entity_key == key,
        models.AuditLog.actor == v.get("issued_by")).order_by(models.AuditLog.id.desc()).limit(1)).first()
    now = _now(now)                                            # after the reads, which can take any time
    after = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    if (not approval_identity.is_founder_id(v.get("issued_by")) or row.updated_by != v.get("issued_by")
            or v.get("action") != ACTION or v.get("task_key") != task.key or not issued or not expires
            or not timedelta(0) < expires - issued <= GRANT_MAX_TTL or issued > now + timedelta(minutes=1)
            or any(after.get(k) != v.get(k) for k in ("task_key", "head_sha", "issued_at", "expires_at", "issued_by"))):
        return INVALID
    if not _signed(v, _number(task)):
        return SIGNATURE_INVALID
    if v.get("head_sha") != head:
        return "merge_grant_head_mismatch"
    if v.get("revoked_at"):
        return "merge_grant_revoked"
    if v.get("consumed_at") is not None:
        return "merge_grant_consumed"
    if now >= expires:
        return "merge_grant_expired"
    if (said := merge_authority.denial(task.key, v["signature"], _number(task), head)) is not None:
        return said                                        # first: a withdrawn grant needs a new one, whatever the release
    if _release() is None or v.get("release") != _release():
        return OTHER_RELEASE
    return merge_review.denial(task, _number(task), head)
