"""C6 merge executor: tokens left by a crash, and what may settle a merge call or free a grant."""
import secrets
from datetime import datetime, timedelta, timezone

import pytest

from app import desk, enums, merge_authority, merge_review, models, stage_c_merge_app, stage_c_merge_executor as ex, stage_c_merge_view as view, stage_c_merge_grant as grants, stage_c_merge_reader as reader, stage_c_merge_gate as gate
from tests.test_c6_merge_grant import _refused
from tests.test_founder_authorization import FID, _c, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)
from tests.test_c6_merge import (  # noqa: F401 (fixtures)
    BOT, GitHub, _actions, _drop_reviews, _grant, _grant_key, _intents, _pg_engine, _reviewed, _run, _base, _shown, _tick,
    _tokens, host, ready,
)


def test_crash_token_survives_settlement(ready, tmp_path):
    """The binding review's case: the host dies after minting; the attempt later settles or is replaced. The token may still be valid, so the Desk keeps showing it until its latest expiry, then never again."""
    db, task, gh = ready
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    def die(number, head, token):
        raise SystemExit("killed")
    with pytest.raises(SystemExit):
        ex._execute(db, task, notes={}, facts_fn=gh.read, merge_fn=die, mint_fn=gh.mint,
                    revoke_fn=lambda t: (_ for _ in ()).throw(SystemExit("killed again")), sleep=lambda s: None, now=t0)
    db.rollback()
    later = t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=5)
    ex._set_attempt(db, ex._grant_row(db, task.key, lock=True), task, state="NOT_MERGED", no_call=True, reason="x")
    db.commit()
    for record in (tmp_path / "authority/host").glob("*.called"):                                 # as if no call had been made
        record.unlink()
    assert [i["kind"] for i in _shown(db, now=later)] == ["merge_token", "merge_refused"]   # still shown after settling, with the used-up grant
    _grant(db, task, now=later)                                                          # a new grant replaces the attempt
    assert [i["kind"] for i in _shown(db, now=later)] == ["merge_token"]          # ... and it is still shown
    still = t0 + stage_c_merge_app.TOKEN_MAX_LIFETIME + timedelta(seconds=1)       # GitHub's hour may start later
    assert "merge_token" in [i["kind"] for i in _shown(db, now=still)]
    gone = stage_c_merge_app.latest_expiry(t0) + timedelta(seconds=1)
    assert "merge_token" not in [i["kind"] for i in _shown(db, now=gone)]


def test_crash_between_mint_and_spend_shown(ready):
    db, task, gh = ready
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    def mint_then_die():
        gh.mint()
        raise SystemExit("killed after GitHub minted")
    with pytest.raises(SystemExit):
        ex._execute(db, task, notes={}, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=mint_then_die,
                    revoke_fn=gh.revoke, sleep=lambda s: None, now=t0)
    db.rollback()
    assert ex.attempt_of(db, task.key) is None and len(_intents(db)) == 1                # nothing spent, intent kept
    later = t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=1)
    assert [i["kind"] for i in _shown(db, now=later)] == ["merge_token"]
    assert _shown(db, now=t0) == []                                                # not during a normal call


def test_no_token_no_intent_left(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    def refuse():
        raise stage_c_merge_app.AppAuthError("GitHub refused the App request (401/401)")
    assert _run(db, task, gh, mint=refuse)["outcome"] == "APP_AUTH_FAILED" and _intents(db) == []

    def full(*a):
        raise merge_authority.Unavailable("disk full")
    monkeypatch.setattr(merge_authority, "write_token", full)              # no record, no token
    assert _run(db, task, gh, mint=lambda: 1 / 0) == {"outcome": "NO_AUTHORITY", "reason": "merge_authority_unavailable"}


def test_timed_out_mint_stays_shown(ready):
    """The binding review of 2239b23: a token request that timed out may have minted a token we never received. Its
    intent stays (Desk warning until the latest expiry); a definite refusal clears it."""
    db, task, gh = ready
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    def timed_out():
        err = stage_c_merge_app.AppAuthError("the GitHub App token request failed (ReadTimeout)")
        err.maybe_minted = True
        raise err
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=timed_out, revoke_fn=gh.revoke,
                     sleep=lambda s: None, now=t0)
    assert out["outcome"] == "APP_AUTH_FAILED" and gh.calls == []
    (item,) = _shown(db, now=t0)                                   # at once, with the real reason
    assert item["kind"] == "merge_token" and "never received" in item["why"]
    still = t0 + stage_c_merge_app.TOKEN_MAX_LIFETIME + timedelta(seconds=1)       # GitHub's hour may start later
    assert "merge_token" in [i["kind"] for i in _shown(db, now=still)]
    gone = stage_c_merge_app.latest_expiry(t0) + timedelta(seconds=1)
    assert _shown(db, now=gone) == []


