"""Guards of the emergency stops, of the ledger's record names and of what the Desk is sent: each test here fails when one
of them is removed."""
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import control, desk, merge_authority as ledger, models, stage_c_merge_executor as ex, stage_c_runner
from tests.test_c6_merge import _grant, _grant_key, _pg_engine, ready  # noqa: F401 (fixtures)
from tests.test_c6_merge_release import _stop, _unavailable
from tests.test_emergency_stop import STOP
from tests.test_founder_authorization import ASSERT, FID, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_hardening import _codex, _final_event, _review_json
from tests.test_stage_c_merge_gate import SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)


@pytest.mark.parametrize("name", [
    f"TASK-\u0661.{SHA}.claude.review", f"TASK-\u0661.{SHA}.review-try", f"pr-\u0661.{SHA}.called", f"pr-\u0661.{SHA}.closed-1.seen",
    f"pr-1.{SHA}.closed-\u0661.seen", f"main.{SHA}.\u0661.acknowledged", f"main.{SHA}.{SHA}.\u0661.baseline"])
def test_no_record_name_has_other_digits(name):
    ascii_name = name.replace("\u0661", "1")
    forms = (ledger._NAME, ledger._REVIEW, ledger._TRY, ledger._CALL, ledger._SEEN, ledger._ACK, ledger._BASELINE)
    assert any(f.fullmatch(ascii_name) for f in forms) and not any(f.fullmatch(name) for f in forms)


@pytest.mark.parametrize("stop", ["desk", "command"])
def test_a_held_ledger_lock_delays_no_withdrawal(ready, env, monkeypatch, capsys, stop):   # noqa: F811
    db, task, _ = ready
    signature = _grant(db, task)["signature"]
    monkeypatch.setattr(ledger, "withdraw_unused", _unavailable)
    if stop == "desk":
        assert _founder().post("/control/agents", json=STOP, headers=ASSERT).status_code == 503
    else:
        assert _stop(db, monkeypatch, capsys)[1] == 3
    assert ledger.denial(task.key, signature, 7, SHA) == "merge_grant_revoked"


@pytest.mark.parametrize("stop", ["desk", "command"])
def test_an_unreadable_ledger_does_not_prevent_the_pause(ready, env, monkeypatch, capsys, stop):   # noqa: F811
    from app import main
    db, _, _ = ready
    monkeypatch.setattr(ledger, "void_unused", _unavailable)
    monkeypatch.setattr(ledger, "withdraw_unused", _unavailable)
    if stop == "desk":
        r = _founder().post("/control/agents", json=STOP, headers=ASSERT)
        assert r.status_code == 503 and r.json()["detail"].startswith("Agents are paused, but")
        assert control.agents_paused(next(main.app.dependency_overrides[main.get_db]()))
    else:
        out, code = _stop(db, monkeypatch, capsys)
        assert code == 3 and out["paused"] is True and out["merge_error"]


def test_a_pause_whose_fence_is_unavailable_still_withdraws_after_the_wait(ready, env, monkeypatch):   # noqa: F811
    asked = []
    monkeypatch.setattr(ledger, "withdraw_unused", lambda: asked.append(1) or 0)

    def fence(*a, **kw):
        raise control.PauseUnavailable("coder pause fence is unavailable; pause was not applied")
    monkeypatch.setattr(control, "set_agents_paused", fence)
    r = _founder().post("/control/agents", json=STOP, headers=ASSERT)
    assert r.status_code == 503 and "was not applied" in r.json()["detail"] and "is withdrawn" in r.json()["detail"] and asked == [1]


def test_a_pause_neither_stored_nor_withdrawn_is_not_said_to_be_paused(ready, env, monkeypatch):   # noqa: F811
    def down(*a, **kw):
        raise OperationalError("x", {}, Exception("down"))
    monkeypatch.setattr(control, "set_agents_paused", down)
    monkeypatch.setattr(ledger, "withdraw_unused", _unavailable)
    said = _founder().post("/control/agents", json=STOP, headers=ASSERT).json()["detail"]
    assert "may not be stored" in said and "may still be under way" in said and "Agents are paused" not in said


def test_no_transaction_is_open_while_the_pause_waits_for_the_ledger(ready, monkeypatch):   # noqa: F811
    from app import main, schemas
    db, seen = ready[0], []
    monkeypatch.setattr(main.approval_identity, "principal_of", lambda r: SimpleNamespace(id=FID))
    monkeypatch.setattr(ledger, "withdraw_unused", lambda: seen.append(db.in_transaction()) or 0)
    assert main.control_agents(schemas.AgentExecutionControl(**STOP), db, request=None)["paused"] is True and seen == [False]


@pytest.mark.parametrize("key,revoke", [(control.PILOT_AUTHORIZATION, control.revoke_pilot_authorization), (control.STANDING_AUTHORIZATION, control.revoke_standing)],
                         ids=["pilot", "standing"])
