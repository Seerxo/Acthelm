"""C6: the Stage C merge executor. It merges a READY_TO_MERGE Stage C PR ONLY under an explicit founder merge grant for
that exact head, through the existing merge gate, and records the result the same way scripts/merge-pr does.

Authority (any miss refuses; nothing here widens the founder's merge default):
  0. the merge host's own review of that head, kept in the merge authority ledger (merge_review);
  1. a per-task FOUNDER MERGE GRANT: issued through the Desk (POST /tasks/{key}/merge) by the verified founder, naming the
     exact head the founder typed, short-lived (<= 30 min), audited, spent once. It is its own row (a merge scope
     of the per-task founder grant), never the singleton coding/publication grant, so it can never start a coder. The API
     signs it (GRANT_KEY_ENV, held by the API and the merge host only): the database credential is shared by every
     service, so a row alone, or its audit row, is never the founder's authority;
  2. stage_c_merge_gate.authorize on live GitHub facts: independent reviewer APPROVE for exactly that head, reviewer is not
     the coder (Codex vs Claude), CI success on the exact head, delivery-evidence commit == PR head (stage_c_ci._eligibility);
  3. authorize again right before the merge call (the re-check merge-pr makes; it must return the same authorization id).
The merge call is bounded (timeout -k) like scripts/merge-pr. Before it, the spent grant and a durable merge ATTEMPT are
committed; the call runs under the ledger's lock and the grant row's, so revocation serializes with it; afterwards GitHub's PR state settles
the attempt only when it shows the merge; anything else stays IN_FLIGHT, then UNRESOLVED, visible in the Desk and never
retried (see "the merge attempt" below for exactly what is and is not guaranteed). Recording goes through
stage_c_merge_gate.complete, which accepts the App's login as merger only with that durable attempt for the exact head.
Acthelm never claims who performed the merge beyond GitHub's merged_by.

CREDENTIAL (founder GO 2026-12-03): a dedicated GitHub App, installed on Seerxo/Acthelm only (app/stage_c_merge_app.py). Per
merge the executor mints a short-lived installation token limited to that repository and to Contents: write + Pull requests:
read, uses it for the reads before the spend and right before the merge call (read_base) and for that call, revokes it, and does not log or
store it. No App configuration, or any App-auth error, means no
merge: never a fallback to another token. ENABLE_STAGE_C_MERGE_EXECUTOR defaults off.
"""
import contextlib
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import subprocess
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError, SQLAlchemyError, TimeoutError as PoolTimeout
from sqlalchemy.orm import Session

from app import (approval_identity, audit, enums, main_watch, merge_authority, merge_review, models, repo_guardian_github, stage_c,
                 stage_c_ci, stage_c_merge_app, stage_c_merge_gate)

log = logging.getLogger("company.stage_c_merge_executor")

FLAG = "ENABLE_STAGE_C_MERGE_EXECUTOR"
GRANT_KEY_ENV, GRANT_KEY_MIN = "STAGE_C_MERGE_GRANT_KEY", 32
SIGNED = ("task_key", "action", "pr_number", "head_sha", "issued_at", "expires_at", "issued_by", "release")
KEY_PREFIX = "stage-c-merge-grant:"
ACTION = "stage_c.merge"
GRANT_MAX_TTL = timedelta(minutes=30)
MERGE_CALL_TIMEOUT, KILL_GRACE = 30, 2        # the same bounds as scripts/merge-pr
VERIFY_TRIES, VERIFY_INTERVAL = 6, 5
MAX_PER_TICK = 1
COMPARE_FILES = 300                         # GitHub's comparison lists at most this many files
RECONCILE_WINDOW = timedelta(hours=24)   # an UNKNOWN merge outcome is re-read from GitHub this long, then left to the founder
REVOKE_TRIES, REVOKE_BACKOFF = 3, (1, 3)      # attempts in all, and the waits between them
APP_COOLDOWN = timedelta(minutes=5)                   # after an App auth failure no token is minted for this long
HEARTBEAT_FRESH = timedelta(minutes=3)
READ_CHECK = timedelta(minutes=10)                    # an idle host, enabled or not, proves its read token this often
ACTOR = "stage-c-merge-executor"
MAX_PROBLEMS = 20                                     # unusable rows named in the Desk per loop; the rest are counted
ROW_LOCK_WAIT = "5s"
BASE_READ_TIMEOUT = 10                       # four such reads are made while the ledger lock is held (merge_authority.LOCK_WAIT)
_SHA = re.compile(r"^[0-9a-f]{40}$")
MAIN_MOVED = "main moved past the commit this change was reviewed against: close this PR and continue in a new task, which starts from main"
_KEY = re.compile(r"^TASK-\d{1,6}$")


def enabled() -> bool:
    return os.environ.get(FLAG, "false").lower() == "true" and stage_c_merge_app.configured()


HOST_STATES = ("enabled", "disabled", "paused", "cooling", "github_unreadable")


def host_view(now: datetime | None = None) -> dict:
    """What the merge host (the only process holding the App key) will do, from its own heartbeat in the ledger; the API
    process does not have the App configuration, so its enabled() says nothing. state: "enabled" only when the heartbeat is
    fresh, agents are not paused, no App cooldown runs and the last reads of GitHub did not all fail (github_read is None until
    the first one); otherwise the reason (HOST_STATES)."""
    try:
        v = merge_authority.read_state(merge_authority.HOST_STATE) or {}
    except merge_authority.Unavailable:                         # main_watch.attention says so
        v = {}
    at, now = _utc(v.get("at")), _now(now)
    fresh = at is not None and now - at < HEARTBEAT_FRESH
    state = ("disabled" if v.get("enabled") is not True or not fresh else "paused" if v.get("paused")
             else "cooling" if (_utc(v.get("app_cooldown_until")) or now) > now
             else "github_unreadable" if v.get("github_read") == "failed" else "enabled")
    return {"state": state, "running": fresh, "heartbeat_at": v.get("at"), "github_read": v.get("github_read"),
            "github_read_at": v.get("github_read_at")}


def host_state(now: datetime | None = None) -> str:
    return host_view(now)["state"]


def _heartbeat(now: datetime | None, **extra) -> dict:
    """Written by the merge loop only (one writer). A ledger that cannot be written stops no reconciliation: the heartbeat
    then goes stale, which the Desk shows as a host that is not running."""
    try:
        value = {**(merge_authority.read_state(merge_authority.HOST_STATE) or {}), "enabled": True, **extra,
                 "at": _now(now).isoformat()}
        merge_authority.write_state(value, merge_authority.HOST_STATE)
        return value
    except merge_authority.Unavailable as exc:
        log.error("merge host heartbeat not recorded (%s)", exc)
        return {}


class NotAGrant(ValueError):
    """The row names no task, or is not what the API wrote when it issued the grant."""


def _problem(row: str, exc: Exception) -> dict:
    """One row a loop could not handle, as the Desk shows it: its key and the error's type, no content of the row."""
    why = ("not an authorization the API issued, or it was altered. Authorize the merge again on the task" if isinstance(exc, NotAGrant)
           else f"{type(exc).__name__} while handling it")
    return {"row": re.sub(r"[^\w:-]", "?", str(row))[:80], "why": f"{why}; the other rows are handled"}


def _named(problems: list[dict]) -> list[dict]:
    more = len(problems) - MAX_PROBLEMS
    return problems[:MAX_PROBLEMS] + ([{"row": f"{more} more", "why": "see the merge host's log"}] if more > 0 else [])


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(timezone.utc)


def _utc(text) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


# ---------------------------------------------------------------- the founder merge grant
def ready_head(task: models.Task) -> str | None:
    """The head the task is READY_TO_MERGE for (the recorded evidence), or None."""
    imp = ((task.context or {}).get("improvement") or {})
    head = stage_c_ci._evidence(task, "READY_TO_MERGE").get("commit")
    return head if imp.get("stage") == "READY_TO_MERGE" and isinstance(head, str) and _SHA.fullmatch(head) else None


def _mac(*fields) -> str | None:
    """HMAC-SHA256 with the key the worker does not hold, or None without a usable key. Never logged."""
    key = os.environ.get(GRANT_KEY_ENV, "")
    if len(key) < GRANT_KEY_MIN:
        return None
    return hmac.new(key.encode(), json.dumps(fields).encode(), hashlib.sha256).hexdigest()


def _signature(v: dict) -> str | None:
    """Over everything the founder authorized (SIGNED)."""
    return _mac("acthelm-stage-c-merge-grant-v1", stage_c_merge_gate.REPOSITORY, *(v.get(k) for k in SIGNED))


def _login_proof(signature, login) -> str | None:
    """The merge host's own statement of which App login this grant's call is made as."""
    return _mac("acthelm-stage-c-merger-login-v1", signature, login)


def _release() -> str | None:
    """The release this process runs, as the deploy names it, or None when that is not a full commit."""
    sha = os.environ.get("COMPANY_OS_GIT_SHA", "")
    return sha if _SHA.fullmatch(sha) else None


def _signed(v: dict, number: int | None) -> bool:
    """The grant is exactly what the API signed, for this PR."""
    want, got = _signature(v), v.get("signature")
    return (want is not None and isinstance(got, str) and hmac.compare_digest(want.encode(), got.encode())
            and number is not None and v.get("pr_number") == number)


