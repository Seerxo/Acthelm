"""C6: the Stage C merge executor. It merges a READY_TO_MERGE Stage C PR ONLY under an explicit founder merge grant for
that exact head, through the existing merge gate, and records the result the same way scripts/merge-pr does.

Authority, in the order the executor checks it (any miss refuses; nothing here widens the founder's merge default):
  1. a per-task FOUNDER MERGE GRANT: issued through the Desk (POST /tasks/{key}/merge) by the verified founder, naming the
     exact head the founder typed, short-lived (<= 30 min), audited, spent once. It is its own row (a merge scope
     of the per-task founder grant), never the singleton coding/publication grant, so it can never start a coder. The API
     signs it (GRANT_KEY_ENV, held by the API and the merge host only): the database credential is shared by every
     service, so a row alone, or its audit row, is never the founder's authority;
  2. stage_c_merge_gate.authorize on live GitHub facts: independent reviewer APPROVE for exactly that head, reviewer is not
     the coder (Codex vs Claude), CI success on the exact head, delivery-evidence commit == PR head (stage_c_ci._eligibility);
  3. authorize again right before the merge call (the re-check merge-pr makes; it must return the same authorization id).
The merge call is bounded (timeout -k) like scripts/merge-pr. Before it, the spent grant and a durable merge ATTEMPT are
committed; the call runs under the grant row's lock so revocation serializes with it; afterwards GitHub's PR state settles
the attempt only when it shows the merge; anything else stays IN_FLIGHT, then UNRESOLVED, visible in the Desk and never
retried (see "the merge attempt" below for exactly what is and is not guaranteed). Recording goes through
stage_c_merge_gate.complete, which accepts the App's login as merger only with that durable attempt for the exact head.
Acthelm never claims who performed the merge beyond GitHub's merged_by.

CREDENTIAL (founder GO 2026-12-03): a dedicated GitHub App, installed on Seerxo/Acthelm only (app/stage_c_merge_app.py). Per
merge the executor mints a short-lived installation token limited to that repository and to Contents: write + Pull requests:
write, uses it only for the merge call, and never logs or keeps it. No App configuration, or any App-auth error, means no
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

from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import (approval_identity, audit, enums, main_watch, merge_authority, merge_review, models, repo_guardian_github, stage_c,
                 stage_c_ci, stage_c_merge_app, stage_c_merge_gate)

log = logging.getLogger("company.stage_c_merge_executor")

FLAG = "ENABLE_STAGE_C_MERGE_EXECUTOR"
GRANT_KEY_ENV, GRANT_KEY_MIN = "STAGE_C_MERGE_GRANT_KEY", 32
SIGNED = ("task_key", "action", "pr_number", "head_sha", "issued_at", "expires_at", "issued_by")
KEY_PREFIX = "stage-c-merge-grant:"
ACTION = "stage_c.merge"
GRANT_MAX_TTL = timedelta(minutes=30)
MERGE_CALL_TIMEOUT, KILL_GRACE = 30, 2        # the same bounds as scripts/merge-pr
VERIFY_TRIES, VERIFY_INTERVAL = 6, 5
MAX_PER_TICK = 1
COMPARE_FILES = 300                         # GitHub's comparison lists at most this many files
RECONCILE_WINDOW = timedelta(hours=24)   # an UNKNOWN merge outcome is re-read from GitHub this long, then left to the founder
REVOKE_TRIES, REVOKE_BACKOFF = 3, (1, 3)      # bounded retries within the tick
WARNING_PREFIX = "stage-c-merge-token-warning:"
INTENT_PREFIX = "stage-c-merge-token-intent:"         # one per merge-token mint: written BEFORE it, removed on revocation
HOST_HEARTBEAT = "stage-c-merge-host"                 # written by the merge host each pass; read by the API
APP_COOLDOWN = timedelta(minutes=5)                   # after an App auth failure no token is minted for this long
HEARTBEAT_FRESH = timedelta(minutes=3)
READ_CHECK = timedelta(minutes=10)                    # an idle host proves its read token this often
ACTOR = "stage-c-merge-executor"
ROW_LOCK_WAIT = "5s"
BASE_READ_TIMEOUT = 15                       # two such reads are made while the ledger lock is held (merge_authority.LOCK_WAIT)
_SHA = re.compile(r"^[0-9a-f]{40}$")
_KEY = re.compile(r"^TASK-\d{1,6}$")


def enabled() -> bool:
    return os.environ.get(FLAG, "false").lower() == "true" and stage_c_merge_app.configured()


HOST_STATES = ("enabled", "disabled", "paused", "cooling", "github_unreadable")


def host_state(db: Session, now: datetime | None = None) -> str:
    """What the merge host (the only process holding the App key) will do, from its own heartbeat; the API process never
    has the App configuration, so its enabled() says nothing. "enabled" only when the heartbeat is fresh, agents are not
    paused, no App cooldown runs and the last GitHub read worked; otherwise the reason (HOST_STATES)."""
    row = db.get(models.ControlState, HOST_HEARTBEAT)
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    at, now = _utc(v.get("at")), _now(now)
    if v.get("enabled") is not True or at is None or now - at >= HEARTBEAT_FRESH:
        return "disabled"
    if v.get("paused"):
        return "paused"
    if (_utc(v.get("app_cooldown_until")) or now) > now:
        return "cooling"
    if v.get("github_read") == "failed":
        return "github_unreadable"
    return "enabled"


def _heartbeat(db: Session, now: datetime | None, **extra) -> None:
    row = db.get(models.ControlState, HOST_HEARTBEAT)
    value = {**((row.value or {}) if row is not None else {}), **extra, "enabled": True, "at": _now(now).isoformat()}
    if row is None:
        db.add(models.ControlState(key=HOST_HEARTBEAT, value=value, updated_by=ACTOR))
    else:
        row.value, row.updated_by = value, ACTOR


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


def issue_grant(db: Session, task: models.Task, head: str, typed: str, *, founder: str, ttl: timedelta = timedelta(minutes=15),
                now: datetime | None = None) -> dict:
    """The verified founder's merge authority for exactly `head`. `typed` is the head the founder typed (merge-pr's
    confirmation); it must equal `head` and the head the task is READY_TO_MERGE for. Raises ValueError, writes nothing."""
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may issue a merge grant")
    try:
        with merge_authority.lock():                  # before the row locks, until the commit: never beside a withdrawal
            return _issue_row(db, task, head, typed, founder=founder, ttl=ttl, now=_now(now))
    except OperationalError:
        db.rollback()
        raise ValueError("the task is locked by another operation; nothing was authorized, try again") from None
    except merge_authority.Unavailable as exc:
        raise ValueError(f"the merge authorization cannot be recorded: {exc}") from None


def _issue_row(db: Session, task: models.Task, head: str, typed: str, *, founder: str, ttl: timedelta, now: datetime) -> dict:
    if not _KEY.fullmatch(task.key or "") or not _SHA.fullmatch(head or "") or typed != head \
            or not timedelta(0) < ttl <= GRANT_MAX_TTL:
        raise ValueError("a merge grant needs the exact 40-hex head typed again, and a ttl up to 30 minutes")
    _bound_locks(db)
    db.refresh(task, with_for_update=True)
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
             "pr_number": _number(task)}
    value["signature"] = _signature(value)
    if value["signature"] is None or value["pr_number"] is None:
        raise ValueError(f"the merge authorization cannot be signed: {GRANT_KEY_ENV} is not set on the API, or the task "
                         "has no PR of this repository")
    if (denial := merge_review.denial(task, value["pr_number"], head)) is not None:
        raise ValueError(f"the merge host has no approving review of this head by both reviewers ({denial})")
    if any(kind == "called" for _, kind in merge_authority.records(task.key)):
        raise ValueError("a merge call was already made for this task, whatever the database says; no new grant is "
                         "accepted (close the PR and continue in a new task)")
    if (value["pr_number"], head) in merge_authority.calls():
        raise ValueError("a merge call was already made for this PR at this head, under another task; no new grant is accepted")
    merge_authority.withdraw(task.key)                # a newer grant replaces every older one, in the ledger too
    merge_authority.record(task.key, value["signature"], "issued")
    if row is None:
        db.add(models.ControlState(key=key, value=value, updated_by=founder))
    else:
        row.value, row.updated_by = value, founder
    audit.record(db, actor=founder, action="stage-c.merge-grant.issue", entity_type="control_state", entity_key=key,
                 reason=f"{task.key} @ {head[:7]}", before=before, after=value, task_id=task.id)
    db.commit()
    return value


def _no_call(attempt) -> bool:
    """The one proof that a spent grant reached no merge call: written by the pre-call refusal branch only."""
    return isinstance(attempt, dict) and attempt.get("state") == "NOT_MERGED" and attempt.get("no_call") is True


def _retire(db: Session, task_key: str, *, actor: str, reason: str) -> bool:
    """The founder gives up on an attempt whose PR the host last saw closed: the task becomes ABANDONED. This claims
    nothing about the merge: the attempt stays open for the host, and no grant can ever replace it."""
    row = _grant_row(db, task_key, lock=True)
    a = (row.value or {}).get("attempt") or {} if row is not None else {}
    task = db.scalar(select(models.Task).where(models.Task.key == task_key).execution_options(populate_existing=True))
    if (task is None or a.get("state") not in ATTEMPT_OPEN or a.get("pr_state") != "closed" or a.get("merged_on_github")
            or a.get("retired_at") or ready_head(task) is None):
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
            early = merge_authority.withdraw(task_key)
            with merge_authority.lock():
                withdrawn = merge_authority.withdraw(task_key) or early
                return _revoke_row(db, task_key, actor=actor, reason=reason) or withdrawn
        except merge_authority.Unavailable:
            _revoke_row(db, task_key, actor=actor, reason=reason)
            raise
    except OperationalError:
        db.rollback()
        raise merge_authority.Unavailable("the task is locked by another operation in the database") from None


def _revoke_row(db: Session, task_key: str, *, actor: str, reason: str) -> bool:
    """Withdrawing authority is the safe direction (founder or host operator), as for the coding grant. For an unresolved
    attempt whose PR is closed, the founder's revocation also retires it (_retire)."""
    if not isinstance(actor, str) or not (approval_identity.is_founder_id(actor) or actor.startswith("operator:")):
        raise PermissionError("revocation needs a verified founder or operator identity")
    key = KEY_PREFIX + task_key
    if (attempt_of(db, task_key) or {}).get("pr_state") == "closed" and approval_identity.is_founder_id(actor) \
            and _retire(db, task_key, actor=actor, reason=reason):
        return True
    _bound_locks(db)
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update()
                    .execution_options(populate_existing=True))
    if row is None or not isinstance(row.value, dict):
        return False
    a = row.value.get("attempt") if isinstance(row.value.get("attempt"), dict) else {}
    if a.get("state") in ATTEMPT_OPEN and a.get("merged_on_github"):
        # GitHub shows the merge but recording it was refused: the founder hands it to the founder-only merge review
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
_ALTERED = "the merge authority ledger says otherwise than the database: the database record may have been altered"
UNTRUSTED = {SIGNATURE_INVALID: "this authorization's signature does not verify: it was not written by the API, or the API "
             f"and the merge host have different {GRANT_KEY_ENV} values",
             "merge_authority_unavailable": f"the merge host cannot read the merge authority directory "
             f"({merge_authority.DIR_ENV})", "merge_grant_not_issued": _ALTERED, "merge_grant_revoked": _ALTERED,
             "merge_grant_consumed": _ALTERED}          # a live-looking row (tick skips rows that say spent or revoked)


