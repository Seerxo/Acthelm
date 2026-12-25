"""Pausing agents, the stop command and every start of the API withdraw the unused merge authorizations."""
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import control, merge_authority, merge_authority as ledger, models, schemas, stage_c_merge_executor as ex, stage_c_merge_grant as grants, stage_c_merge_view as view
from tests.test_c6_merge import GitHub, _base, _grant, _grant_key, _pg_engine, _run, _tick, host, ready  # noqa: F401 (fixtures)
from tests.test_emergency_stop import STOP, _stop, _unavailable
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)


def test_an_api_start_withdraws_every_unused_grant(host, tmp_path):
    """A release restarts the API but not the merge host: a grant given before it must not be used after it."""
    from fastapi.testclient import TestClient
    from app import main
    db, task, gh = host
    _grant(db, task)
    used, ledger = "a" * 64, tmp_path / "authority"
    for kind in ("issued", "host/spent", "host/called"):
        where, _, kind = kind.rpartition("/")
        (ledger / where / f"TASK-0999.{used}.{kind}").touch()
    with TestClient(main.app):
        for _ in range(200):
            if not main._withdrawing.is_set():
                break
            time.sleep(0.02)
    assert not main._withdrawing.is_set()
    assert not (ledger / f"TASK-0999.{used}.void").exists()                           # its call is on record: left as it is
    _tick(db, gh)
    assert gh.calls == [] and ex.grant_denial(db, task, SHA) == "merge_grant_revoked"
    (item,) = [i for i in view.attention(db) if i["kind"] == "merge_refused"]
    assert "Authorize the merge again" in item["why"]
    _grant(db, task)
    _tick(db, gh)
    assert len(gh.calls) == 1


def test_the_api_start_arms_the_health_gate(ready, monkeypatch):
    """/health is 503 from the start of the API until the withdrawal is done."""
    import threading
    from fastapi.testclient import TestClient
    from app import main
    from app.db import get_db
    go = threading.Event()
    monkeypatch.setattr(merge_authority, "withdraw_unused", lambda: go.wait(10) and 0)
    main.app.dependency_overrides[get_db] = lambda: ready[0]
    try:
        with TestClient(main.app) as c:
            assert c.get("/health").status_code == 503
            go.set()
            for _ in range(200):
                if not main._withdrawing.is_set():
                    break
                time.sleep(0.02)
            assert c.get("/health").status_code == 200
    finally:
        go.set()
        main.app.dependency_overrides.pop(get_db, None)


def test_health_fails_until_the_withdrawal_at_start_is_done(ready, env, monkeypatch):   # noqa: F811
    """The release gate asks the container's health: a release is not accepted while an old grant may still be used."""
    from fastapi import HTTPException
    from app import main
    db, tries = ready[0], []
    def withdraw():
        with pytest.raises(HTTPException) as e:
            main.health(db)
        tries.append(e.value.status_code)
        if len(tries) < 3:
            raise merge_authority.Unavailable("x")
        return 0
    monkeypatch.setattr(main, "MERGE_WITHDRAW_RETRY_S", 0)
    monkeypatch.setattr(merge_authority, "withdraw_unused", withdraw)
    main._withdrawing.set()
    try:
        refused = _founder().post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=ASSERT)
        assert refused.status_code == 503 and "still starting" in refused.json()["detail"]      # it would be withdrawn too
        main._withdraw_merge_grants()
        assert tries == [503] * 3 and main.health(db)["status"] == "ok"
    finally:
        main._withdrawing.clear()


@pytest.mark.parametrize("ledger", [None, "/dev/null", "missing"])
def test_health_never_passes_without_the_ledger(ready, monkeypatch, tmp_path, ledger):
    """Binding review of fc3771c: the mount was removed, but a merge host that still runs has the old ledger and a grant."""
    from types import SimpleNamespace
    from fastapi.testclient import TestClient
    from app import main
    from app.db import get_db
    db, task, _ = ready
    _grant(db, task)
    if ledger is None:
        monkeypatch.delenv(merge_authority.DIR_ENV)
    else:
        monkeypatch.setenv(merge_authority.DIR_ENV, ledger if ledger == "/dev/null" else str(tmp_path / ledger))
    monkeypatch.setattr(main, "MERGE_WITHDRAW_RETRY_S", 0.01)
    main.app.dependency_overrides[get_db] = lambda: SimpleNamespace(execute=lambda q: None)      # not `db`: another thread
    try:
        with TestClient(main.app) as c:
            time.sleep(0.3)                                        # many tries
            assert c.get("/health").status_code == 503
            monkeypatch.setenv(merge_authority.DIR_ENV, str(tmp_path / "authority"))      # the ledger is back
            for _ in range(200):
                if not main._withdrawing.is_set():
                    break
                time.sleep(0.02)
            assert c.get("/health").status_code == 200
    finally:
        main.app.dependency_overrides.pop(get_db, None)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"


