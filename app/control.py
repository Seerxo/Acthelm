"""Persistent controls for agent execution. Production services are never touched."""
import fcntl
import logging
import os
import re
import stat
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import approval_identity, audit, enums, models

log = logging.getLogger("company.control")

_PAUSE_KEY = "agents_paused"
CODER_PAUSE_FENCE = "/run/company-coder-pause.lock"
_FENCE_UID = 0
_FENCE_TIMEOUT = 10


class PauseUnavailable(RuntimeError):
    pass


def open_coder_pause_fence() -> int:
    fd = os.open(CODER_PAUSE_FENCE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != _FENCE_UID or st.st_mode & 0o222 or st.st_nlink != 1:
        os.close(fd)
        raise OSError("invalid coder pause fence")
    return fd


@contextmanager
def coder_pause_fence():
    # Legacy LEVEL 1 works without this mount; the root launcher refuses unless it is enabled.
    if os.environ.get("CODER_PAUSE_FENCE_ENABLED") != "true":
        yield
        return
    try:
        fd = open_coder_pause_fence()
        try:
            deadline = time.monotonic() + _FENCE_TIMEOUT
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise PauseUnavailable("coder admission is busy; pause was not applied, retry")
                    time.sleep(0.05)
            yield
        finally:
            os.close(fd)
    except OSError as exc:
        raise PauseUnavailable("coder pause fence is unavailable; pause was not applied") from exc


def agents_paused(db: Session) -> bool:
    row = db.get(models.ControlState, _PAUSE_KEY, populate_existing=True)
    return bool((row.value or {}).get("paused")) if row else False


def paused_or_unreadable(db: Session) -> bool:
    """The kill switch for background loops (business reconciler, experiment scheduler): fail closed.
    An unreadable or malformed pause row counts as paused; the session is rolled back after a failed read."""
    try:
        row = db.get(models.ControlState, _PAUSE_KEY, populate_existing=True)
        if row is None:
            return False
        if not isinstance(row.value, dict):
            return True
        return bool(row.value.get("paused"))
    except Exception:  # noqa: BLE001 - any read failure means "do not act"
        log.warning("agents_paused unreadable; treating agents as paused", exc_info=True)
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return True


def set_agents_paused(db: Session, paused: bool, *, actor: str, reason: str) -> dict:
    with coder_pause_fence():
        return _set_agents_paused(db, paused, actor=actor, reason=reason)


def _set_agents_paused(db: Session, paused: bool, *, actor: str, reason: str) -> dict:
    row = db.get(models.ControlState, _PAUSE_KEY)
    before = dict(row.value) if row else {"paused": False}
    if row is None:
        row = models.ControlState(key=_PAUSE_KEY, value={}, updated_by=actor)
        db.add(row)
    row.value = {"paused": paused, "reason": reason}
    row.updated_by = actor
    audit.record(
        db, actor=actor, action="agents.pause" if paused else "agents.resume",
        entity_type="control_state", entity_key=_PAUSE_KEY, reason=reason,
        before=before, after=row.value,
    )
    db.commit()
    db.refresh(row)
    return {"paused": paused, "updated_by": row.updated_by,
            "updated_at": row.updated_at.isoformat(), "reason": reason}


# --------------------------------------------------------------------------- Stage C attended pilot authorization
# ENABLE_AUTONOMOUS_CODE_WRITE is a global capability. A code write also needs this founder-issued
# authorization: one task, one repository, one deployed SHA, short-lived, spent when an attempt claims it.
PILOT_AUTHORIZATION = "stage-c-pilot-authorization"
PILOT_ACTION = "stage_c.code_write"
AUTH_REPOSITORY = "seerxo/acthelm"
AUTH_MAX_TTL = timedelta(hours=1)
_TASK_KEY = re.compile(r"^[A-Z]+-\d{1,6}$")
_SHA = re.compile(r"^[a-f0-9]{40}$")


def _utc(text) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def _issue_audited(db: Session, value: dict, *, action="stage-c.authorization.issue", key=PILOT_AUTHORIZATION,
                   fields=("task_key", "source_sha", "issued_at", "expires_at", "issued_by")) -> bool:
    """The endpoint-written issue audit row for exactly this authorization (same actor, task, SHA, times)."""
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == action, models.AuditLog.entity_key == key,
        models.AuditLog.actor == value.get("issued_by")).order_by(models.AuditLog.id.desc()).limit(1)).first()
    after = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    return all(after.get(k) == value.get(k) for k in fields)


