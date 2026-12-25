"""C6 merge executor: the merge host's own GitHub reads, its reported state, and what the Desk shows."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import enums, models, stage_c_merge_executor as ex, stage_c_merge_view as view, stage_c_merge_grant as grants, stage_c_merge_gate as gate
from tests.test_c6_app import key_file  # noqa: F401 (fixture)
from tests.test_founder_authorization import FID, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)
from tests.test_c6_merge import (  # noqa: F401 (fixtures)
    BOT, FUTURE, GitHub, _actions, _grant, _grant_key, _intents, _pg_engine, _run, _base, _shown, _tick, host, ready,
)


# ---- the merge host's own GitHub reads (it holds no credential but the App key)
# ---- failures known locally settle at once; unknown ones never do
def test_unreadable_before_spend_keeps_grant(ready):
    db, task, gh = ready
    _grant(db, task)
    def read(number):
        raise RuntimeError("GitHub read failed")
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "UNREADABLE" and not out.get("called") and gh.calls == []
    assert ex.grant_denial(db, task, SHA) is None and ex.attempt_of(db, task.key) is None


def test_unreadable_after_spend_settles_no_call(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(1)
        if len(reads) == 2:                                       # the re-check right before the call
            raise RuntimeError("GitHub read failed")
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and "unreadable" in out["reason"] and gh.calls == []
    assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"
    (item,) = view.attention(db)                                    # said, with what to do; a new grant ends it
    assert item["task"] == task.key and "used up" in item["why"] and "Authorize the merge again" in item["action"]
    assert gh.revoked == ["ghs_one_merge_token"]
    _grant(db, task)                                              # settled: the founder may grant again
    assert view.attention(db) == []


def test_error_without_spend_keeps_slot(host, monkeypatch):
    db, task, gh = host
    other = models.Task(key="TASK-0069", title="broken", success_criteria="s", status=enums.TaskStatus.REVIEW,
                        priority=enums.Priority.P1)
    db.add(other)
    db.add(models.ControlState(key=ex.KEY_PREFIX + "TASK-0069", updated_by=FID,
                               value={"task_key": "TASK-0069", "head_sha": SHA, "consumed_at": None}))
    db.commit()
    _grant(db, task)
    monkeypatch.setattr(ex, "ready_head", lambda t: SHA)
    real_denial, real_execute = ex.grant_denial, ex.execute
    monkeypatch.setattr(ex, "grant_denial", lambda d, t, h, now=None, **k: None if t.key == "TASK-0069"
                        else real_denial(d, t, h, now, **k))
    def boom(d, t, **kw):
        if t.key == "TASK-0069":
            raise KeyError("malformed history")                   # every pass, before any spend
        return real_execute(d, t, **kw)
    monkeypatch.setattr(ex, "execute", boom)
    assert [(o["task"], o["outcome"]) for o in _tick(db, gh)] == [("TASK-0069", "ERROR"), ("TASK-0070", "MERGED")]


# ---- what the Desk is told
def test_unrecorded_merge_says_so(ready, monkeypatch):
    db, task, gh = ready
    gh.completes, gh.rc = False, 124
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    monkeypatch.setattr(gate, "complete", lambda *a, **k: (_ for _ in ()).throw(ValueError("eligibility refused")))
    assert _run(db, task, gh)["outcome"] == "UNRECORDED"
    item = _shown(db)[0]
    assert item["title"].endswith("merged on GitHub, not recorded") and "eligibility refused" in item["why"]
    assert len(gh.calls) == 1                                       # never merged again


def test_attempt_settled_when_recorded_elsewhere(ready):
    """The founder merges the attempt's PR with scripts/merge-pr, which records it: the attempt settles, nothing twice."""
    db, task, gh = ready
    gh.completes, gh.rc = False, 124
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    gh.facts.update(state="closed", merged=True, merged_by=gate.FOUNDER, merge_commit=MERGE)
    receipt = gate.authorize(db, task, 7, SHA, gh.facts)
    gate.complete(db, task, 7, SHA, receipt["authorization_id"], gh.facts)
    from app import stage_c_ci, repo_guardian_github
    policy = gate._policy()
    stage_c_ci.ingest(db, task, gh.facts, repository=gate.REPOSITORY, founder_login=gate.FOUNDER,
                      tracked_branch=repo_guardian_github.tracked_branch(policy, gate.REPOSITORY),
                      required_statuses=repo_guardian_github.merge_statuses(policy)[1],
                      head_repository=gate.head_repository(policy))
    db.commit()
    out = _run(db, task, gh)
    assert out["outcome"] == "MERGED" and out["recorded"] == "ELSEWHERE"
    assert ex.attempt_of(db, task.key)["state"] == "MERGED" and _shown(db) == []
    assert _actions(db).count("improvement.merge_completed") == 1