def test_a_pause_before_the_call_stops_the_call_and_withdraws_every_grant(ready, env, monkeypatch):   # noqa: F811
    db, task, gh = ready
    _grant(db, task)
    def pause():
        return _founder().post("/control/agents", json={"paused": True, "actor": "founder", "reason": "stop"}, headers=ASSERT)
    reads = []
    def read(number):
        reads.append(1)
        if len(reads) == 2:                                                           # after the spend, before the call
            assert pause().status_code == 200
        return gh.read(number)
    ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert len(reads) >= 2 and gh.calls == [] and ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"
    monkeypatch.setattr(merge_authority, "withdraw_unused", _unavailable)             # a merge call holds the ledger's lock
    r = pause()
    assert r.status_code == 503 and "Agents are paused, but a merge call may still be under way" in r.json()["detail"]
    from app import control, main
    assert control.agents_paused(next(main.app.dependency_overrides[main.get_db]()))


def test_an_authorization_that_waited_through_a_pause_and_a_resume_is_refused(ready, monkeypatch):
    """All on one database: the API's own route pauses and resumes while the request waits."""
    from app import control, main
    db, task, _ = ready
    monkeypatch.setattr(grants, "_REVOKED", {})
    arrived = time.monotonic()

    def agents(paused):
        return main.control_agents(schemas.AgentExecutionControl(paused=paused, actor="founder", reason="test"), db, request=None)
    monkeypatch.setattr(main.approval_identity, "principal_of", lambda r: SimpleNamespace(id=FID))
    monkeypatch.setattr(main.approval_identity, "require_founder", lambda r: SimpleNamespace(id=FID))
    assert agents(True)["paused"] is True
    with pytest.raises(ValueError, match="agents are paused"):
        _grant(db, task)
    assert agents(False)["paused"] is False
    with pytest.raises(ValueError, match="paused or resumed, while this request waited"):
        _grant(db, task, received=arrived)
    assert _grant(db, task) and ex.grant_denial(db, task, SHA) is None                 # a new decision after the resume
    arrived = time.monotonic()                                                         # between a slow resume and this pause
    assert agents(True)["paused"] is True
    control.set_agents_paused(db, False, actor=FID, reason="the slow resume, stored last")
    with pytest.raises(ValueError, match="paused or resumed, while this request waited"):
        _grant(db, task, received=arrived)


@pytest.mark.parametrize("held", [False, True])
def test_the_stop_command_withdraws_every_grant_and_says_when_it_cannot(ready, monkeypatch, capsys, held):
    db, task, _ = ready
    _grant(db, task)
    if held:
        monkeypatch.setattr(merge_authority, "withdraw_unused", _unavailable)
    out, code = _stop(db, monkeypatch, capsys)
    assert out["paused"] is True and code == (3 if held else 0)
    assert out["merge_grants_withdrawn"] == (None if held else 1) and ("merge_error" in out) is held
    assert held or ex.grant_denial(db, task, SHA) == "merge_grant_revoked"
    with pytest.raises(ValueError, match="agents are paused"):                         # also one that waited for the lock
        _grant(db, task)


def test_the_stop_command_withdraws_the_grants_without_the_database(ready, monkeypatch, capsys):
    from sqlalchemy.exc import OperationalError
    from app import control
    db, task, _ = ready
    _grant(db, task)

    def down(*a, **kw):
        raise OperationalError("x", {}, Exception("down"))
    for name in ("revoke_pilot_authorization", "revoke_standing", "set_agents_paused"):
        monkeypatch.setattr(control, name, down)
    out, code = _stop(db, monkeypatch, capsys)
    assert code == 3 and out == {"paused": False, "merge_grants_withdrawn": 1} | dict.fromkeys(("pilot_error", "standing_error", "pause_error"), "OperationalError")
    assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"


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
