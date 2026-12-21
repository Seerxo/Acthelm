"""C6 merge executor: it merges a READY_TO_MERGE Stage C PR only under a live founder merge grant for that exact head,
through the existing merge gate, with a short-lived App token that is revoked on every path; off by default."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import enums, models, stage_c_merge_app, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (autouse)

BOT = "acthelm-stagec-merge[bot]"
FUTURE = datetime.now(timezone.utc) + timedelta(minutes=50)


class GitHub:
    """Live PR facts as the gate reads them; a merge call flips them to merged by `merger`."""

    def __init__(self, facts, merger=BOT, rc=0, completes=True):
        self.facts, self.merger, self.rc, self.completes = dict(facts), merger, rc, completes
        self.calls, self.revoked = [], []

    def read(self, number):
        assert number == 7
        return dict(self.facts)

    def merge(self, number, head, token):
        self.calls.append((number, head, token))
        if self.completes:
            self.facts.update(state="closed", merged=True, merged_by=self.merger, merge_commit=MERGE)
        return self.rc, "merge call finished"

    def mint(self):
        return "ghs_one_merge_token", FUTURE, BOT

    def revoke(self, token):
        self.revoked.append(token)
        return None


@pytest.fixture
def ready():
    db, task, facts = _ready()
    db.commit()                                       # issue_grant re-reads the task under its row lock
    return db, task, GitHub(facts)


def _run(db, task, gh, mint=None):
    return ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=mint or gh.mint, revoke_fn=gh.revoke,
                      sleep=lambda s: None)


def _grant(db, task, **kw):
    return ex.issue_grant(db, task, SHA, SHA, founder=FID, **kw)


def _actions(db):
    return [a.action for a in db.scalars(select(models.AuditLog).order_by(models.AuditLog.id))]


def test_founder_grant_merges_exactly_that_head_once_and_revokes_the_token(ready):
    db, task, gh = ready
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "MERGED" and out["merge_commit"] == MERGE and out["token_revoked"] is True
    assert gh.calls == [(7, SHA, "ghs_one_merge_token")] and gh.revoked == ["ghs_one_merge_token"]
    done = [a for a in db.scalars(select(models.AuditLog)) if a.action == "improvement.merge_completed"]
    assert len(done) == 1 and done[0].after["merged_by"] == BOT
    assert "stage-c.merge-grant.consume" in _actions(db)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_consumed"       # spent once: never a second merge call


def test_no_grant_no_merge(ready):
    db, task, gh = ready
    assert _run(db, task, gh) == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_missing"}
    assert gh.calls == []


@pytest.mark.parametrize("case", ["other-head", "revoked", "expired", "forged-issuer"])
def test_a_grant_that_does_not_stand_never_merges(ready, case):
    db, task, gh = ready
    if case == "expired":
        _grant(db, task, now=datetime.now(timezone.utc) - timedelta(hours=1))
    else:
        _grant(db, task)
    row = db.get(models.ControlState, ex.KEY_PREFIX + task.key)
    if case == "other-head":
        row.value = {**row.value, "head_sha": "c" * 40}
    elif case == "forged-issuer":                     # a row edited to name someone else than the audited founder
        row.value = {**row.value, "issued_by": "founder:access:intruder@example.com"}
    elif case == "revoked":
        assert ex.revoke_grant(db, task.key, actor=FID) is True
    db.commit()
    out = _run(db, task, gh)
    assert out["outcome"] == "NO_AUTHORITY" and gh.calls == []


def test_only_the_verified_founder_issues_a_grant_for_the_ready_head_typed_twice(ready):
    db, task, _ = ready
    with pytest.raises(PermissionError):
        ex.issue_grant(db, task, SHA, SHA, founder="operator:local")
    for head, typed, ttl in ((SHA, "c" * 40, 15), ("c" * 40, "c" * 40, 15), (SHA, SHA, 31)):
        with pytest.raises(ValueError):
            ex.issue_grant(db, task, head, typed, founder=FID, ttl=timedelta(minutes=ttl))
    assert db.get(models.ControlState, ex.KEY_PREFIX + task.key) is None


def test_the_gate_decides_before_the_grant_is_spent(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)

    def refuse(*a, **k):
        raise ValueError("merge refused: no independent review")
    monkeypatch.setattr(gate, "authorize", refuse)
    out = _run(db, task, gh)
    assert out["outcome"] == "REFUSED" and gh.calls == []
    assert ex.grant_denial(db, task, SHA) is None                       # still unspent


def test_an_app_auth_failure_never_spends_the_grant(ready):
    db, task, gh = ready
    _grant(db, task)

    def broken():
        raise stage_c_merge_app.AppAuthError("the merge App is not configured")
    out = _run(db, task, gh, mint=broken)
    assert out["outcome"] == "APP_AUTH_FAILED" and gh.calls == [] and ex.grant_denial(db, task, SHA) is None


def test_a_timed_out_call_is_unknown_never_recorded(ready):
    db, task, _ = ready
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "UNKNOWN" and gh.revoked == ["ghs_one_merge_token"]
    assert "improvement.merge_completed" not in _actions(db)


def test_a_merge_by_anyone_else_is_never_recorded_as_authorized(ready):
    db, task, _ = ready
    gh = GitHub(_ready()[2], merger="someone-else")
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNRECORDED"
    assert "improvement.merge_completed" not in _actions(db)


def test_the_app_login_counts_as_merger_only_on_the_executor_path(ready):
    """scripts/merge-pr and every other caller of complete still require the founder's own merge."""
    db, task, gh = ready
    receipt = gate.authorize(db, task, 7, SHA, gh.facts)
    merged = {**gh.facts, "state": "closed", "merged": True, "merged_by": BOT, "merge_commit": MERGE}
    with pytest.raises(ValueError):
        gate.complete(db, task, 7, SHA, receipt["authorization_id"], merged)