def _authorization_denial(db: Session, row, task_key: str, sha: str, now: datetime) -> str | None:
    """Deterministic, model-free. Anything missing, malformed or unknown is a denial. Authority is the verified
    founder principal id recorded at issue; the legacy string "founder" is not an authorization."""
    if row is None:
        return "stage_c_authorization_missing"
    value = row.value if isinstance(row.value, dict) else {}
    issued, expires = _utc(value.get("issued_at")), _utc(value.get("expires_at"))
    issuer = value.get("issued_by")
    if (not approval_identity.is_founder_id(issuer) or row.updated_by != issuer
            or value.get("action") != PILOT_ACTION or not issued or not expires
            or not _SHA.match(sha or "") or value.get("repository") != AUTH_REPOSITORY
            or value.get("task_key") != task_key or value.get("source_sha") != sha
            or not (timedelta(0) < expires - issued <= AUTH_MAX_TTL) or issued > now + timedelta(minutes=1)
            or not _issue_audited(db, value)):
        return "stage_c_authorization_invalid"
    if value.get("revoked_at"):
        return "stage_c_authorization_revoked"   # a revoked grant (kept for its in-flight run) never re-activates
    if value.get("consumed_at") is not None:
        return "stage_c_authorization_consumed"
    if now >= expires:
        return "stage_c_authorization_expired"
    from app import stage_c_handoff  # late: stage_c_handoff imports this module
    task = db.scalar(select(models.Task).where(models.Task.key == task_key))
    if task is not None and stage_c_handoff.task_revoked(db, task, stage_c_handoff._grant_issue_id(db, value)):
        return stage_c_handoff.TASK_REVOKED   # revoked for this task after this grant's issue, native or imported
    return None


def pilot_authorization_denial(db: Session, task_key: str, sha: str, now: datetime | None = None) -> str | None:
    return _authorization_denial(db, db.get(models.ControlState, PILOT_AUTHORIZATION), task_key, sha,
                                 now or datetime.now(timezone.utc))


def after_locks(now: datetime | None) -> datetime:
    """The decision time: callers call this only after their row locks are held, so a lock wait can never let an
    expired grant pass under a time read before it. Production callers pass None (the clock is read here);
    an explicit `now` is a test's simulated clock."""
    return now if now is not None else datetime.now(timezone.utc)