def test_warning_keeps_latest_expiry(ready):
    db, task, _ = ready
    t0 = datetime.now(timezone.utc)
    late, early = (t0 + timedelta(minutes=50)).isoformat(), (t0 + timedelta(minutes=20)).isoformat()
    ex._warn_unrevoked(db, task.key, task.id, late, "Timeout", {}, secrets.token_hex(8))
    ex._warn_unrevoked(db, task.key, task.id, early, "HTTP_500", {}, secrets.token_hex(8))                   # an earlier expiry never shortens the warning
    db.commit()
    assert [w["task"] for w in _tokens(t0 + timedelta(minutes=30))] == [task.key]


def test_failed_revoke_shown_past_github_expiry(ready):
    """GitHub's expires_at is on GitHub's clock: a token whose revocation failed stays shown past it by the margin."""
    db, task, gh = ready
    _grant(db, task)
    minted = []
    def mint():
        minted.append(gh.mint())
        return minted[-1]
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=mint, revoke_fn=lambda token: "HTTP_500",
                     sleep=lambda s: None)
    github_expiry = minted[0][1]
    assert out["outcome"] == "MERGED" and _intents(db) == []
    assert _tokens(github_expiry + timedelta(minutes=5))          # past GitHub's expiry: still shown
    assert not _tokens(github_expiry + stage_c_merge_app.VISIBILITY_MARGIN + timedelta(seconds=1))


def test_late_check_binds_the_spent_grant(ready):
    """Binding review of 1b3e3ba: the attempt is settled while this pass prepares its call and a new grant replaces it. The pass must not merge under the replacement grant, and must not
    touch the replacement's state. (The race is injected at the pre-call GitHub read, the last point outside the locks.)"""
    db, task, gh = ready
    _grant(db, task)
    reads = {"n": 0}
    def read(number):
        reads["n"] += 1
        if reads["n"] == 2:                                   # the read right before the call: the race happens here
            row = ex._grant_row(db, task.key, lock=True)
            ex._set_attempt(db, row, task, state="NOT_MERGED", no_call=True,
                            settled_at=datetime.now(timezone.utc).isoformat(), reason="another pass refused before its call")
            db.commit()
            _grant(db, task)                                  # the founder grants again; the head is back
            db.commit()
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                     sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_replaced" and gh.calls == []
    v = ex._grant_row(db, task.key).value
    assert v.get("consumed_at") is None and (v.get("attempt") or {}).get("state") is None   # the new grant: untouched
    assert ex.grant_denial(db, task, SHA) is None and _run(db, task, gh)["outcome"] == "MERGED"   # and still usable

def test_stale_settle_never_judges_newer_attempt(ready):
    """Facts read for attempt A (head moved) must not settle attempt B that replaced it meanwhile (B may have merged)."""
    db, task, gh = ready
    _grant(db, task)
    assert ex._spend(db, task, SHA, None, "acthelm-stagec-merge[bot]", "auth-a", "spend-a") is None
    db.commit()
    old = ex._ident(ex.attempt_of(db, task.key))
    row = ex._grant_row(db, task.key, lock=True)                          # A settles elsewhere; the founder grants B
    ex._set_attempt(db, row, task, state="NOT_MERGED", no_call=True, reason="x")
    db.commit()
    _grant(db, task)
    assert ex._spend(db, task, SHA, None, "acthelm-stagec-merge[bot]", "auth-b", "spend-b") is None
    db.commit()
    moved = {**gh.facts, "merged": False, "state": "open", "head_sha": "f" * 40}
    out = ex._settle(db, task, 7, SHA, moved, now=None, ident=old)
    assert out["outcome"] == "SUPERSEDED"
    a = ex.attempt_of(db, task.key)
    assert a["spend_id"] == "spend-b" and a["state"] == "IN_FLIGHT"
    closed = {**moved, "state": "closed"}
    assert ex._settle(db, task, 7, SHA, closed, now=None, ident=old)["outcome"] == "SUPERSEDED"
    assert "pr_state" not in ex.attempt_of(db, task.key)                  # nothing of A's facts lands on B
    out = ex._settle(db, task, 7, SHA, closed, now=None, ident=ex._ident(a))   # its own facts are B's, and settle nothing
    assert out["outcome"] == "UNKNOWN" and ex.attempt_of(db, task.key)["pr_state"] == "closed"


