"""The two emergency stops (Pause in the Desk, `companyctl stage-c stop`) while a compromised worker holds the pause row."""
import time

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import control, merge_authority, models
from tests.test_c6_merge import GitHub, _grant, _grant_key, _pg_engine, _run, ready  # noqa: F401 (fixtures)
from tests.test_c6_merge_release import _stop
from tests.test_founder_authorization import ASSERT, CALLERS, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)

STOP = {"paused": True, "actor": "founder", "reason": "stop"}


@pytest.mark.parametrize("stop", ["desk", "command"])
def test_pg_a_held_pause_row_delays_no_withdrawal(env, monkeypatch, capsys, stop):   # noqa: F811
    from app import main
    monkeypatch.setattr(control, "_LOCK_WAIT", "300ms")
    engine = _pg_engine()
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
                assert r.status_code == 503 and "not stored" in r.json()["detail"] and "is withdrawn" in r.json()["detail"]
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