def authorize_pilot(db: Session, task_key: str, sha: str, *, founder: str, ttl: timedelta = timedelta(minutes=30),
                    now: datetime | None = None, handoff_id: str | None = None,
                    payload_sha256: str | None = None, publish_commit: str | None = None,
                    auto_publish: bool = False, _retried: bool = False) -> dict:
    """Record the authorization for the verified founder `founder` (a Principal.id from require_founder).
    It enables nothing by itself: the flag, acceptance and readiness still apply. Anything but a founder
    principal id raises PermissionError and writes nothing. A task imported by the production handoff
    (app/stage_c_handoff.py) also needs its handoff id and payload digest, which the grant then carries.
    `publish_commit` (imports only) makes it the founder's publication grant for exactly that delivery commit: its run
    only pushes that commit and opens its PR (stage_c_handoff.publication_denial), never codes; a grant without it never
    publishes. Stage C never pushes on its own.
    `auto_publish` (R4a-2b, imports only, never with publish_commit): the founder arms this coding grant so that its run
    publishes the delivery itself, each GitHub write still needing production's committed permit
    (stage_c_handoff.publication_permit); off unless the host enables automatic publication."""
    from app import stage_c_handoff  # late: stage_c_handoff imports this module
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may issue a Stage C authorization")
    if not _TASK_KEY.match(task_key) or not _SHA.match(sha) or not (timedelta(0) < ttl <= AUTH_MAX_TTL):
        raise ValueError("authorization needs a task key, a 40-hex source SHA and a ttl up to one hour")
    if publish_commit is not None and (handoff_id is None or not _SHA.match(publish_commit)):
        raise ValueError("a publication grant names an imported task's 40-hex delivery commit")
    if auto_publish and not stage_c_handoff.WITHDRAWN_PUBLICATION_DISCOVERY:
        raise ValueError(stage_c_handoff.AUTO_PUBLISH_REFUSED)
    if auto_publish and (handoff_id is None or publish_commit is not None or not stage_c_handoff.auto_publish_enabled()):
        raise ValueError("automatic publication arms an imported task's coding grant, with the feature enabled")
    if handoff_id is not None and ttl < stage_c_handoff.MIN_GRANT_TTL:   # claimable only after production confirms it
        raise ValueError(f"an imported task's authorization needs at least {stage_c_handoff.MIN_GRANT_TTL} to be "
                         "confirmed by production and claimed")
    # Lock order task -> grant -> handoff row, the same as a claim (consume_write_authorization).
    task = db.scalar(select(models.Task).where(models.Task.key == task_key).with_for_update()
                     .execution_options(populate_existing=True))
    if task is None:
        raise ValueError(f"{task_key} does not exist")
    if publish_commit is not None and task.status == enums.TaskStatus.REVIEW \
            and (task.artifacts or {}).get("commit") == publish_commit:
        # Publication dispatch: a reviewed, tested delivery waits in REVIEW. The founder's grant for exactly that commit
        # makes it READY, so the worker's publication leg picks it up (it verifies the durable bundle before pushing).
        # Any other grant is still recorded and bound at publish time (publication_denial); it dispatches nothing.
        task.status = enums.TaskStatus.READY
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == PILOT_AUTHORIZATION)
                    .with_for_update().execution_options(populate_existing=True))
    before = dict(row.value) if row and isinstance(row.value, dict) else None
    # The binding takes the last lock (an import's handoff row) and reads the decision time after it.
    binding, now = stage_c_handoff.authorization_binding(db, task, handoff_id, payload_sha256, now)
    run_id = (before or {}).get("consumed_by_run_id")
    run = db.get(models.AgentRun, run_id) if type(run_id) is int else None
    going = run is not None and run.status == enums.AgentRunStatus.STARTED
    if (before is not None and before.get("task_key") != task_key
            and (binding is not None or before.get("handoff_id"))):
        # One outstanding authorized handoff at a time: never replace another task's live or in-flight grant, whether
        # the new grant or the current one is the handoff's.
        live = before.get("consumed_at") is None and (_utc(before.get("expires_at")) or now) > now
        if live or going:
            raise ValueError("another task's Stage C authorization is still live; revoke it or let it finish first")
    if binding is not None and before is not None and before.get("task_key") == task_key and going:
        # An import's own grant is in use by a run still STARTED: never replace it (and its run binding), however old
        # the run. A lost run is ended by the worker's recovery (worker.recover_stale); then the founder re-authorizes.
        raise ValueError("this task's Stage C authorization is in use by a run still going; let it finish first")
    value = {"task_key": task_key, "repository": AUTH_REPOSITORY, "source_sha": sha, "action": PILOT_ACTION,
             "issued_at": now.isoformat(), "expires_at": (now + ttl).isoformat(), "issued_by": founder,
             "consumed_at": None, "consumed_by_run_id": None, **(binding or {}),
             **({"publish_commit": publish_commit} if publish_commit is not None else {}),
             **({"auto_publish": True} if auto_publish else {})}
    if row is None:
        try:
            with db.begin_nested():   # two first authorizations: the loser retries once, against the winner's row
                db.add(models.ControlState(key=PILOT_AUTHORIZATION, value=value, updated_by=founder))
        except IntegrityError:
            db.rollback()
            if _retried:
                raise ValueError("another Stage C authorization was issued at the same time; try again")
            return authorize_pilot(db, task_key, sha, founder=founder, ttl=ttl, handoff_id=handoff_id,
                                   payload_sha256=payload_sha256, publish_commit=publish_commit,
                                   auto_publish=auto_publish, _retried=True)
    else:
        row.value, row.updated_by = value, founder
    audit.record(db, actor=founder, action="stage-c.authorization.issue", entity_type="control_state",
                 entity_key=PILOT_AUTHORIZATION,
                 reason=f"{task_key} @ {sha[:7]}" + (f" publish {publish_commit[:7]}" if publish_commit else ""),
                 before=before, after=value)
    db.commit()
    return value


