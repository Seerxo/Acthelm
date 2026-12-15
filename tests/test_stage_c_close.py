"""G3: a production-closed delivery is closed safely on Stage C: reconcile first, never over an unresolved external write,
idempotent, bounded, visible. Production's founder still sets DONE/CANCELLED; nothing here adds authority."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import enums, models, stage_c_ci, stage_c_close as sc, stage_c_handoff as h, stage_c_merge_gate as gate
from tests.test_acceptance_9 import ASSERT, GitHub, MERGE, Journey, _ready, _to_delivery, j  # noqa: F401
from tests.test_b5 import w  # noqa: F401
from tests.test_stage_c_merge_executor import _audits, _grant, _run

NOW = datetime.now(timezone.utc)


def tick(j, facts_fn=None, lookup_fn=None, now=None, **kw):
    with j.w.on("sc"), Session(j.w.sc) as s:
        return sc.tick(s, facts_fn=facts_fn, lookup_fn=lookup_fn, now=now or datetime.now(timezone.utc), **kw)


def close_row(j):
    with Session(j.w.sc) as s:
        row = s.get(models.ControlState, sc.KEY_PREFIX + j.rel["id"])
        return dict(row.value) if row is not None else None


def sc_task(j):
    with Session(j.w.sc) as s:
        t = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        return t.status, t.error


def merged(j):
    """Through the C6 executor: grant, merge, recorded MERGED."""
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, None)["outcome"] == "MERGED"
    return commit, gh


# ------------------------------------------------------------------------------------------------ the happy path
def test_merged_delivery_closed_done(j):
    commit, gh = merged(j)
    j.close(j.keys[0], "DONE")                                         # the founder's close; the withdrawal reached Stage C
    assert tick(j, gh.facts) == [{"task": j.imp.key, "outcome": sc.CLOSED, "status": "DONE"}]
    row = close_row(j)
    assert row["state"] == sc.CLOSED and row["outcome"] == "DONE" and row["facts"]["merged"] is True
    assert row["facts"]["merge_commit"] == MERGE and row["facts"]["merge_after_authority"] is False
    assert sc_task(j)[0] == enums.TaskStatus.DONE
    assert [a.after["status"] for a in _audits(j, "handoff.import_closed")] == ["DONE"]
    # production: one final read of Stage C's report, then the Desk shows the closed delivery with the merge facts
    with j.w.on("prod"), Session(j.w.prod) as s:
        assert sc.final_fetch(s, j.w.transport)[0]["outcome"] == "DONE"
    with j.w.on("prod"):
        row = next(x for x in j.w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"] if x["key"] == j.keys[0])
    assert row["handoff"]["final_fetch"]["state"] == "DONE" and row["handoff"]["close_state"] == "CLOSED"
    closure = row["handoff"]["snapshot"]["closure"]
    assert closure["state"] == "CLOSED" and closure["merged"] is True and closure["merge_commit"] == MERGE


def test_unmerged_delivery_closed_cancelled(j):
    _to_delivery(j)
    j.close(j.keys[0], "CANCELLED")
    out = tick(j, None)
    assert out == [{"task": j.imp.key, "outcome": sc.CLOSED, "status": "CANCELLED"}]
    assert close_row(j)["facts"]["merged"] is False and sc_task(j)[0] == enums.TaskStatus.CANCELLED


def test_closing_idempotent(j):
    commit, gh = merged(j)
    j.close(j.keys[0], "DONE")
    assert tick(j, gh.facts)[0]["outcome"] == sc.CLOSED
    before = (close_row(j), len(_audits(j, "handoff.import_closed")))
    assert tick(j, gh.facts) == [] and (close_row(j), len(_audits(j, "handoff.import_closed"))) == before


def test_closed_import_attempt_changes_nothing(j):
    commit, gh = merged(j)
    j.close(j.keys[0], "DONE")
    assert tick(j, gh.facts)[0]["outcome"] == sc.CLOSED
    before = (close_row(j), len(_audits(j, "handoff.import_closed")))
    with j.w.on("sc"), Session(j.w.sc) as s:                             # called directly, past the tick's own skip
        assert sc._attempt(s, j.rel["id"], {"task_key": j.imp.key}, facts_fn=gh.facts, lookup_fn=None,
                           now=datetime.now(timezone.utc))["outcome"] == "ALREADY_CLOSED"
    assert (close_row(j), len(_audits(j, "handoff.import_closed"))) == before


def test_close_needs_withdrawal_and_receiver(j, monkeypatch):
    _to_delivery(j)
    assert tick(j) == [] and close_row(j) is None                      # production has not closed it: no withdrawal
    j.close(j.keys[0], "CANCELLED")
    with j.w.on("sc", **{h.RECEIVER_FLAG: None}), Session(j.w.sc) as s:
        assert sc.tick(s) == []                                         # receiver off: the tick does nothing


# ------------------------------------------------------------------------------------------------ reconcile first
def unknown(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit, merge_result="timeout")
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "UNKNOWN"
    return commit, gh


def test_close_never_goes_over_unknown_merge(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    boom = lambda number: (_ for _ in ()).throw(RuntimeError("github unreachable"))   # noqa: E731
    out = tick(j, boom)
    assert out == [{"task": j.imp.key, "outcome": sc.WAITING, "reason": "merge_unknown"}]
    row = close_row(j)
    assert row["state"] == sc.WAITING and row["reason"] == "merge_unknown" and row["attempts"] == 1 and row["next_check_at"]
    assert sc_task(j)[0] == enums.TaskStatus.REVIEW and _audits(j, "handoff.import_closed") == []   # nothing was closed
    assert [a.after["state"] for a in _audits(j, "handoff.close_waiting")] == [sc.WAITING]
    assert tick(j, boom) == []                                          # not due yet: bounded, no hammering
    assert tick(j, boom, now=datetime.now(timezone.utc) + timedelta(minutes=1))[0]["outcome"] == sc.WAITING
    assert len(_audits(j, "handoff.close_waiting")) == 1                # one audit row per change, never per tick
    with j.w.on("sc"):
        state = j.w.client().get("/stage-c/state", headers=ASSERT).json()
    assert state["closures"] == [{"task": j.imp.key, "state": sc.WAITING, "reason": "merge_unknown", "attempts": 2}]


def test_pr_recorded_before_close_merge(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    gh.merged = True                                                    # GitHub completed the merge the call timed out on
    out = tick(j, gh.facts)
    assert out[0]["outcome"] == sc.WAITING and out[0]["reason"] == "merge_not_recorded"   # merged, not yet recorded: reconcile
    assert [a.after["merged"] for a in _audits(j, "handoff.close_pr_observed")] == [True]  # the facts were recorded first
    with j.w.on("sc"), Session(j.w.sc) as s:                            # the existing reconcile records the merge
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        policy = gate._policy()
        from app import repo_guardian_github
        _, contexts = repo_guardian_github.merge_statuses(policy)
        rec = stage_c_ci.ingest(s, task, gh.facts(999), repository=gate.REPOSITORY, tracked_branch="main",
                                founder_login="stagec-merger", required_statuses=contexts, head_repository=j.fork)
        s.commit()
    assert rec["outcome"] in ("MERGED", "MERGE_UNVERIFIED")
    out = tick(j, gh.facts, now=datetime.now(timezone.utc) + timedelta(minutes=2))
    assert out[0]["outcome"] in (sc.CLOSED, sc.WAITING)
    ids = [a.id for a in _audits(j, "handoff.close_pr_observed")]
    closed = _audits(j, "handoff.import_closed")
    assert not closed or max(ids) < closed[0].id                         # observation first, close second


def test_open_pr_at_close_resolved_fact(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    later = datetime.now(timezone.utc) + sc.MERGE_SETTLE
    out = tick(j, gh.facts, now=later)                                   # GitHub says: still open, not merged, long after
    assert out == [{"task": j.imp.key, "outcome": sc.CLOSED, "status": "CANCELLED"}]
    assert close_row(j)["facts"]["pr_open_at_close"] is True and close_row(j)["facts"]["merged"] is False


def test_open_pr_too_soon_waits(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    assert tick(j, gh.facts) == [{"task": j.imp.key, "outcome": sc.WAITING, "reason": "merge_unknown"}]
    assert close_row(j)["facts"] == {}                                   # nothing is stated as "not merged" while waiting
    gh.merged = True                                                     # the timed-out call completes after that read
    out = tick(j, gh.facts, now=datetime.now(timezone.utc) + sc.MERGE_SETTLE)
    assert out[0]["reason"] == "merge_not_recorded" and _audits(j, "handoff.import_closed") == []


def test_closed_unmerged_pr_resolves(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    out = tick(j, lambda number: {**gh.facts(number), "state": "closed"})
    assert out[0]["outcome"] == sc.CLOSED and close_row(j)["facts"]["pr_open_at_close"] is False


def test_open_pr_never_sticks_the_close(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    now, n = datetime.now(timezone.utc), 0
    while tick(j, gh.facts, now=now)[0]["outcome"] == sc.WAITING:        # every read exactly when it is due
        now, n = h._utc(close_row(j)["next_check_at"]), n + 1
    assert close_row(j)["state"] == sc.CLOSED and n < sc.MAX_ATTEMPTS / 2


def test_run_going_blocks_close(j):
    _to_delivery(j)
    with Session(j.w.sc) as s:
        s.add(models.AgentRun(task_id=j.imp.id, provider="claude", status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True}))
        s.commit()
    j.close(j.keys[0], "CANCELLED")
    assert tick(j)[0] == {"task": j.imp.key, "outcome": sc.WAITING, "reason": "run_in_progress"}
    assert _audits(j, "handoff.import_closed") == []


def test_unknown_publication_waits_for_lookup(j):
    _to_delivery(j)
    with Session(j.w.sc) as s:
        t = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        t.error = "PR_FAILED"
        s.commit()
    j.close(j.keys[0], "CANCELLED")
    assert tick(j)[0]["reason"] == "publication_unknown"
    out = tick(j, lookup_fn=lambda branch: {"state": "absent"}, now=datetime.now(timezone.utc) + timedelta(minutes=1))
    assert out[0]["outcome"] == sc.CLOSED


# ------------------------------------------------------------------------------------------------ bounded and visible
def test_retries_bounded_then_close_blocked(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    boom = lambda number: (_ for _ in ()).throw(RuntimeError("down"))   # noqa: E731
    t = datetime.now(timezone.utc)
    for i in range(sc.MAX_ATTEMPTS):
        tick(j, boom, now=t + timedelta(hours=i))
    row = close_row(j)
    assert row["state"] == sc.BLOCKED and row["attempts"] == sc.MAX_ATTEMPTS and row["reason"] == "merge_unknown"
    assert tick(j, boom, now=t + timedelta(days=3)) == []               # stopped: no endless retry
    assert [a.after["state"] for a in _audits(j, "handoff.close_blocked")] == [sc.BLOCKED]
    with j.w.on("sc"):
        assert j.w.client().get("/stage-c/state", headers=ASSERT).json()["closures"][0]["state"] == sc.BLOCKED
        assert j.w.client().post(f"/tasks/{j.imp.key}/close-retry", headers=ASSERT).json() == {"retried": True}
    assert close_row(j)["state"] == sc.WAITING and close_row(j)["attempts"] == 0
    gh.merged = True
    assert tick(j, gh.facts, now=t + timedelta(days=4))[0]["reason"] == "merge_not_recorded"


@pytest.mark.parametrize("who", ["admin", "desk", "operator"])
def test_only_founder_can_retry_blocked_close(j, who):
    _to_delivery(j)
    host = "127.0.0.1" if who == "operator" else "172.18.0.5"
    headers = {"admin": {"authorization": "Bearer " + "a" * 40}, "desk": {"authorization": "Bearer " + "d" * 40}}.get(who, {})
    with j.w.on("sc"):
        r = j.w.client(host="api.example.invalid", peer=host).post(f"/tasks/{j.imp.key}/close-retry", headers=headers)
    assert r.status_code in (401, 403)


def test_retry_refuses_non_founder_actor(j):
    _to_delivery(j)
    with j.w.on("sc"), Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        with pytest.raises(PermissionError):
            sc.retry(s, task, actor="admin")


def test_state_survives_restart(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")
    boom = lambda number: (_ for _ in ()).throw(RuntimeError("down"))   # noqa: E731
    tick(j, boom)
    first = close_row(j)
    for _ in range(2):                                                    # new sessions each time: nothing lives in memory
        tick(j, boom)
    assert close_row(j) == first and first["attempts"] == 1               # the schedule is in the database
    assert tick(j, gh.facts, now=datetime.now(timezone.utc) + timedelta(minutes=2))[0]["outcome"] in (sc.CLOSED, sc.WAITING)


# ------------------------------------------------------------------------------------------------ production's final read
def test_production_reads_until_closed_pending(j, monkeypatch):
    commit, gh = unknown(j, monkeypatch)
    j.close(j.keys[0], "CANCELLED")                                           # Stage C never closes (waiting)
    t = datetime.now(timezone.utc)
    for i in range(sc.FINAL_FETCH_ATTEMPTS):
        with j.w.on("prod"), Session(j.w.prod) as s:
            sc.final_fetch(s, j.w.transport, now=t + timedelta(hours=i))
    with j.w.on("prod"):
        row = next(x for x in j.w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"] if x["key"] == j.keys[0])
    assert row["handoff"]["final_fetch"] == {"state": "STAGE_C_CLOSE_PENDING", "attempts": sc.FINAL_FETCH_ATTEMPTS}
    with j.w.on("prod"), Session(j.w.prod) as s:
        assert sc.final_fetch(s, j.w.transport, now=t + timedelta(days=9)) == []   # stated, then stops


def test_done_refused_without_verified_merge(j, monkeypatch):
    unknown(j, monkeypatch)

    with pytest.raises(
        AssertionError,
        match="DONE needs production to verify the merge",
    ):
        j.close(j.keys[0], "DONE")

    assert close_row(j) is None
    assert sc_task(j)[0] == enums.TaskStatus.REVIEW
    assert _audits(j, "handoff.import_closed") == []