def test_stale_merged_facts_never_settle_newer(ready):
    """Facts saying 'merged', read for attempt A, are not applied to attempt B that replaced it; for B they would be."""
    db, task, gh = ready
    _grant(db, task)
    assert ex._spend(db, task, SHA, None, "acthelm-stagec-merge[bot]", "auth-a", "spend-a") is None
    db.commit()
    old = ex._ident(ex.attempt_of(db, task.key))
    row = ex._grant_row(db, task.key, lock=True)
    ex._set_attempt(db, row, task, state="NOT_MERGED", no_call=True, reason="x")
    db.commit()
    _grant(db, task)
    assert ex._spend(db, task, SHA, None, "acthelm-stagec-merge[bot]", "auth-b", "spend-b") is None
    db.commit()
    merged = {**gh.facts, "merged": True, "state": "closed", "merge_commit": "c" * 40,
              "merged_by": "acthelm-stagec-merge[bot]"}
    assert ex._settle(db, task, 7, SHA, merged, now=None, ident=old)["outcome"] == "SUPERSEDED"
    a = ex.attempt_of(db, task.key)
    assert a["spend_id"] == "spend-b" and a["state"] == "IN_FLIGHT" and not a.get("merged_on_github")
    out = ex._record(db, task, 7, SHA, merged, old)                          # evidence bound to the attempt
    b_after = ex.attempt_of(db, task.key)
    assert not out.get("authorized_by_grant") and b_after["state"] == "IN_FLIGHT" and not b_after.get("merged_on_github")


def test_pg_task_evidence_locked_through_call(monkeypatch):
    """Binding review of ec8d1d3: from the final gate re-check to the merge call, the task's approval and delivery
    evidence cannot change: another session's write to the task row is blocked until the call has returned."""
    from sqlalchemy import text
    from sqlalchemy.orm import Session as _S
    from app import stage_c_merge_gate as gate
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        real, attempts = gate.authorize, []
        def authorize(*a, **kw):
            out = real(*a, **kw)
            if len(attempts) == 1:                                 # the executor's final re-check (the 2nd call)
                with _S(engine) as other:
                    other.execute(text("SET lock_timeout = '300ms'"))
                    try:
                        other.execute(text("UPDATE tasks SET context = '{}' WHERE id = :i"), {"i": task.id})
                        other.commit()
                        attempts.append("evidence_changed")
                    except Exception:
                        other.rollback()
                        attempts.append("blocked")
            else:
                attempts.append("first_check")
            return out
        monkeypatch.setattr(gate, "authorize", authorize)
        out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                         sleep=lambda s: None)
        assert attempts[:2] == ["first_check", "blocked"] and out["outcome"] == "MERGED" and len(gh.calls) == 1
    finally:
        db.close()
        models.Base.metadata.drop_all(engine)
        engine.dispose()


# ---------------------------------------------------------------- only a merge settles a call; only "no call" frees a grant
def _lost_call(db, task, gh):
    """A merge call whose answer never came; GitHub does not show the merge (yet)."""
    gh.completes, gh.rc = False, 124
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN" and len(gh.calls) == 1


def _merge_lands(gh):
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)