def grant_denial(db: Session, task: models.Task, head: str, now: datetime | None = None, *, lock: bool = False) -> str | None:
    """None when a live founder merge grant names this task and exactly this head."""
    key = KEY_PREFIX + task.key
    q = select(models.ControlState).where(models.ControlState.key == key)
    row = db.scalar(q.with_for_update().execution_options(populate_existing=True) if lock else q)
    if row is None:
        return "merge_grant_missing"
    v = row.value if isinstance(row.value, dict) else {}
    issued, expires, now = _utc(v.get("issued_at")), _utc(v.get("expires_at")), _now(now)
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "stage-c.merge-grant.issue", models.AuditLog.entity_key == key,
        models.AuditLog.actor == v.get("issued_by")).order_by(models.AuditLog.id.desc()).limit(1)).first()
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
    return merge_authority.denial(task.key, v["signature"], _number(task), head) or merge_review.denial(task, _number(task), head)


# ---------------------------------------------------------------- the merge attempt (durable, written before the call)
# What is and is not guaranteed around the external GitHub merge (there is no atomicity across the two systems):
# - The grant is spent and an ATTEMPT is recorded (state IN_FLIGHT, exact head, the App's login) in one committed
#   transaction BEFORE any merge call. Whatever then happens to this process, the outcome stays reconcilable.
# - The merge call is made while holding the grant row's lock, after re-reading revocation and expiry under that lock.
#   (The gate re-check before it commits; the lock that counts is the one taken for the final grant re-read, held from
#   that re-read through the call.) A revocation committed before that re-read prevents the call. A revocation issued
#   after it waits for the call (the call is bounded) and then takes effect; the call may already have merged on GitHub, so its outcome is
#   reconciled and shown in the Desk, never assumed either way.
# - GitHub's PR state is the only truth about whether a merge happened. A merge is recorded as AUTHORIZED only with
#   durable evidence: this task's spent grant carries an open attempt for exactly that head. Any other merge (another
#   client, another token) keeps the gate's founder-only rule and is never recorded as authorized by the executor.
# - Ambiguity is never settled optimistically. Once the merge call may have been made, the ONLY thing that settles the
#   attempt is GitHub showing the PR merged. An open PR, a moved or restored head, a closed PR (it can be reopened), an
#   exit code and elapsed time prove nothing: a request GitHub received may still complete. The attempt stays IN_FLIGHT
#   for RECONCILE_WINDOW, then UNRESOLVED, and the host keeps reading GitHub for it.
# - NOT_MERGED means one thing: this process knows it made no call (a refusal after the spend and before the call). It is
#   written with no_call=True by that branch only, and it is the only spent attempt a new grant may replace (issue_grant).
# - Recovery without a new grant: the founder merges the PR (scripts/merge-pr or GitHub) and the host records it; or
#   closes the PR and revokes the authorization in the Desk, which retires the attempt (revoke_grant): the task becomes
#   ABANDONED and the work continues as a new task. The host still watches a retired attempt, and a reopened PR or a
#   late merge is shown in the Desk again (attention()).
ATTEMPT_OPEN = ("IN_FLIGHT", "UNRESOLVED")
STALE_IN_FLIGHT = timedelta(seconds=MERGE_CALL_TIMEOUT + KILL_GRACE + VERIFY_TRIES * VERIFY_INTERVAL + 60)


