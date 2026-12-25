"""The two emergency stops (Pause in the Desk, `companyctl stage-c stop`) while a compromised worker holds the pause row."""
import time

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import control, merge_authority, models
from tests.test_c6_merge import GitHub, _base, _grant, _grant_key, _pg_engine, _run, ready  # noqa: F401 (fixtures)
from tests.test_founder_authorization import ASSERT, CALLERS, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)

STOP = {"paused": True, "actor": "founder", "reason": "stop"}


def _unavailable():
    raise merge_authority.Unavailable("the merge authority directory is locked")


def _stop(db, monkeypatch, capsys):
    """The program `companyctl stage-c stop` runs in company-api."""
    import contextlib
    import json
    from pathlib import Path
    text = (Path(__file__).parents[1] / "scripts/companyctl").read_text()
    program = text[text.index("import json\nfrom app import control\nfrom app.db import SessionLocal\n\ntry:"):].split("\n' ;;")[0]
    monkeypatch.setattr("app.db.SessionLocal", lambda: contextlib.nullcontext(db))
    with pytest.raises(SystemExit) as stop:
        exec(program, {})
    return json.loads(capsys.readouterr().out), stop.value.code


@pytest.mark.parametrize("stop", ["desk", "command"])
def test_pg_a_held_pause_row_delays_no_withdrawal(env, monkeypatch, capsys, stop):   # noqa: F811
    from app import main
    monkeypatch.setattr(control, "_LOCK_WAIT", "300ms")
    engine = _pg_engine()
    engine.dispose()
    # A wait that is not bounded ends after 12 seconds and fails the test, instead of hanging it.
    event.listen(engine, "do_connect", lambda dialect, record, args, params: params.update(options="-c statement_timeout=12s"))
    try:
        db, task, facts = _ready(engine)
        db.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": False}, updated_by="founder"))
        db.commit()
        key, gh, signature = task.key, GitHub(facts), _grant(db, task)["signature"]
        with Session(engine) as worker, Session(engine) as api:
            monkeypatch.setitem(main.app.dependency_overrides, main.get_db, lambda: api)
            worker.scalar(select(models.ControlState).where(models.ControlState.key == control._PAUSE_KEY).with_for_update())
            real, seen = control.set_agents_paused, []

            def stored(*a, **kw):                        # what the ledger says before the database is asked at all
                seen.append(merge_authority.denial(key, signature, 7, SHA))
                return real(*a, **kw)
            monkeypatch.setattr(control, "set_agents_paused", stored)
            started = time.monotonic()
            if stop == "desk":
                r = _founder().post("/control/agents", json=STOP, headers=ASSERT)
                assert r.status_code == 503 and "may not be stored" in r.json()["detail"] and "is withdrawn" in r.json()["detail"]
            else:
                out, code = _stop(api, monkeypatch, capsys)
                assert code == 3 and out["pause_error"] == "OperationalError" and out["merge_grants_withdrawn"] == 1
            assert seen == ["merge_grant_revoked"] and time.monotonic() - started < 10
            worker.rollback()
            assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY" and gh.calls == []
            if stop == "desk":                           # once the row is free the same request is stored
                assert _founder().post("/control/agents", json=STOP, headers=ASSERT).status_code == 200
        db.close()
    finally:
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_a_pause_the_database_cannot_store_still_withdraws(ready, env, monkeypatch):   # noqa: F811
    db, task, _ = ready
    signature = _grant(db, task)["signature"]

    def down(*a, **kw):
        raise OperationalError("x", {}, Exception("down"))
    monkeypatch.setattr(control, "set_agents_paused", down)
    r = _founder().post("/control/agents", json=STOP, headers=ASSERT)
    assert r.status_code == 503 and "is withdrawn" in r.json()["detail"]
    assert merge_authority.denial(task.key, signature, 7, SHA) == "merge_grant_revoked"


@pytest.mark.parametrize("broken", ["revoke_pilot_authorization", "revoke_standing"])
def test_the_stop_command_pauses_although_a_revocation_fails(ready, monkeypatch, capsys, broken):   # noqa: F811
    db, task, _ = ready
    _grant(db, task)

    def down(*a, **kw):
        raise OperationalError("x", {}, Exception("locked"))
    monkeypatch.setattr(control, broken, down)
    out, code = _stop(db, monkeypatch, capsys)
    assert code == 3 and out["paused"] is True and out["merge_grants_withdrawn"] == 1 and "OperationalError" in out.values()
    assert control.agents_paused(db)


@pytest.mark.parametrize("value", ["x", [1], 5])
def test_a_malformed_pause_row_is_replaced_by_the_pause(ready, value):   # noqa: F811
    db, _, _ = ready
    db.add(models.ControlState(key=control._PAUSE_KEY, value=value, updated_by="worker"))
    db.commit()
    assert control.set_agents_paused(db, True, actor="founder", reason="stop")["paused"] is True
    assert control.agents_paused(db)


def test_nothing_after_the_commit_can_report_a_stored_change_as_failed(ready, monkeypatch):   # noqa: F811
    db, _, _ = ready
    commit = db.commit

    def last():
        commit()
        for name in ("refresh", "execute", "get", "scalar"):
            monkeypatch.setattr(db, name, lambda *a, **kw: pytest.fail("a read after the commit"))
    monkeypatch.setattr(db, "commit", last)
    assert control.set_agents_paused(db, False, actor="founder", reason="resume")["updated_at"]


def test_pg_the_stop_command_pauses_although_an_authorization_row_is_held(ready, monkeypatch, capsys):   # noqa: F811
    """The failed step ends the transaction in PostgreSQL: the pause after it needs a new one."""
    monkeypatch.setattr(control, "_LOCK_WAIT", "300ms")
    engine = _pg_engine()
    try:
        models.Base.metadata.create_all(engine)
        with Session(engine) as worker, Session(engine) as api:
            worker.add(models.ControlState(key=control.PILOT_AUTHORIZATION, value={}, updated_by="founder"))
            worker.commit()
            worker.scalar(select(models.ControlState).where(models.ControlState.key == control.PILOT_AUTHORIZATION).with_for_update())
            out, code = _stop(api, monkeypatch, capsys)
            assert code == 3 and out["pilot_error"] == "OperationalError" and out["paused"] is True
            worker.rollback()
    finally:
        models.Base.metadata.drop_all(engine)
        engine.dispose()