def test_close_reopen_late_merge(host):
    """Closing proves nothing: the PR is closed, reopened, and the first request then completes. No grant was accepted
    anywhere in between, there was one call, and the merge is recorded against the grant that made it."""
    db, task, gh = host
    _lost_call(db, task, gh)
    for state in ("closed", "open", "closed", "open"):
        gh.facts["state"] = state
        assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"]
        _refused(db, task)
    _merge_lands(gh)
    out = _tick(db, gh)
    assert [o["outcome"] for o in out] == ["MERGED"] and out[0]["authorized_by_grant"] is True and len(gh.calls) == 1
    with pytest.raises(ValueError):
        _grant(db, task)                                                               # merged: still never a new grant


def test_move_close_restore_reopen(host):
    """The worst order: head moved, PR closed at the other head, head restored, PR reopened, then the merge lands."""
    db, task, gh = host
    _lost_call(db, task, gh)
    for change in ({"head_sha": "f" * 40}, {"state": "closed"}, {"head_sha": SHA}, {"state": "open"}):
        gh.facts.update(change)
        assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"]
        _refused(db, task)
    _merge_lands(gh)
    assert [o["outcome"] for o in _tick(db, gh)] == ["MERGED"] and len(gh.calls) == 1


UNPROVEN = (
    None, "x", {}, {"state": "IN_FLIGHT"}, {"state": "UNRESOLVED"}, {"state": "UNRESOLVED", "pr_state": "closed"},
    {"state": "MERGED"}, {"state": "MERGED_UNRECORDED"}, {"state": "NOT_MERGED"}, {"state": "NEW_STATE", "no_call": True},
    {"state": "NOT_MERGED", "no_call": "yes"})


def test_no_call_frees_the_grant(ready):
    """A refusal before the call is proven: a new grant works, and only that branch writes the proof."""
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:
            raise RuntimeError("GitHub down")
        return gh.read(number)
    ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert ex.attempt_of(db, task.key)["no_call"] is True and gh.calls == []
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "MERGED" and "no_call" not in ex.attempt_of(db, task.key)


def test_crash_points(monkeypatch, tmp_path):
    """The host stops at each step from the spend to the call, and the worker then restores the unspent row. No step leads to
    a second use of the grant. Without a call record the founder may authorize again; with one, only GitHub settles it."""
    record, record_call = merge_authority.record, merge_authority.record_call
    monkeypatch.setattr(reader, "enabled", lambda: True)
    for step in ("spent", "read", "pr", "called", "half", "task"):
        monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / step))
        (tmp_path / step / "host").mkdir(parents=True)
        _reviewed()
        db, task, facts = _ready()
        db.commit()
        gh = GitHub(facts)
        monkeypatch.setattr(stage_c_merge_app, "installation_token", gh.mint)
        monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", gh.revoke)
        live, reads, armed = _grant(db, task), [], [True]

        def stop_after(kind, number=None):
            if armed and kind == step:
                raise SystemExit(step)
            if armed and step == "half" and kind == "called-next":
                raise merge_authority.Unavailable("disk full")

        def rec(key, signature, kind):
            if kind == "called":
                stop_after("called-next")
            record(key, signature, kind)
            stop_after(kind)

        def rec_call(number, head):
            record_call(number, head)
            stop_after("pr")

        def read(number):
            reads.append(1)
            if len(reads) == 2:
                stop_after("read")
                stop_after("task")
            return gh.read(number)
        monkeypatch.setattr(merge_authority, "record", rec)
        monkeypatch.setattr(merge_authority, "record_call", rec_call)
        try:
            out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
            assert step == "half" and out["outcome"] == "REFUSED" and ex.attempt_of(db, task.key)["no_call"] is True
        except SystemExit:
            db.rollback()
        armed.clear()
        row = ex._grant_row(db, task.key)
        kept = dict(row.value)
        if step == "task":                                  # the task's own call record is enough to keep it open
            record(task.key, live["signature"], "called")
        assert (kept["consumed_at"] is None) is (step == "spent")
        row.value = live                                                               # the worker undoes the spend
        db.commit()
        assert _tick(db, gh) == [] and gh.calls == [], step
        assert "uthorize the merge again" in str(_shown(db)) or step not in ("spent", "read")
        row = ex._grant_row(db, task.key)
        row.value = kept
        db.commit()
        if step in ("spent", "read"):
            assert [o["outcome"] for o in _tick(db, gh)] == ([] if step == "spent" else ["REFUSED"]) and gh.calls == []
            _grant(db, task)
            assert [o["outcome"] for o in _tick(db, gh)] == ["MERGED"] and len(gh.calls) == 1
        else:
            assert [o["outcome"] for o in _tick(db, gh)] == ([] if step == "half" else ["UNKNOWN"])
            with pytest.raises(ValueError, match="no settled outcome" if step != "half" else "for this PR at this head"):
                _grant(db, task)
            assert gh.calls == []