def _grant_row(db: Session, task_key: str, *, lock: bool = False):
    """With lock: the task row first, then the grant row: the one order every path uses (issue_grant, the spend, the
    call, settling, recording). An audit row naming the task needs a key-share lock on it, so the grant lock is never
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


def _set_attempt(db: Session, row, task: models.Task, **changes) -> None:
    before = dict(row.value)
    row.value = {**before, "attempt": {**(before.get("attempt") or {}), **changes}}
    audit.record(db, actor=ACTOR, action="stage-c.merge-attempt." + str(changes.get("state", "update")).lower(),
                 entity_type="control_state", entity_key=row.key, task_id=task.id, before=before, after=row.value,
                 reason=str(changes.get("reason", ""))[:300] or None)


def _late_denial(v: dict, number: int, head: str, now: datetime | None, spend_id: str) -> str | None:
    """Under the row lock, after the spend: None only while the grant is still THE one this pass spent (same spend, its
    attempt still IN_FLIGHT: not settled, not replaced by a new grant), as signed, for this head, unrevoked, unexpired."""
    expires = _utc(v.get("expires_at"))
    a = v.get("attempt") if isinstance(v.get("attempt"), dict) else {}
    if v.get("spend_id") != spend_id or a.get("spend_id") != spend_id or a.get("state") != "IN_FLIGHT":
        return "merge_grant_replaced"
    if not _signed(v, number):
        return SIGNATURE_INVALID
    if v.get("head_sha") != head:
        return "merge_grant_head_mismatch"
    if v.get("revoked_at"):
        return "merge_grant_revoked"
    if expires is None or _now(now) >= expires:
        return "merge_grant_expired"
    return merge_authority.denial(str(v.get("task_key")), v["signature"], number, head)


def _spend(db: Session, task: models.Task, head: str, now: datetime | None, login: str, authorization_id,
           spend_id: str) -> str | None:
    """Spend the grant once and record the attempt, in the caller's transaction, under the TASK row lock and then the
    grant row lock (the one order used everywhere). The task lock serializes with the Stage C worker, which judges a PR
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
    return None


