"""C6: the Stage C merge executor. It merges a READY_TO_MERGE Stage C PR ONLY under an explicit founder merge grant for
that exact head, through the existing merge gate, and records the result the same way scripts/merge-pr does.

Authority, in the order the executor checks it (any miss refuses; nothing here widens the founder's merge default):
  1. a per-task FOUNDER MERGE GRANT: issued through the Desk (POST /tasks/{key}/merge) by the verified founder, naming the
     exact head the founder typed, short-lived (<= 30 min), audited, spent once. It is its own row (a merge scope
     of the per-task founder grant), never the singleton coding/publication grant, so it can never start a coder;
  2. stage_c_merge_gate.authorize on live GitHub facts: independent reviewer APPROVE for exactly that head, reviewer is not
     the coder (Codex vs Claude), CI success on the exact head, delivery-evidence commit == PR head (stage_c_ci._eligibility);
  3. authorize again right before the merge call (the re-check merge-pr makes; it must return the same authorization id).
The merge call is bounded (timeout -k) like scripts/merge-pr; any failed call re-reads the PR state, a timed-out call never
means "not merged", and an unresolved outcome is UNKNOWN (nothing is recorded). Recording goes through
stage_c_merge_gate.complete, which accepts the App's login as merger only on this path. Acthelm never claims who performed
the merge beyond GitHub's merged_by.

CREDENTIAL (founder GO 2026-12-03): a dedicated GitHub App, installed on Seerxo/Acthelm only (app/stage_c_merge_app.py). Per
merge the executor mints a short-lived installation token limited to that repository and to Contents: write + Pull requests:
write, uses it only for the merge call, and never logs or keeps it. No App configuration, or any App-auth error, means no
merge: never a fallback to another token. ENABLE_STAGE_C_MERGE_EXECUTOR defaults off.
"""
import logging
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import approval_identity, audit, enums, models, repo_guardian_github, stage_c_ci, stage_c_merge_app, stage_c_merge_gate

log = logging.getLogger("company.stage_c_merge_executor")

FLAG = "ENABLE_STAGE_C_MERGE_EXECUTOR"
KEY_PREFIX = "stage-c-merge-grant:"
ACTION = "stage_c.merge"
GRANT_MAX_TTL = timedelta(minutes=30)
MERGE_CALL_TIMEOUT, KILL_GRACE = 30, 2        # the same bounds as scripts/merge-pr
VERIFY_TRIES, VERIFY_INTERVAL = 6, 5
MAX_PER_TICK = 1
RECONCILE_WINDOW = timedelta(hours=24)   # an UNKNOWN merge outcome is re-read from GitHub this long, then left to the founder
REVOKE_TRIES, REVOKE_BACKOFF = 3, (1, 3)      # bounded retries within the tick
WARNING_PREFIX = "stage-c-merge-token-warning:"
ACTOR = "stage-c-merge-executor"
_SHA = re.compile(r"^[0-9a-f]{40}$")
_KEY = re.compile(r"^TASK-\d{1,6}$")


def enabled() -> bool:
    return os.environ.get(FLAG, "false").lower() == "true" and stage_c_merge_app.configured()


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


def issue_grant(db: Session, task: models.Task, head: str, typed: str, *, founder: str, ttl: timedelta = timedelta(minutes=15),
                now: datetime | None = None) -> dict:
    """The verified founder's merge authority for exactly `head`. `typed` is the head the founder typed (merge-pr's
    confirmation); it must equal `head` and the head the task is READY_TO_MERGE for. Raises ValueError, writes nothing."""
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may issue a merge grant")
    now = _now(now)
    if not _KEY.fullmatch(task.key or "") or not _SHA.fullmatch(head or "") or typed != head \
            or not timedelta(0) < ttl <= GRANT_MAX_TTL:
        raise ValueError("a merge grant needs the exact 40-hex head typed again, and a ttl up to 30 minutes")
    db.refresh(task, with_for_update=True)
    if task.status != enums.TaskStatus.REVIEW or ready_head(task) != head:
        raise ValueError("the task is not READY_TO_MERGE for that exact head")
    key = KEY_PREFIX + task.key
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update()
                    .execution_options(populate_existing=True))
    before = dict(row.value) if row is not None and isinstance(row.value, dict) else None
    value = {"task_key": task.key, "action": ACTION, "head_sha": head, "issued_at": now.isoformat(),
             "expires_at": (now + ttl).isoformat(), "issued_by": founder, "consumed_at": None, "revoked_at": None}
    if row is None:
        db.add(models.ControlState(key=key, value=value, updated_by=founder))
    else:
        row.value, row.updated_by = value, founder
    audit.record(db, actor=founder, action="stage-c.merge-grant.issue", entity_type="control_state", entity_key=key,
                 reason=f"{task.key} @ {head[:7]}", before=before, after=value, task_id=task.id)
    db.commit()
    return value