def revoke_pilot_authorization(db: Session, *, actor: str, reason: str = "revoked") -> bool:
    """Withdrawing authority is the safe direction, so a verified founder or the host operator may do it;
    `actor` is a Principal.id (never a body string) and is what the audit row records. Lock order task -> grant (as
    a claim and authorize_pilot): the grant's task is peeked, locked, then the grant is re-read under its own lock and
    must still name that task, else this starts over once (a replacement landed in between)."""
    if not isinstance(actor, str) or not (approval_identity.is_founder_id(actor) or actor.startswith("operator:")):
        raise PermissionError("revocation needs a verified founder or operator identity")
    for _ in range(2):
        peek = db.scalar(select(models.ControlState).where(models.ControlState.key == PILOT_AUTHORIZATION)
                         .execution_options(populate_existing=True))
        if peek is None:
            return False
        key = peek.value.get("task_key") if isinstance(peek.value, dict) else None
        if isinstance(key, str):
            db.scalar(select(models.Task).where(models.Task.key == key).with_for_update())
        row = db.scalar(select(models.ControlState).where(models.ControlState.key == PILOT_AUTHORIZATION)
                        .with_for_update().execution_options(populate_existing=True))
        if row is None:
            db.commit()
            return False
        before = dict(row.value) if isinstance(row.value, dict) else None
        if (before or {}).get("task_key") != key:
            db.rollback()
            continue
        run_id = (before or {}).get("consumed_by_run_id")
        run = db.get(models.AgentRun, run_id) if type(run_id) is int else None
        after = None
        if (before or {}).get("handoff_id") and run is not None and run.status == enums.AgentRunStatus.STARTED:
            # An import's grant whose run is still going: keep the consumed binding (authorize_pilot's in-flight guard
            # reads it) and mark it revoked, which the import's run checks at every step (stage_c_handoff.run_denial).
            # Consumed, it authorizes no new claim. A native grant is deleted as before.
            row.value = after = {**before, "revoked_at": after_locks(None).isoformat(), "revoked_by": actor}
        else:
            db.delete(row)
        audit.record(db, actor=actor, action="stage-c.authorization.revoke", entity_type="control_state",
                     entity_key=PILOT_AUTHORIZATION, reason=reason, before=before, after=after)
        db.commit()
        return True
    raise ValueError("the Stage C authorization changed while it was being revoked; try again")


def consume_pilot_authorization(db: Session, task_key: str, sha: str, run_id: int,
                         now: datetime | None = None) -> str | None:
    """Spend the authorization for this attempt, or return the denial. The row is locked and re-validated in
    the caller's transaction, with the time read after the lock, so two claimants cannot both spend it. Caller
    commits."""
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == PILOT_AUTHORIZATION)
                    .with_for_update().execution_options(populate_existing=True))
    now = after_locks(now)
    denial = _authorization_denial(db, row, task_key, sha, now)
    if denial:
        return denial
    before = dict(row.value)
    row.value = {**before, "consumed_at": now.isoformat(), "consumed_by_run_id": run_id}
    audit.record(db, actor="company-worker", action="stage-c.authorization.consume", entity_type="control_state",
                 entity_key=PILOT_AUTHORIZATION, reason=f"{task_key} run {run_id}", before=before, after=row.value)
    return None


# --------------------------------------------------------------------------- Stage C standing authorization
# The one-task pilot authorization above stays the strictest form. A standing authorization lets the founder
# approve ONCE a short list of allow-listed files for a few days and a few runs a day, so the worker does not
# need a new click per task. It is the same authority, only wider in time: founder-issued from a verified
# principal, bound to the deployed SHA (any deploy voids it, so a new release needs a new decision),
# limited to named files, capped per UTC day, revocable, and spent one run at a time under a row lock.
# It enables nothing by itself: the global flag, host acceptance and runtime readiness still apply, and
# merge and deploy stay outside it.
STANDING_AUTHORIZATION = "stage-c-standing-authorization"
STANDING_ACTION = "stage_c.code_write.standing"
STANDING_MAX_TTL = timedelta(days=7)
STANDING_MAX_PER_DAY = 3
_STANDING_FIELDS = ("source_sha", "paths", "max_per_day", "issued_at", "expires_at", "issued_by")


def _task_paths(task):
    scope = (task.context or {}).get("stage_c") if isinstance(task.context, dict) else None
    return scope.get("paths") if isinstance(scope, dict) else None