# ---------------------------------------------------------------- the bounded GitHub merge call
def gh_merge(number: int, head: str, token: str, run=subprocess.run) -> tuple[int, str]:
    """`gh pr merge` bounded by timeout -k, pinned to the head, with the installation token only in this call's environment."""
    # A MINIMAL environment: nothing of the worker's own (database URL, other tokens, the key file's path) reaches gh.
    env = {"PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "HOME": "/tmp", "LANG": "C", "GH_TOKEN": token,
           "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"}
    try:
        out = run(["timeout", "-k", str(KILL_GRACE), str(MERGE_CALL_TIMEOUT), "gh", "pr", "merge", str(number), "--repo",
                   stage_c_merge_gate.REPOSITORY, "--merge", "--match-head-commit", head],
                  capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, timeout=MERGE_CALL_TIMEOUT + KILL_GRACE + 5)
        return out.returncode, "merge call finished"          # output may carry secrets: never surfaced
    except (OSError, subprocess.SubprocessError):
        return 124, "merge call did not finish"


def read_base(number: int, head: str, token: str, run=subprocess.run) -> str:
    """The commit where `head` leaves main now, read right before the merge call with that call's own token. Raises
    ValueError when the PR is no longer open at `head` against main, RuntimeError when GitHub cannot be read."""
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
        raise RuntimeError("GitHub base read failed")
    if get(f"pulls/{int(number)}", "[.state, .base.ref, .head.sha]") != ["open", main_watch.main_guard.BRANCH, head]:
        raise ValueError("the PR is no longer open at this head against main")
    return get(f"compare/main...{head}", "[.merge_base_commit.sha]")[0]


def _with_read_token(ask, permissions, mint_fn, revoke_fn, run, on_unrevoked):
    """ask(run) with a READ-ONLY App installation token minted for this read and revoked after it. The merge host holds no
    other GitHub credential, and none of the process environment reaches gh. Any failure raises."""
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


READ_WARNING = WARNING_PREFIX + "read-token"


def _keep_latest(db: Session, key: str, value: dict) -> None:
    """One warning row per key: it keeps the LATEST expiry of every unrevoked token it stands for."""
    row = db.get(models.ControlState, key)
    if row is None:
        db.add(models.ControlState(key=key, value=value, updated_by=ACTOR))
        db.flush()                          # a second warning in this transaction finds the row
        return
    prior = _utc((row.value or {}).get("expires_at")) if isinstance(row.value, dict) else None
    if prior is None or (_utc(value["expires_at"]) or prior) >= prior:
        row.value, row.updated_by = value, ACTOR


UNANSWERED = "token request not answered"
UNVERIFIED = "GitHub's answer was not verified as what was requested: it may be able to write, up to everything the App may do"


def _left_behind(exc, started: datetime) -> tuple | None:
    """(latest expiry, why, verified=False) of a token a failed READ mint may have left valid at GitHub, or None: one the
    checks refused and that was not revoked, or one GitHub may have minted without our getting a usable answer. (For a
    merge mint the same two cases are the _warn_unrevoked call and the kept intent in _execute.)"""
    if getattr(exc, "unrevoked", None):
        return exc.unrevoked["expires_by"], exc.unrevoked["failure"], False
    if exc.maybe_minted:
        return stage_c_merge_app.latest_expiry(started).isoformat(), UNANSWERED, False
    return None


def _warn_read_token(db: Session, expires_by: str, failure, read_only: bool) -> None:
    """A token minted for reading that we could not revoke: audited and shown in the Desk until it expires. `read_only`
    only when GitHub's answer passed every check; a token refused by them may carry any authority the App has, so it is
    never called read-only, and it has its own row: a read-only warning cannot replace it."""
    kind = "read-only token" if read_only else "token of unverified permissions"
    authority = "It is read-only: it can change nothing" if read_only else UNVERIFIED
    value = {"task_key": "merge host", "token": kind, "authority": authority, "expires_at": expires_by,
             "failure": str(failure)[:60]}
    key = READ_WARNING if read_only else READ_WARNING + "-unverified"
    audit.record(db, actor=ACTOR, action="improvement.merge_executor.token_revoke_failed", entity_type="control_state",
                 entity_key=key, reason=f"{kind} not revoked; expires by {expires_by}", after=value)
    _keep_latest(db, key, value)


def _number(task: models.Task) -> int | None:
    pr = (stage_c_ci.publication(task) or {}).get("pr") or ""
    m = re.fullmatch(rf"https://github.com/{re.escape(stage_c_merge_gate.REPOSITORY)}/pull/(\d+)", pr)
    return int(m.group(1)) if m else None


