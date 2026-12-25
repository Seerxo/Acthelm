"""What a compromised worker or merge host writes can neither hide a warning nor fail an answer of the Desk."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app import desk, main_watch, merge_authority, merge_review, models, stage_c_ci, stage_c_merge_executor as ex, stage_c_merge_reader as reader
from tests.test_c6_merge import _grant, _grant_key, _base, _shown, _tick, ready  # noqa: F401 (fixtures)
from tests.test_stage_c_merge_gate import SHA, _same_repository_publishing  # noqa: F401 (fixture)

DEEP = json.loads("[" * 300 + "]" * 300)


def _row(db):
    return db.scalar(select(models.ControlState).where(models.ControlState.key == ex.KEY_PREFIX + "TASK-0070"))


@pytest.mark.parametrize("change", ["task_key", "head_sha", "expires_at"])
def test_an_altered_live_grant_is_shown_whatever_was_altered(ready, monkeypatch, change):   # noqa: F811
    db, task, gh = ready
    monkeypatch.setattr(reader, "enabled", lambda: True)
    _grant(db, task)
    db.add(models.Task(key="TASK-0071", title="t", success_criteria="s"))
    new = {"task_key": "TASK-0071", "head_sha": "f" * 40, "expires_at": _row(db).value["issued_at"][:-13] + "59.000000+00:00"}[change]
    audit = db.scalar(select(models.AuditLog).where(models.AuditLog.action == "stage-c.merge-grant.issue"))
    _row(db).value, audit.after = {**_row(db).value, change: new}, {**audit.after, change: new}
    db.commit()
    _tick(db, gh)
    _tick(db, gh)
    assert gh.calls == [] and [i for i in _shown(db) if "TASK-0070" in i["title"]]


@pytest.mark.parametrize("context", [["x"], "x", {"improvement": ["x"]}, {"improvement": {"stage": "CI", "history": 5}},
                                     {"improvement": {"stage": "CI", "history": [{}]}}, {"improvement": {"stage": ["CI"], "history": [1]}}])
def test_a_malformed_task_hides_no_other(context):
    good = {"improvement": {"stage": "CI", "history": [{"at": "2026-12-01", "evidence": {"pr_number": 7}}]}}
    tasks = [SimpleNamespace(key=k, title="t", context=c) for k, c in (("TASK-0001", context), ("TASK-0002", good))]
    assert [i["task"] for i in desk.improvements(tasks)] == ["TASK-0002"]


def test_the_merge_panel_is_sent_only_texts_it_can_show(ready):   # noqa: F811
    db, task, _ = ready
    for provider in merge_review.PROVIDERS:
        merge_authority.write_try("TASK-0070", "e" * 40, {"out": {provider: 5}})
    view = main_watch.merge_view(task, 7, "e" * 40)
    assert [r["why"] for r in view["reviews"]] == [None] * len(merge_review.PROVIDERS)


def test_a_merge_after_the_task_was_abandoned_gets_its_own_reason():
    said = stage_c_ci._merge_problems("ABANDONED", {}, {"commit": SHA}, "f", "main")
    assert said[0] == "merged after the task was abandoned"