def _bound_locks(db: Session) -> None:
    """A row lock another session holds is waited for a bounded time in this transaction, then OperationalError: a
    compromised worker holding one cannot keep a revocation, a grant or the merge host waiting."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.set_config("lock_timeout", ROW_LOCK_WAIT, True)))


_REVOKED: dict[str, float] = {}      # task key -> time.monotonic() of its last revocation. The API, which alone issues and revokes, is one process
_ALL = "*"                            # in _REVOKED: every task, when agents were paused or resumed (POST /control/agents)


_MEANWHILE = ("the merge authorization of this task was revoked, or agents were paused or resumed, while this request waited; "
              "nothing was authorized. Authorize it again if you still want the merge")


def _revoked_since(task_key: str, received: float) -> bool:
    return any(_REVOKED.get(k, received - 1) >= received for k in (task_key, _ALL))


def agents_switched() -> None:
    """Agents are being paused or resumed: an authorization that arrived before this is refused, also after a later resume."""
    _REVOKED[_ALL] = time.monotonic()


def issue_grant(db: Session, task: models.Task, head: str, typed: str, *, founder: str, ttl: timedelta = timedelta(minutes=15),
                now: datetime | None = None, received: float | None = None) -> dict:
    """The verified founder's merge authority for exactly `head`. `typed` is the head the founder typed (merge-pr's
    confirmation); it must equal `head` and the head the task is READY_TO_MERGE for. `received`: when the founder's request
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
    if control.agents_paused(db):                     # read under the ledger's lock: a pause withdraws grants under it, after it is stored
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
                         "grant is accepted (merge the PR yourself, which GitHub refuses while only the merge App may change "
                         "main; or close it and continue in a new task)")
    value = {"task_key": task.key, "action": ACTION, "head_sha": head, "issued_at": now.isoformat(),
             "expires_at": (now + ttl).isoformat(), "issued_by": founder, "consumed_at": None, "revoked_at": None,
             "pr_number": _number(task), "release": _release()}
    if value["release"] is None:
        raise ValueError("the merge authorization cannot name its release: COMPANY_OS_GIT_SHA is not set on the API")
    value["signature"] = _signature(value)
    if value["signature"] is None or value["pr_number"] is None:
        raise ValueError(f"the merge authorization cannot be signed: {GRANT_KEY_ENV} is not set on the API, or the task "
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
                             "Revoke the merge authorization now, until the Desk confirms it") from None
        finally:
            _rollback(db)
        raise ValueError(_MEANWHILE if _revoked_since(task_key, received) else "the merge authorization could not be completed "
                         "and was withdrawn; nothing is authorized, try again") from None
    return value


def _no_call(attempt) -> bool:
    """A spent grant that reached no merge call, as the merge host settled it (_execute, _settle_uncalled). A database claim:
    _issue_row also asks the ledger, where the record of a call precedes the call."""
    return isinstance(attempt, dict) and attempt.get("state") == "NOT_MERGED" and attempt.get("no_call") is True


def _is_ready(task) -> bool:
    try:
        return ready_head(task) is not None
    except (TypeError, ValueError, AttributeError, KeyError):      # a malformed task retires nothing; the revocation itself goes on
        return False


def _retire(db: Session, task_key: str, *, actor: str, reason: str) -> bool:
    """The founder gives up on an attempt whose PR the host last saw closed: the task becomes ABANDONED. This claims
    nothing about the merge: the attempt stays open for the host, and the abandoned task accepts no grant."""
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
    database. It is written before waiting for any lock, so a merge host that is itself still waiting for one sees it at its
    last check, and again under the ledger's lock, for a grant issued meanwhile. If the ledger cannot be written or locked,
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


SIGNATURE_INVALID = "merge_grant_signature_invalid"
OTHER_RELEASE = "merge_host_other_release"             # a release does not recreate the merge host: it merges nothing until then
_ALTERED = "the merge authority ledger says otherwise than the database: the database record may have been altered"
_WITHDRAWN = ("this authorization was withdrawn: after it was given, agents were paused or the API started again (as in every release), "
              "or the database record was altered. Authorize the merge again")
_USED = ("the merge authority ledger says this authorization was used: the merge host stopped while using it, or the database "
         "record was altered. Unless a merge call is on record, authorize the merge again")
UNTRUSTED = {SIGNATURE_INVALID: "this authorization's signature does not verify: it was not written by the API, or the API "
             f"and the merge host have different {GRANT_KEY_ENV} values",
             OTHER_RELEASE: "the merge host does not run the release of the API that signed this authorization. Recreate the "
             "merge host (docs/runbooks/stage-c-merge-app.md, step 6)",
             "merge_authority_unavailable": f"the merge host cannot read the merge authority directory "
             f"({merge_authority.DIR_ENV})", "merge_grant_not_issued": _ALTERED, "merge_grant_revoked": _WITHDRAWN,
             "merge_grant_consumed": _USED,             # a live-looking row (tick skips rows that say spent or revoked)
             "merge_review_changed": "the task's objective, criteria or PR changed after the merge host's review. Restore them, "
             "or close the PR and continue in a new task",
             "merge_review_rejected": "a reviewer of the merge host rejected this head. Close the PR and continue in a new task",
             "merge_review_interrupted": "a review of this commit under another task is under way, or its answer was lost and may have "
                                         "been a rejection. If this stays for 15 minutes, close the PR and continue in a new task",
             "merge_review_missing": "the merge host has no approval of this head by both reviewers on record"}
INVALID = "merge_grant_invalid"                        # not shown by attention(): nothing such a row says can be relied on
REJECTED = "merge_review_rejected"
RENEW = {SIGNATURE_INVALID, "merge_grant_not_issued", "merge_grant_revoked", "merge_grant_consumed"}    # no retry can use these
CLOSE = "A merge call for this PR and head is on record: close the PR and continue in a new task"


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
        return "merge_grant_invalid"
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


# ---------------------------------------------------------------- the merge attempt (durable, written before the call)
# What is and is not guaranteed around the external GitHub merge (there is no atomicity across the two systems):
# - The grant is recorded as spent in the ledger, then its ATTEMPT (state IN_FLIGHT, exact head, the App's login) is
#   committed, BEFORE any merge call. The call itself is recorded in the ledger before it is made.
# - The merge call is made while holding the ledger's lock, the task row's and the grant row's, after re-reading revocation
#   and expiry under them (the gate's re-check there flushes and does not commit). A revocation in the ledger before that
#   re-read prevents the call. One issued after it waits for the call (the call is bounded) and then takes effect; the call
#   may already have merged on GitHub, so its outcome is reconciled and shown in the Desk.
# - GitHub's PR state is what says whether a merge happened. A merge is recorded as AUTHORIZED only with durable evidence:
#   this task's spent grant carries an open attempt for exactly that head and the ledger holds its call. Any other merge
#   (another client, another token) keeps the gate's founder-only rule.
# - Once the merge call may have been made (the ledger holds a call record), only GitHub showing the PR merged settles the
#   attempt. An open PR, a moved or restored head, a closed PR (it can be reopened), an exit code and elapsed time prove
#   nothing: a request GitHub received may still complete. The attempt stays IN_FLIGHT for RECONCILE_WINDOW, then
#   UNRESOLVED, and the host keeps reading GitHub for it.
# - NOT_MERGED with no_call=True: the merge host knows it made no call. Either the pass that spent the grant refused before
#   the call, or a later pass found the spend in the ledger without a call record (_settle_uncalled: the host stopped
#   between the two). A new grant may replace such an attempt (issue_grant).
# - Where a stop leaves things: before the ledger's spend, the grant is still live. After it and before the commit, the
#   database shows a live grant the ledger refuses: the founder authorizes again. After the commit and before the call
#   record: _settle_uncalled. After the call record: open until GitHub shows the merge.
# - Recovery without a new grant: the founder merges the PR (scripts/merge-pr or GitHub) and the host records it; or
#   closes the PR and revokes the authorization in the Desk, which retires the attempt (revoke_grant): the task becomes
#   ABANDONED and the work continues as a new task. The host still watches a retired attempt, and a reopened PR or a
#   late merge is shown in the Desk again (attention()).
ATTEMPT_OPEN = ("IN_FLIGHT", "UNRESOLVED")
STALE_IN_FLIGHT = timedelta(seconds=MERGE_CALL_TIMEOUT + KILL_GRACE + VERIFY_TRIES * VERIFY_INTERVAL + 60)


def _grant_row(db: Session, task_key: str, *, lock: bool = False):
    """With lock: the task row first, then the grant row: the order of issue_grant, the spend, the call, settling and
    recording. An audit row naming the task needs a key-share lock on it, so the grant lock is not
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


def _value(row) -> dict:
    """The row's content; {} for one that is gone or malformed (any service can delete or rewrite it)."""
    return row.value if row is not None and isinstance(row.value, dict) else {}


def _set_attempt(db: Session, row, task: models.Task, **changes) -> None:
    """Nothing on a row that is gone: the ledger, not this row, decides what follows."""
    if not (before := dict(_value(row))):
        return
    row.value = {**before, "attempt": {**(before.get("attempt") or {}), **changes}}
    audit.record(db, actor=ACTOR, action="stage-c.merge-attempt." + str(changes.get("state", "update")).lower(),
                 entity_type="control_state", entity_key=row.key, task_id=task.id, before=before, after=row.value,
                 reason=str(changes.get("reason", ""))[:300] or None)