def test_pg_a_held_authorization_row_delays_the_revocation_for_a_bounded_time(monkeypatch, key, revoke):
    monkeypatch.setattr(control, "_LOCK_WAIT", "300ms")
    engine = _pg_engine()
    try:
        models.Base.metadata.create_all(engine)
        with Session(engine) as worker, engine.connect() as one, Session(one) as api:     # one connection: a setting left on it shows
            worker.add(models.ControlState(key=key, value={}, updated_by="founder"))
            worker.commit()
            worker.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update())
            api.execute(text("SET statement_timeout = '5s'"))                       # ends the test when the wait is not bounded
            with pytest.raises(OperationalError, match="lock timeout"):
                revoke(api, actor="operator:host-root")
            api.rollback()
            worker.rollback()
            assert revoke(api, actor="operator:host-root") is True
            assert api.scalar(text("SHOW lock_timeout")) == "0"                      # of that transaction only
    finally:
        models.Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.mark.parametrize("event_", [{"type": "turn.failed", "error": {"message": "Reconnecting... 5/5"}},
                                    {"type": "error", "message": "Reconnecting... 1/5000"}], ids=["failed-turn", "number"])
def test_what_only_looks_like_a_reconnect_refuses_the_answer(tmp_path, event_):
    events = [json.dumps(event_), _final_event(_review_json(["why"])), json.dumps({"type": "turn.completed"})]
    r = _codex(tmp_path, lambda *a: (0, "\n".join(events), ""))[0].run("x", stage_c_runner.REVIEW_SCHEMA, cwd="/tmp", timeout_s=5, max_turns=1)
    assert not r.ok and r.output is None and r.answer_lost


@pytest.mark.parametrize("at", [5, ["x"], {"a": 1}])
def test_the_time_of_an_improvement_is_a_text_or_none(at):
    task = SimpleNamespace(key="TASK-0001", title="t", context={"improvement": {"stage": "CI", "history": [{"at": at}]}})
    assert desk.improvements([task])[0]["updated_at"] is None


def test_a_row_nested_too_deep_hides_no_ledger_warning(ready, monkeypatch):   # noqa: F811
    db = ready[0]
    ledger.record_call(7, "e" * 40)

    def deep(*a):
        raise RecursionError
    monkeypatch.setattr(ex, "attention", deep)
    titles = [i["title"] for i in desk._merge_attention(db)]
    assert any("PR #7" in t for t in titles) and "The merge records in the database are malformed" in titles


@pytest.mark.parametrize("value", [json.loads("[" * 300 + "]" * 300), "\ud800", {"\ud800": 1}], ids=["deep", "surrogate", "surrogate-key"])
def test_no_finding_of_a_review_fails_the_merge_panel(ready, value):   # noqa: F811
    db, task, _ = ready
    ledger.write_review("TASK-0070", "e" * 40, "claude", {"verdict": "REJECT", "findings": [value]})
    from app import main_watch
    view = main_watch.merge_view(task, 7, "e" * 40)
    json.dumps(view, ensure_ascii=False).encode()
    nested, depth = view["reviews"][0]["findings"], 0
    while isinstance(nested, list) and nested:
        nested, depth = nested[0], depth + 1
    assert view["reviews"][0]["verdict"] == "REJECT" and depth < 10


def test_the_whole_detail_of_a_main_change_is_sent(env, monkeypatch):   # noqa: F811   -> test_desk_api.py
    from datetime import datetime, timezone
    from app import enums
    from tests.test_desk_api import _call, _seed
    _seed(env[0], monkeypatch)
    with Session(env[0]) as db:
        db.add(models.Event(source="t", event_type="MAIN_UNEXPECTED_CHANGE", severity=enums.Severity.CRITICAL,
                            occurred_at=datetime.now(timezone.utc), payload={"title": "main", "detail": "x" * 1000}))
        db.commit()
    code, state = _call("/desk/state")
    found = [e for e in state["activity"] if e["type"] == "MAIN_UNEXPECTED_CHANGE"]
    assert code == 200 and len(found[0]["detail"]) == 1000


def test_a_row_naming_a_task_that_does_not_exist_is_shown(ready, monkeypatch):   # noqa: F811   -> test_c6_merge_malformed.py
    from tests.test_c6_merge import _shown, _tick
    db, _, gh = ready
    monkeypatch.setattr(ex, "enabled", lambda: True)
    db.add(models.ControlState(key=ex.KEY_PREFIX + "TASK-0999", value={"task_key": "TASK-0999"}, updated_by="worker"))
    db.commit()
    _tick(db, gh)
    assert [i for i in _shown(db) if "TASK-0999" in i["title"] and "not an authorization" in i["why"]] and gh.calls == []


def test_times_of_any_type_can_be_ordered():
    items = [{"task": None, "kind": "k", "title": "t", "why": "w", "since": since, "action": "a"} for since in (5, "2026-12-01", None)]
    assert len([i for i in desk.needs_you([], [], [], {}, None, False, merge_attention=items) if i["title"] == "t"]) == 3
