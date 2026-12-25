"""One stored value of the wrong kind must not take the whole Desk state down: it hides all that needs the founder."""
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app import desk, enums, main_guard, models
from tests.test_founder_authorization import ASSERT, _founder, env  # noqa: F401 (fixture)


def _state():
    r = _founder().get("/desk/state", headers=ASSERT)
    assert r.status_code == 200, r.text
    return r.json()


def _event(db, payload, event_type="X"):
    db.add(models.Event(source="t", event_type=event_type, severity=enums.Severity.HIGH, occurred_at=datetime.now(timezone.utc),
                        payload=payload))
    db.commit()


def test_a_text_or_number_that_json_cannot_carry(env):  # noqa: F811
    with Session(env[0]) as db:
        db.add(models.ControlState(key=desk.watchdog.HOST_METRICS_KEY, updated_by="t", value={
            "cpu_percent": float("nan"), "ram_percent": 41.5, "collection": {"box \udfff": "UNKNOWN"}}))
        db.commit()
    health = _state()["health"]
    assert health["resources"]["cpu_percent"] is None and health["resources"]["ram_percent"] == 41.5
    assert health["collection"] == {r"box \udfff": "UNKNOWN"}


def test_a_state_json_can_carry_is_not_changed():
    value = {"a": ["ß🚀\u2028\x00", 1, 1.5, None, True, ("x",)], 3: {"é": -0.0}}
    assert json.dumps(desk._encodable(value)) == json.dumps(value)


@pytest.mark.parametrize("payload", [["x"], "x", 5])
def test_an_event_whose_payload_is_no_object(env, payload):  # noqa: F811
    with Session(env[0]) as db:
        _event(db, payload)
        _event(db, {"title": "fine", "message": "seen"})
    assert {(e["title"], e["detail"]) for e in _state()["activity"]} == {("X", None), ("fine", "seen")}


@pytest.mark.parametrize("context", [["x"], "x", {"improvement": ["x"]}, {"improvement": {"stage": "CI", "history": 5}},
                                     {"improvement": {"stage": "CI", "history": [{}]}}, {"improvement": {"stage": ["CI"], "history": [1]}}])
def test_a_malformed_code_task_hides_no_other(context):
    good = {"improvement": {"stage": "CI", "history": [{"at": "2026-12-01", "evidence": {"pr_number": 7}}]}}
    tasks = [SimpleNamespace(key=k, title="t", context=c) for k, c in (("TASK-0001", context), ("TASK-0002", good))]
    assert [i["task"] for i in desk.improvements(tasks)] == ["TASK-0002"]


@pytest.mark.parametrize("at", [5, ["x"], {"a": 1}])
def test_the_time_of_a_code_task_is_a_text_or_none(at):
    task = SimpleNamespace(key="TASK-0001", title="t", context={"improvement": {"stage": "CI", "history": [{"at": at}]}})
    assert desk.improvements([task])[0]["updated_at"] is None


def test_a_time_that_is_no_text_beside_an_item_without_one():
    items = desk.needs_you([], [], [], {"status": "STALE", "heartbeat_at": 5}, None, False)
    assert {i["since"] for i in items if i["kind"] == "STOPPED"} == {5, None}


def test_the_whole_message_of_a_main_change_is_sent(env):  # noqa: F811
    with Session(env[0]) as db:
        _event(db, {"title": "main", "message": "x" * main_guard.MAX_DETAIL}, "MAIN_UNEXPECTED_CHANGE")
        _event(db, {"title": "other", "message": "x" * main_guard.MAX_DETAIL})
    assert {e["title"]: len(e["detail"]) for e in _state()["activity"]} == {"main": main_guard.MAX_DETAIL, "other": 300}