def _late_denial(v: dict, key: str, spent: str, number: int, head: str, now: datetime | None, spend_id: str) -> str | None:
    """Under the row lock, after the spend: None only while the grant is still THE one this pass spent (same spend, its
    attempt still IN_FLIGHT: not settled, not replaced by a new grant), as signed, for this head, unrevoked, unexpired. The
    spend id is a database value and can be copied onto another grant, another task's too: the row must still be the grant
    `spent` of task `key`, and the ledger is asked about exactly that one."""
    expires = _utc(v.get("expires_at"))
    a = v.get("attempt") if isinstance(v.get("attempt"), dict) else {}
    if v.get("spend_id") != spend_id or a.get("spend_id") != spend_id or a.get("state") != "IN_FLIGHT" \
            or v.get("task_key") != key or v.get("signature") != spent:
        return "merge_grant_replaced"
    if not _signed(v, number):
        return SIGNATURE_INVALID
    if v.get("head_sha") != head:
        return "merge_grant_head_mismatch"
    if v.get("revoked_at"):
        return "merge_grant_revoked"
    if expires is None or _now(now) >= expires:
        return "merge_grant_expired"
    return merge_authority.denial(key, spent, number, head, spent=True)


def _paused(db: Session) -> str | None:
    """The kill switch, read again before a grant is spent, under the locks before the grant's own last check, and once more
    after the call is recorded, right before the merge call: a pass can wait minutes for GitHub and for locks after tick() read it."""
    from app import control
    return "agents are paused" if control.agents_paused(db) else None


def _spend(db: Session, task: models.Task, head: str, now: datetime | None, login: str, authorization_id,
           spend_id: str) -> str | None:
    """Spend the grant once and record the attempt, in the caller's transaction, under the TASK row lock and then the
    grant row lock. The spend is in the ledger when this returns None, before the caller commits: from then on no database
    row makes this grant usable. The task lock serializes with the Stage C worker, which judges a PR
    only under that lock and skips it once an attempt exists: so the worker never sees this merge without the attempt."""
    _bound_locks(db)
    locked = db.scalar(select(models.Task).where(models.Task.id == task.id).with_for_update()
                       .execution_options(populate_existing=True))
    imp = ((locked.context or {}).get("improvement") or {}) if locked is not None else {}
    if locked is None or locked.status != enums.TaskStatus.REVIEW or imp.get("stage") != "READY_TO_MERGE" \
            or ready_head(locked) != head:
        return "the task is no longer ready to merge at this head"
    if denial := grant_denial(db, task, head, now, lock=True):
        return denial
    row = _grant_row(db, task.key)
    before = dict(row.value)
    row.value = {**before, "consumed_at": _now(now).isoformat(), "spend_id": spend_id}
    audit.record(db, actor=ACTOR, action="stage-c.merge-grant.consume", entity_type="control_state",
                 entity_key=row.key, reason=f"{task.key} @ {head[:7]}", before=before, after=row.value, task_id=task.id)
    _set_attempt(db, row, task, state="IN_FLIGHT", head=head, started_at=_now(now).isoformat(), merger_login=login,
                 merger_proof=_login_proof(before["signature"], login),
                 authorization_id=authorization_id, spend_id=spend_id, reason="grant spent; the merge call comes next")
    db.flush()                                                   # what the database refuses, it refuses before the spend
    try:
        merge_authority.record(task.key, before["signature"], "spent")
    except merge_authority.Unavailable:
        return "merge_authority_unavailable"
    return None


# ---------------------------------------------------------------- the bounded GitHub merge call
def gh_merge(number: int, head: str, token: str, run=subprocess.run) -> tuple[int, str]:
    """Merge exactly `head` into main, bounded by timeout -k, with the installation token only in this call's environment.
    POST /merges names both the target branch and the commit; the pull request's own merge call names no target, so a PR
    retargeted after the last read would be merged elsewhere. main's ruleset (_strict_ruleset) lets GitHub accept this only while
    an open PR against main has this head, is up to date and has green checks; GitHub then shows an open PR with this head as merged."""
    # A MINIMAL environment: nothing of this process's own (database URL, other tokens, the key file's path) reaches gh.
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "LANG": "C", "GH_TOKEN": token,
           "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    try:
        out = run(["timeout", "-k", str(KILL_GRACE), str(MERGE_CALL_TIMEOUT), "gh", "api", "--method", "POST",
                   f"repos/{stage_c_merge_gate.REPOSITORY}/merges", "-f", f"base={main_watch.main_guard.BRANCH}", "-f", f"head={head}",
                   "-f", f"commit_message=Merge pull request #{int(number)} at {head}"],
                  capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=MERGE_CALL_TIMEOUT + KILL_GRACE + 5)
        return out.returncode, "merge call finished"          # output may carry secrets: never surfaced
    except (OSError, subprocess.SubprocessError):
        return 124, "merge call did not finish"


REQUIRED_CHECKS = {"python-tests", "frontend-tests", "trufflehog"}    # the job of each workflow agents/repository_guardian.yaml requires


def _strict_ruleset(rules) -> int | None:
    """The id of the ruleset behind the first strict rule that names every one of REQUIRED_CHECKS, when the same ruleset requires a
    pull request. GitHub then holds both at the merge itself: an open PR of this head against main, up to date (strict), its checks
    green, also when one of these changes after the last read here. The rule that lets only the App update main is another ruleset:
    neither needed here nor enough. None: there is no such ruleset."""
    rules = [r for r in rules if isinstance(r, dict)] if isinstance(rules, list) else []
    with_pr = {r.get("ruleset_id") for r in rules if r.get("type") == "pull_request"}
    for rule in rules:
        p = rule.get("parameters") if rule.get("type") == "required_status_checks" else None
        if (isinstance(p, dict) and p.get("strict_required_status_checks_policy") is True and type(rule.get("ruleset_id")) is int
                and rule["ruleset_id"] in with_pr):
            checks = p.get("required_status_checks")
            if isinstance(checks, list) and REQUIRED_CHECKS <= {c.get("context") for c in checks if isinstance(c, dict)}:
                return rule["ruleset_id"]
    return None


