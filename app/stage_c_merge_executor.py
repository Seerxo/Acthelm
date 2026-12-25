"""C6: the Stage C merge executor. It merges a READY_TO_MERGE Stage C PR ONLY under the founder's merge authorization for that
exact head (app/stage_c_merge_grant.py), through the existing merge gate, and records the result the same way scripts/merge-pr does.
The Desk's Merge panel gives such an authorization (POST /tasks/{key}/merge).

Authority (any miss refuses; nothing here widens the founder's merge default):
  0. the merge host's own review of that head, kept in the merge authority ledger (merge_review);
  1. the founder's authorization for the task, PR and head: signed, short-lived, spent once (stage_c_merge_grant.grant_denial);
  2. stage_c_merge_gate.authorize on live GitHub facts: independent reviewer APPROVE for exactly that head, reviewer is not
     the coder (Codex vs Claude), CI success on the exact head, delivery-evidence commit == PR head (stage_c_ci._eligibility);
  3. authorize again right before the merge call (the re-check merge-pr makes; it must return the same authorization id).
The merge call is bounded (timeout -k) like scripts/merge-pr. Before it, the spent grant and a durable merge ATTEMPT are
committed; the call runs under the ledger's lock and the grant row's, so revocation serializes with it; afterwards GitHub's PR state
settles the attempt only when it shows the merge; anything else stays IN_FLIGHT, then UNRESOLVED, and is never retried (see "the
merge attempt" below for exactly what is and is not guaranteed). Recording goes through stage_c_merge_gate.complete, which
accepts the App's login as merger only with that durable attempt for the exact head. Acthelm never claims who performed the
merge beyond GitHub's merged_by.

CREDENTIAL (founder GO 2026-12-03): a dedicated GitHub App, installed on Seerxo/Acthelm only (app/stage_c_merge_app.py). Per
merge the executor mints a short-lived installation token limited to that repository and to Contents: write + Pull requests:
read, uses it for the reads before the spend and right before the merge call (read_base) and for that call, revokes it, and does
not log or store it. No App configuration, or any App-auth error, means no merge: never a fallback to another token.
ENABLE_STAGE_C_MERGE_EXECUTOR defaults off.
"""
import contextlib
import hmac
import json
import logging
import os
import secrets
import subprocess
import time
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from app import (audit, enums, main_watch, merge_authority, merge_review, models, repo_guardian_github, stage_c_ci, stage_c_merge_app,
                 stage_c_merge_gate, stage_c_merge_reader)
from app.stage_c_merge_grant import (
    ATTEMPT_OPEN, GRANT_KEY_ENV, INVALID, KEY_PREFIX, OTHER_RELEASE, SIGNATURE_INVALID, _bound_locks, _grant_row, _mac,
    _signed, _value, attempt_of, grant_denial)
from app.stage_c_merge_reader import (
    _SHA, ACTOR, NotAGrant, UNANSWERED, UNVERIFIED, _audit, _collect, _heartbeat, _named, _note_token, _now, _number,
    _problem, _prove_reads, _reads_done, _rollback, _utc, _why, _with_read_token, ready_head)

log = logging.getLogger("company.stage_c_merge_executor")

MERGE_CALL_TIMEOUT, KILL_GRACE = 30, 2        # the same bounds as scripts/merge-pr
VERIFY_TRIES, VERIFY_INTERVAL = 6, 5
MAX_PER_TICK = 1
RECONCILE_WINDOW = timedelta(hours=24)   # an UNKNOWN merge outcome is re-read from GitHub this long, then left to the founder
REVOKE_TRIES, REVOKE_BACKOFF = 3, (1, 3)      # attempts in all, and the waits between them
APP_COOLDOWN = timedelta(minutes=5)                   # after an App auth failure no token is minted for this long
BASE_READ_TIMEOUT = 10                       # four such reads are made while the ledger lock is held (merge_authority.LOCK_WAIT)
MAIN_MOVED = "main moved past the commit this change was reviewed against: close this PR and continue in a new task, which starts from main"