def _standing_task_denial(db: Session, task) -> str | None:
    """A standing authorization names files, never a task, so it does not give back what the founder revoked for this
    one task: only a newer one-task authorization does."""
    from app import stage_c_handoff  # late: stage_c_handoff imports this module
    return stage_c_handoff.TASK_REVOKED if stage_c_handoff.task_revoked(db, task, 0) else None


def _standing_denial(db: Session, row, wanted, sha: str, now: datetime) -> str | None:
    """Deterministic and model-free; anything missing, malformed or out of scope is a denial."""
    if row is None:
        return "stage_c_standing_missing"
    value = row.value if isinstance(row.value, dict) else {}
    issued, expires = _utc(value.get("issued_at")), _utc(value.get("expires_at"))
    issuer, paths, cap = value.get("issued_by"), value.get("paths"), value.get("max_per_day")
    if (not approval_identity.is_founder_id(issuer) or row.updated_by != issuer
            or value.get("action") != STANDING_ACTION or not issued or not expires
            or not _SHA.match(sha or "") or value.get("repository") != AUTH_REPOSITORY
            or value.get("source_sha") != sha
            or not isinstance(paths, list) or not 1 <= len(paths) <= 20
            or not all(isinstance(p, str) and p for p in paths)
            or isinstance(cap, bool) or not isinstance(cap, int) or not 1 <= cap <= STANDING_MAX_PER_DAY
            or not (timedelta(0) < expires - issued <= STANDING_MAX_TTL) or issued > now + timedelta(minutes=1)
            or not _issue_audited(db, value, action="stage-c.standing.issue", key=STANDING_AUTHORIZATION,
                                  fields=_STANDING_FIELDS)):
        return "stage_c_standing_invalid"
    if now >= expires:
        return "stage_c_standing_expired"
    if not isinstance(wanted, list) or not wanted or not set(wanted) <= set(paths):
        return "stage_c_standing_scope"
    used = value.get("used") if isinstance(value.get("used"), dict) else {}
    if used.get("day") == now.date().isoformat() and isinstance(used.get("count"), int) and used["count"] >= cap:
        return "stage_c_standing_daily_limit"
    return None


# Set on the Stage C worker by the host arming component (scripts/stage-c-arm): the one task that Start Pilot
# armed it for. While it is set (even empty), this process grants no code write to any other task, by any
# authorization, and the armed task itself writes only under its own one-task (pilot) grant: no standing fallback, so
# once that grant is consumed or revoked the task cannot claim another run before the worker is disarmed. Unset (a
# worker not armed for a task) leaves the authorization checks below as they are; the global
# ENABLE_AUTONOMOUS_CODE_WRITE gate is unchanged either way.
ARMED_TASK_ENV = "STAGE_C_ARMED_TASK"


def armed_task_denial(task) -> str | None:
    armed = os.environ.get(ARMED_TASK_ENV)
    if armed is None:
        return None
    return None if _TASK_KEY.match(armed) and armed == getattr(task, "key", None) else "stage_c_armed_for_other_task"


def write_authorization_denial(db: Session, task, sha: str, now: datetime | None = None) -> str | None:
    """None when this task may claim a code write: its own one-task authorization, else the standing one."""
    from app import stage_c_handoff  # late: stage_c_handoff imports this module
    now = now or datetime.now(timezone.utc)
    if (armed := armed_task_denial(task)) is not None:
        return armed
    pilot = pilot_authorization_denial(db, task.key, sha, now)
    if stage_c_handoff.imported(db, task):
        # A handed-off task: only its own handoff-bound one-task grant, never the standing fallback.
        row = db.get(models.ControlState, PILOT_AUTHORIZATION)
        return pilot or stage_c_handoff.grant_denial(db, task, row.value if row is not None else {}, now)
    if pilot is None or ARMED_TASK_ENV in os.environ:
        return pilot                     # armed: the one-task grant only, never the standing fallback
    row = db.get(models.ControlState, STANDING_AUTHORIZATION)
    standing = _standing_denial(db, row, _task_paths(task), sha, now) or _standing_task_denial(db, task)
    if standing is None:
        return None
    # Both forms deny; the decision is made above and only the reported reason is chosen here. Report the
    # standing reason whenever a standing row exists, unless a pilot row was issued for THIS task and is
    # broken (invalid), which is then the relevant one. A pilot row that is absent, for another task, already
    # consumed or expired is stale and must not mask the standing blocker. With no standing row (never issued
    # or revoked), the pilot wording stays. Standing reasons follow _standing_denial's order:
    # missing > invalid > expired > scope > daily_limit.
    pilot_row = db.get(models.ControlState, PILOT_AUTHORIZATION)
    pilot_value = pilot_row.value if pilot_row is not None and isinstance(pilot_row.value, dict) else {}
    pilot_is_relevant = pilot == "stage_c_authorization_invalid" and pilot_value.get("task_key") == task.key
    return pilot if row is None or pilot_is_relevant else standing