def revoke_grant(db: Session, task_key: str, *, actor: str, reason: str = "revoked") -> bool:
    """Withdrawing authority is the safe direction (founder or host operator), as for the coding grant."""
    if not isinstance(actor, str) or not (approval_identity.is_founder_id(actor) or actor.startswith("operator:")):
        raise PermissionError("revocation needs a verified founder or operator identity")
    key = KEY_PREFIX + task_key
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update()
                    .execution_options(populate_existing=True))
    if row is None or not isinstance(row.value, dict) or row.value.get("revoked_at"):
        return False
    before = dict(row.value)
    row.value = {**before, "revoked_at": _now(None).isoformat()}
    audit.record(db, actor=actor, action="stage-c.merge-grant.revoke", entity_type="control_state", entity_key=key,
                 reason=reason, before=before, after=row.value)
    db.commit()
    return True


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
    if v.get("head_sha") != head:
        return "merge_grant_head_mismatch"
    if v.get("revoked_at"):
        return "merge_grant_revoked"
    if v.get("consumed_at") is not None:
        return "merge_grant_consumed"
    if now >= expires:
        return "merge_grant_expired"
    return None


def _spent_grant_denial(db: Session, task: models.Task, head: str, now: datetime | None) -> str | None:
    """After the spend: None only while the grant is still for this head, not revoked and not expired (fresh read)."""
    row = db.scalar(select(models.ControlState).where(models.ControlState.key == KEY_PREFIX + task.key)
                    .execution_options(populate_existing=True))
    v = row.value if row is not None and isinstance(row.value, dict) else {}
    expires = _utc(v.get("expires_at"))
    if v.get("head_sha") != head:
        return "merge_grant_head_mismatch"
    if v.get("revoked_at"):
        return "merge_grant_revoked"
    if expires is None or _now(now) >= expires:
        return "merge_grant_expired"
    return None


def _spend(db: Session, task: models.Task, head: str, now: datetime | None) -> str | None:
    """Spend the grant once, under its row lock, in the caller's transaction."""
    if denial := grant_denial(db, task, head, now, lock=True):
        return denial
    row = db.get(models.ControlState, KEY_PREFIX + task.key)
    before = dict(row.value)
    row.value = {**before, "consumed_at": _now(now).isoformat()}
    audit.record(db, actor=ACTOR, action="stage-c.merge-grant.consume", entity_type="control_state",
                 entity_key=row.key, reason=f"{task.key} @ {head[:7]}", before=before, after=row.value, task_id=task.id)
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
        warning = f"installation token revocation failed; token expires by {expires.isoformat()}"
        audit.record(db, actor=ACTOR, action="improvement.merge_executor.token_revoke_failed", entity_type="task",
                     entity_key=task.key, task_id=task.id, reason=warning,
                     after={"failure": str(failure)[:60], "attempts": REVOKE_TRIES, "expires_at": expires.isoformat()})
        row = db.get(models.ControlState, WARNING_PREFIX + task.key)
        value = {"task_key": task.key, "expires_at": expires.isoformat(), "failure": str(failure)[:60]}
        if row is None:
            db.add(models.ControlState(key=WARNING_PREFIX + task.key, value=value, updated_by=ACTOR))
        else:
            row.value, row.updated_by = value, ACTOR
        notes.update(token_revoked=False, warning=warning)
    db.commit()


def active_warnings(db: Session, now: datetime | None = None) -> list[dict]:
    """Founder-visible warnings (the Desk reads them): failed token revocations whose token has not yet expired."""
    now, out = _now(now), []
    for row in db.scalars(select(models.ControlState).where(models.ControlState.key.like(WARNING_PREFIX + "%"))):
        v = row.value if isinstance(row.value, dict) else {}
        at = _utc(v.get("expires_at"))
        if at is not None and at > now:
            out.append({"task": v.get("task_key"), "warning": f"installation token revocation failed; token expires by {v['expires_at']}"})
    return out