def test_vanished_row(ready):
    """The worker deletes or replaces the grant row between the spend and the call, or during the call."""
    db, task, gh = ready

    def swap(value):
        db.query(models.ControlState).filter_by(key=ex.KEY_PREFIX + task.key).delete()
        if value is not None:
            db.add(models.ControlState(key=ex.KEY_PREFIX + task.key, value=value, updated_by=FID))
        db.commit()
    for other in (None, {}, "x", {"spend_id": 5}):
        live, reads = _grant(db, task), []

        def read(number):
            reads.append(1)
            if len(reads) == 2:
                swap(other)
            return gh.read(number)
        out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
        assert out["outcome"] == "REFUSED" and out["grant_spent"] and out["token_revoked"] and gh.calls == []
        swap(live)
        assert _run(db, task, gh) == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_revoked"} and gh.calls == []
    _grant(db, task)
    merge = gh.merge

    def erased(*a):
        swap(None)
        return merge(*a)
    gh.merge = erased
    out = _run(db, task, gh)
    assert out["called"] is True and out["token_revoked"] is True and merge_authority.calls() == {(7, SHA)}


def test_gone_at_settlement(ready, monkeypatch):
    """The row disappears while GitHub's merge is being recorded: the merge is still recorded."""
    db, task, gh = ready
    _grant(db, task)
    complete = gate.complete

    def erased(*a, **kw):
        db.query(models.ControlState).filter_by(key=ex.KEY_PREFIX + task.key).delete()
        return complete(*a, **kw)
    monkeypatch.setattr(gate, "complete", erased)
    assert _run(db, task, gh)["outcome"] == "MERGED"


def test_malformed_rows(host, monkeypatch, tmp_path):
    """Rows any service can write: each is shown and none stops the merge loop, the review loop or the Desk's list."""
    db, task, gh = host
    bad = models.Task(key="TASK-0001", title="t", objective="o", success_criteria="s", context={"improvement": "x"},
                      status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1)
    db.add(bad)
    db.add_all([models.ControlState(key=f"{ex.KEY_PREFIX}TASK-0001:{n}", value={"task_key": "TASK-0001"}, updated_by="worker")
                for n in range(99)])
    _grant(db, task)
    out = _tick(db, gh)                                    # the gate itself refuses while a publication is unreadable
    assert [(o["task"], o["outcome"]) for o in out] == [("TASK-0070", "REFUSED")]
    assert "TASK-0001 has unreadable" in out[0]["reason"] and "TASK-0001 has unreadable" in str(_shown(db))
    _drop_reviews(tmp_path)
    reviewers = {p: lambda packet: {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]} for p in merge_review.PROVIDERS}
    read = lambda n, h: ("e" * 40, "diff")                                                                 # noqa: E731
    assert reader.review_pass(db, reviewers, diff_fn=read, facts_fn=gh.read)["task"] == "TASK-0070"
    shown = [i["title"].split(": the merge")[0] for i in _shown(db) if i["kind"] == "merge_host"]
    assert len(shown) == reader.MAX_PROBLEMS + 2 and f"{99 - reader.MAX_PROBLEMS} more" in shown and shown[-1] == "TASK-0001"
    db.query(models.ControlState).filter(models.ControlState.key.like("%:%:%")).delete()
    db.delete(bad)
    for n, value in enumerate(({"task_key": ["x"]}, "x", {"task_key": "TASK-0070", "consumed_at": 1, "attempt": {"state": "IN_FLIGHT"}},
                               {"task_key": "TASK-0070", "last_refusal": "x"})):
        db.add(models.ControlState(key=f"{ex.KEY_PREFIX}TASK-000{n}", value=value, updated_by="worker"))
    db.commit()
    assert [o["outcome"] for o in _tick(db, gh)][-1] == "MERGED" and len(gh.calls) == 1
    assert all(f"{ex.KEY_PREFIX}TASK-000{n}" in str(_shown(db)) for n in (0, 1))
    assert desk._merge_attention(db)

    def full(*a, **k):
        raise merge_authority.Unavailable("disk full")
    monkeypatch.setattr(merge_authority, "write_state", full)                          # the recording itself does not raise
    assert reader.review_pass(db, reviewers) is None and isinstance(_tick(db, gh), list)