# Why a live-looking authorization is not used, for the founder: our own text, never the row's.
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
             "merge_review_rejected": "a reviewer of the merge host rejected this head or the same change. The same change stays "
             "refused under any commit, PR or task; only a changed diff is reviewed anew. Close the PR",
             "merge_review_interrupted": "another review of this commit or of the same change is under way, or its answer was lost and "
             "may have been a rejection. If this stays for 15 minutes, close the PR: the same change stays refused under any commit, PR or "
             "task, and only a changed diff is reviewed anew",
             "merge_review_missing": "the merge host has no approval of this head by both reviewers on record"}


# ---------------------------------------------------------------- the merge attempt (durable, written before the call)
# What is and is not guaranteed around the external GitHub merge (there is no atomicity across the two systems):
# - The grant is recorded as spent in the ledger, then its ATTEMPT (state IN_FLIGHT, exact head, the App's login) is
#   committed, BEFORE any merge call. The call itself is recorded in the ledger before it is made.
# - The merge call is made while holding the ledger's lock, the task row's and the grant row's, after re-reading revocation
#   and expiry under them (the gate's re-check there flushes and does not commit). A revocation in the ledger before that
#   re-read prevents the call. One issued after it waits for the call (the call is bounded) and then takes effect; the call
#   may already have merged on GitHub, so its outcome is reconciled.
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
#   closes the PR and revokes the authorization, which retires the attempt (revoke_grant): the task becomes
#   ABANDONED and the work continues as a new task. The host still watches a retired attempt, and
#   records a reopened PR or a late merge on it.
STALE_IN_FLIGHT = timedelta(seconds=MERGE_CALL_TIMEOUT + KILL_GRACE + VERIFY_TRIES * VERIFY_INTERVAL + 60)


def _login_proof(signature, login) -> str | None:
    """The merge host's own statement of which App login this grant's call is made as."""
    return _mac("acthelm-stage-c-merger-login-v1", signature, login)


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
                         "would not refuse a merge after main moved or without an open PR of this head. Enable the main ruleset (docs/runbooks/stage-c-merge-app.md)")
    if get(f"rulesets/{ruleset}", "[.enforcement, .current_user_can_bypass]") != ["active", "never"]:
        raise ValueError("GitHub does not confirm that main's required checks bind the merge App: remove it from that ruleset's "
                         "bypass list (docs/runbooks/stage-c-merge-app.md)")
    if get(f"pulls/{int(number)}", "[.state, .base.ref, .head.sha]") != ["open", main_watch.main_guard.BRANCH, head]:
        raise ValueError("the PR is no longer open at this head against main")
    tip, base, behind = get(f"compare/main...{head}", "[.base_commit.sha, .merge_base_commit.sha, .behind_by]")
    if not _SHA.fullmatch(str(tip)) or base != tip or type(behind) is not int or behind != 0:
        raise ValueError(MAIN_MOVED)
    return tip