def test_app_merge_path_is_recorded(ready):
    db, task, gh = ready
    _grant(db, task)
    _run(db, task, gh)
    last = task.context["improvement"]["history"][-1]
    assert last["stage"] == "MERGED" and last["evidence"]["merge_path"] == "stage_c_merge_app"
    assert last["evidence"]["merged_by"] == BOT and last["actor"] == f"founder (github:{BOT}, via stage_c_merge_app)"


def test_restart_reconciles_from_the_database(host):
    """A new process (new session, nothing in memory) finds the open attempt and settles it from GitHub; no second call."""
    db, task, gh = host
    gh.completes, gh.rc = False, 124
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    bind = db.get_bind()
    db.close()
    from sqlalchemy.orm import Session as _S
    with _S(bind) as fresh:
        gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
        out = ex.tick(fresh, facts_fn=gh.read, merge_fn=gh.merge)
        assert [o["outcome"] for o in out] == ["MERGED"] and len(gh.calls) == 1


def test_pg_worker_and_spend_serialize():
    """The Stage C worker judges a PR only under the task row lock; the executor's spend takes that lock first. A worker
    pass that holds it (here: blocks the task, as its ingest may) makes the spend wait, then refuse: no merge call."""
    import threading
    import time as _time
    from sqlalchemy.orm import Session as _S
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        held, done = threading.Event(), []
        def worker():
            with _S(engine) as w:
                t = w.scalar(select(models.Task).where(models.Task.id == task.id).with_for_update(skip_locked=True))
                held.set()
                _time.sleep(1.5)                                   # the worker's slow GitHub read
                t.status, t.error = enums.TaskStatus.BLOCKED, "MERGE_NOT_RECORDED: test"
                w.commit()
                done.append("worker_committed")
        th = threading.Thread(target=worker)
        def mint():                                                # after the gate committed, before the spend
            th.start()
            held.wait(10)
            return gh.mint()
        out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=mint, revoke_fn=gh.revoke,
                         sleep=lambda s: None)
        th.join(20)
        assert done == ["worker_committed"] and gh.calls == [], out
        assert out["outcome"] in ("NO_AUTHORITY", "REFUSED") and ex.attempt_of(db, task.key) is None
    finally:
        db.close()
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_crash_left_token_is_shown(ready, tmp_path):
    """The host died between the mint and the revoke: the token's own record, written before the mint, carries its expiry. It
    is in the ledger, so it stays shown when the worker empties the database's rows; it holds no token material."""
    db, task, gh = ready
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    def die(number, head, token):
        raise SystemExit("killed")
    with pytest.raises(SystemExit):
        ex._execute(db, task, notes={}, facts_fn=gh.read, merge_fn=die, mint_fn=gh.mint,
                    revoke_fn=lambda t: (_ for _ in ()).throw(SystemExit("killed again")), sleep=lambda s: None, now=t0)
    db.rollback()
    later = t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=1)
    assert "merge_token" in [i["kind"] for i in _shown(db, now=later)]
    assert len(_intents(db)) == 1                                         # nothing revoked it: shown until expiry
    db.query(models.ControlState).delete()
    assert "merge_token" in [i["kind"] for i in _shown(db, now=later)]
    assert not any(b"ghs_" in f.read_bytes() for f in (tmp_path / "authority/host").iterdir())


def test_revoked_token_not_shown(ready):
    db, task, gh = ready
    gh.completes, gh.rc = False, 124
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
               sleep=lambda s: None, now=t0)
    later = t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=1)
    assert "merge_token" not in [i["kind"] for i in _shown(db, now=later)] and _intents(db) == []


