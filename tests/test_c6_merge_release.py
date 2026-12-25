"""C6 merge executor: held rows, the review pass, a pause, and grants across releases and API starts."""
import secrets
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import enums, merge_authority, merge_review, models, schemas, stage_c_merge_app, stage_c_merge_executor as ex
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)
from tests.test_c6_merge import (  # noqa: F401 (fixtures)
    BOT, GitHub, RELEASE, _drop_reviews, _grant, _grant_key, _intents, _pg_engine, _run, _tick, host, ready,
)


def test_pg_a_held_row_cannot_hold_up_a_revocation(monkeypatch):
    """A worker holding the task row: the revocation is in the ledger at once and answers after the bounded lock wait."""
    import time as _time
    from sqlalchemy.orm import Session as _S
    monkeypatch.setattr(ex, "ROW_LOCK_WAIT", "300ms")
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        key, gh = task.key, GitHub(facts)
        signature = _grant(db, task)["signature"]
        with _S(engine) as worker, _S(engine) as api:
            worker.scalar(select(models.Task).where(models.Task.key == key).with_for_update())
            worker.scalar(select(models.ControlState).where(models.ControlState.key == ex.KEY_PREFIX + key).with_for_update())
            started = _time.monotonic()
            with pytest.raises(merge_authority.Unavailable, match="locked"):
                ex.revoke_grant(api, key, actor=FID)
            assert _time.monotonic() - started < 5
            assert merge_authority.denial(key, signature, 7, SHA) == "merge_grant_revoked"
            with pytest.raises(ValueError, match="locked"):
                _grant(api, api.scalar(select(models.Task).where(models.Task.key == key)))
            worker.rollback()
        assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY" and gh.calls == []
    finally:
        db.close()
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_pg_held_row_never_stops_the_host(monkeypatch):
    """The worker holds rows the host needs: at the gate, and after the call. The host's own connections wait a bounded time
    in every transaction; the pass goes on, the token is revoked and the call stays known."""
    import time as _time
    from sqlalchemy import text
    from sqlalchemy.orm import Session as _S
    from app import stage_c_merge_host
    monkeypatch.setattr(ex, "ROW_LOCK_WAIT", "300ms")
    monkeypatch.setattr(ex, "enabled", lambda: True)
    engine = _pg_engine()
    own = __import__("sqlalchemy").create_engine(engine.url)
    stage_c_merge_host.bound_lock_waits(own)
    worker = _S(engine)
    hold = select(models.Task).where(models.Task.key == "TASK-0070").with_for_update()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        db.close()
        with _S(own) as host_db:
            host_db.rollback()
            assert host_db.scalar(text("SHOW lock_timeout")) == "300ms"
            monkeypatch.setattr(stage_c_merge_app, "installation_token", gh.mint)
            worker.scalar(hold)
            started = _time.monotonic()
            assert [o["outcome"] for o in _tick(host_db, gh)] == ["LOCKED"] and gh.calls == []
            ex._audit(host_db, action="x", entity_type="task", entity_key="TASK-0070", task_id=1)     # waits, never raises
            worker.rollback()

            def revoke(token):                                             # the call's transaction has just ended
                worker.scalar(hold)
                return gh.revoke(token)
            monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", revoke)
            (out,) = _tick(host_db, gh)
            assert out["called"] is True and out["outcome"] == "UNKNOWN" and out["token_revoked"] is True and _intents(db) == []
            assert _time.monotonic() - started < 8 and len(gh.calls) == 1
            worker.rollback()
            assert [o["outcome"] for o in _tick(host_db, gh)] == ["MERGED"] and len(gh.calls) == 1
    finally:
        worker.close()
        own.dispose()
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_an_unreviewable_head_never_holds_up_another(ready, tmp_path, monkeypatch):
    db, task, _ = ready
    _drop_reviews(tmp_path)
    context = {**task.context}
    db.add(models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI", context=context,
                       status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    bodies, asked = ["Binary files a/x and b/x differ\n", "diff"], []

    def approve(packet):
        asked.append(packet["diff"])
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    reviewers = {p: approve for p in merge_review.PROVIDERS}
    out = ex.review_pass(db, reviewers, diff_fn=lambda n, h: ("e" * 40, bodies.pop(0)))
    assert out["task"] == "TASK-0071" and out["claude"] == "APPROVE" and asked == ["diff"] * 2
    from app import main_watch
    shown = main_watch.merge_view(task, 7, SHA)["reviews"]
    assert [r["verdict"] for r in shown] == [None, None] and all("binary" in r["why"] for r in shown)


def test_a_contract_edited_during_an_earlier_review_is_reviewed_as_it_is_now(ready, tmp_path, monkeypatch):
    """A verdict on the old text would be kept for that head, which could then never be merged."""
    db, task, _ = ready
    _drop_reviews(tmp_path)
    later = models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                        context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1)
    db.add(later)
    db.commit()
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    bodies = ["Binary files a/x and b/x differ\n", "diff"]

    def read(number, head):
        if len(bodies) == 2:                               # while TASK-0070 is tried
            with db.get_bind().begin() as other:           # another connection: this session keeps the row it loaded
                other.execute(models.Task.__table__.update().where(models.Task.key == "TASK-0071").values(objective="fix more"))
        return "e" * 40, bodies.pop(0)
    reviewers = {p: lambda packet: {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]} for p in merge_review.PROVIDERS}
    assert ex.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0071"
    db.refresh(later)
    assert later.objective == "fix more" and merge_review.denial(later, 7, SHA) is None


