"""What a compromised worker or merge host writes can neither hide a warning nor fail an answer of the Desk."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import api_auth, desk, main_watch, merge_authority, merge_review, models, stage_c_ci, stage_c_merge_executor as ex
from tests.test_c6_merge import _grant, _grant_key, _shown, _tick, ready  # noqa: F401 (fixtures)
from tests.test_founder_authorization import FID
from tests.test_stage_c_merge_gate import SHA, _same_repository_publishing  # noqa: F401 (fixture)

DEEP = json.loads("[" * 300 + "]" * 300)


def _row(db):
    return db.scalar(select(models.ControlState).where(models.ControlState.key == ex.KEY_PREFIX + "TASK-0070"))


@pytest.mark.parametrize("change", ["task_key", "head_sha", "expires_at"])
def test_an_altered_live_grant_is_shown_whatever_was_altered(ready, monkeypatch, change):   # noqa: F811
    db, task, gh = ready
    monkeypatch.setattr(ex, "enabled", lambda: True)
    _grant(db, task)
    db.add(models.Task(key="TASK-0071", title="t", success_criteria="s"))
    new = {"task_key": "TASK-0071", "head_sha": "f" * 40, "expires_at": _row(db).value["issued_at"][:-13] + "59.000000+00:00"}[change]
    audit = db.scalar(select(models.AuditLog).where(models.AuditLog.action == "stage-c.merge-grant.issue"))
    _row(db).value, audit.after = {**_row(db).value, change: new}, {**audit.after, change: new}
    db.commit()
    _tick(db, gh)
    _tick(db, gh)
    assert gh.calls == [] and [i for i in _shown(db) if "TASK-0070" in i["title"]]


def test_the_reason_shown_is_the_apis_text_and_stays_after_the_expiry(ready, monkeypatch):   # noqa: F811
    from datetime import datetime, timedelta, timezone
    db, task, _ = ready
    monkeypatch.setattr(ex, "host_state", lambda now=None: "paused")
    _grant(db, task)
    ex._note_refusal(db, task.key, "merge_grant_revoked", "WORKER TEXT", None)
    (item,) = ex.attention(db)
    assert "withdrawn" in item["why"] and "WORKER" not in item["why"] and item["action"].startswith("Authorize the merge again")
    ex._note_refusal(db, task.key, "GITHUB_UNREADABLE", "timeout", None)
    (item,) = ex.attention(db)
    assert item["action"].startswith("The merge host is paused: no merge is made") and "retries until" in item["action"]
    (item,) = ex.attention(db, datetime.now(timezone.utc) + timedelta(hours=1))
    assert "expired unused" in item["why"] and "timeout" in item["why"] and item["action"].startswith("Authorize the merge again")


@pytest.mark.parametrize("value", [DEEP, "\ud800", {"a": 1}, 5], ids=["deep", "surrogate", "object", "number"])
def test_no_value_in_a_record_fails_the_desk(ready, value):   # noqa: F811
    db, task, _ = ready
    _grant(db, task)
    for name in (merge_authority.STATE, merge_authority.HOST_STATE, merge_authority.REVIEWS_STATE):
        merge_authority.write_state({"at": value, "checked_at": value, "enabled": True, "problems": [
            {"row": "r", "why": value, "at": value, "commit": "a" * 40, "found": 1, "what": value}]}, name)
    row = _row(db)
    row.value = {**row.value, "consumed_at": "x", "attempt": {"state": "UNRESOLVED", "head": SHA, "started_at": value}}
    db.commit()
    items = desk._merge_attention(db)
    json.dumps(items, ensure_ascii=False).encode()
    assert len(items) >= 4 and all(i["since"] is None for i in items)


@pytest.mark.parametrize("context", [["x"], "x", {"improvement": ["x"]}, {"improvement": {"stage": "CI", "history": 5}},
                                     {"improvement": {"stage": "CI", "history": [{}]}}, {"improvement": {"stage": ["CI"], "history": [1]}}])
def test_a_malformed_task_hides_no_other(context):
    good = {"improvement": {"stage": "CI", "history": [{"at": "2026-12-01", "evidence": {"pr_number": 7}}]}}
    tasks = [SimpleNamespace(key=k, title="t", context=c) for k, c in (("TASK-0001", context), ("TASK-0002", good))]
    assert [i["task"] for i in desk.improvements(tasks)] == ["TASK-0002"]


def test_a_malformed_review_record_is_a_refusal_and_no_crash(ready, monkeypatch):   # noqa: F811
    from app import main
    db, task, _ = ready
    monkeypatch.setattr(main.approval_identity, "require_founder", lambda r: SimpleNamespace(id=FID))
    merge_authority.write_try("TASK-0099", SHA, {"asks": ["x"]})
    assert merge_review.denial(task, 7, SHA) == "merge_authority_unavailable"
    with pytest.raises(ValueError):
        _grant(db, task)
    merge_authority.write_try("TASK-0070", SHA, {"asks": {}, "out": {"claude": DEEP}})
    json.dumps(main.merge_evidence("TASK-0070", None, db), ensure_ascii=False).encode()
    merge_authority.record_call(7, "e" * 40)
    merge_authority.write_state({"merges": ["x"]})
    with pytest.raises(main.HTTPException) as refused:
        main.merge_evidence("TASK-0070", None, db)
    assert refused.value.status_code == 503


def test_the_merge_panel_is_sent_only_texts_it_can_show(ready):   # noqa: F811
    db, task, _ = ready
    for provider in merge_review.PROVIDERS:
        merge_authority.write_try("TASK-0070", "e" * 40, {"out": {provider: 5}})
    view = main_watch.merge_view(task, 7, "e" * 40)
    assert [r["why"] for r in view["reviews"]] == [None] * len(merge_review.PROVIDERS)


def test_revoking_goes_on_when_the_task_is_malformed(ready):   # noqa: F811
    db, task, _ = ready
    _grant(db, task)
    row = _row(db)
    row.value = {**row.value, "consumed_at": "x", "attempt": {"state": "UNRESOLVED", "head": SHA, "pr_state": "closed"}}
    task.context = ["x"]
    db.commit()
    assert ex.revoke_grant(db, "TASK-0070", actor=FID) is True and _row(db).value["revoked_at"]


def test_a_merge_after_the_task_was_abandoned_gets_its_own_reason():
    said = stage_c_ci._merge_problems("ABANDONED", {}, {"commit": SHA}, "f", "main")
    assert said[0] == "merged after the task was abandoned"


def test_the_merge_routes_are_enforce_always():
    for path in ("/tasks/TASK-0070/merge", "/tasks/TASK-0070/merge/revoke", "/main-watch/acknowledge", "/main-watch/baseline", "/main-watch/call"):
        assert api_auth._match(api_auth.ENFORCE_ALWAYS, "POST", path)