def read_base(number: int, head: str, token: str, run=subprocess.run) -> str:
    """main's tip, which `head` contains, read with the merge token before the spend and again right before the call. Raises
    ValueError when GitHub would not enforce that at the merge itself, the PR is no longer open at `head` against main, or
    main moved past the branch; RuntimeError when GitHub cannot be read.

    The merge call names main but not the tip it had here, so a move of main after this read is GitHub's to refuse: main's strict
    required checks rule does (GET /rules/branches/main), unless the App may bypass it. GitHub says that for the token that asks
    (GET /rulesets/{id}, current_user_can_bypass): any answer but "never", or none, means no merge."""
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "LANG": "C", "GH_TOKEN": token,
           "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}

    def get(path: str, jq: str):
        try:
            out = run(["gh", "api", "--method", "GET", f"repos/{stage_c_merge_gate.REPOSITORY}/{path}", "--jq", jq],
                      capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=BASE_READ_TIMEOUT)
            if out.returncode == 0:
                return json.loads(out.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        raise RuntimeError(f"GitHub did not answer {path.split('/')[0]}")
    ruleset = _strict_ruleset(get(f"rules/branches/{main_watch.main_guard.BRANCH}?per_page=100", "."))
    if ruleset is None:
        raise ValueError("main has no active ruleset that requires a pull request and status checks on an up-to-date branch: GitHub "
                         "would not refuse a merge after main moved or without an open PR of this head. Enable the main ruleset (runbook stage-c-merge-app)")
    if get(f"rulesets/{ruleset}", "[.enforcement, .current_user_can_bypass]") != ["active", "never"]:
        raise ValueError("GitHub does not confirm that main's required checks bind the merge App: remove it from that ruleset's "
                         "bypass list (runbook stage-c-merge-app)")
    if get(f"pulls/{int(number)}", "[.state, .base.ref, .head.sha]") != ["open", main_watch.main_guard.BRANCH, head]:
        raise ValueError("the PR is no longer open at this head against main")
    tip, base, behind = get(f"compare/main...{head}", "[.base_commit.sha, .merge_base_commit.sha, .behind_by]")
    if not _SHA.fullmatch(str(tip)) or base != tip or type(behind) is not int or behind != 0:
        raise ValueError(MAIN_MOVED)
    return tip


def _with_read_token(ask, permissions, mint_fn, revoke_fn, run, on_unrevoked):
    """ask(run) with a READ-ONLY App installation token minted for this use and revoked after it (a diff takes three requests,
    a check of main many). The merge host holds no other GitHub credential, and none of the process environment reaches gh. Any failure raises."""
    mint_fn = mint_fn or (lambda: stage_c_merge_app.installation_token(permissions=permissions))
    revoke_fn = revoke_fn or stage_c_merge_app.revoke_installation_token
    started = _now(None)
    try:
        token, expires, _ = mint_fn()
    except stage_c_merge_app.AppAuthError as exc:
        if on_unrevoked and (left := _left_behind(exc, started)):
            on_unrevoked(*left)
        raise RuntimeError(f"no GitHub read token ({str(exc)[:120]})") from None
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "LANG": "C", "GH_TOKEN": token,
           "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}

    def bound(cmd, **kw):
        return run(cmd, **{**kw, "env": env, "stdin": subprocess.DEVNULL})
    try:
        return ask(bound)
    finally:
        if (failure := revoke_fn(token)) is not None:
            log.warning("read installation token not revoked (%s); it expires within the hour", failure)
            if on_unrevoked:
                on_unrevoked((expires + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), failure, True)


def read_facts(number: int, *, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> dict:
    """GitHub facts for one PR (_with_read_token). Any failure raises: an unreadable PR is never a settled fact."""
    def ask(bound):
        policy = stage_c_merge_gate._policy()
        publisher, contexts = repo_guardian_github.merge_statuses(policy)
        return stage_c_ci.gh_facts(stage_c_merge_gate.REPOSITORY, number, set(policy["workflows"]),
                                   publisher=publisher, status_contexts=contexts, run=bound)
    return _with_read_token(ask, stage_c_merge_app.READ_PERMISSIONS, mint_fn, revoke_fn, run, on_unrevoked)


UNANSWERED = "token request not answered"
UNVERIFIED = "GitHub's answer was not verified as what was requested: it may be able to write, up to everything the App may do"


def _left_behind(exc, started: datetime) -> tuple | None:
    """(latest expiry, why, verified=False) of a token a failed READ mint may have left valid at GitHub, or None: one the
    checks refused and that was not revoked, or one GitHub may have minted without our getting a usable answer. (For a
    merge mint the same two cases are handled in _execute, on the intent.)"""
    if getattr(exc, "unrevoked", None):
        return exc.unrevoked["expires_by"], exc.unrevoked["failure"], False
    if exc.maybe_minted:
        return stage_c_merge_app.latest_expiry(started).isoformat(), UNANSWERED, False
    return None


def _note_token(token_id: str, task_key: str | None, kind: str, why: str, expires_at: str, **more) -> None:
    """A token that may still be valid, in the ledger, where main_watch.attention shows it until it expires. No token
    material. Never raises: when it cannot be written, the log says so, and an earlier record of the same token stays."""
    try:
        merge_authority.write_token(token_id, {"task": task_key, "kind": kind, "why": why, "expires_at": expires_at, **more})
        for old, t in merge_authority.tokens().items():          # long expired: shown nowhere any more
            until = _utc((t or {}).get("expires_at"))
            if until is not None and until < _now(None) - READ_CHECK and old != token_id:
                merge_authority.drop_token(old)
    except merge_authority.Unavailable as exc:
        log.error("%s may be unrevoked until %s; not recorded for the Desk (%s)", kind, expires_at, exc)


def _why(failure) -> str:
    return (f"{UNANSWERED}, so GitHub may hold one that was never received" if failure == UNANSWERED
            else f"installation token revocation failed ({str(failure)[:60]})")


def _read_token_left(expires_by: str, failure, read_only: bool) -> None:
    """A token minted for reading that we could not revoke. `read_only` only when GitHub's answer passed every check; a token
    refused by them may carry any authority the App has, so it is not called read-only and is shown as its own kind."""
    _note_token(secrets.token_hex(8), None, "read-only token" if read_only else "token of unverified permissions",
                f"{_why(failure)}. " + ("It is read-only: it can change nothing" if read_only else UNVERIFIED), expires_by)


def _collect(unrevoked: list):
    """on_unrevoked for a loop: in the ledger at once; the audit row follows when the loop next uses the database."""
    def seen(expires_by: str, failure, read_only: bool) -> None:
        _read_token_left(expires_by, failure, read_only)
        unrevoked.append((expires_by, failure, read_only))
    return seen


def _audit_read_tokens(db: Session, unrevoked: list) -> None:
    for expires_by, failure, read_only in unrevoked:
        kind = "read-only token" if read_only else "token of unverified permissions"
        _audit(db, action="improvement.merge_executor.token_revoke_failed", entity_type="control_state",
               entity_key="stage-c-merge-host", reason=f"{kind} not revoked; expires by {expires_by}",
               after={"token": kind, "expires_at": expires_by, "failure": str(failure)[:60]})


def _audit(db: Session, **entry) -> None:
    """An audit row in its own transaction, best effort: what it reports is already done or in the ledger."""
    try:
        audit.record(db, actor=ACTOR, **entry)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        log.error("audit row %s not written (%s)", entry.get("action"), type(exc).__name__)


def _number(task: models.Task) -> int | None:
    pr = (stage_c_ci.publication(task) or {}).get("pr") or ""
    m = re.fullmatch(rf"https://github.com/{re.escape(stage_c_merge_gate.REPOSITORY)}/pull/(\d+)", pr)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- the executor
def _revoke(db: Session, task_key: str, task_id: int, token: str, expires: datetime, intent: str, revoke_fn, sleep,
            notes: dict) -> None:
    """Revoke the installation token now, then say so: in the ledger, then as an audit row. Success is recorded as
    token_revoked only when GitHub confirmed it; a failure (after REVOKE_TRIES attempts) as token_revoke_failed (failure class
    only, no token material) with a founder-visible warning until the token expires on its own. The merge outcome is not
    changed by it."""
    failure = "unknown"
    for attempt in range(REVOKE_TRIES):
        try:
            failure = revoke_fn(token)
        except Exception as exc:  # noqa: BLE001 - a revoke helper must not break the merge record; only its class is kept
            failure = type(exc).__name__
        if failure is None:
            break
        if attempt + 1 < REVOKE_TRIES:
            sleep(REVOKE_BACKOFF[min(attempt, len(REVOKE_BACKOFF) - 1)])
    if failure is None:
        _token_done(intent)
        notes["token_revoked"] = True
        _audit(db, action="improvement.merge_executor.token_revoked", entity_type="task", entity_key=task_key, task_id=task_id,
               reason="installation token revoked by GitHub (204)")
    else:
        # GitHub's expiry is on GitHub's clock: shown with the same margin, never shorter than the token can live
        _warn_unrevoked(db, task_key, task_id, (expires + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), failure, notes, intent)


def _token_intent(task_key: str, now: datetime | None) -> str:
    """In the ledger before a merge token is minted, or Unavailable and none is minted: a host that stops anywhere from the
    mint to the revocation leaves it, so the Desk shows that a write-capable token may exist until the latest expiry GitHub
    can give one."""
    intent, at = secrets.token_hex(8), _now(now)
    merge_authority.write_token(intent, {
        "task": task_key, "kind": "merge token", "why": "the merge host stopped between minting a merge token and revoking it",
        "expires_at": stage_c_merge_app.latest_expiry(at).isoformat(), "shown_from": (at + STALE_IN_FLIGHT).isoformat()})
    return intent


def _token_done(intent: str) -> None:
    """GitHub confirmed the revocation, or nothing was minted. If the record cannot be removed it stays shown to its expiry."""
    try:
        merge_authority.drop_token(intent)
    except merge_authority.Unavailable as exc:
        log.error("token record %s not removed (%s)", intent, exc)


def _warn_unrevoked(db: Session, task_key: str, task_id: int, expires_by: str, failure, notes: dict, intent: str, *,
                    verified: bool = True) -> None:
    """A write-capable installation token we could not revoke: its intent now says why, and it is shown in the Desk until it
    expires. One the checks refused (`verified` False) may carry more than a merge token does, and is shown as such."""
    warning = f"installation token revocation failed; token expires by {expires_by}"
    _note_token(intent, task_key, "merge token" if verified else "merge token of unverified permissions",
                _why(failure) + ("" if verified else f". {UNVERIFIED}"), expires_by)
    notes.update(token_revoked=False, warning=warning)
    _audit(db, action="improvement.merge_executor.token_revoke_failed", entity_type="task", entity_key=task_key, task_id=task_id,
           reason=warning, after={"failure": str(failure)[:60], "attempts": REVOKE_TRIES if verified else 1, "expires_at": expires_by})


def _call_on_record(task: models.Task, head) -> bool:
    """The API then accepts no new grant for this PR at this head (a call's record that failed half way is one too)."""
    try:
        return (_number(task), head) in merge_authority.calls()
    except merge_authority.Unavailable:                         # main_watch.attention says so
        return False


def attention(db: Session, now: datetime | None = None) -> list[dict]:
    """What the database adds to main_watch.attention for the Desk (desk.needs_you): merge attempts whose outcome is not
    settled (UNRESOLVED, IN_FLIGHT longer than one bounded call and its verification, or merged on GitHub but not recorded),
    grants used up without a call, and live grants the host could not use. Each item says what will happen next, from the merge host's own heartbeat."""
    now, out = _now(now), []
    state = host_state(now)
    host = ("" if state in ("enabled", "cooling") else
            f"The merge host is {state.replace('_', ' ')}: no merge is made, retried or settled until it runs again. ")
    todo = {"open": "Merge the PR yourself (scripts/merge-pr; GitHub refuses it while only the merge App may change main) "
                    "and the host records it; or close it, then revoke the merge authorization here to abandon this task and continue in a new one",
            "closed": "The PR is closed, which does not prove the merge cannot complete. Revoke the merge authorization here "
                      "to abandon this task and continue in a new one; do not reopen the PR"}
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(KEY_PREFIX + "%"))
                          .order_by(models.ControlState.key)):
        v = row.value if isinstance(row.value, dict) else {}
        a = v.get("attempt") if isinstance(v.get("attempt"), dict) and v.get("consumed_at") is not None else None
        refusal = v.get("last_refusal") if isinstance(v.get("last_refusal"), dict) else None
        unused = not a and refusal and v.get("consumed_at") is None
        expired = unused and (_utc(v.get("expires_at")) or now) <= now
        uncalled = a and a.get("state") == "NOT_MERGED" and a.get("no_call") is True
        task = None                                                 # only while the task can still be merged at that head:
        if (unused or uncalled) and not v.get("revoked_at") and isinstance(v.get("task_key"), str):   # the Desk offers it then
            task = db.scalar(select(models.Task).where(models.Task.key == v.get("task_key")))
        ready = (task is not None and task.status == enums.TaskStatus.REVIEW
                 and ready_head(task) == (a.get("head") if uncalled else v.get("head_sha")))
        if unused and ready:
            out.append({"task": v.get("task_key"), "kind": "merge_refused",
                        "title": f"{v.get('task_key')}: merge authorized, not made",
                        "why": ("the authorization expired unused; last refusal: " if expired else "")    # the text is the API's own
                        + f"{refusal.get('outcome')}: {UNTRUSTED.get(str(refusal.get('outcome'))) or refusal.get('reason') or 'see the merge host log'}",
                        "since": refusal.get("at"),
                        "action": CLOSE if _call_on_record(task, v.get("head_sha")) else
                        "Close the PR and continue in a new task" if refusal.get("outcome") == REJECTED else
                        "Authorize the merge again on the task, or revoke the authorization to put this away"
                        if expired or str(refusal.get("outcome")) in RENEW else
                        host + "The merge host retries until the authorization expires; fix the cause, or revoke it"})
        if uncalled and ready:
            out.append({"task": task.key, "kind": "merge_refused", "title": f"{task.key}: merge authorized, not made",
                        "why": f"{a.get('reason')}. The authorization is used up", "since": a.get("settled_at"),
                        "action": CLOSE if _call_on_record(task, a.get("head")) else
                        "Authorize the merge again on the task once the cause is gone"})
        if not a or a.get("state") not in ATTEMPT_OPEN:
            continue
        started, key, head = _utc(a.get("started_at")), v.get("task_key"), str(a.get("head"))[:12]
        if a.get("merged_on_github"):
            out.append({"task": key, "kind": "merge_outcome", "title": f"{key}: merged on GitHub, not recorded",
                        "why": f"GitHub shows the PR of the merge call for {head} merged, but recording it was refused: {a.get('last_error')}",
                        "since": a.get("started_at"),
                        "action": "Review the merge on GitHub (revert it there if unwanted). The task was abandoned, so it "
                                  "cannot be recorded on it; revoking the merge authorization on the task acknowledges this item"
                                  if a.get("retired_at") else
                                  "Review the refusal. It is retried for recording each pass and never merged again; "
                                  "revoking the merge authorization hands it to your merge review (MERGE_NOT_RECORDED)"})
        elif a.get("retired_at"):
            if a.get("pr_state") != "closed":
                out.append({"task": key, "kind": "merge_outcome", "title": f"{key}: the PR of a retired merge was reopened",
                            "why": f"the earlier merge call for {head} was never proven dead; while the PR is open it may "
                                   "still complete", "since": a.get("started_at"), "action": host + "Close the PR again"})
        elif a.get("state") == "UNRESOLVED" or (started is None or now - started > STALE_IN_FLIGHT):
            out.append({"task": key, "kind": "merge_outcome",
                        "title": f"{key}: merge outcome {a.get('state').lower().replace('_', ' ')}",
                        "why": f"the merge call for {head} may have been made and GitHub does not show it merged; nothing is "
                               "recorded, and no new merge authorization is accepted for this task",
                        "since": a.get("started_at"),
                        "action": host + todo["closed" if a.get("pr_state") == "closed" else "open"]})
    return out


