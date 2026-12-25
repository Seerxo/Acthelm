"""What the Desk shows of the merges: the merge host's state, and what the database adds to main_watch.attention.

Read-only. The merge host writes both sources: its heartbeat in the merge authority ledger, and the merge attempts on the grant rows
(app/stage_c_merge_executor.py). Any service can rewrite a database row, so nothing here decides a merge."""
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import enums, merge_authority, models
from app.stage_c_merge_executor import STALE_IN_FLIGHT, UNTRUSTED
from app.stage_c_merge_grant import ATTEMPT_OPEN, KEY_PREFIX, SIGNATURE_INVALID
from app.stage_c_merge_reader import _now, _number, _utc, ready_head

HEARTBEAT_FRESH = timedelta(minutes=3)
HOST_STATES = ("enabled", "disabled", "paused", "cooling", "github_unreadable")
REJECTED = "merge_review_rejected"
REFUSED_CHANGE = "Close the PR. Only a changed diff is reviewed anew: the same change stays refused under any commit, PR or task"
RENEW = {SIGNATURE_INVALID, "merge_grant_not_issued", "merge_grant_revoked", "merge_grant_consumed"}    # no retry can use these
CLOSE = "A merge call for this PR and head is on record: close the PR and continue in a new task"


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
                        REFUSED_CHANGE if refusal.get("outcome") == REJECTED else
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