def execute(db: Session, task: models.Task, **kw) -> dict:
    """One merge attempt for `task` under its founder merge grant. Returns {\"outcome\": ...} plus token_revoked/warning; commits."""
    notes: dict = {}
    return {**_execute(db, task, notes=notes, **kw), **notes}


def _execute(db: Session, task: models.Task, *, notes: dict, facts_fn=None, merge_fn=None, mint_fn=None, revoke_fn=None,
             sleep=time.sleep, now: datetime | None = None) -> dict:
    """One merge attempt for `task` under its founder merge grant. Returns {"outcome": ...}; commits."""
    facts_fn = facts_fn or stage_c_merge_gate._github_facts
    mint_fn = mint_fn or stage_c_merge_app.installation_token
    revoke_fn = revoke_fn or stage_c_merge_app.revoke_installation_token
    gate = stage_c_merge_gate
    number, head = _number(task), ready_head(task)
    if number is None or head is None:
        return {"outcome": "NOT_READY"}
    try:
        facts = facts_fn(number)
    except ValueError as exc:
        return {"outcome": "REFUSED", "reason": str(exc)[:300]}
    # An earlier attempt whose outcome was UNKNOWN may have completed on GitHub since: recording a merge that happened needs
    # no live grant (merge-pr: never merge it again, verify it); causing a merge always does.
    if not facts.get("merged") and (denial := grant_denial(db, task, head, now)) is not None:
        return {"outcome": "NO_AUTHORITY", "reason": denial}
    try:
        task = gate.task_for_pr(db, number, facts)
        receipt = gate.authorize(db, task, number, head, facts)            # reviewer, CI, delivery evidence
    except ValueError as exc:
        db.rollback()
        return {"outcome": "REFUSED", "reason": str(exc)[:300]}
    login = ""
    if facts.get("merged"):
        merged_already = True
        try:
            spare, _, login = mint_fn()   # only for the merger's identity; no grant is spent on this path
            _revoke(db, task, spare, _now(now) + timedelta(hours=1), revoke_fn, sleep, notes)   # and the token is not kept
        except stage_c_merge_app.AppAuthError:
            login = ""
        # an earlier UNKNOWN that completed: recorded now
    else:
        merged_already = False
        try:                                  # the App token first: an auth failure never costs the founder's grant
            app_token, expires, login = mint_fn()
        except stage_c_merge_app.AppAuthError as exc:
            db.rollback()
            return {"outcome": "APP_AUTH_FAILED", "reason": str(exc)[:200]}
        if _now(now) + stage_c_merge_app.TOKEN_MIN_LEFT >= expires:
            _revoke(db, task, app_token, expires, revoke_fn, sleep, notes)
            return {"outcome": "APP_AUTH_FAILED", "reason": "the installation token is about to expire"}
        try:                                  # the token lives only until the merge call returns, on every path
            if (denial := _spend(db, task, head, now)) is not None:            # exactly once, before the call
                db.rollback()
                return {"outcome": "NO_AUTHORITY", "reason": denial}
            audit.record(db, actor=ACTOR, action="improvement.merge_executor.started", entity_type="task", entity_key=task.key,
                         task_id=task.id, reason="founder merge grant spent; merge call next",
                         after={"pr_number": number, "head_sha": head, "authorization_id": receipt["authorization_id"]})
            db.commit()
            try:                                                                # the last re-check, right before the call
                again = gate.authorize(db, task, number, head, facts_fn(number))
            except ValueError as exc:
                db.rollback()
                return {"outcome": "REFUSED", "reason": str(exc)[:300], "grant_spent": True}
            if again["authorization_id"] != receipt["authorization_id"]:
                return {"outcome": "REFUSED", "reason": "authorization changed", "grant_spent": True}
            # Spending the grant does not end the founder's control: a revocation or the expiry after the spend still
            # stops the call. Re-read from the database, not the session's copy.
            if (late := _spent_grant_denial(db, task, head, now)) is not None:
                return {"outcome": "REFUSED", "reason": late, "grant_spent": True}
            rc, _ = (merge_fn or gh_merge)(number, head, app_token)
        finally:
            _revoke(db, task, app_token, expires, revoke_fn, sleep, notes)
        facts = facts_fn(number)                                            # the PR state decides, on success and error
        tries = 0
        while not facts.get("merged") and rc in (124, 137) and tries < VERIFY_TRIES:
            sleep(VERIFY_INTERVAL)
            facts, tries = facts_fn(number), tries + 1
        if not facts.get("merged"):
            if rc in (124, 137):
                audit.record(db, actor=ACTOR, action="improvement.merge_executor.unknown", entity_type="task",
                             entity_key=task.key, task_id=task.id, reason="merge call timed out; GitHub still shows it open",
                             after={"pr_number": number, "head_sha": head})
                row = db.get(models.ControlState, KEY_PREFIX + task.key)
                row.value = {**row.value, "unknown_at": _now(now).isoformat()}  # tick re-reads GitHub for it (record only)
                db.commit()
                return {"outcome": "UNKNOWN"}                               # nothing recorded as merged or not merged
            return {"outcome": "NOT_MERGED", "rc": rc}
    try:
        task = gate.task_for_pr(db, number, facts)
        done = gate.complete(db, task, number, head, receipt["authorization_id"], facts, merged_by_ok=(gate.FOUNDER, login) if login else (gate.FOUNDER,))
    except ValueError as exc:
        db.rollback()
        return {"outcome": "UNRECORDED", "reason": str(exc)[:300]}          # the reconcile records it, flagged
    policy = gate._policy()          # record MERGED on the task now (the executor's login is the merger), as the reconcile would
    _, contexts = repo_guardian_github.merge_statuses(policy)
    recorded = stage_c_ci.ingest(db, task, facts, repository=gate.REPOSITORY,
                                 tracked_branch=repo_guardian_github.tracked_branch(policy, gate.REPOSITORY),
                                 founder_login=login, required_statuses=contexts, head_repository=gate.head_repository(policy))
    db.commit()
    return {"outcome": "MERGED", "already": merged_already, "merge_commit": done["merge_commit"],
            "authorization_id": receipt["authorization_id"], "recorded": recorded.get("outcome")}