def execute(db: Session, task: models.Task, **kw) -> dict:
    """One merge attempt (or one reconciliation) for `task`. Returns {"outcome": ...} plus token_revoked/warning; commits.
    A row that stays locked, or a database that does not answer, is tried again on the next pass."""
    notes: dict = {}
    try:
        out = _execute(db, task, notes=notes, **kw)
    except Exception as exc:
        _rollback(db)
        if notes.get("called"):                          # the ledger holds the call; the attempt is reconciled later
            log.error("after the merge call (%s)", type(exc).__name__)
            out = {"outcome": "UNKNOWN", "reason": type(exc).__name__}
        elif isinstance(exc, OperationalError):
            out = {"outcome": "LOCKED", "reason": LOCKED}
        else:
            raise
    return {**out, **notes}


def _rollback(db: Session) -> None:
    with contextlib.suppress(SQLAlchemyError):
        db.rollback()


def _call_recorded(db: Session, task_key: str, number: int, head: str, login: str) -> bool:
    """The ledger (not the database) says the merge host made a call under this task's grant, signed for this PR and head,
    and the merge host itself named `login` as the App's."""
    v = _value(_grant_row(db, task_key))
    try:
        proof = str((v.get("attempt") or {}).get("merger_proof"))
        return (_signed(v, number) and hmac.compare_digest((_login_proof(v["signature"], login) or "").encode(), proof.encode())
                and v.get("task_key") == task_key and v.get("head_sha") == head
                and (v["signature"], "called") in merge_authority.records(task_key))
    except merge_authority.Unavailable:
        return False


def _record(db: Session, task: models.Task, number: int, head: str, facts: dict, ident: tuple) -> dict:
    """Record a merge GitHub shows. The App counts as the merger ONLY with durable evidence: this task's spent grant has an
    open attempt for exactly this head, and the authority ledger recorded the call before it was made. Otherwise the
    gate's founder-only rule applies."""
    gate = stage_c_merge_gate
    a = attempt_of(db, task.key)
    evidence = a is not None and a.get("state") in ATTEMPT_OPEN and a.get("head") == head and _ident(a) == ident
    login = (a.get("merger_login") if evidence and isinstance(a.get("merger_login"), str)
             and _call_recorded(db, task.key, number, head, a["merger_login"]) else None)
    accepted = (gate.FOUNDER, login) if login else (gate.FOUNDER,)
    # The merger the CI record expects is whoever GitHub shows, when accepted here; anything else is refused by
    # gate.complete below and never recorded.
    merger = facts.get("merged_by") if facts.get("merged_by") in accepted else gate.FOUNDER
    stage = ((task.context or {}).get("improvement") or {}).get("stage")
    if evidence and stage in ("MERGED", "VERIFYING") and facts.get("merge_commit") and any(
            (h.get("evidence") or {}).get("merge_commit") == facts.get("merge_commit")
            for h in ((task.context or {}).get("improvement") or {}).get("history") or [] if isinstance(h, dict)):
        # Recorded by another path (e.g. the founder's scripts/merge-pr): only the attempt is settled here.
        _set_attempt(db, _grant_row(db, task.key, lock=True), task, state="MERGED", settled_at=_now(None).isoformat(),
                     merge_commit=facts["merge_commit"], reason="GitHub shows it merged; recorded by another path")
        db.commit()
        return {"outcome": "MERGED", "authorized_by_grant": False, "merge_commit": facts["merge_commit"],
                "recorded": "ELSEWHERE"}
    try:
        task = gate.task_for_pr(db, number, facts)
        receipt = gate.authorize(db, task, number, head, facts, via=ACTOR)
        done = gate.complete(db, task, number, head, receipt["authorization_id"], facts,
                             merged_by_ok=accepted, via=ACTOR)
    except ValueError as exc:
        db.rollback()
        if evidence:                                     # ours: stays open, and the Desk says exactly what is wrong
            _set_attempt(db, _grant_row(db, task.key, lock=True), task, merged_on_github=True,
                         merge_commit=facts.get("merge_commit"), last_error=str(exc)[:200])
            db.commit()
        return {"outcome": "UNRECORDED", "reason": str(exc)[:300]}
    policy = gate._policy()
    _, contexts = repo_guardian_github.merge_statuses(policy)
    recorded = stage_c_ci.ingest(db, task, facts, repository=gate.REPOSITORY,
                                 tracked_branch=repo_guardian_github.tracked_branch(policy, gate.REPOSITORY),
                                 founder_login=merger, required_statuses=contexts,
                                 head_repository=gate.head_repository(policy),
                                 merge_path="stage_c_merge_app" if login and merger == login else "founder_github")
    if recorded.get("outcome") != "MERGED":
        # GitHub shows the merge and the gate completed it, but the task record refused it: kept open and shown.
        why = f"the task record refused it ({recorded.get('outcome')}: {recorded.get('problems') or recorded.get('reason')})"
        if evidence:
            _set_attempt(db, _grant_row(db, task.key, lock=True), task, merged_on_github=True,
                         merge_commit=done["merge_commit"], last_error=str(why)[:200])
        db.commit()
        return {"outcome": "UNRECORDED", "reason": str(why)[:300], "merge_commit": done["merge_commit"]}
    if evidence:
        _set_attempt(db, _grant_row(db, task.key, lock=True), task, state="MERGED", settled_at=_now(None).isoformat(),
                     merge_commit=done["merge_commit"], reason="GitHub shows the PR merged; recorded")
    db.commit()
    return {"outcome": "MERGED", "authorized_by_grant": evidence, "merge_commit": done["merge_commit"],
            "authorization_id": receipt["authorization_id"], "recorded": recorded.get("outcome")}


def _read(facts_fn, number):
    try:
        return facts_fn(number)
    except Exception:  # noqa: BLE001 - an unreadable PR is an unknown outcome, never a settled one
        return None


def _ident(a: dict | None) -> tuple:
    """Which attempt this is: its spend (and start, for records written before spend ids existed)."""
    return ((a or {}).get("spend_id"), (a or {}).get("started_at"))