@pytest.mark.parametrize("change", ["objective", "rejected", "text", "empty", "task_key", "expires_at", "issued_by", "audit"])
def test_a_grant_that_cannot_be_used_is_shown(host, change):
    """Each of these ways to make a live authorization unusable is shown."""
    db, task, gh = host
    value = _grant(db, task)
    row = db.get(models.ControlState, ex.KEY_PREFIX + task.key)
    if change == "objective":
        task.objective = "something else"
    elif change == "rejected":
        merge_authority.write_review("TASK-0999", SHA, "codex", {"pr": 7, "base": "e" * 40, "head": SHA, "contract": {}, "diff": "f" * 64, "verdict": "REJECT"})
    elif change == "audit":
        db.query(models.AuditLog).filter_by(action="stage-c.merge-grant.issue").delete()
    else:
        row.value = {"text": "x", "empty": {}, "task_key": {**value, "task_key": "nope"}, "expires_at": {**value, "expires_at": "x"},
                     "issued_by": {**value, "issued_by": 5}}[change]
    db.commit()
    for _ in range(2):
        assert _tick(db, gh) == [] and gh.calls == []
        (item,) = [i for i in _shown(db) if i["kind"] in ("merge_refused", "merge_host")]
        assert ("changed after" if change == "objective" else "only a changed diff is reviewed anew" if change == "rejected" else
                "not an authorization the API issued") in item["why"]
        assert change != "rejected" or item["action"] == view.REFUSED_CHANGE


def test_a_call_record_that_failed_half_way_names_the_way_out(ready, monkeypatch):
    """The ledger names the PR and head, but no call was made: the API accepts no new grant, so none is advised."""
    db, task, gh = ready
    record = merge_authority.record

    def fails(task_key, signature, kind):
        if kind == "called":
            raise merge_authority.Unavailable("disk full")
        record(task_key, signature, kind)
    monkeypatch.setattr(merge_authority, "record", fails)
    _grant(db, task)
    _run(db, task, gh)
    assert gh.calls == [] and merge_authority.calls() == {(7, SHA)}
    (item,) = [i for i in _shown(db) if i["kind"] == "merge_refused"]
    assert item["action"] == view.CLOSE


def test_founder_merge_settles_unresolved(host):
    """Recovery 1: the founder merges the PR; the host records it, also after it was closed and reopened."""
    db, task, gh = host
    _lost_call(db, task, gh)
    gh.facts["state"] = "closed"
    _tick(db, gh)
    gh.facts.update(state="closed", merged=True, merged_by="semihbugrasezer", merge_commit=MERGE)
    assert [o["outcome"] for o in _tick(db, gh)] == ["MERGED"] and _shown(db) == []


def _late(db):
    return _shown(db, now=datetime.now(timezone.utc) + ex.STALE_IN_FLIGHT + timedelta(seconds=5))


