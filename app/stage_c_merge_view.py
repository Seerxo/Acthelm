"""The merge host's state, as the API answers it with a merge authorization and a task's merge.

Read-only, from the heartbeat the merge host writes to the merge authority ledger (app/stage_c_merge_executor.py)."""
from datetime import datetime, timedelta

from app import merge_authority
from app.stage_c_merge_reader import _now, _utc

HEARTBEAT_FRESH = timedelta(minutes=3)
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