def test_a_pause_during_a_review_starts_no_other_one(ready, tmp_path, monkeypatch):
    from app import control
    db, task, _ = ready
    _drop_reviews(tmp_path)
    db.add(models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                       context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    read = []

    def unreviewable(number, head):                        # so the pass would go on to the next head
        read.append(head)
        with db.get_bind().begin() as other:
            other.execute(models.ControlState.__table__.insert().values(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        return "e" * 40, "Binary files a/x and b/x differ\n"
    assert ex.review_pass(db, dict.fromkeys(merge_review.PROVIDERS), diff_fn=unreviewable)["task"] == "TASK-0070"
    assert len(read) == 1 and ex.review_pass(db, {}, diff_fn=unreviewable) is None


def test_a_pause_between_the_two_reviewers_of_a_pass_stops_the_second(ready, tmp_path, monkeypatch):
    from app import control
    db, _, _ = ready
    _drop_reviews(tmp_path)
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    first, second = merge_review.PROVIDERS

    def approve_and_pause(packet):
        with db.get_bind().begin() as other:
            other.execute(models.ControlState.__table__.insert().values(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    out = ex.review_pass(db, {first: approve_and_pause}, diff_fn=lambda n, h: ("e" * 40, "diff"))
    assert out[first] == "APPROVE" and out[second] == "NOT_ASKED (agents are paused)"


def test_no_transaction_is_open_while_a_review_runs(ready, tmp_path, monkeypatch):
    """A review takes minutes: an open transaction holds the tasks table against a migration for that long."""
    db, task, _ = ready
    _drop_reviews(tmp_path)
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    seen = []

    def read(number, head):
        seen.append(("diff", db.in_transaction()))
        return "e" * 40, "diff"

    def reviewer(provider):
        def ask(packet):
            seen.append((provider, db.in_transaction()))
            return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
        return ask
    ex.review_pass(db, {p: reviewer(p) for p in merge_review.PROVIDERS}, diff_fn=read)
    assert seen == [(step, False) for step in ("diff", *merge_review.PROVIDERS)]
    assert merge_review.denial(task, 7, SHA) is None                      # the review is of the task's own text
    task.objective = "something else"
    assert merge_review.denial(task, 7, SHA) == "merge_review_changed"    # and a text changed meanwhile is still refused


def test_the_longest_untried_head_is_reviewed_first(ready, tmp_path, monkeypatch):
    db, task, _ = ready
    _drop_reviews(tmp_path)
    db.add(models.Task(key="TASK-0071", title="later", objective="fix", success_criteria="reviewed CI",
                       context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    merge_authority.write_try("TASK-0070", SHA, {"at": "2026-12-22T00:00:00+00:00", "out": {}})
    reviewers = {p: lambda packet: {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]} for p in merge_review.PROVIDERS}
    read = lambda n, h: ("e" * 40, "diff")                                                                 # noqa: E731
    assert [ex.review_pass(db, reviewers, diff_fn=read)["task"] for _ in range(2)] == ["TASK-0071", "TASK-0070"]


def test_accept_baseline_route_is_the_founders(env):   # noqa: F811
    body = {"checked": "a" * 40, "head": "b" * 40, "found": 7}
    for label, headers, host in CALLERS:
        assert _c(host=host).post("/main-watch/baseline", json=body, headers=headers).status_code in (401, 403), label
    assert _founder().post("/main-watch/baseline", json=body, headers=ASSERT).status_code == 409           # not reported
    merge_authority.write_state({"head": "a" * 40, "unlinked": "b" * 40, "unlinked_found": 7})
    for other in ({"head": "c" * 40}, {"found": 8}):
        assert _founder().post("/main-watch/baseline", json={**body, **other}, headers=ASSERT).status_code == 409
    assert _founder().post("/main-watch/baseline", json=body, headers=ASSERT).status_code == 200
    assert merge_authority.baselines() == {("a" * 40, "b" * 40, 7)}


def test_a_call_outcome_is_put_away_by_the_founder_only(env):   # noqa: F811
    body = {"pr": 7, "head": "a" * 40, "outcome": "closed", "found": 6}
    merge_authority.record_call(7, "a" * 40)
    merge_authority.write_state({"merges": {f"7.{'a' * 40}": {"state": "CLOSED", "found": 6}}})
    for label, headers, host in CALLERS:
        assert _c(host=host).post("/main-watch/call", json=body, headers=headers).status_code in (401, 403), label
    for other, code in (({"pr": 8}, 409), ({"found": 5}, 409), ({"outcome": "late"}, 409), ({"outcome": "merged"}, 422), ({"head": "a" * 12}, 422)):
        assert _founder().post("/main-watch/call", json={**body, **other}, headers=ASSERT).status_code == code, other
    assert merge_authority.seen_outcomes() == set()
    assert _founder().post("/main-watch/call", json=body, headers=ASSERT).status_code == 200
    assert merge_authority.seen_outcomes() == {(7, "a" * 40, "closed", 6)}
    with Session(env[0]) as db:
        assert db.scalar(select(models.AuditLog.entity_key).where(models.AuditLog.action == "main-watch.call")) == "a" * 40


def test_malformed_database_rows_keep_the_ledger_warnings(ready, monkeypatch):
    from app import desk, main_watch
    db, _, _ = ready
    monkeypatch.setattr(main_watch, "attention", lambda: [{"task": None, "kind": "main_watch", "title": "ledger", "why": "w",
                                                           "since": 5, "action": "a"}])

    def broken(db):
        raise TypeError("rows")
    monkeypatch.setattr(ex, "attention", broken)
    items = desk._merge_attention(db)
    assert [i["title"] for i in items] == ["ledger", "The merge records in the database are malformed"]
    monkeypatch.setattr(ex, "attention", lambda db: db.execute(text("select no_such_column")))       # refused by the database
    assert [i["title"] for i in desk._merge_attention(db)] == [i["title"] for i in items]
    items[1]["since"] = "2026-12-22T00:00:00+00:00"                  # a number beside a text never breaks the list
    assert len([i for i in desk.needs_you([], [], [], {}, None, False, merge_attention=items) if i["kind"] == "SECURITY"]) == 2


def test_a_spent_grant_of_another_task_does_not_replace_a_revoked_one(ready):
    """Both grants are real, for one PR and head; the worker copies this pass's spend id onto the other task's grant."""
    import copy
    db, task, gh = ready
    twin = models.Task(**{**{c.name: copy.deepcopy(getattr(task, c.name)) for c in models.Task.__table__.columns
                             if c.name not in ("id", "key", "dedupe_key")}, "key": "TASK-0099"})
    db.add(twin)
    db.commit()
    for p in merge_review.PROVIDERS:
        merge_authority.write_review("TASK-0099", SHA, p, {"pr": 7, "base": "e" * 40, "head": SHA, "verdict": "APPROVE",
                                                            "contract": merge_review.contract(twin)})
    other = dict(ex.issue_grant(db, twin, SHA, SHA, founder=FID))
    assert ex._spend(db, twin, SHA, None, BOT, 1, secrets.token_hex(8)) is None
    db.rollback()                                                    # spent in the ledger, the database commit failed
    twin.context = {}
    db.commit()
    _grant(db, task)
    reads = []

    def read(number):
        reads.append(number)
        if len(reads) == 2:
            assert merge_authority.withdraw(task.key) is True        # the founder revokes
            row = ex._grant_row(db, task.key)
            row.value = {**other, **{k: row.value[k] for k in ("consumed_at", "spend_id", "attempt")}}
            db.commit()
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert gh.calls == [] and out["reason"] == "merge_grant_replaced"


@pytest.mark.parametrize("at", ["facts", "mint", "late"])
def test_a_pause_during_the_pass_stops_the_merge(ready, at):
    from app import control
    db, task, gh = ready
    _grant(db, task)
    reads = []

    def pause():
        db.merge(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        db.commit()

    def read(number):
        reads.append(number)
        if len(reads) == {"facts": 1, "late": 2}.get(at):
            pause()
        return gh.read(number)

    def mint():
        if at == "mint":
            pause()
        return gh.mint()
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert gh.calls == [] and merge_authority.calls() == set() and out["reason"] == "agents are paused"
    assert (ex._grant_row(db, task.key).value["consumed_at"] is None) == (at != "late")      # nothing spent: still usable


@pytest.mark.parametrize("host_release", ["8" * 40, "", "7" * 7])
def test_a_host_of_another_release_merges_nothing(host, monkeypatch, host_release):
    """A release does not recreate the merge host: the old one must not merge what the new release authorizes."""
    db, task, gh = host
    _grant(db, task)
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", host_release)
    _tick(db, gh)
    assert gh.calls == [] and ex.grant_denial(db, task, SHA) == "merge_host_other_release"
    assert ex._grant_row(db, task.key).value["consumed_at"] is None                   # nothing is spent
    (item,) = [i for i in ex.attention(db) if i["kind"] == "merge_refused"]
    assert "Recreate the merge host" in item["why"]
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", RELEASE)                                 # recreated: the same grant is used
    _tick(db, gh)
    assert len(gh.calls) == 1


@pytest.mark.parametrize("api_release", ["", "7" * 7])
def test_no_grant_without_a_named_release(ready, monkeypatch, api_release):
    db, task, _ = ready
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", api_release)
    with pytest.raises(ValueError, match="COMPANY_OS_GIT_SHA"):
        _grant(db, task)
    db.rollback()
    assert ex._grant_row(db, task.key) is None


def test_the_release_of_a_grant_is_signed(ready, monkeypatch):
    db, task, _ = ready
    _grant(db, task)
    row = ex._grant_row(db, task.key)
    row.value = {**row.value, "release": "8" * 40}
    db.commit()
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_signature_invalid"


def test_a_host_of_another_release_still_records_its_earlier_merge(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    gh.completes = False                                                              # the call is made, its outcome unknown
    _run(db, task, gh)
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    assert _run(db, task, gh)["outcome"] == "MERGED" and len(gh.calls) == 1


def test_two_unnamed_releases_are_not_the_same_release(ready, monkeypatch):
    db, task, _ = ready
    _grant(db, task)
    row = ex._grant_row(db, task.key)
    unnamed = {**row.value, "release": None}
    row.value = {**unnamed, "signature": ex._signature(unnamed)}                      # even signed and issued
    merge_authority.record_issued(task.key, row.value["signature"])
    db.commit()
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "")
    assert ex.grant_denial(db, task, SHA) == "merge_host_other_release"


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
    (item,) = [i for i in ex.attention(db) if i["kind"] == "merge_refused"]
    assert "Authorize the merge again" in item["why"]
    _grant(db, task)
    _tick(db, gh)
    assert len(gh.calls) == 1


def test_an_api_start_between_spend_and_call_stops_the_call(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(1)
        if len(reads) == 2:                                                           # after the spend, before the call
            merge_authority.withdraw_unused()
        return gh.read(number)
    ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert len(reads) >= 2 and gh.calls == [] and ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"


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
    monkeypatch.setattr(ex, "_REVOKED", {})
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


def _unavailable():
    raise merge_authority.Unavailable("the merge authority directory is locked")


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


def test_the_withdrawal_at_start_waits_for_a_merge_call_under_way(ready):
    """A call that passed its last check cannot be stopped: the withdrawal is done only after it returned."""
    import threading
    db, task, _ = ready
    _grant(db, task)
    done = threading.Event()
    with merge_authority.lock():                                                      # as the merge host holds it
        t = threading.Thread(target=lambda: (merge_authority.withdraw_unused(), done.set()))
        t.start()
        assert not done.wait(0.3)
        assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"                 # but already seen by a last check
    t.join(10)
    assert done.is_set()


def test_the_review_pass_keeps_the_count_of_asks(host, tmp_path):
    db, task, _ = host
    for f in (tmp_path / "authority/host").glob("*.review"):
        f.unlink()
    asked = []
    def bad(packet):
        asked.append(1)
        raise RuntimeError("timeout")
    t0 = datetime.now(timezone.utc)
    for minute in (0, 1, 5, 6, 10, 15):
        ex.review_pass(db, {p: bad for p in merge_review.PROVIDERS}, diff_fn=lambda n, h: ("e" * 40, "+x\n"),
                       now=t0 + timedelta(minutes=minute))
    assert len(asked) == 2 * 3                                                         # at 0, 5 and 15 minutes


def test_a_withdrawn_grant_is_said_to_be_withdrawn_on_a_recreated_host(ready, monkeypatch):
    db, task, _ = ready
    _grant(db, task)
    merge_authority.withdraw_unused()
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"


@pytest.mark.parametrize("task_key", [{"a": 1}, ["x"], 7, None])
def test_a_malformed_task_key_leaves_the_ledgers_warnings(ready, monkeypatch, task_key):
    from app import desk, main_watch
    db, task, _ = ready
    db.add(models.ControlState(key=ex.KEY_PREFIX + "TASK-0998", updated_by="x", value={
        "task_key": task_key, "consumed_at": "x", "attempt": {"state": "NOT_MERGED", "no_call": True}}))
    db.commit()
    monkeypatch.setattr(main_watch, "attention", lambda now=None: [{"kind": "ledger warning"}])
    assert [i["kind"] for i in desk._merge_attention(db)] == ["ledger warning"]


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


def test_a_grant_issued_while_the_start_waits_is_withdrawn_too(ready, tmp_path):
    import threading
    late = "TASK-0997." + "b" * 64
    with merge_authority.lock():
        t = threading.Thread(target=merge_authority.withdraw_unused)
        t.start()
        time.sleep(0.3)
        (tmp_path / "authority" / f"{late}.issued").touch()
    t.join(10)
    assert (tmp_path / "authority" / f"{late}.void").exists()