def _settle(db: Session, task: models.Task, number: int, head: str, facts, *, now, ident: tuple) -> dict:
    """Settle an open attempt whose call may have been made: only when GitHub shows the PR merged. The facts were read
    for the attempt `ident`; under the row lock nothing is settled unless it is still that attempt, still open (a newer
    attempt is not judged on facts read for an older one). A merge GitHub shows is final and is recorded as such."""
    row = _grant_row(db, task.key, lock=True)
    v = _value(row)
    a = v.get("attempt") if isinstance(v.get("attempt"), dict) else {}
    if v.get("consumed_at") is None or _ident(a) != ident or a.get("state") not in ATTEMPT_OPEN:
        db.commit()
        return {"outcome": "SUPERSEDED", "reason": "the attempt these facts were read for is no longer the open one"}
    if facts is not None and facts.get("merged"):
        db.commit()                                     # _record re-reads the attempt and binds its evidence to `ident`
        return _record(db, task, number, head, facts, ident)
    # Not merged now is never "will not merge": an open PR, any head, and a closed PR (it can be reopened) all leave a
    # request GitHub received able to complete. Whether the PR is closed is kept for the Desk and for _retire only.
    seen = (facts or {}).get("state")
    if seen in ("open", "closed") and (seen == "closed") != (a.get("pr_state") == "closed"):
        _set_attempt(db, row, task, pr_state=seen, reason=f"GitHub shows the PR {seen}, not merged; the outcome stays open")
        a = row.value["attempt"]
    started = _utc(a.get("started_at"))
    if a.get("state") == "IN_FLIGHT" and (started is None or _now(now) - started > RECONCILE_WINDOW):
        _set_attempt(db, row, task, state="UNRESOLVED", reason="no settled GitHub outcome within the reconcile window")
        db.commit()
        return {"outcome": "UNRESOLVED"}
    db.commit()
    return {"outcome": "UNKNOWN" if a.get("state") == "IN_FLIGHT" else a.get("state", "UNKNOWN")}


LOCKED = "the task or its grant is locked by another operation in the database, or the database did not answer"


def _uncalled(task_key: str, number: int, v: dict) -> bool:
    """The ledger holds this grant's spend and no merge call of its task, nor of this PR at its head."""
    seen = merge_authority.records(task_key)
    return ((v.get("signature"), "spent") in seen and not any(kind == "called" for _, kind in seen)
            and (number, v.get("head_sha")) not in merge_authority.calls())


def _settle_uncalled(db: Session, task: models.Task, number: int, ident: tuple, now: datetime | None) -> dict | None:
    """The host stopped after the spend and before the call: the call's record would precede the call, so without one none
    was made. Settled under the ledger's lock, which the call is made under, so it is never settled beside a call. None when
    this does not apply; the attempt then stays open."""
    try:
        if not _uncalled(task.key, number, _value(_grant_row(db, task.key))):
            return None
        with merge_authority.lock():
            row = _grant_row(db, task.key, lock=True)
            v = _value(row)
            a = v.get("attempt") if isinstance(v.get("attempt"), dict) else {}
            if (_ident(a) != ident or a.get("state") not in ATTEMPT_OPEN or not _signed(v, number)
                    or not _uncalled(task.key, number, v)):
                db.rollback()
                return None
            merge_authority.record(task.key, v["signature"], "void")       # first: that spend can no longer reach a call
            reason = "no call: the merge host stopped between the spend and the call"
            _set_attempt(db, row, task, state="NOT_MERGED", no_call=True, settled_at=_now(now).isoformat(), reason=reason)
            db.commit()
            return {"outcome": "REFUSED", "reason": reason, "grant_spent": True}
    except merge_authority.Unavailable:
        db.rollback()
        return None


def _moved(task_key: str, number: int, head: str, token: str, base_fn) -> str | None:
    """None only while main's tip is the base the reviewers saw and the branch contains it: the merge then brings exactly the
    reviewed change. If main moves between this read and the call, GitHub refuses the merge (read_base: the strict rule)."""
    try:
        base = base_fn(number, head, token)
        if base != merge_review.reviewed_base(task_key, head):
            return MAIN_MOVED
    except ValueError as exc:
        return str(exc)
    except (RuntimeError, merge_authority.Unavailable) as exc:
        return f"the merge base could not be checked ({str(exc)[:120]})"
    return None


def _execute(db: Session, task: models.Task, *, notes: dict, facts_fn=None, merge_fn=None, mint_fn=None, revoke_fn=None,
             base_fn=None, sleep=time.sleep, now: datetime | None = None) -> dict:
    facts_fn, base_fn = facts_fn or read_facts, base_fn or read_base
    mint_fn = mint_fn or stage_c_merge_app.installation_token
    revoke_fn = revoke_fn or stage_c_merge_app.revoke_installation_token
    gate = stage_c_merge_gate
    number = _number(task)
    if number is None:
        return {"outcome": "NOT_READY"}
    a = attempt_of(db, task.key)
    if a is not None and a.get("state") in ATTEMPT_OPEN:        # an earlier attempt: reconcile it, never call again
        facts = _read(facts_fn, number)
        if not (facts or {}).get("merged") and (settled := _settle_uncalled(db, task, number, _ident(a), now)):
            return settled
        return _settle(db, task, number, a.get("head", ""), facts, now=now, ident=_ident(a))
    head = ready_head(task)
    if head is None:
        return {"outcome": "NOT_READY"}
    try:
        facts = facts_fn(number)
    except ValueError as exc:
        return {"outcome": "REFUSED", "reason": str(exc)[:300]}
    except Exception as exc:  # noqa: BLE001 - nothing was spent: unreadable now, tried again next pass
        db.rollback()
        return {"outcome": "UNREADABLE", "reason": type(exc).__name__}
    if facts.get("merged"):                                      # not our attempt: the Stage C worker records it
        db.rollback()
        return {"outcome": "MERGED_ELSEWHERE"}
    if (denial := grant_denial(db, task, head, now)) is not None:
        return {"outcome": "NO_AUTHORITY", "reason": denial}
    try:
        task = gate.task_for_pr(db, number, facts)
        receipt = gate.authorize(db, task, number, head, facts, via=ACTOR)  # reviewer, CI, delivery evidence
    except ValueError as exc:
        db.rollback()
        return {"outcome": "REFUSED", "reason": str(exc)[:300]}
    key, task_id = task.key, task.id                             # for what must be said even if the row is gone by then
    try:
        intent = _token_intent(key, now)                         # durable before any token can exist
    except merge_authority.Unavailable:
        return {"outcome": "NO_AUTHORITY", "reason": "merge_authority_unavailable"}
    try:                                                         # the App token first: an auth failure never spends the grant
        app_token, expires, login = mint_fn()
    except stage_c_merge_app.AppAuthError as exc:
        db.rollback()
        if getattr(exc, "unrevoked", None):                       # GitHub minted a token we refused and could not revoke
            _warn_unrevoked(db, key, task_id, exc.unrevoked["expires_by"], exc.unrevoked["failure"], notes, intent,
                            verified=False)
        elif not exc.maybe_minted:
            _token_done(intent)
        else:                                                     # a token we never received stays shown until its expiry
            _note_token(intent, key, "merge token", _why(UNANSWERED), stage_c_merge_app.latest_expiry(_now(now)).isoformat())
        _heartbeat(now, app_cooldown_until=(_now(now) + APP_COOLDOWN).isoformat())
        return {"outcome": "APP_AUTH_FAILED", "reason": str(exc)[:200]}
    called, rc, authority = False, None, contextlib.ExitStack()
    try:                                                         # the token is revoked once this ends, call or not
        if _now(now) + stage_c_merge_app.TOKEN_MIN_LEFT >= expires:
            _heartbeat(now, app_cooldown_until=(_now(now) + APP_COOLDOWN).isoformat())
            return {"outcome": "APP_AUTH_FAILED", "reason": "the installation token is about to expire"}
        if (early := _moved(key, number, head, app_token, base_fn) or _paused(db)) is not None:
            return {"outcome": "REFUSED", "reason": early}       # nothing is spent
        # Spent first on purpose, so it can never be used twice; a refusal below settles as no call, and a new one is accepted.
        spend_id = secrets.token_hex(8)                          # binds this pass to the grant and attempt it spends
        try:
            denial = _spend(db, task, head, now, login, receipt["authorization_id"], spend_id)
            if denial is None:
                own = _grant_row(db, key).value                  # still locked: the grant this pass writes records for,
                spent, mine = own["signature"], _ident(own["attempt"])   # and its attempt, for every later settlement
                db.commit()                                      # durable: spent grant + IN_FLIGHT attempt, before any call
        except OperationalError:                                 # no call; if the ledger has the spend, _USED is shown
            denial = LOCKED
        if denial is not None:
            _rollback(db)
            return {"outcome": "NO_AUTHORITY", "reason": denial}
        late = None
        try:                                                     # GitHub first: no row lock is held over this read
            facts_now = facts_fn(number)
        except Exception as exc:  # noqa: BLE001 - known here: no call was made, so the attempt settles NOT_MERGED
            db.rollback()
            late = f"GitHub unreadable right before the call ({type(exc).__name__})"
        if late is None:                                         # the ledger's lock first, then the row locks (one order)
            try:
                authority.enter_context(merge_authority.lock())
            except merge_authority.Unavailable as exc:
                late = str(exc)
        try:
            if late is None:
                # The last re-check, under the TASK row lock (re-read from the database), then the grant lock; nothing is
                # committed until the call returns, so a change of the task's approval and delivery evidence or of the grant
                # waits for the call.
                _bound_locks(db)
                locked = db.scalar(select(models.Task).where(models.Task.id == task_id).with_for_update()
                                   .execution_options(populate_existing=True))
                imp = ((locked.context or {}).get("improvement") or {}) if locked is not None else {}
                if locked is None or locked.status != enums.TaskStatus.REVIEW or imp.get("stage") != "READY_TO_MERGE" \
                        or ready_head(locked) != head:
                    late = "the task is no longer ready to merge at this head"
                else:
                    try:
                        again = gate.authorize(db, locked, number, head, facts_now, via=ACTOR, commit=False)
                        late = ("authorization changed" if again["authorization_id"] != receipt["authorization_id"]
                                else merge_review.denial(locked, number, head) or _moved(key, number, head, app_token, base_fn))
                    except ValueError as exc:
                        late = str(exc)[:300]
            # Last: the grant itself, under its row lock (gone or replaced: refused); the locks are then held through the
            # call. A withdrawal is in the ledger before it waits for them, so it is seen here or it waits until the call
            # returned.
            granted = _value(_grant_row(db, key, lock=True))
            # The pause first: it is a database read, which can take any time. The reviews, expiry and the ledger are judged after
            # it, from the ledger's files and what is already loaded.
            late = late or _paused(db) or merge_review.denial(locked, number, head) or _late_denial(granted, key, spent, number, head, now, spend_id)
        except OperationalError:
            db.rollback()
            late = LOCKED
        if late is None:
            try:
                merge_authority.record_call(number, head)               # both durable before the call
                merge_authority.record(key, spent, "called")
                # A stalled disk: the pause, then what the ledger says now, and last the time limit, hold up to the call.
                late = _paused(db) or merge_review.denial(locked, number, head) or (
                    "merge_grant_revoked" if (spent, "void") in merge_authority.records(key) else None)
                if late is None and _now(now) >= _utc(granted["expires_at"]):
                    late = "merge_grant_expired"
            except merge_authority.Unavailable as exc:
                late = str(exc)
            except Exception as exc:  # noqa: BLE001 - whatever failed: no call was made, and it is settled as that
                _rollback(db)
                late = LOCKED if isinstance(exc, OperationalError) else f"the last check failed ({type(exc).__name__})"
        if late is not None:                                     # no call was made: settled, not merged
            with contextlib.suppress(merge_authority.Unavailable):   # spent without a call: never usable again either
                merge_authority.record(key, spent, "void")
            try:
                row = _grant_row(db, key, lock=True)
                a = _value(row).get("attempt")
                if isinstance(a, dict) and a.get("spend_id") == spend_id and a.get("state") == "IN_FLIGHT":   # only this pass's
                    _set_attempt(db, row, task, state="NOT_MERGED", no_call=True, settled_at=_now(now).isoformat(),
                                 reason="no call: " + late)
                db.commit()
            except OperationalError:                             # the attempt stays open: settled later, or retired when the PR is closed
                _rollback(db)
            return {"outcome": "REFUSED", "reason": late, "grant_spent": True}
        called = notes["called"] = True
        rc, _ = (merge_fn or gh_merge)(number, head, app_token)
        try:
            row = _grant_row(db, key)
            if _value(row).get("spend_id") == spend_id:
                _set_attempt(db, row, task, call_returned_at=_now(now).isoformat(), rc=rc)
            db.commit()                                          # releases the row locks
        except SQLAlchemyError:                                  # a note only: the ledger holds the call
            _rollback(db)
    finally:                                                     # a stalled database delays the token's revocation (runbook, known limits)
        authority.close()
        _rollback(db)                                            # whatever was to be kept is committed
        _revoke(db, key, task_id, app_token, expires, intent, revoke_fn, sleep, notes)
    if not called:
        return {"outcome": "REFUSED"}
    facts, tries = _read(facts_fn, number), 0
    while (facts is None or not facts.get("merged")) and tries < VERIFY_TRIES:
        sleep(VERIFY_INTERVAL)
        facts, tries = _read(facts_fn, number), tries + 1
    out = _settle(db, task, number, head, facts, now=now, ident=mine)
    if out["outcome"] == "UNKNOWN":
        audit.record(db, actor=ACTOR, action="improvement.merge_executor.unknown", entity_type="task", entity_key=task.key,
                     task_id=task.id, reason="merge call timed out or the PR could not be read; reconciled by the host",
                     after={"pr_number": number, "head_sha": head, "rc": rc})
        db.commit()
    return {**out, "rc": rc}