def tick(db: Session, *, facts_fn=None, merge_fn=None, now: datetime | None = None) -> list[dict]:
    """One pass of the merge host (app/stage_c_merge_host.py, the only process holding the App key). Nothing unless enabled.
    1. Reconcile: a spent grant whose merge outcome was UNKNOWN is re-read from GitHub (within RECONCILE_WINDOW) and recorded
       if GitHub shows it merged. That path never merges: a spent grant authorizes nothing.
    2. Merge: at most MAX_PER_TICK tasks whose grant is live for the task's ready head. An expired, revoked, invalid or
       mismatched grant is skipped without counting, so it can never hold up a valid one."""
    if not enabled():
        return []
    from app import control
    if control.agents_paused(db):
        return []
    out, merged = [], 0
    rows = db.scalars(select(models.ControlState).where(models.ControlState.key.like(KEY_PREFIX + "%"))
                      .order_by(models.ControlState.key)).all()
    for row in rows:
        v = row.value if isinstance(row.value, dict) else {}
        task = db.scalar(select(models.Task).where(models.Task.key == v.get("task_key")))
        if task is None or task.status != enums.TaskStatus.REVIEW or v.get("revoked_at") and not v.get("unknown_at"):
            continue
        unknown = _utc(v.get("unknown_at"))
        if v.get("consumed_at") is not None:
            if unknown is None or _now(now) - unknown > RECONCILE_WINDOW:
                continue                                                  # spent and settled, or left to the founder
        else:
            head = ready_head(task)
            if head is None or grant_denial(db, task, head, now) is not None or merged >= MAX_PER_TICK:
                continue                                                  # not counted: never blocks a valid grant
            merged += 1
        try:
            out.append({"task": task.key, **execute(db, task, facts_fn=facts_fn, merge_fn=merge_fn, now=now)})
        except Exception as exc:  # noqa: BLE001 - one task's failure never stops the worker tick; only the type is logged
            db.rollback()
            log.error("merge executor failed for %s (%s)", task.key, type(exc).__name__)
            out.append({"task": task.key, "outcome": "ERROR"})
    return out