def test_disabled_by_default(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    for k in (ex.FLAG, *("STAGE_C_MERGE_APP_ID", "STAGE_C_MERGE_APP_INSTALLATION_ID", "STAGE_C_MERGE_APP_KEY_FILE")):
        monkeypatch.delenv(k, raising=False)
    assert ex.enabled() is False and ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge) == [] and gh.calls == []
    monkeypatch.setenv(ex.FLAG, "true")
    assert ex.enabled() is False                                         # the flag alone is not a credential


def test_the_merge_call_gets_only_the_token_and_is_bounded(monkeypatch):
    seen = {}

    def run(cmd, **kw):
        seen.update(cmd=cmd, env=kw["env"])
        return type("R", (), {"returncode": 0})()
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    monkeypatch.setenv("STAGE_C_MERGE_APP_KEY_FILE", "/run/secrets/stage-c-merge-app.pem")
    assert ex.gh_merge(7, SHA, "ghs_tok", run=run)[0] == 0
    assert seen["cmd"][:4] == ["timeout", "-k", "2", "30"] and "--match-head-commit" in seen["cmd"] and SHA in seen["cmd"]
    assert seen["env"]["GH_TOKEN"] == "ghs_tok"
    assert not any("secret" in v or "pem" in v for k, v in seen["env"].items() if k != "GH_TOKEN")


@pytest.mark.parametrize("label,headers,host", CALLERS)
def test_only_the_founder_reaches_the_merge_route(env, label, headers, host):   # noqa: F811
    r = _c(host=host).post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=headers)
    assert r.status_code in (401, 403), label


def test_the_founder_is_refused_for_a_task_that_is_not_ready(env):   # noqa: F811
    r = _founder().post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=ASSERT)
    assert r.status_code == 422


def test_the_founder_revokes_through_the_api_and_is_told_the_attempt_state(env):   # noqa: F811
    r = _founder().post("/tasks/TASK-0045/merge/revoke", headers=ASSERT)
    assert r.status_code == 200 and r.json() == {"revoked": False, "attempt": None}


@pytest.mark.parametrize("label,headers,host", [c for c in CALLERS if c[0] in ("anonymous", "desk token")])
def test_an_anonymous_or_desk_token_caller_cannot_revoke(env, label, headers, host):   # noqa: F811
    r = _c(host=host).post("/tasks/TASK-0045/merge/revoke", headers=headers)
    assert r.status_code in (401, 403), label


@pytest.fixture
def host(ready, monkeypatch):
    """The merge host's tick with the App calls replaced by the fake GitHub."""
    db, task, gh = ready
    monkeypatch.setattr(ex, "enabled", lambda: True)
    monkeypatch.setattr(stage_c_merge_app, "installation_token", gh.mint)
    monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", gh.revoke)
    return db, task, gh


def _tick(db, gh):
    return ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge)


