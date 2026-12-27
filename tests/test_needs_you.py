"""Founder attention queue: deterministic, ordered by founder authority, no fake alarms."""
from datetime import datetime, timedelta, timezone

from app import enums, models
from app.desk import needs_you, provider_health

NOW = datetime(2026, 10, 2, 16, 0, tzinfo=timezone.utc)
HEALTHY = {"status": "HEALTHY", "heartbeat_at": NOW.isoformat(), "heartbeat_age_s": 5,
           "providers": {"claude": "AVAILABLE", "codex": "AVAILABLE"}, "cooldown": {}}


def _backup(hours_ago=2, ok=True, verified=True):
    return models.BackupRun(target="company-db", ok=ok, uploaded=verified, integrity_verified=verified,
                            started_at=NOW - timedelta(hours=hours_ago))


def _q(approvals=(), incidents=(), tasks=(), worker=None, backup="fresh", paused=False,
       backup_verified=None):
    row = _backup() if backup == "fresh" else backup
    return needs_you(list(approvals), list(incidents), list(tasks), worker or HEALTHY,
                     row, paused, now=NOW,
                     backup_verified=(backup == "fresh") if backup_verified is None else backup_verified)


def _incident(sev, key="INC-0001"):
    return models.Incident(key=key, severity=sev, title=f"{sev.value} problem", description="d",
                           started_at=NOW - timedelta(hours=3), detected_by="watchdog",
                           status=enums.IncidentStatus.INVESTIGATING)


def _blocked(priority, key):
    return models.Task(key=key, title=f"blocked {priority.value}", success_criteria="s",
                       status=enums.TaskStatus.BLOCKED, priority=priority,
                       risk_level=enums.RiskLevel.LOW, updated_at=NOW - timedelta(hours=1))


def test_healthy_unattended_company_needs_nothing():
    # Break caught: a calm company shown as needing attention trains the founder to ignore it.
    assert _q() == []


def test_items_follow_founder_authority_order():
    approval = models.Approval(key="APR-0001", action="Deploy", reason="fix", risk_level=enums.RiskLevel.MEDIUM,
                               requested_by="developer", created_at=NOW - timedelta(minutes=5))
    out = _q(approvals=[approval],
             incidents=[_incident(enums.IncidentSeverity.SEV1), _incident(enums.IncidentSeverity.SEV2, "INC-2"),
                        _incident(enums.IncidentSeverity.SEV0, "INC-0")],
             tasks=[_blocked(enums.Priority.P1, "TASK-1"), _blocked(enums.Priority.P0, "TASK-0"),
                    _blocked(enums.Priority.P2, "TASK-2")],
             paused=True)
    assert [i["kind"] for i in out] == ["SEV0", "SEV1", "APPROVAL", "BLOCKED_P0", "BLOCKED_P1", "OTHER"]
    assert out[2]["target"] == {"page": "approvals", "key": "APR-0001"}
    assert all(i["title"] and i["why"] and i["action"] for i in out)


def test_a_stopped_code_task_needs_the_founder_at_any_priority():
    # Break caught: the Desk creates code tasks as P2, and a stopped one was in no list of what needs the founder.
    def code(status, priority=enums.Priority.P2, context=None, error="CI_FAILED"):
        t = _blocked(priority, "TASK-9")
        t.status, t.error, t.context = status, error, {"stage_c": {"paths": ["a.py"]}} if context is None else context
        return t
    [item] = _q(tasks=[code(enums.TaskStatus.BLOCKED)])
    assert item["kind"] == "BLOCKED_CODE" and "CI_FAILED" in item["why"] and item["target"] == {"page": "tasks", "key": "TASK-9"}
    assert _q(tasks=[code(enums.TaskStatus.BLOCKED, error=None)])[0]["why"] == "A code task stopped."
    [pushed] = _q(tasks=[code(enums.TaskStatus.BLOCKED, error="PR_FAILED")])       # the worker may still settle this one
    assert "not confirmed" in pushed["why"] and "only if it stays stopped" in pushed["action"]
    assert [i["kind"] for i in _q(tasks=[code(enums.TaskStatus.BLOCKED, enums.Priority.P1)])] == ["BLOCKED_P1"]     # once
    for calm in (code(enums.TaskStatus.IN_PROGRESS), code(enums.TaskStatus.WAITING_EXTERNAL),
                 code(enums.TaskStatus.BLOCKED, context={}), code(enums.TaskStatus.BLOCKED, context={"stage_c": None})):
        assert _q(tasks=[calm]) == []


def _review(key, stage=None, improvement=None):
    t = _blocked(enums.Priority.P2, key)
    t.status = enums.TaskStatus.REVIEW
    t.context = {"improvement": improvement if improvement is not None else {"stage": stage}} if stage or improvement is not None else {}
    return t