# ---------------------------------------------------------------- the executor
def _revoke(db: Session, task: models.Task, token: str, expires: datetime, revoke_fn, sleep, notes: dict) -> None:
    """Revoke the installation token now. Success is recorded as token_revoked only when GitHub confirmed it; a failure is
    retried a bounded number of times, then recorded as token_revoke_failed (failure class only, no token material) with a
    founder-visible warning until the token expires on its own. The merge outcome is never changed by it."""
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
        audit.record(db, actor=ACTOR, action="improvement.merge_executor.token_revoked", entity_type="task",
                     entity_key=task.key, task_id=task.id, reason="installation token revoked by GitHub (204)")
        notes["token_revoked"] = True
    else:
        # GitHub's expiry is on GitHub's clock: shown with the same margin, never shorter than the token can live
        _warn_unrevoked(db, task, (expires + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), failure, notes)


def _token_intent(db: Session, task: models.Task, now: datetime | None) -> str:
    """Committed before a merge token is minted: a host that stops anywhere from the mint to the revocation leaves it,
    so the Desk shows that a write-capable token may exist until the latest expiry GitHub can give one."""
    key = f"{INTENT_PREFIX}{task.key}:{secrets.token_hex(8)}"
    db.add(models.ControlState(key=key, updated_by=ACTOR, value={
        "task_key": task.key, "minted_at": _now(now).isoformat(),
        "expires_at": stage_c_merge_app.latest_expiry(_now(now)).isoformat()}))
    db.commit()
    return key


def _token_done(db: Session, key: str) -> None:
    """The token was revoked (GitHub confirmed), never minted, or is now covered by a revocation-failure warning."""
    row = db.get(models.ControlState, key)
    if row is not None:
        db.delete(row)


def _warn_unrevoked(db: Session, task: models.Task, expires_by: str, failure, notes: dict, *, verified: bool = True) -> None:
    """A write-capable installation token we could not revoke: audited, and shown in the Desk until it expires. One the
    checks refused (`verified` False) may carry more than a merge token does: it says so, in its own row."""
    warning = f"installation token revocation failed; token expires by {expires_by}"
    audit.record(db, actor=ACTOR, action="improvement.merge_executor.token_revoke_failed", entity_type="task",
                 entity_key=task.key, task_id=task.id, reason=warning,
                 after={"failure": str(failure)[:60], "attempts": REVOKE_TRIES, "expires_at": expires_by})
    value = {"task_key": task.key, "expires_at": expires_by, "failure": str(failure)[:60]}
    if not verified:
        value.update(token="merge token of unverified permissions", authority=UNVERIFIED)
    _keep_latest(db, WARNING_PREFIX + task.key + ("" if verified else "-unverified"), value)
    notes.update(token_revoked=False, warning=warning)


def active_warnings(db: Session, now: datetime | None = None) -> list[dict]:
    """Failed token revocations whose token has not yet expired."""
    now, out = _now(now), []
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(WARNING_PREFIX + "%"))):
        v = row.value if isinstance(row.value, dict) else {}
        at = _utc(v.get("expires_at"))
        if at is not None and at > now:
            out.append({"task": v.get("task_key"), "kind": v.get("token") or "merge token",
                        "warning": (f"{UNANSWERED}, so GitHub may hold one that was never received; it expires by "
                                    if v.get("failure") == UNANSWERED else
                                    "installation token revocation failed; token expires by ") + v["expires_at"]
                                   + (f". {v['authority']}" if v.get("authority") else "")})
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(INTENT_PREFIX + "%"))):
        v = row.value if isinstance(row.value, dict) else {}
        at, minted = _utc(v.get("expires_at")), _utc(v.get("minted_at"))
        if at is not None and at > now and (minted is None or now - minted > STALE_IN_FLIGHT):
            out.append({"task": v.get("task_key"), "warning": "the merge host stopped between minting a merge token and "
                        f"revoking it; the token may be valid until {v['expires_at']}"})
    return out