def test_a_revocation_after_the_grant_is_spent_still_stops_the_merge_call(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:                                   # the last re-check, after the spend: the founder revokes
            ex.revoke_grant(db, task.key, actor=FID)
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_revoked" and out["grant_spent"] is True
    assert gh.calls == [] and gh.revoked == ["ghs_one_merge_token"]


def test_a_grant_that_expires_after_it_is_spent_never_reaches_the_merge_call(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:                                   # time passes past the expiry between spend and call
            row = db.get(models.ControlState, ex.KEY_PREFIX + task.key)
            row.value = {**row.value, "expires_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()}
            db.commit()
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_expired" and gh.calls == []


def test_an_unknown_merge_that_github_completes_later_is_recorded_by_the_host_without_a_second_call(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN" and len(gh.calls) == 1
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)   # GitHub finished it after all
    out = _tick(db, gh)
    assert [o["outcome"] for o in out] == ["MERGED"] and len(gh.calls) == 1             # recorded, never merged again
    assert "improvement.merge_completed" in _actions(db)


def test_an_unknown_merge_that_never_happened_is_never_retried_by_the_host(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    out = _tick(db, gh)
    assert [o["outcome"] for o in out] == ["UNKNOWN"] and len(gh.calls) == 1           # read again, never called again
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"


def test_a_grant_that_cannot_merge_never_holds_up_a_valid_one(host):
    db, task, gh = host
    other = models.Task(key="TASK-0069", title="old", success_criteria="s", status=enums.TaskStatus.REVIEW,
                        priority=enums.Priority.P1)
    db.add(other)
    db.add(models.ControlState(key=ex.KEY_PREFIX + "TASK-0069", updated_by=FID,       # sorts first; not ready, no audit
                               value={"task_key": "TASK-0069", "head_sha": SHA, "consumed_at": None}))
    db.commit()
    _grant(db, task)
    out = _tick(db, gh)
    assert [(o["task"], o["outcome"]) for o in out] == [("TASK-0070", "MERGED")] and len(gh.calls) == 1


def test_an_expired_grant_is_skipped_without_a_call(host):
    db, task, gh = host
    _grant(db, task, now=datetime.now(timezone.utc) - timedelta(hours=1))
    assert _tick(db, gh) == [] and gh.calls == []


# ---------------------------------------------------------------- durable attempts, fault injection, Desk visibility
def test_a_crash_during_the_merge_call_leaves_a_durable_attempt_the_host_settles_from_github(host):
    db, task, _ = host
    gh = GitHub(_ready()[2])
    _grant(db, task)
    def crash(number, head, token):
        gh.calls.append((number, head, token))
        gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)  # GitHub merged it...
        raise SystemExit("process killed")                                               # ...and the process died
    with pytest.raises(SystemExit):
        ex.execute(db, task, facts_fn=gh.read, merge_fn=crash, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT" and gh.revoked == ["ghs_one_merge_token"]
    out = _tick(db, gh)
    assert [o["outcome"] for o in out] == ["MERGED"] and out[0]["authorized_by_grant"] is True and len(gh.calls) == 1
    assert ex.attempt_of(db, task.key)["state"] == "MERGED"


def test_an_unreadable_pr_after_the_call_is_unknown_and_reconciled_later(host):
    db, task, _ = host
    gh = GitHub(_ready()[2])
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) >= 3:                                   # every read after the call fails
            raise RuntimeError("GitHub unavailable")
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "UNKNOWN" and ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"
    assert "improvement.merge_completed" not in _actions(db)
    assert [o["outcome"] for o in _tick(db, gh)] == ["MERGED"] and len(gh.calls) == 1


def test_an_app_merge_without_a_spent_grant_is_never_recorded_as_authorized(ready):
    db, task, _ = ready
    gh = GitHub({**_ready()[2], "state": "closed", "merged": True, "merged_by": BOT, "merge_commit": MERGE})
    _grant(db, task)                                          # a live, UNSPENT grant is not evidence of this merge
    out = _run(db, task, gh)
    assert out["outcome"] == "UNRECORDED" and gh.calls == []
    assert "improvement.merge_completed" not in _actions(db)


def test_an_attempt_github_cannot_settle_becomes_unresolved_is_shown_blocks_a_new_grant_and_still_settles(host):
    """GitHub unreadable for the whole window after a timed-out call: UNRESOLVED (shown, never retried, no new grant);
    the host keeps reading, and a merge GitHub later shows (e.g. the founder's own) settles and records it."""
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    down = {"on": False}
    def read(number):
        if down["on"]:
            raise RuntimeError("GitHub unavailable")
        return gh.read(number)
    def merge(number, head, token):
        down["on"] = True                                     # from the call on, GitHub cannot be read
        return gh.merge(number, head, token)
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    assert ex.execute(db, task, facts_fn=read, merge_fn=merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                      sleep=lambda s: None, now=t0)["outcome"] == "UNKNOWN"
    assert ex.attention(db, now=t0) == []                                              # still within one bounded call
    assert [a["kind"] for a in ex.attention(db, now=t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=1))] == ["merge_outcome"]
    late = t0 + ex.RECONCILE_WINDOW + timedelta(minutes=1)
    assert [o["outcome"] for o in ex.tick(db, facts_fn=read, merge_fn=merge, now=late)] == ["UNRESOLVED"]
    assert ex.attempt_of(db, task.key)["state"] == "UNRESOLVED" and len(gh.calls) == 1
    assert "unresolved" in ex.attention(db)[0]["title"]
    with pytest.raises(ValueError, match="no settled outcome"):
        _grant(db, task)                                                               # never overwrites the evidence
    down["on"] = False
    gh.facts.update(state="closed", merged=True, merged_by="semihbugrasezer", merge_commit=MERGE)  # founder merged it
    out = ex.tick(db, facts_fn=read, merge_fn=merge, now=late)                         # UNRESOLVED is still reconciled
    assert [o["outcome"] for o in out] == ["MERGED"] and len(gh.calls) == 1 and ex.attention(db) == []


def test_a_timed_out_call_github_still_shows_open_long_after_settles_not_merged_and_frees_the_task(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    assert ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                      sleep=lambda s: None, now=t0)["outcome"] == "UNKNOWN"
    assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"]                        # too early to settle
    out = ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=5))
    assert [o["outcome"] for o in out] == ["NOT_MERGED"] and len(gh.calls) == 1
    _grant(db, task)                                                                   # a new grant is accepted again