def test_a_pull_request_that_waits_for_the_founders_merge_is_listed_once():
    # Break caught: a task READY_TO_MERGE waited for the founder and no list said so.
    [item] = _q(tasks=[_review("TASK-9", "READY_TO_MERGE")])
    assert item["kind"] == "MERGE" and item["target"] == {"page": "tasks", "key": "TASK-9"}
    unsettled = {"task": "TASK-9", "title": "x", "why": "y", "kind": "merge_outcome", "action": "z"}
    out = needs_you([], [], [_review("TASK-9", "READY_TO_MERGE")], HEALTHY, _backup(), False, now=NOW,
                    backup_verified=True, merge_attention=[unsettled])
    assert [i["kind"] for i in out] == ["SECURITY"]
    token = needs_you([], [], [_review("TASK-9", "READY_TO_MERGE")], HEALTHY, _backup(), False, now=NOW,
                      backup_verified=True, merge_attention=[{**unsettled, "kind": "merge_token"}])
    assert [i["kind"] for i in token] == ["SECURITY", "MERGE"]                     # a token warning does not hide the merge
    for stage in ("PR_OPEN", "CI", "MERGED", "VERIFYING"):      # these wait for GitHub or the worker
        assert _q(tasks=[_review("TASK-9", stage)]) == []
    for ended in ({"stage": "ABANDONED"}, {}, {"stage": 7}, "text", ["x"]):     # nothing but the founder moves these on
        [item] = _q(tasks=[_review("TASK-9", improvement=ended)])
        assert item["kind"] == "BLOCKED_CODE" and item["target"] == {"page": "tasks", "key": "TASK-9"}
        assert "without a merge" not in item["why"]                               # nothing here proves that
    lost = needs_you([], [], [_review("TASK-9", "ABANDONED")], HEALTHY, _backup(), False, now=NOW,
                     backup_verified=True, merge_attention=[unsettled])
    assert [i["kind"] for i in lost] == ["SECURITY"]                              # one line for one problem


def test_finished_tasks_that_wait_for_acceptance_are_one_line():
    # Break caught: tasks stayed in REVIEW for weeks and nothing said that only the founder can close them.
    [one] = _q(tasks=[_review("TASK-3")])
    assert one["kind"] == "RESULTS" and one["title"].startswith("1 finished task waits")
    assert one["target"] == {"page": "tasks", "key": "TASK-3"}
    [many] = _q(tasks=[_review("TASK-3"), _review("TASK-1", "MEASURED")])
    assert many["title"].startswith("2 finished tasks wait") and many["affected"] == "TASK-1, TASK-3"
    assert many["target"] == {"page": "tasks", "key": None}


def test_one_provider_at_quota_is_capacity_not_a_founder_problem():
    one = {**HEALTHY, "providers": {"claude": "QUOTA_EXHAUSTED", "codex": "AVAILABLE"}}
    assert _q(worker=one) == []
    both = {**HEALTHY, "providers": {"claude": "QUOTA_EXHAUSTED", "codex": "RATE_LIMITED"}}
    [item] = _q(worker=both)
    # Break caught: quota shown as a failure (or as something to buy).
    assert item["level"] == "info" and "no retry is consumed" in item["why"]
    assert "buy" not in item["action"].lower()


def test_login_problem_needs_the_founder():
    w = {**HEALTHY, "providers": {"claude": "AUTH_REQUIRED", "codex": "AVAILABLE"}}
    [item] = _q(worker=w)
    assert item["kind"] == "PROVIDER" and item["level"] == "warning"


def test_active_cooldown_overrides_last_local_check():
    w = {**HEALTHY, "cooldown": {"claude": {"until": (NOW + timedelta(hours=1)).isoformat(),
                                            "health": "QUOTA_EXHAUSTED"}}}
    assert provider_health(w, NOW)["claude"] == "QUOTA_EXHAUSTED"
    expired = {**HEALTHY, "cooldown": {"claude": {"until": (NOW - timedelta(minutes=1)).isoformat(),
                                                  "health": "QUOTA_EXHAUSTED"}}}
    assert provider_health(expired, NOW)["claude"] == "AVAILABLE"


def test_silent_worker_and_missing_backup_are_critical():
    stale = {**HEALTHY, "status": "STALE", "heartbeat_age_s": 1800}
    kinds = [(i["kind"], i["level"], i["title"]) for i in _q(worker=stale, backup=None)]
    assert ("STOPPED", "critical", "Autonomous worker stopped reporting") in kinds
    assert ("STOPPED", "critical", "No verified off-site database backup") in kinds


def test_upload_alone_is_not_a_verified_backup():
    item = _q(backup=_backup(ok=True, verified=False))[0]
    assert item["title"] == "Latest database backup is not verified off-site"
    old_backup = _backup(hours_ago=48)
    [old] = _q(backup=old_backup, backup_verified=True)
    assert old["level"] == "warning" and "too old" in old["title"]


def test_successful_backup_without_its_verification_event_needs_attention():
    # A good run row is not enough: only its matching durable event proves verification.
    item = _q(backup=_backup(ok=True, verified=True), backup_verified=False)[0]
    assert item["title"] == "Latest database backup is not verified off-site"
    assert "verified_event=False" in item["evidence"]