def test_retire_closed_attempt(host):
    """Recovery 2, all in the Desk: close the PR, revoke. The task is abandoned and never accepts a grant; the host keeps
    watching, so a reopened PR and a late merge are both shown again."""
    db, task, gh = host
    _lost_call(db, task, gh)
    assert grants.revoke_grant(db, task.key, actor=FID) is True                            # PR open: revoked, not retired
    assert "retired_at" not in ex.attempt_of(db, task.key) and ex.ready_head(task) == SHA
    assert grants._retire(db, task.key, actor=FID, reason="x") is False                    # re-checked under the lock too
    gh.facts["state"] = "closed"
    _tick(db, gh)
    assert "does not prove" in _late(db)[0]["action"] and "Revoke the merge authorization" in _late(db)[0]["action"]
    assert grants.revoke_grant(db, task.key, actor=FID) is True                            # already revoked: now retires it
    a = ex.attempt_of(db, task.key)
    assert a["retired_at"] and a["state"] in ex.ATTEMPT_OPEN and _late(db) == []
    assert task.context["improvement"]["stage"] == "ABANDONED" and "stage-c.merge-attempt.retired" in _actions(db)
    with pytest.raises(ValueError):
        _grant(db, task)
    _tick(db, gh)
    assert _late(db) == []
    gh.facts["state"] = "open"
    _tick(db, gh)
    assert "reopened" in _late(db)[0]["title"]
    _merge_lands(gh)
    assert [o["outcome"] for o in _tick(db, gh)] == ["UNRECORDED"] and len(gh.calls) == 1
    assert "merged on GitHub, not recorded" in _late(db)[0]["title"] and "acknowledges" in _late(db)[0]["action"]
    assert not grants.revoke_grant(db, task.key, actor="operator:host") and _late(db)      # not a host operator's to put away
    assert grants.revoke_grant(db, task.key, actor=FID) is True and _late(db) == []        # acknowledged


def test_operator_cannot_retire(host):
    db, task, gh = host
    _lost_call(db, task, gh)
    gh.facts["state"] = "closed"
    _tick(db, gh)
    assert grants.revoke_grant(db, task.key, actor="operator:host") is True                # withdraws authority only
    assert "retired_at" not in ex.attempt_of(db, task.key) and task.context["improvement"]["stage"] == "READY_TO_MERGE"


def test_worker_defers_closed_attempt(host):
    """A closed PR with an unsettled call is still the executor's: the worker neither abandons nor judges it."""
    from app import stage_c_worker
    db, task, gh = host
    _lost_call(db, task, gh)
    gh.facts["state"] = "closed"
    _tick(db, gh)
    assert stage_c_worker._merge_attempt_open(db, task.key) is True


def test_pg_retire_waits_for_call():
    """A founder's retirement and a new grant race a merge that is landing: the locks serialize them, the merge wins,
    and neither abandons a merged task nor replaces its attempt."""
    import threading
    import time as _time
    from sqlalchemy.orm import Session as _S
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _lost_call(db, task, gh)
        gh.facts["state"] = "closed"
        ident = ex._ident(ex.attempt_of(db, task.key))
        assert ex._settle(db, task, 7, SHA, gh.read(7), now=None, ident=ident)["outcome"] == "UNKNOWN"
        ex._grant_row(db, task.key, lock=True)                                         # the executor holds both locks
        got, key, tid = {}, task.key, task.id
        def founder(name, fn):
            with _S(engine) as other:
                try:
                    got[name] = fn(other)
                except Exception as exc:  # noqa: BLE001
                    got[name] = type(exc).__name__
        ths = [threading.Thread(target=founder, args=("retire", lambda o: grants.revoke_grant(o, key, actor=FID))),
               threading.Thread(target=founder, args=("grant", lambda o: grants.issue_grant(o, o.get(models.Task, tid), SHA, SHA,
                                                                                        founder=FID)))]
        [t.start() for t in ths]
        _time.sleep(1)
        assert got == {}                                                               # both wait
        ex._set_attempt(db, ex._grant_row(db, key), task, merged_on_github=True, merge_commit=MERGE)
        db.commit()
        [t.join(20) for t in ths]
        db.expire_all()
        a = ex.attempt_of(db, key)
        assert got == {"retire": True, "grant": "ValueError"} and a["state"] == "MERGED_UNRECORDED" and "retired_at" not in a
        assert task.context["improvement"]["stage"] == "READY_TO_MERGE"                # the worker's merge review takes it
    finally:
        db.close()
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_token_guarantees_match(host, monkeypatch):
    """Read and merge tokens, same rules: a token request GitHub did not answer, and a token refused by the checks and
    not revoked, are both shown as of unverified permissions until their latest expiry, and an ordinary later warning
    does not replace them. A definite refusal shows nothing."""
    db, task, gh = host
    def failing(**attrs):
        def mint(**kw):
            err = stage_c_merge_app.AppAuthError("x")
            for k, v in attrs.items():
                setattr(err, k, v)
            raise err
        return mint
    late = datetime.now(timezone.utc) + timedelta(minutes=70)
    refused = failing(unrevoked={"failure": "HTTP_500", "expires_by": late.isoformat()})
    def titles():
        db.commit()
        return sorted(i["title"] for i in _shown(db, now=late - timedelta(minutes=2)))
    monkeypatch.setattr(stage_c_merge_app, "installation_token", failing())
    ex.tick(db)
    assert titles() == []                                                              # definite refusal: nothing exists
    monkeypatch.setattr(stage_c_merge_app, "installation_token", failing(maybe_minted=True))
    ex._heartbeat(None, github_read_at=None)
    ex.tick(db)                                                                        # the idle check's path
    (item,) = _shown(db)
    assert "unverified" in item["title"] and "not answered" in item["why"] and "may be able to write" in item["why"]
    seen = []
    with pytest.raises(RuntimeError):
        ex.read_facts(7, on_unrevoked=lambda *a: seen.append(a))
    assert len(seen) == 1 and seen[0][2] is False and "not answered" in seen[0][1]     # the per-read path
    for token in merge_authority.tokens():
        merge_authority.drop_token(token)
    _grant(db, task)
    assert _run(db, task, gh, mint=refused)["outcome"] == "APP_AUTH_FAILED"
    ex._warn_unrevoked(db, task.key, task.id, (late + timedelta(minutes=1)).isoformat(), "Timeout", {}, secrets.token_hex(8))
    assert titles() == [f"{task.key}: merge token may be unrevoked",
                        f"{task.key}: merge token of unverified permissions may be unrevoked"]
    assert _shown(db, now=late + timedelta(minutes=2)) == []