def test_an_exit_code_alone_never_settles_an_attempt(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=1, completes=False)                                   # gh failed, e.g. a lost response
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "UNKNOWN" and ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"


def test_a_moved_head_settles_the_attempt_not_merged(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    gh.facts["head_sha"] = "f" * 40                                                    # the branch was pushed again
    assert [o["outcome"] for o in _tick(db, gh)] == ["NOT_MERGED"]


def test_a_failed_token_revocation_and_an_unsettled_merge_reach_the_desk_attention_queue(host):
    from app import desk
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    gh.revoke = lambda token: "HTTP_500"
    t0 = datetime.now(timezone.utc) - ex.STALE_IN_FLIGHT - timedelta(minutes=1)
    _grant(db, task, now=t0)
    ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None,
               now=t0)
    items = desk.needs_you([], [], [], {}, None, False, merge_attention=desk._merge_attention(db))
    kinds = {i["evidence"]: i for i in items if i["evidence"] in ("merge_token", "merge_outcome")}
    assert set(kinds) == {"merge_token", "merge_outcome"}
    assert all(i["kind"] == "SECURITY" and i["level"] == "critical" and i["target"] == {"page": "tasks", "key": task.key}
               for i in kinds.values())


def test_a_refusal_after_the_spend_settles_the_attempt_as_not_merged_without_a_call(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:
            ex.revoke_grant(db, task.key, actor=FID)
        return gh.read(number)
    ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED" and gh.calls == [] and ex.attention(db) == []


def _pg_engine():
    import os
    from sqlalchemy import create_engine
    from sqlalchemy.engine import make_url
    url = os.environ.get("EXTERNAL_RELEASE_TEST_DATABASE_URL")
    if not url:
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI requires the disposable PostgreSQL URL; skipping is forbidden")
        pytest.skip("disposable PostgreSQL URL not supplied")
    if make_url(url).database != "company_external_release_test":
        pytest.fail("Only the disposable external-release test database is allowed")
    engine = create_engine(url, pool_size=4)
    models.Base.metadata.drop_all(engine)
    return engine


def test_postgres_a_revocation_during_the_merge_call_waits_for_it_then_lands():
    """Revocation and the merge call serialize on the grant row: a revoke issued during the call waits for it (the call
    is bounded), then lands. The call's outcome is GitHub's (here: merged) and is recorded from the durable attempt."""
    import threading
    import time as _time
    from sqlalchemy.orm import Session as _S
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        in_call, timeline = threading.Event(), []
        def slow_merge(number, head, token):
            in_call.set()
            _time.sleep(1.5)
            timeline.append("merge_returned")
            return gh.merge(number, head, token)
        def revoke():
            in_call.wait(10)
            with _S(engine) as other:
                ex.revoke_grant(other, task.key, actor=FID)
            timeline.append("revoke_committed")
        t = threading.Thread(target=revoke)
        t.start()
        out = ex.execute(db, task, facts_fn=gh.read, merge_fn=slow_merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                         sleep=lambda s: None)
        t.join(20)
        assert timeline == ["merge_returned", "revoke_committed"]
        assert out["outcome"] == "MERGED" and out["authorized_by_grant"] is True and len(gh.calls) == 1
    finally:
        db.close()                                                         # no session may hold the tables open
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_postgres_a_revocation_committed_after_the_spend_but_before_the_call_lock_prevents_the_call(monkeypatch):
    from sqlalchemy.orm import Session as _S
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        real, fired = ex._grant_row, []
        def grant_row(session, key, *, lock=False):
            if lock and not fired and ex.attempt_of(session, key):             # spent and committed, lock not yet taken
                fired.append(1)
                with _S(engine) as other:                                     # the founder revokes from the Desk
                    ex.revoke_grant(other, key, actor=FID)
            return real(session, key, lock=lock)
        monkeypatch.setattr(ex, "_grant_row", grant_row)
        out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                         sleep=lambda s: None)
        assert fired and out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_revoked" and gh.calls == []
        assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"
    finally:
        db.close()                                                         # no session may hold the tables open
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_a_founder_merge_without_any_attempt_is_recorded_against_the_founder_not_blocked(ready):
    db, task, gh = ready
    gate.authorize(db, task, 7, SHA, gh.facts)                            # scripts/merge-pr authorizes, then the founder merges
    db.commit()
    gh.facts.update(state="closed", merged=True, merged_by=gate.FOUNDER, merge_commit=MERGE)
    out = _run(db, task, gh)
    assert out["outcome"] == "MERGED", out
    assert out["authorized_by_grant"] is False and gh.calls == []
    assert task.status != enums.TaskStatus.BLOCKED and "improvement.merge_completed" in _actions(db)