def _note_refusal(db: Session, task_key: str, outcome: str, reason: str, now: datetime | None) -> None:
    """Why a live grant was not used, kept on it for the Desk. A row someone else holds does not end the pass."""
    try:
        g = _grant_row(db, task_key, lock=True)
        if _value(g) and g.value.get("consumed_at") is None:
            g.value = {**g.value, "last_refusal": {"outcome": outcome, "reason": reason, "at": _now(now).isoformat()}}
        db.commit()
    except OperationalError:
        db.rollback()


def tick(db: Session, *, facts_fn=None, merge_fn=None, now: datetime | None = None) -> list[dict]:
    """One pass of the merge host (app/stage_c_merge_host.py, the only process holding the App key).
    The heartbeat (host_view) is written every pass, saying whether it is enabled, paused, cooling down or unable to read
    GitHub, and which rows it could not handle. Disabled, it otherwise only proves its GitHub read token (READ_CHECK).
    1. Reconcile every open attempt (IN_FLIGHT or UNRESOLVED, retired ones too): record a merge GitHub shows, or settle a
       spend the ledger shows without a call. A spent grant authorizes no new call.
    2. Merge: live grants for the task's ready head, in order, until one merge call was made (MAX_PER_TICK). Only a pass
       that reached the merge call uses the slot, so a refused or unreadable grant does not hold up a valid one.
       An App auth failure stops minting merge tokens for APP_COOLDOWN (it is App-wide, not one grant's).
    Paused agents: neither runs (the Desk says so)."""
    from app import control
    on = enabled()
    paused = on and control.agents_paused(db)
    hb = _heartbeat(now, enabled=on, paused=paused, **({} if on and not paused else {"problems": []}))
    if paused:
        return []
    reads = {"ok": 0, "failed": 0}
    unrevoked: list = []
    out, problems = _pass(db, hb, reads, unrevoked, facts_fn, merge_fn, now) if on else ([], [])
    if (stage_c_merge_app.configured() or on) and not (reads["ok"] or reads["failed"]) and facts_fn is None and (
            _now(now) - (_utc(hb.get("github_read_at")) or datetime.min.replace(tzinfo=timezone.utc)) > READ_CHECK):
        started, left_valid = _now(None), _collect(unrevoked)
        try:                                                      # idle: prove the read path still works
            token, expires = read_token_check()
            reads["ok"] += 1
            if (failure := stage_c_merge_app.revoke_installation_token(token)) is not None:
                left_valid((expires + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), failure, True)
        except stage_c_merge_app.AppAuthError as exc:
            reads["failed"] += 1
            if left := _left_behind(exc, started):
                left_valid(*left)
        except Exception:  # noqa: BLE001 - only the outcome is kept
            reads["failed"] += 1
    _heartbeat(now, enabled=on, problems=_named(problems), **({
        "github_read": "failed" if reads["failed"] and not reads["ok"] else "ok",
        "github_read_at": _now(now).isoformat()} if reads["ok"] or reads["failed"] else {}))
    _audit_read_tokens(db, unrevoked)
    return out


def _pass(db: Session, hb: dict, reads: dict, unrevoked: list, facts_fn, merge_fn, now) -> tuple[list[dict], list[dict]]:
    """(results, rows that could not be handled). Each row is read and handled inside its own try: a malformed one stops
    neither the others nor the pass."""
    base = facts_fn or (lambda number: read_facts(number, on_unrevoked=_collect(unrevoked)))

    def counted(number):
        try:
            facts = base(number)
        except ValueError:
            reads["ok"] += 1                                       # GitHub answered; the answer was refused
            raise
        except Exception:
            reads["failed"] += 1
            raise
        reads["ok"] += 1
        return facts
    out, problems, calls = [], [], 0
    cooling = (_utc(hb.get("app_cooldown_until")) or _now(now)) > _now(now)
    try:
        keys = list(db.scalars(select(models.ControlState.key).where(models.ControlState.key.like(KEY_PREFIX + "%"))
                               .order_by(models.ControlState.key)))
    except Exception as exc:  # noqa: BLE001 - said in the Desk, tried again next pass
        _rollback(db)
        return [], [_problem(KEY_PREFIX + "rows", exc)]
    for key in keys:
        try:
            result, new = _one(db, key, now, counted, merge_fn, may_merge=not cooling and calls < MAX_PER_TICK)
        except Exception as exc:  # noqa: BLE001 - this row only; the type is logged and shown
            _rollback(db)
            log.error("merge host cannot handle %s (%s)", key, type(exc).__name__)
            problems.append(_problem(key, exc))
            continue
        if result is None:
            continue
        out.append(result)
        if (failed := result.pop("error", None)) is not None:
            problems.append(_problem(key, failed))
        if new and result.get("called"):
            calls += 1
        if result["outcome"] == "APP_AUTH_FAILED":
            cooling = True
    return out, problems