def read_facts(number: int, *, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> dict:
    """GitHub facts for one PR (_with_read_token). Any failure raises: an unreadable PR is never a settled fact."""
    def ask(bound):
        policy = stage_c_merge_gate._policy()
        publisher, contexts = repo_guardian_github.merge_statuses(policy)
        return stage_c_ci.gh_facts(stage_c_merge_gate.REPOSITORY, number, set(policy["workflows"]),
                                   publisher=publisher, status_contexts=contexts, run=bound)
    return _with_read_token(ask, stage_c_merge_app.READ_PERMISSIONS, mint_fn, revoke_fn, run, on_unrevoked)


# ---------------------------------------------------------------- the merge token
def _revoke(db: Session, task_key: str, task_id: int, token: str, expires: datetime, intent: str, revoke_fn, sleep,
            notes: dict) -> None:
    """Revoke the installation token now, then say so: in the ledger, then as an audit row. Success is recorded as
    token_revoked only when GitHub confirmed it; a failure (after REVOKE_TRIES attempts) as token_revoke_failed (failure class
    only, no token material) with a warning in the ledger until the token expires on its own. The merge outcome is not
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
    mint to the revocation leaves it, so main_watch.attention says that a write-capable token may exist until the latest
    expiry GitHub can give one."""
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
    """A write-capable installation token we could not revoke: its intent now says why, and it is shown until it
    expires. One the checks refused (`verified` False) may carry more than a merge token does, and is shown as such."""
    warning = f"installation token revocation failed; token expires by {expires_by}"
    _note_token(intent, task_key, "merge token" if verified else "merge token of unverified permissions",
                _why(failure) + ("" if verified else f". {UNVERIFIED}"), expires_by)
    notes.update(token_revoked=False, warning=warning)
    _audit(db, action="improvement.merge_executor.token_revoke_failed", entity_type="task", entity_key=task_key, task_id=task_id,
           reason=warning, after={"failure": str(failure)[:60], "attempts": REVOKE_TRIES if verified else 1, "expires_at": expires_by})


# ---------------------------------------------------------------- the executor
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
        if evidence:                                     # ours: stays open, with exactly what is wrong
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
    # request GitHub received able to complete. Whether the PR is closed is kept for the founder and for _retire only.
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
    mint_fn = mint_fn or (lambda: stage_c_merge_app.installation_token(permissions=stage_c_merge_app.MERGE_PERMISSIONS))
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
        except OperationalError:                                 # no call; if the ledger has the spend, the grant is used up (_USED)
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
    finally:                                                     # a stalled database delays the token's revocation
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
    """Why a live grant was not used, kept on it for the founder. A row someone else holds does not end the pass."""
    try:
        g = _grant_row(db, task_key, lock=True)
        if _value(g) and g.value.get("consumed_at") is None:
            g.value = {**g.value, "last_refusal": {"outcome": outcome, "reason": reason, "at": _now(now).isoformat()}}
        db.commit()
    except OperationalError:
        db.rollback()


def tick(db: Session, *, facts_fn=None, merge_fn=None, now: datetime | None = None) -> list[dict]:
    """One pass of the merge host (app/stage_c_merge_host.py, the only process holding the App key).
    The heartbeat is written every pass, saying whether it is enabled, paused, cooling down or unable to read
    GitHub, and which rows it could not handle. Disabled, it otherwise only proves its GitHub read token (READ_CHECK).
    1. Reconcile every open attempt (IN_FLIGHT or UNRESOLVED, retired ones too): record a merge GitHub shows, or settle a
       spend the ledger shows without a call. A spent grant authorizes no new call.
    2. Merge: live grants for the task's ready head, in order, until one merge call was made (MAX_PER_TICK). Only a pass
       that reached the merge call uses the slot, so a refused or unreadable grant does not hold up a valid one.
       An App auth failure stops minting merge tokens for APP_COOLDOWN (it is App-wide, not one grant's).
    Paused agents: neither runs."""
    from app import control
    on = stage_c_merge_reader.enabled()
    paused = on and control.agents_paused(db)
    hb = _heartbeat(now, enabled=on, paused=paused, **({} if on and not paused else {"problems": []}))
    if paused:
        return []
    reads = {"ok": 0, "failed": 0}
    unrevoked: list = []
    out, problems = _pass(db, hb, reads, unrevoked, facts_fn, merge_fn, now) if on else ([], [])
    if facts_fn is None and not (reads["ok"] or reads["failed"]):
        _prove_reads(hb, on, reads, unrevoked, now)
    _reads_done(db, on, reads, unrevoked, now, problems=_named(problems))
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
    except Exception as exc:  # noqa: BLE001 - kept in the ledger, tried again next pass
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
            _note_refusal(db, task_key, denial, UNTRUSTED[denial], now)   # not merged under, and why is kept
        if denial == INVALID or denial == SIGNATURE_INVALID and v.get("head_sha") != head:      # a row for another head
            raise NotAGrant                                       # named in the ledger: the row itself cannot be relied on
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
        # A live grant the host could not use this pass: kept on the grant, with why nothing merged.
        _note_refusal(db, task_key, result["outcome"], str(result.get("reason") or "")[:200], now)
    return {"task": task_key, **result}, a is None