def test_the_app_merge_is_recorded_against_the_app_with_the_attempt_and_the_task_is_not_blocked(ready):
    db, task, gh = ready
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "MERGED" and out["authorized_by_grant"] is True and out["recorded"] != "BLOCKED"
    assert task.status != enums.TaskStatus.BLOCKED


def test_the_worker_leaves_a_pr_with_an_open_merge_attempt_to_the_executor(ready):
    from app import stage_c_worker
    db, task, _ = ready
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    assert stage_c_worker._merge_attempt_open(db, task.key) is True
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"           # nothing but the executor settles it


def test_the_api_reports_the_merge_host_state_not_its_own(ready):
    db, task, gh = ready
    now = datetime.now(timezone.utc)
    assert ex.host_state(db, now) == "disabled"                          # no heartbeat: no merge will happen
    ex._heartbeat(db, now)
    db.commit()
    assert ex.host_state(db, now) == "enabled"
    assert ex.host_state(db, now + ex.HEARTBEAT_FRESH + timedelta(seconds=1)) == "disabled"   # a stopped host


def test_a_grant_refused_without_a_call_never_takes_the_slot_of_a_valid_one(host, monkeypatch):
    db, task, gh = host
    other = models.Task(key="TASK-0069", title="refused", success_criteria="s", status=enums.TaskStatus.REVIEW,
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
    monkeypatch.setattr(ex, "execute", lambda d, t, **kw: {"outcome": "REFUSED", "reason": "CI failed"}
                        if t.key == "TASK-0069" else real_execute(d, t, **kw))
    out = _tick(db, gh)
    assert [(o["task"], o["outcome"]) for o in out] == [("TASK-0069", "REFUSED"), ("TASK-0070", "MERGED")]


def test_a_refused_token_github_would_not_revoke_reaches_the_desk_and_minting_cools_down(host):
    db, task, gh = host
    _grant(db, task)
    mints = []
    def mint():
        mints.append(1)
        err = stage_c_merge_app.AppAuthError("the installation token carries other permissions; the minted token was "
                                              "NOT revoked (HTTP_500)")
        err.unrevoked = {"failure": "HTTP_500", "expires_by": FUTURE.isoformat()}
        raise err
    monkeypatch_mint = stage_c_merge_app.installation_token
    stage_c_merge_app.installation_token = mint
    try:
        assert [o["outcome"] for o in _tick(db, gh)] == ["APP_AUTH_FAILED"]
        assert [o["outcome"] for o in _tick(db, gh)] == []                 # cooling down: no new token is minted
    finally:
        stage_c_merge_app.installation_token = monkeypatch_mint
    assert len(mints) == 1 and gh.calls == []
    assert [a["kind"] for a in ex.attention(db)] == ["merge_token"]
    assert "improvement.merge_executor.token_revoke_failed" in _actions(db)
    assert ex.grant_denial(db, task, SHA) is None                          # the grant was never spent
