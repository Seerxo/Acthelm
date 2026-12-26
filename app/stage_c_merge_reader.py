"""What the merge host reads and records with READ-ONLY GitHub App tokens (app/stage_c_merge_host.py runs it): its own review
of each READY_TO_MERGE head (merge_review), its check of main (main_watch) and its heartbeat, all kept in the merge authority
ledger. Nothing here can merge, and no token that can write is requested: app/stage_c_merge_executor.py does that.

Each token is minted for one use, limited to Seerxo/Acthelm, and revoked after it (app/stage_c_merge_app.py). One that could not
be revoked is recorded in the ledger until it expires, and in the audit log; one that the host held when it was killed is not.
No App configuration, or any App-auth error, means no read: never a fallback to another token. ENABLE_STAGE_C_MERGE_EXECUTOR
defaults off; it enables the reviews and the merges.
"""
import contextlib
import json
import logging
import os
import re
import secrets
import subprocess
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app import audit, enums, main_watch, merge_authority, merge_review, models, stage_c_ci, stage_c_merge_app, stage_c_merge_gate

log = logging.getLogger("company.stage_c_merge_reader")

FLAG = "ENABLE_STAGE_C_MERGE_EXECUTOR"
COMPARE_FILES = 300                         # GitHub's comparison lists at most this many files
READ_CHECK = timedelta(minutes=10)                    # an idle host, enabled or not, proves its read token this often
ACTOR = "stage-c-merge-executor"
MAX_PROBLEMS = 20                                     # unusable rows named per loop; the rest are counted
ROW_LOCK_WAIT = "5s"
_SHA = re.compile(r"^[0-9a-f]{40}$")


def enabled() -> bool:
    """Whether this host reviews ready heads and may merge. Its check of main runs without it."""
    return os.environ.get(FLAG, "false").lower() == "true" and stage_c_merge_app.configured()


def _heartbeat(now: datetime | None, **extra) -> dict:
    """Written by the main loop only (one writer). A ledger that cannot be written ends no pass: the heartbeat then goes stale."""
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
    """One row a loop could not handle, for the ledger: its key and the error's type, no content of the row."""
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


def ready_head(task: models.Task) -> str | None:
    """The head the task is READY_TO_MERGE for (the recorded evidence), or None."""
    imp = ((task.context or {}).get("improvement") or {})
    head = stage_c_ci._evidence(task, "READY_TO_MERGE").get("commit")
    return head if imp.get("stage") == "READY_TO_MERGE" and isinstance(head, str) and _SHA.fullmatch(head) else None


def _number(task: models.Task) -> int | None:
    pr = (stage_c_ci.publication(task) or {}).get("pr") or ""
    m = re.fullmatch(rf"https://github.com/{re.escape(stage_c_merge_gate.REPOSITORY)}/pull/(\d+)", pr)
    return int(m.group(1)) if m else None


def _rollback(db: Session) -> None:
    with contextlib.suppress(SQLAlchemyError):
        db.rollback()


def _audit(db: Session, **entry) -> None:
    """An audit row in its own transaction, best effort: what it reports is already done or in the ledger."""
    try:
        audit.record(db, actor=ACTOR, **entry)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        log.error("audit row %s not written (%s)", entry.get("action"), type(exc).__name__)


# ---------------------------------------------------------------- read-only tokens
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


UNANSWERED = "token request not answered"
UNVERIFIED = "GitHub's answer was not verified as what was requested: it may be able to write, up to everything the App may do"


def _left_behind(exc, started: datetime) -> tuple | None:
    """(latest expiry, why, verified=False) of a token a failed READ mint may have left valid at GitHub, or None: one the
    checks refused and that was not revoked, or one GitHub may have minted without our getting a usable answer."""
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
        log.error("%s may be unrevoked until %s; not in the ledger (%s)", kind, expires_at, exc)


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


# ---------------------------------------------------------------- the three loops of the host
def read_token_check() -> tuple[str, datetime]:
    """Mint a read-only token (the read path's credential); the caller revokes it."""
    token, expires, _ = stage_c_merge_app.installation_token(permissions=stage_c_merge_app.READ_PERMISSIONS)
    return token, expires


def _prove_reads(hb: dict, on: bool, reads: dict, unrevoked: list, now: datetime | None) -> None:
    """Nothing was read in this pass: at most every READ_CHECK, prove that the read path still works."""
    if not (stage_c_merge_app.configured() or on) or (
            _now(now) - (_utc(hb.get("github_read_at")) or datetime.min.replace(tzinfo=timezone.utc)) <= READ_CHECK):
        return
    started, left_valid = _now(None), _collect(unrevoked)
    try:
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