def issue_standing(db: Session, paths: list[str], sha: str, *, founder: str, days: int = 3, max_per_day: int = 1,
                   now: datetime | None = None) -> dict:
    """Record the standing authorization for a verified founder principal. Writes nothing unless valid."""
    from app import stage_c_scope  # late: stage_c_scope reads the project profile
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may issue a Stage C standing authorization")
    now = now or datetime.now(timezone.utc)
    ttl = timedelta(days=days)
    if (not _SHA.match(sha) or not isinstance(paths, list) or not 1 <= len(paths) <= 20
            or len(set(paths)) != len(paths)
            or not all(stage_c_scope.path_allowed(p, stage_c_scope.allow_patterns()) for p in paths)
            or isinstance(max_per_day, bool) or not 1 <= max_per_day <= STANDING_MAX_PER_DAY
            or not timedelta(0) < ttl <= STANDING_MAX_TTL):
        raise ValueError("a standing authorization needs 1-20 files in the repository profile (none hard-denied), a 40-hex SHA, up to "
                         f"{STANDING_MAX_PER_DAY} runs a day and up to {STANDING_MAX_TTL.days} days")
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == STANDING_AUTHORIZATION)
                    .with_for_update().execution_options(populate_existing=True))
    before = dict(row.value) if row and isinstance(row.value, dict) else None
    value = {"repository": AUTH_REPOSITORY, "source_sha": sha, "action": STANDING_ACTION, "paths": sorted(paths),
             "max_per_day": max_per_day, "issued_at": now.isoformat(), "expires_at": (now + ttl).isoformat(),
             "issued_by": founder, "used": {"day": None, "count": 0}}
    if row is None:
        row = models.ControlState(key=STANDING_AUTHORIZATION, value=value, updated_by=founder)
        db.add(row)
    else:
        row.value, row.updated_by = value, founder
    audit.record(db, actor=founder, action="stage-c.standing.issue", entity_type="control_state",
                 entity_key=STANDING_AUTHORIZATION, reason=f"{len(paths)} file(s), {max_per_day}/day, {days}d @ {sha[:7]}",
                 before=before, after=value)
    db.commit()
    return value


def revoke_standing(db: Session, *, actor: str, reason: str = "revoked") -> bool:
    """Withdrawing authority is the safe direction: a verified founder or the host operator may do it."""
    if not isinstance(actor, str) or not (approval_identity.is_founder_id(actor) or actor.startswith("operator:")):
        raise PermissionError("revocation needs a verified founder or operator identity")
    row = db.get(models.ControlState, STANDING_AUTHORIZATION)
    if row is None:
        return False
    before = dict(row.value) if isinstance(row.value, dict) else None
    db.delete(row)
    audit.record(db, actor=actor, action="stage-c.standing.revoke", entity_type="control_state",
                 entity_key=STANDING_AUTHORIZATION, reason=reason, before=before, after=None)
    db.commit()
    return True