def _one(db: Session, key: str, now, facts_fn, merge_fn, *, may_merge: bool) -> tuple[dict | None, bool]:
    """(result or None, whether it was a live grant rather than an earlier attempt) of one grant row."""
    v = _value(db.scalar(select(models.ControlState).where(models.ControlState.key == key)
                         .execution_options(populate_existing=True)))
    if key != KEY_PREFIX + str(v.get("task_key")):                  # the API writes a grant under its own task only
        raise NotAGrant
    task = db.scalar(select(models.Task).where(models.Task.key == v.get("task_key")))
    if task is None:
        raise NotAGrant
    task_key = task.key
    a = v.get("attempt") if isinstance(v.get("attempt"), dict) and v.get("consumed_at") is not None else None
    if a is not None:
        if a.get("state") not in ATTEMPT_OPEN:
            return None, False                                    # settled
    elif v.get("consumed_at") is not None or v.get("revoked_at") or task.status != enums.TaskStatus.REVIEW:
        return None, False
    else:
        head = ready_head(task)
        denial = grant_denial(db, task, head, now) if head is not None else "merge_grant_head_mismatch"
        if denial in UNTRUSTED and (v.get("last_refusal") or {}).get("outcome") != denial:
            _note_refusal(db, task_key, denial, UNTRUSTED[denial], now)   # not merged under, and the Desk says why
        if denial == INVALID or denial == SIGNATURE_INVALID and v.get("head_sha") != head:      # attention() drops another head's row
            raise NotAGrant                                       # said from the ledger: the row itself cannot be relied on
        if not may_merge or denial is not None:
            return None, False
    try:
        result = execute(db, task, facts_fn=facts_fn, merge_fn=merge_fn, now=now)
    except Exception as exc:  # noqa: BLE001 - only the type is logged and shown
        _rollback(db)
        log.error("merge executor failed for %s (%s)", task_key, type(exc).__name__)
        # Unknown whether the call was reached: counted as made if this pass spent the grant (conservative).
        opened = a is None and (attempt_of(db, task_key) or {}).get("state") in ATTEMPT_OPEN
        result = {"outcome": "ERROR", "called": opened, "error": exc}
    if a is None and not result.get("called") and result["outcome"] not in ("MERGED", "MERGED_ELSEWHERE"):
        # A live grant the host could not use this pass: kept on the grant, so the Desk says why nothing merged.
        _note_refusal(db, task_key, result["outcome"], str(result.get("reason") or "")[:200], now)
    return {"task": task_key, **result}, a is None


def read_diff(number: int, head: str, *, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> tuple[str, str]:
    """(base, diff): the complete change from `base`, where the branch left main, to `head`, asked by commit SHA. By PR
    number, a head swapped during the read and then restored would have another change reviewed. The branch must be a plain
    line of commits from `base` (a merge commit in it makes the base ambiguous), or Unreviewable; _moved checks before the
    call that `base` is still where it leaves main. The diff is GitHub's bytes, no line ending translated. Raises if
    GitHub's list and the diff do not have the same number of files, or the list may be cut (GitHub stops at 300 files)."""
    if not _SHA.fullmatch(head):
        raise ValueError("invalid head sha")

    def ask(bound):
        def get(span: str, *args) -> bytes:
            out = bound(["gh", "api", "--method", "GET", *args, f"repos/{stage_c_merge_gate.REPOSITORY}/compare/{span}"],
                        capture_output=True, timeout=60)
            if out.returncode:
                raise RuntimeError("GitHub diff read failed")
            return out.stdout
        base = json.loads(get(f"main...{head}"))["merge_base_commit"]["sha"]
        if not _SHA.fullmatch(base or ""):
            raise RuntimeError("GitHub's comparison names no base")
        span = json.loads(get(f"{base}...{head}"))
        files, commits = span["files"], span["commits"]
        if not 0 < len(commits) == span["total_commits"]:
            raise merge_review.Unreviewable("the branch has too many commits to list")
        if any(len(c["parents"]) != 1 for c in commits):
            raise merge_review.Unreviewable("the branch contains a merge commit; close the PR and continue in a new task")
        try:
            diff = get(f"{base}...{head}", "-H", "Accept: application/vnd.github.diff").decode()
        except UnicodeDecodeError:
            raise merge_review.Unreviewable("the change is not UTF-8 text") from None
        if not 0 < len(files) < COMPARE_FILES or len(re.findall(r"(?m)^diff --git ", diff)) != len(files):
            raise RuntimeError("GitHub's diff is not shown to be complete")
        return base, diff
    return _with_read_token(ask, stage_c_merge_app.DIFF_PERMISSIONS, mint_fn, revoke_fn, run, on_unrevoked)


def watch_pass(*, now: datetime | None = None, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> dict:
    """main, checked by the merge host (main_watch). It runs whether or not the executor is enabled or agents are paused."""
    login = []

    def mint():
        token, expires, who = (mint_fn or (lambda: stage_c_merge_app.installation_token(
            permissions=stage_c_merge_app.DIFF_PERMISSIONS)))()
        login.append(who)
        return token, expires, who

    def ask(bound):
        def fetch(path: str):
            out = bound(["gh", "api", "--method", "GET", path.lstrip("/")], capture_output=True, text=True, timeout=30)
            if out.returncode:
                raise RuntimeError("GitHub read failed")
            return json.loads(out.stdout)
        return main_watch.run(fetch, login[0], _now(now))
    try:
        return _with_read_token(ask, stage_c_merge_app.DIFF_PERMISSIONS, mint, revoke_fn, run, on_unrevoked)
    except RuntimeError as exc:                                  # no token: said in the ledger
        return main_watch.failed(exc, _now(now))


def review_pass(db: Session, reviewers: dict, *, diff_fn=None, now: datetime | None = None) -> dict | None:
    """The merge host's own review (merge_review) of ready heads that lack one, the longest untried first, until one got a
    verdict: a head that cannot be reviewed does not hold up the others. Why a head got none, and which rows could not be
    handled, is kept in the ledger for the Desk. None when no head was tried; otherwise the last one."""
    from app import control
    problems: list = []
    unrevoked: list = []
    last = None
    try:
        merge_review.write_kept()                     # every pass: a head whose rejection is kept in memory is no longer waiting
    except merge_authority.Unavailable as exc:
        log.error("a rejection is not in the ledger yet (%s)", exc)
    if enabled() and not control.agents_paused(db):
        diff_fn = diff_fn or (lambda number, head: read_diff(number, head, on_unrevoked=_collect(unrevoked)))
        last = _review_waiting(db, reviewers, diff_fn, now, problems)
    _reviewed(now, problems)
    _audit_read_tokens(db, unrevoked)
    return last


def _reviewed(now: datetime | None, problems: list) -> None:
    try:
        merge_authority.write_state({"at": _now(now).isoformat(), "problems": _named(problems)}, merge_authority.REVIEWS_STATE)
    except merge_authority.Unavailable as exc:
        log.error("the review pass is not recorded (%s)", exc)


def _review_waiting(db: Session, reviewers: dict, diff_fn, now, problems: list) -> dict | None:
    from app import control

    def unusable(key: str, exc: Exception) -> None:
        _rollback(db)
        log.warning("no review for %s (%s)", key, type(exc).__name__)
        problems.append(_problem(key, exc))

    def paused() -> bool:
        """Read right before each model call, and its transaction ended: none is open while a review runs."""
        try:
            return control.agents_paused(db)
        finally:
            _rollback(db)
    waiting, last = [], None
    for task_id, key in db.execute(select(models.Task.id, models.Task.key).where(
            models.Task.status == enums.TaskStatus.REVIEW).order_by(models.Task.id)).all():
        try:
            task = db.get(models.Task, task_id, populate_existing=True)
            head, number = ready_head(task), _number(task)
            if head is not None and number is not None and merge_review.denial(task, number, head) == "merge_review_missing":
                waiting.append((str((merge_authority.read_try(key, head) or {}).get("at") or ""), task_id, key, head, number))
        except Exception as exc:  # noqa: BLE001 - this row only
            unusable(key, exc)
    for _, task_id, key, head, number in sorted(waiting, key=lambda w: w[:2]):
        if control.agents_paused(db):                            # an earlier review took minutes: a pause starts no other one
            break
        checks = "CI success is verified on GitHub for this exact commit before any merge."
        try:
            task = db.get(models.Task, task_id, populate_existing=True)     # an earlier review took minutes: review what it says now
            if ready_head(task) != head or _number(task) != number:
                continue
            # A review takes minutes, and a transaction left open for that long blocks a migration. The reviewers get a copy of
            # the task's text; whether it is still the task's text is judged again before a grant and a merge (merge_review.denial).
            asked = SimpleNamespace(key=task.key, title=task.title, objective=task.objective, success_criteria=task.success_criteria)
            _rollback(db)
            had = set()
            try:
                had = {p for p in merge_review.PROVIDERS if merge_authority.read_review(key, head, p)}
                out = merge_review.obtain(asked, number, head, checks, diff_fn, reviewers, _now(now), paused)
            except Exception as exc:  # noqa: BLE001 - this head has no review yet; the next one is still tried
                log.warning("no review for %s (%s)", key, type(exc).__name__)
                out = {p: f"NO_VERDICT (the change could not be read or recorded: {type(exc).__name__})" for p in merge_review.PROVIDERS}
            last = {"task": key, "head": head, **out}
            _reviewed(now, problems)                             # each head can take minutes: the pass is alive
            merge_authority.write_try(key, head, {**(merge_authority.read_try(key, head) or {}), "at": _now(now).isoformat(), "out": out})
        except Exception as exc:  # noqa: BLE001 - this head only
            unusable(key, exc)
            continue
        if any(v in ("APPROVE", "REJECT") for p, v in out.items() if p not in had):     # a verdict of this pass
            break
    return last


def read_token_check() -> tuple[str, datetime]:
    """Mint a read-only token (the read path's credential); the caller revokes it."""
    token, expires, _ = stage_c_merge_app.installation_token(permissions=stage_c_merge_app.READ_PERMISSIONS)
    return token, expires