def test_crash_mid_call_stays_open_until_github(ready):
    """No call_returned_at (the host died in the call): however long ago, a PR GitHub still shows open at the same head
    settles nothing (the request may still complete), and neither does GitHub closing it; never a new call."""
    db, task, gh = ready
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    def die(number, head, token):
        raise SystemExit("killed")
    with pytest.raises(SystemExit):
        ex.execute(db, task, facts_fn=gh.read, merge_fn=die, mint_fn=gh.mint, revoke_fn=gh.revoke,
                   sleep=lambda s: None, now=t0)
    db.rollback()
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"                     # too early: the call might still be running
    long_after = t0 + ex.STALE_IN_FLIGHT + ex.RECONCILE_WINDOW + timedelta(hours=1)
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                     sleep=lambda s: None, now=long_after)
    assert out["outcome"] in ("UNKNOWN", "UNRESOLVED") and ex.attempt_of(db, task.key)["state"] in ex.ATTEMPT_OPEN
    gh.facts["state"] = "closed"
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                     sleep=lambda s: None, now=long_after)
    assert out["outcome"] == "UNRESOLVED" and gh.calls == []


def test_revoke_hands_unrecorded_merge_to_founder(ready, monkeypatch):
    db, task, gh = ready
    gh.completes, gh.rc = False, 124
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    monkeypatch.setattr(gate, "complete", lambda *a, **k: (_ for _ in ()).throw(ValueError("eligibility refused")))
    assert _run(db, task, gh)["outcome"] == "UNRECORDED"
    assert grants.revoke_grant(db, task.key, actor=FID) is True
    assert ex.attempt_of(db, task.key)["state"] == "MERGED_UNRECORDED" and _shown(db) == []
    assert "stage-c.merge-attempt.merged_unrecorded" in _actions(db)
    from app import stage_c_worker
    assert stage_c_worker._merge_attempt_open(db, task.key) is False     # the worker's merge review takes it


def test_refusal_of_live_grant_is_shown(host, monkeypatch):
    db, task, gh = host
    _grant(db, task)
    monkeypatch.setattr(gate, "authorize", lambda *a, **k: (_ for _ in ()).throw(ValueError("merge refused: CI failed")))
    assert [o["outcome"] for o in _tick(db, gh)] == ["REFUSED"]
    item = [i for i in _shown(db) if i["kind"] == "merge_refused"][0]
    assert "CI failed" in item["why"] and gh.calls == []
    grants.revoke_grant(db, task.key, actor=FID)
    assert _shown(db) == []                                          # a revoked grant is no longer pending


def test_ingest_refusal_keeps_attempt_open(ready, monkeypatch):
    """GitHub shows the App's merge and the gate completes it, but the task record refuses it: never marked MERGED."""
    from app import stage_c_ci
    db, task, gh = ready
    _grant(db, task)
    monkeypatch.setattr(stage_c_ci, "ingest", lambda *a, **k: {"outcome": "MERGE_UNVERIFIED", "problems": ["x"]})
    out = _run(db, task, gh)
    a = ex.attempt_of(db, task.key)
    assert out["outcome"] == "UNRECORDED" and a["state"] == "IN_FLIGHT" and a["merged_on_github"] is True
    assert _shown(db)[0]["title"].endswith("merged on GitHub, not recorded") and len(gh.calls) == 1
    assert f"the PR of the merge call for {SHA[:12]} merged" in _shown(db)[0]["why"]   # perhaps at another head: not claimed


def test_pg_grant_during_call_no_deadlock():
    """The founder authorizes again while a merge call holds the locks: one lock order (task, then grant) everywhere,
    so the request waits for the call and is then refused (an attempt is open); the executor's records all land."""
    import threading
    import time as _time
    from sqlalchemy.orm import Session as _S
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        in_call, errors = threading.Event(), []
        def slow_merge(number, head, token):
            in_call.set()
            _time.sleep(1.5)
            return gh.merge(number, head, token)
        def founder_again():
            in_call.wait(10)
            with _S(engine) as other:
                other.execute(__import__("sqlalchemy").text("SET lock_timeout = '20s'"))
                t = other.scalar(select(models.Task).where(models.Task.id == task.id))
                try:
                    grants.issue_grant(other, t, SHA, SHA, founder=FID)
                except Exception as exc:  # noqa: BLE001
                    errors.append(type(exc).__name__ + ": " + str(exc)[:80])
        th = threading.Thread(target=founder_again)
        th.start()
        out = ex.execute(db, task, facts_fn=gh.read, merge_fn=slow_merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                         sleep=lambda s: None)
        th.join(30)
        assert out["outcome"] == "MERGED" and len(gh.calls) == 1
        assert len(errors) == 1 and "Deadlock" not in errors[0] and errors[0].startswith("ValueError"), errors
        assert _intents(db) == []                                          # revoked: no intent left
    finally:
        db.close()
        models.Base.metadata.drop_all(engine)
        engine.dispose()