def consume_write_authorization(db: Session, task, sha: str, run_id: int, now: datetime | None = None) -> str | None:
    """Spend the one-task authorization if it is valid, else one run of the standing one. Caller commits. The decision
    time is read only after the row locks (after_locks), never before a lock wait."""
    from app import stage_c_handoff  # late: stage_c_handoff imports this module
    if (armed := armed_task_denial(task)) is not None:
        return armed                     # nothing spent: the armed worker belongs to another task
    if stage_c_handoff.imported(db, task):
        row = db.scalar(select(models.ControlState).where(models.ControlState.key == PILOT_AUTHORIZATION)
                        .with_for_update().execution_options(populate_existing=True))
        stage_c_handoff.import_record(db, task, lock=True)   # the last lock: task -> grant -> handoff row
        now = after_locks(now)   # class B: every check below (grant expiry included) uses the time read after it
        denial = (_authorization_denial(db, row, task.key, sha, now) or stage_c_handoff.grant_denial(
            db, task, row.value if row is not None else {}, now, lock=True)
            or consume_pilot_authorization(db, task.key, sha, run_id, now))   # no standing fallback
        if denial is None:
            stage_c_handoff.record_consumption(db, task, run_id)   # the merge gate's binding (merge_denial)
        return denial
    pilot = consume_pilot_authorization(db, task.key, sha, run_id, now)
    if pilot is None or ARMED_TASK_ENV in os.environ:
        return pilot                     # armed: the one-task grant only, never the standing fallback
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == STANDING_AUTHORIZATION)
                    .with_for_update().execution_options(populate_existing=True))
    now = after_locks(now)
    denial = _standing_denial(db, row, _task_paths(task), sha, now) or _standing_task_denial(db, task)
    if denial:
        return write_authorization_denial(db, task, sha, now) or denial
    before = dict(row.value)
    used = before.get("used") if isinstance(before.get("used"), dict) else {}
    day = now.date().isoformat()
    count = (used.get("count") if used.get("day") == day and isinstance(used.get("count"), int) else 0) + 1
    row.value = {**before, "used": {"day": day, "count": count}}
    audit.record(db, actor="company-worker", action="stage-c.standing.consume", entity_type="control_state",
                 entity_key=STANDING_AUTHORIZATION, reason=f"{task.key} run {run_id} ({count} today)",
                 before=before, after=row.value)
    return None


def refund_standing_run(db: Session, task, run_id: int, now: datetime | None = None) -> bool:
    """Give back the standing run a claim spent when the attempt then failed only on provider capacity (quota,
    rate limit, auth): nothing was produced, and an unavailable provider must not use up the founder's daily
    allowance. Exactly-once: only a run whose own consume audit exists, and only once. Caller commits."""
    now = now or datetime.now(timezone.utc)
    reason = f"{task.key} run {run_id} "
    spent = db.scalar(select(models.AuditLog.id).where(
        models.AuditLog.action == "stage-c.standing.consume", models.AuditLog.entity_key == STANDING_AUTHORIZATION,
        models.AuditLog.reason.like(reason + "(%")))
    refunded = db.scalar(select(models.AuditLog.id).where(
        models.AuditLog.action == "stage-c.standing.refund", models.AuditLog.entity_key == STANDING_AUTHORIZATION,
        models.AuditLog.reason.like(reason + "%")))
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == STANDING_AUTHORIZATION)
                    .with_for_update().execution_options(populate_existing=True))
    if not spent or refunded or row is None or not isinstance(row.value, dict):
        return False
    used = row.value.get("used") if isinstance(row.value.get("used"), dict) else {}
    count = used.get("count")
    if used.get("day") != now.date().isoformat() or not isinstance(count, int) or count < 1:
        return False  # the day rolled over: that run is no longer counted
    before = dict(row.value)
    row.value = {**before, "used": {"day": used["day"], "count": count - 1}}
    audit.record(db, actor="company-worker", action="stage-c.standing.refund", entity_type="control_state",
                 entity_key=STANDING_AUTHORIZATION, reason=f"{reason}(provider capacity failure; {count - 1} today)",
                 before=before, after=row.value)
    return True


def standing_covers(db: Session, paths: list[str], sha: str, now: datetime | None = None) -> bool:
    """Is every file in `paths` inside a currently valid standing authorization for this deployed SHA?"""
    return _standing_denial(db, db.get(models.ControlState, STANDING_AUTHORIZATION), paths, sha,
                            now or datetime.now(timezone.utc)) is None


# --------------------------------------------------------------------------- Stage C host acceptance
# The host wizard proves the 12 isolation checks on the host and records them as a CANDIDATE (operator identity: it
# runs as host root, which is not the founder). Only the verified founder (Cloudflare Access, through the API) turns a
# fresh candidate for the deployed SHA into the acceptance. A row merely naming "founder" is never acceptance.
ACCEPTANCE = "stage-c-host-acceptance"
ACCEPTANCE_CANDIDATE = "stage-c-host-acceptance-candidate"
ACCEPTANCE_CANDIDATE_MAX_AGE = timedelta(hours=2)
_ACCEPTANCE_FIELDS = ("source_sha", "checks", "candidate_at", "issued_at", "issued_by")