def _reads_done(db: Session, on: bool, reads: dict, unrevoked: list, now: datetime | None, **extra) -> None:
    _heartbeat(now, enabled=on, **extra, **({
        "github_read": "failed" if reads["failed"] and not reads["ok"] else "ok",
        "github_read_at": _now(now).isoformat()} if reads["ok"] or reads["failed"] else {}))
    _audit_read_tokens(db, unrevoked)


def watch_pass(*, now: datetime | None = None, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> dict:
    """main, checked by the merge host (main_watch). It runs whether or not reviews are enabled or agents are paused."""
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


def read_diff(number: int, head: str, *, mint_fn=None, revoke_fn=None, run=subprocess.run, on_unrevoked=None) -> tuple[str, str]:
    """(base, diff): the complete change from `base`, where the branch left main, to `head`, asked by commit SHA. By PR
    number, a head swapped during the read and then restored would have another change reviewed. The branch must be a plain
    line of commits from `base` (a merge commit in it makes the base ambiguous), or Unreviewable; merge_review.reviewed_base keeps it. The diff is GitHub's bytes, no line ending translated. Raises if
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


def green_checks(head: str, facts: dict, policy: dict | None = None) -> str:
    """What the reviewers are told about CI, from the results GitHub shows for exactly this commit. Raises ChecksNotGreen
    unless each workflow and commit status that the policy requires has passed on it. Decided here from GitHub's own fields
    of each run (path, head_sha, event, status, conclusion), whatever the reader concluded; the reader must agree as well
    (checks_complete, no status_problems)."""
    policy = policy or stage_c_merge_gate._policy()
    required, contexts = set(policy["workflows"]), list(policy["required_statuses"])
    runs = {r["path"]: r for r in facts.get("runs") or []
            if r["head_sha"] == head and r["event"] == "pull_request" and r["status"] == "completed" and r["conclusion"] == "success"}
    if (not required or set(runs) != required or len(facts["runs"]) != len(required)       # one passed run of each, no other
            or any((facts.get("statuses") or {}).get(c) != "success" for c in contexts)
            or facts.get("head_sha") != head or facts.get("checks_complete") is not True or facts.get("status_problems")):
        raise merge_review.ChecksNotGreen("GitHub does not show every required check of this commit as passed yet")
    # Only the policy's own names and this SHA: a run's display name is written by the change under review.
    lines = [f"- workflow {path}: run on head commit {head}, status completed, conclusion success" for path in sorted(runs)]
    lines += [f"- commit status {c} on {head}: success" for c in sorted(contexts)]
    return ("GitHub shows a passed result for this head commit for every CI check that the repository's policy requires, as read "
            "by the merge host for this review:\n" + "\n".join(lines))


def review_pass(db: Session, reviewers: dict, *, diff_fn=None, facts_fn=None, now: datetime | None = None) -> dict | None:
    """The merge host's own review (merge_review) of ready heads that lack one, the longest untried first, until one got a
    verdict: a head that cannot be reviewed does not hold up the others. Why a head got none, and which rows could not be
    handled, is kept in the ledger. None when no head was tried; otherwise the last one."""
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
        if facts_fn is None:
            from app.stage_c_merge_executor import read_facts                       # it imports this module
            facts_fn = lambda number: read_facts(number, on_unrevoked=_collect(unrevoked))    # noqa: E731
        last = _review_waiting(db, reviewers, diff_fn, facts_fn, now, problems)
    _reviewed(now, problems)
    _audit_read_tokens(db, unrevoked)
    return last


def _reviewed(now: datetime | None, problems: list) -> None:
    try:
        merge_authority.write_state({"at": _now(now).isoformat(), "problems": _named(problems)}, merge_authority.REVIEWS_STATE)
    except merge_authority.Unavailable as exc:
        log.error("the review pass is not recorded (%s)", exc)


def _review_waiting(db: Session, reviewers: dict, diff_fn, facts_fn, now, problems: list) -> dict | None:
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
        try:
            task = db.get(models.Task, task_id, populate_existing=True)     # an earlier review took minutes: review what it says now
            if ready_head(task) != head or _number(task) != number:
                continue
            # A review takes minutes, and a transaction left open for that long blocks a migration. The reviewers get a copy of
            # the task's text; whether it is still the task's text is judged again wherever the verdicts are used (merge_review.denial).
            asked = SimpleNamespace(key=task.key, title=task.title, objective=task.objective, success_criteria=task.success_criteria)
            _rollback(db)
            had = set()
            try:
                had = {p for p in merge_review.PROVIDERS if merge_authority.read_review(key, head, p)}
                out = merge_review.obtain(asked, number, head, lambda: green_checks(head, facts_fn(number)), diff_fn, reviewers, _now(now), paused)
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