def attention(db: Session, now: datetime | None = None) -> list[dict]:
    """What the Desk must show the founder (desk.needs_you): an unrevoked merge token, and every merge attempt whose
    outcome is not settled (UNRESOLVED, IN_FLIGHT longer than one bounded call and its verification, or merged on GitHub
    but not recorded). Each item says what will happen next, from the merge host's actual state."""
    now = _now(now)
    state = host_state(db, now)
    token_action = "The token expires on its own by the time shown; revoke the App installation token if it must end sooner"
    out = [{"task": w["task"], "kind": "merge_token", "title": f"{w['task']}: {w.get('kind') or 'merge token'} may be unrevoked",
            "why": w["warning"], "since": None, "action": token_action} for w in active_warnings(db, now)]
    host = ("" if state in ("enabled", "cooling") else
            f"The merge host is {state.replace('_', ' ')}: nothing reads this PR until it runs again. ")
    todo = {"open": "Merge the PR yourself (scripts/merge-pr) and the host records it; or close it, then revoke the merge "
                    "authorization here to abandon this task and continue in a new one",
            "closed": "The PR is closed, which does not prove the merge cannot complete. Revoke the merge authorization here "
                      "to abandon this task and continue in a new one; do not reopen the PR"}
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(KEY_PREFIX + "%"))
                          .order_by(models.ControlState.key)):
        v = row.value if isinstance(row.value, dict) else {}
        a = v.get("attempt") if isinstance(v.get("attempt"), dict) and v.get("consumed_at") is not None else None
        refusal = v.get("last_refusal") if isinstance(v.get("last_refusal"), dict) else None
        if (not a and refusal and not v.get("revoked_at") and v.get("consumed_at") is None
                and (_utc(v.get("expires_at")) or now) > now):
            out.append({"task": v.get("task_key"), "kind": "merge_refused",
                        "title": f"{v.get('task_key')}: merge authorized, not made",
                        "why": f"{refusal.get('outcome')}: {refusal.get('reason') or 'see the merge host log'}",
                        "since": refusal.get("at"),
                        "action": "The merge host retries until the authorization expires; fix the cause, or revoke it"})
        if not a or a.get("state") not in ATTEMPT_OPEN:
            continue
        started, key, head = _utc(a.get("started_at")), v.get("task_key"), str(a.get("head"))[:12]
        if a.get("merged_on_github"):
            out.append({"task": key, "kind": "merge_outcome", "title": f"{key}: merged on GitHub, not recorded",
                        "why": f"GitHub shows {head} merged, but recording it was refused: {a.get('last_error')}",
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
    """One merge attempt (or one reconciliation) for `task`. Returns {"outcome": ...} plus token_revoked/warning; commits."""
    notes: dict = {}
    return {**_execute(db, task, notes=notes, **kw), **notes}


def _call_recorded(db: Session, task_key: str, number: int, head: str, login: str) -> bool:
    """The ledger (not the database) says the merge host made a call under this task's grant, signed for this PR and head,
    and the merge host itself named `login` as the App's."""
    row = _grant_row(db, task_key)
    v = row.value if row is not None and isinstance(row.value, dict) else {}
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
    """Settle an open attempt only when GitHub shows the PR merged; nothing else proves an outcome. The facts were read
    for the attempt `ident`; under the row lock nothing is settled unless it is still that attempt, still open (a newer
    attempt is never judged on facts read for an older one). A merge GitHub shows is final and is recorded as such."""
    row = _grant_row(db, task.key, lock=True)
    a = (row.value or {}).get("attempt") or {}
    if (row.value or {}).get("consumed_at") is None or _ident(a) != ident or a.get("state") not in ATTEMPT_OPEN:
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


LOCKED = "the task or its grant is locked by another operation in the database"


def _moved(task_key: str, number: int, head: str, token: str, base_fn) -> str | None:
    """None only while the branch still leaves main where the reviewed diff starts. If main has taken part of the branch
    since, git merges from a later base than the reviewed one, and the merge can undo what the reviewers never saw. What
    remains is a move of main by someone else in the moment between this read and the call."""
    try:
        base = base_fn(number, head, token)
        if base != merge_review.reviewed_base(task_key, head):
            return "main has taken part of this branch since the review: the merge would not bring the reviewed change"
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
        return _settle(db, task, number, a.get("head", ""), _read(facts_fn, number), now=now, ident=_ident(a))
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
    intent = _token_intent(db, task, now)                        # durable before any token can exist
    try:                                                         # the App token first: an auth failure never spends the grant
        app_token, expires, login = mint_fn()
    except stage_c_merge_app.AppAuthError as exc:
        db.rollback()
        if getattr(exc, "unrevoked", None):                       # GitHub minted a token we refused and could not revoke
            _warn_unrevoked(db, task, exc.unrevoked["expires_by"], exc.unrevoked["failure"], notes, verified=False)
        if not exc.maybe_minted:                                  # a token we never received stays shown until expiry
            _token_done(db, intent)
        _heartbeat(db, now, app_cooldown_until=(_now(now) + APP_COOLDOWN).isoformat())
        db.commit()
        return {"outcome": "APP_AUTH_FAILED", "reason": str(exc)[:200]}
    called, rc, authority = False, None, contextlib.ExitStack()
    try:                                                         # the token lives only until the merge call returns
        if _now(now) + stage_c_merge_app.TOKEN_MIN_LEFT >= expires:
            db.rollback()
            _heartbeat(db, now, app_cooldown_until=(_now(now) + APP_COOLDOWN).isoformat())
            db.commit()
            return {"outcome": "APP_AUTH_FAILED", "reason": "the installation token is about to expire"}
        spend_id = secrets.token_hex(8)                          # binds this pass to the grant and attempt it spends
        try:
            denial = _spend(db, task, head, now, login, receipt["authorization_id"], spend_id)
        except OperationalError:                                 # nothing is spent
            denial = LOCKED
        if denial is not None:
            db.rollback()
            return {"outcome": "NO_AUTHORITY", "reason": denial}
        spent = _grant_row(db, task.key).value["signature"]      # this pass's grant: the only one it writes records for
        db.commit()                                              # durable: spent grant + IN_FLIGHT attempt, before any call
        mine = _ident(attempt_of(db, task.key))                  # this pass's attempt, for every later settlement
        late = None
        try:                                                     # GitHub first: no row lock is held over the network read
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
                # committed until the call returns, so neither the task's approval and delivery evidence nor the grant
                # can change between this decision and the call.
                _bound_locks(db)
                locked = db.scalar(select(models.Task).where(models.Task.id == task.id).with_for_update()
                                   .execution_options(populate_existing=True))
                imp = ((locked.context or {}).get("improvement") or {}) if locked is not None else {}
                if locked is None or locked.status != enums.TaskStatus.REVIEW or imp.get("stage") != "READY_TO_MERGE" \
                        or ready_head(locked) != head:
                    late = "the task is no longer ready to merge at this head"
                else:
                    try:
                        again = gate.authorize(db, locked, number, head, facts_now, via=ACTOR, commit=False)
                        late = ("authorization changed" if again["authorization_id"] != receipt["authorization_id"]
                                else merge_review.denial(locked, number, head) or _moved(task.key, number, head, app_token, base_fn))
                    except ValueError as exc:
                        late = str(exc)[:300]
            # Last: the grant itself, under its row lock; both locks are then held through the call. A withdrawal is in the
            # ledger before it waits for them, so it is seen here or it waits until the call returned.
            granted = _grant_row(db, task.key, lock=True).value
            late = late or _late_denial(granted, number, head, now, spend_id)
        except OperationalError:
            db.rollback()
            late = LOCKED
        if late is None:
            try:
                merge_authority.record_call(number, head)               # both durable before the call
                merge_authority.record(task.key, spent, "called")
            except merge_authority.Unavailable as exc:
                late = str(exc)
        if late is not None:                                     # no call was made: settled, not merged
            with contextlib.suppress(merge_authority.Unavailable):   # spent without a call: never usable again either
                merge_authority.record(task.key, spent, "void")
            try:
                row = _grant_row(db, task.key, lock=True)
            except OperationalError:                             # still locked: the attempt stays open and shown
                db.rollback()
                return {"outcome": "REFUSED", "reason": late, "grant_spent": True}
            mine = ((row.value or {}).get("attempt") or {}).get("spend_id") == spend_id
            if mine and ((row.value or {}).get("attempt") or {}).get("state") == "IN_FLIGHT":   # never another grant's
                _set_attempt(db, row, task, state="NOT_MERGED", no_call=True, settled_at=_now(now).isoformat(),
                             reason="no call: " + late)
            db.commit()
            return {"outcome": "REFUSED", "reason": late, "grant_spent": True}
        called = True
        rc, _ = (merge_fn or gh_merge)(number, head, app_token)
        _set_attempt(db, _grant_row(db, task.key), task, call_returned_at=_now(now).isoformat(), rc=rc)
        db.commit()                                              # releases the row lock
    finally:
        authority.close()
        _revoke(db, task, app_token, expires, revoke_fn, sleep, notes)   # a failure writes its own warning (to expiry)
        _token_done(db, intent)                                          # same transaction as that outcome
        db.commit()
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
    return {**out, "rc": rc, "called": True}


def _note_refusal(db: Session, task_key: str, outcome: str, reason: str, now: datetime | None) -> None:
    """Why a live grant was not used, kept on it for the Desk. A row someone else holds never ends the pass."""
    try:
        g = _grant_row(db, task_key, lock=True)
        if g is not None and isinstance(g.value, dict) and g.value.get("consumed_at") is None:
            g.value = {**g.value, "last_refusal": {"outcome": outcome, "reason": reason, "at": _now(now).isoformat()}}
        db.commit()
    except OperationalError:
        db.rollback()


def tick(db: Session, *, facts_fn=None, merge_fn=None, now: datetime | None = None) -> list[dict]:
    """One pass of the merge host (app/stage_c_merge_host.py, the only process holding the App key). Nothing unless enabled.
    The heartbeat (host_state) is written every pass, saying whether it is paused, cooling down or unable to read GitHub.
    1. Reconcile every open attempt (IN_FLIGHT or UNRESOLVED, retired ones too) from GitHub: record a merge GitHub shows;
       nothing else settles one. A spent grant never authorizes a new call. Reconciliation survives restarts: it is all in the database.
    2. Merge: live grants for the task's ready head, in order, until one merge call was made (MAX_PER_TICK). Only a pass
       that reached the merge call uses the slot, so a refused or unreadable grant never holds up a valid one.
       An App auth failure stops minting for APP_COOLDOWN (it is App-wide, not one grant's).
    Paused agents: nothing runs, reconciliation included (the Desk says so)."""
    if not enabled():
        return []
    from app import control
    paused = control.agents_paused(db)
    _heartbeat(db, now, paused=paused)
    db.commit()
    if paused:
        return []
    reads = {"ok": 0, "failed": 0}
    unrevoked = []
    base = facts_fn or (lambda number: read_facts(number, on_unrevoked=lambda *a: unrevoked.append(a)))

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
    out, calls = [], 0
    hb = db.get(models.ControlState, HOST_HEARTBEAT).value or {}
    cooling = (_utc(hb.get("app_cooldown_until")) or _now(now)) > _now(now)
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(KEY_PREFIX + "%"))
                          .order_by(models.ControlState.key)).all():
        v = row.value if isinstance(row.value, dict) else {}
        task = db.scalar(select(models.Task).where(models.Task.key == v.get("task_key")))
        if task is None:
            continue
        a = v.get("attempt") if isinstance(v.get("attempt"), dict) and v.get("consumed_at") is not None else None
        if a is not None:
            if a.get("state") not in ATTEMPT_OPEN:
                continue                                          # settled
        elif v.get("consumed_at") is not None or v.get("revoked_at") or task.status != enums.TaskStatus.REVIEW:
            continue
        else:
            head = ready_head(task)
            denial = grant_denial(db, task, head, now) if head is not None else "merge_grant_head_mismatch"
            if denial in UNTRUSTED and (v.get("last_refusal") or {}).get("outcome") != denial:
                _note_refusal(db, task.key, denial, UNTRUSTED[denial], now)   # never merged under, never skipped silently
            if cooling or calls >= MAX_PER_TICK or denial is not None:
                continue
        try:
            result = execute(db, task, facts_fn=counted, merge_fn=merge_fn, now=now)
        except Exception as exc:  # noqa: BLE001 - one task's failure never stops the pass; only the type is logged
            db.rollback()
            log.error("merge executor failed for %s (%s)", task.key, type(exc).__name__)
            after = (attempt_of(db, task.key) or {}) if a is None else {}
            # Unknown whether the call was reached: counted as made if this pass spent the grant (conservative).
            result = {"outcome": "ERROR", "called": after.get("state") in ATTEMPT_OPEN}
        out.append({"task": task.key, **result})
        if a is None and not result.get("called") and result["outcome"] not in ("MERGED", "MERGED_ELSEWHERE"):
            # A live grant the host could not use this pass: kept on the grant, so the Desk says why nothing merged.
            _note_refusal(db, task.key, result["outcome"], str(result.get("reason") or "")[:200], now)
        if a is None and result.get("called"):
            calls += 1
        if result["outcome"] == "APP_AUTH_FAILED":
            cooling = True
    if not (reads["ok"] or reads["failed"]) and facts_fn is None and (
            _now(now) - (_utc(hb.get("github_read_at")) or datetime.min.replace(tzinfo=timezone.utc)) > READ_CHECK):
        started = _now(None)
        try:                                                      # idle: prove the read path still works
            token, expires = read_token_check()
            reads["ok"] += 1
            if (failure := stage_c_merge_app.revoke_installation_token(token)) is not None:
                unrevoked.append(((expires + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), failure, True))
        except stage_c_merge_app.AppAuthError as exc:
            reads["failed"] += 1
            if left := _left_behind(exc, started):
                unrevoked.append(left)
        except Exception:  # noqa: BLE001 - only the outcome is kept
            reads["failed"] += 1
    for warning in unrevoked:
        _warn_read_token(db, *warning)
    if reads["ok"] or reads["failed"]:
        _heartbeat(db, now, github_read="failed" if reads["failed"] and not reads["ok"] else "ok",
                   github_read_at=_now(now).isoformat())
    db.commit()
    return out