def record_acceptance_candidate(db: Session, sha: str, checks: dict, *, actor: str = "operator:host-root",
                                evidence: str = "stage-c-host-wizard accept", now: datetime | None = None) -> dict:
    """What the host proved, for the founder to accept. Grants nothing by itself."""
    from app import stage_c_worker  # late: stage_c_worker imports this module
    if not _SHA.match(sha or "") or not isinstance(checks, dict) or set(checks) != stage_c_worker.ACCEPTANCE_CHECKS \
            or not all(type(v) is bool for v in checks.values()) or not actor.startswith("operator:"):
        raise ValueError("a candidate names the deployed SHA and exactly the twelve boolean checks, as the operator")
    now = now or datetime.now(timezone.utc)
    value = {"source_sha": sha, "checks": dict(checks), "evidence": evidence, "recorded_at": now.isoformat()}
    row = db.get(models.ControlState, ACCEPTANCE_CANDIDATE)
    if row is None:
        db.add(models.ControlState(key=ACCEPTANCE_CANDIDATE, value=value, updated_by=actor))
    else:
        row.value, row.updated_by = value, actor
    audit.record(db, actor=actor, action="stage-c.acceptance.candidate", entity_type="control_state",
                 entity_key=ACCEPTANCE_CANDIDATE, reason=f"{sum(checks.values())}/12 @ {sha[:7]}", after=value)
    db.commit()
    return value


def accept_host(db: Session, sha: str, *, founder: str, now: datetime | None = None) -> dict:
    """The verified founder accepts the host for the deployed SHA, from a fresh, all-PASS candidate."""
    from app import stage_c_worker  # late: stage_c_worker imports this module
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may accept the Stage C host")
    now = now or datetime.now(timezone.utc)
    row = db.get(models.ControlState, ACCEPTANCE_CANDIDATE)
    cand = row.value if row is not None and isinstance(row.value, dict) else {}
    recorded = _utc(cand.get("recorded_at"))
    checks = cand.get("checks") if isinstance(cand.get("checks"), dict) else {}
    if (not _SHA.match(sha or "") or cand.get("source_sha") != sha or recorded is None
            or not timedelta(minutes=-1) <= now - recorded <= ACCEPTANCE_CANDIDATE_MAX_AGE
            or set(checks) != stage_c_worker.ACCEPTANCE_CHECKS or not all(v is True for v in checks.values())):
        raise ValueError("no fresh, all-PASS host candidate for the deployed SHA: re-run the host wizard")
    value = {"source_sha": sha, "checks": dict(checks), "evidence": cand.get("evidence"),
             "candidate_at": recorded.isoformat(), "issued_at": now.isoformat(), "issued_by": founder}
    acc = db.get(models.ControlState, ACCEPTANCE)
    before = dict(acc.value) if acc is not None and isinstance(acc.value, dict) else None
    if acc is None:
        db.add(models.ControlState(key=ACCEPTANCE, value=value, updated_by=founder))
    else:
        acc.value, acc.updated_by = value, founder
    audit.record(db, actor=founder, action="stage-c.acceptance.record", entity_type="control_state",
                 entity_key=ACCEPTANCE, reason=f"host accepted @ {sha[:7]}", before=before, after=value)
    db.commit()
    return value


def acceptance_valid(db: Session, sha: str) -> bool:
    """Founder acceptance of this host for exactly `sha`: a verified founder id, all twelve checks true, and the
    endpoint's own audit row for the same values. A hand-written row (any updated_by, no matching audit) is not."""
    from app import stage_c_worker  # late: stage_c_worker imports this module
    row = db.get(models.ControlState, ACCEPTANCE)
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    checks = value.get("checks") if isinstance(value.get("checks"), dict) else {}
    return (row is not None and approval_identity.is_founder_id(row.updated_by)
            and value.get("issued_by") == row.updated_by and bool(_SHA.match(sha or ""))
            and value.get("source_sha") == sha and set(checks) == stage_c_worker.ACCEPTANCE_CHECKS
            and all(v is True for v in checks.values())
            and _issue_audited(db, value, action="stage-c.acceptance.record", key=ACCEPTANCE,
                               fields=_ACCEPTANCE_FIELDS))