def test_a_missing_call_is_settled_under_the_ledgers_lock_and_its_spend_ends(host, monkeypatch):
    """The host stopped between the spend and the call. While a call could be under way nothing is settled; then the spend can
    never reach one."""
    db, task, gh = host
    signature = _grant(db, task)["signature"]

    def stop(number):
        raise SystemExit("stopped")
    with monkeypatch.context() as m:
        m.setattr(ex, "_paused", lambda db: None)
        reads = []
        with pytest.raises(SystemExit):
            ex.execute(db, task, facts_fn=lambda n: gh.read(n) if not reads and not reads.append(1) else stop(n), merge_fn=gh.merge,
                       mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
        db.rollback()
    real = merge_authority.lock
    with monkeypatch.context() as m, real():
        m.setattr(merge_authority, "lock", lambda *a: real(0.1))
        assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"] and ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"
    assert (signature, "void") not in merge_authority.records(task.key)
    assert [o["outcome"] for o in _tick(db, gh)] == ["REFUSED"] and gh.calls == []
    assert ex.attempt_of(db, task.key)["no_call"] is True and (signature, "void") in merge_authority.records(task.key)


def test_one_pass_makes_one_merge_call(host, monkeypatch):
    db, task, _ = host
    db.add(models.Task(key="TASK-0071", title="t", success_criteria="s", context={**task.context}, status=enums.TaskStatus.REVIEW,
                       priority=enums.Priority.P1))
    for key in ("TASK-0070", "TASK-0071"):
        db.add(models.ControlState(key=ex.KEY_PREFIX + key, value={"task_key": key}, updated_by=FID))
    db.commit()
    monkeypatch.setattr(ex, "grant_denial", lambda *a, **k: None)
    asked = []
    monkeypatch.setattr(ex, "execute", lambda db, task, **kw: asked.append(task.key) or {"outcome": "UNKNOWN", "called": True})
    ex.tick(db, facts_fn=lambda n: {})
    assert asked == ["TASK-0070"]


def test_the_worker_republishes_nothing_beside_an_open_attempt(host):
    from app import stage_c_worker
    db, task, gh = host
    _lost_call(db, task, gh)
    task.status, task.error = enums.TaskStatus.BLOCKED, "x"
    db.commit()
    assert stage_c_worker.blocked_published(db, task) is False
    row = ex._grant_row(db, task.key)
    row.value = {**row.value, "attempt": {**row.value["attempt"], "state": "NOT_MERGED"}}
    db.commit()
    assert stage_c_worker.blocked_published(db, task) is True