def read_diff(number: int, head: str, *, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> tuple[str, str]:
    """(base, diff): the complete change from `base`, where the branch left main, to `head`, asked by commit SHA. By PR
    number, a head swapped during the read and then restored would have another change reviewed. The branch must be a plain
    line of commits from `base` (a merge commit in it makes the base ambiguous), or Unreviewable; _moved checks before the
    call that `base` is still where it leaves main. The diff is GitHub's bytes, no line ending translated. Raises if
    GitHub's file list and the diff do not agree, or the list may be cut (GitHub stops at 300 files)."""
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
            raise merge_review.Unreviewable("the branch contains a merge commit; rebase it onto main")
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
    except RuntimeError as exc:                                  # no token: said in the ledger, never silent
        return main_watch.failed(exc, _now(now))


def review_pass(db: Session, reviewers: dict, *, diff_fn=None, now: datetime | None = None) -> dict | None:
    """The merge host's own review (merge_review) of ready heads that lack one, the longest untried first, until one got a
    verdict: a head that cannot be reviewed never holds up the others. Why a head got none is kept in the ledger for the
    Desk. None when no head lacks a review; otherwise the last one tried."""
    from app import control
    if not enabled() or control.agents_paused(db):
        return None
    unrevoked = []
    diff_fn = diff_fn or (lambda number, head: read_diff(number, head, on_unrevoked=lambda *a: unrevoked.append(a)))
    last = None
    try:
        waiting = []
        for task in db.scalars(select(models.Task).where(models.Task.status == enums.TaskStatus.REVIEW)
                               .order_by(models.Task.id)).all():
            head, number = ready_head(task), _number(task)
            if head is not None and number is not None and merge_review.denial(task, number, head) == "merge_review_missing":
                waiting.append((str((merge_authority.read_try(task.key, head) or {}).get("at") or ""), task.id, task, head, number))
        for _, _, task, head, number in sorted(waiting, key=lambda w: w[:2]):
            checks = "CI success is verified on GitHub for this exact commit before any merge."
            try:
                out = merge_review.obtain(task, number, head, checks, diff_fn, reviewers, _now(now))
            except Exception as exc:  # noqa: BLE001 - this head has no review yet; the next one is still tried
                log.warning("no review for %s (%s)", task.key, type(exc).__name__)
                out = {p: f"NO_VERDICT (the change could not be read or recorded: {type(exc).__name__})" for p in merge_review.PROVIDERS}
            merge_authority.write_try(task.key, head, {"at": _now(now).isoformat(), "out": out})
            last = {"task": task.key, "head": head, **out}
            if any(v in ("APPROVE", "REJECT") for v in out.values()):
                break
        return last
    finally:
        for warning in unrevoked:
            _warn_read_token(db, *warning)
        db.commit()


def read_token_check() -> tuple[str, datetime]:
    """Mint a read-only token (the read path's credential); the caller revokes it."""
    token, expires, _ = stage_c_merge_app.installation_token(permissions=stage_c_merge_app.READ_PERMISSIONS)
    return token, expires
