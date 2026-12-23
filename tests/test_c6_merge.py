"""C6 merge executor: it merges a READY_TO_MERGE Stage C PR only under a live founder merge grant for that exact head,
through the existing merge gate, with a short-lived App token that is revoked on every path; off by default."""
import secrets
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import enums, merge_authority, merge_review, models, stage_c_merge_app, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (autouse)
from tests.test_c6_app import key_file  # noqa: F401 (fixture)

BOT = "acthelm-stagec-merge[bot]"
FUTURE = datetime.now(timezone.utc) + timedelta(minutes=50)
RELEASE = "7" * 40


@pytest.fixture(autouse=True)
def _grant_key(monkeypatch, tmp_path):
    monkeypatch.setenv("STAGE_C_MERGE_GRANT_KEY", "k" * 48)
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", RELEASE)
    (tmp_path / "authority/host").mkdir(mode=0o700, parents=True)
    monkeypatch.setattr(ex, "read_base", lambda number, head, token: "e" * 40)     # main's tip, as reviewed
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / "authority"))
    _reviewed()


def _reviewed():
    """_ready()'s task, approved at SHA by the merge host's own review (merge_review)."""
    asked = {"objective": "fix", "success_criteria": "reviewed CI"}
    for p in merge_review.PROVIDERS:
        merge_authority.write_review("TASK-0070", SHA, p, {"pr": 7, "base": "e" * 40, "head": SHA, "contract": asked, "verdict": "APPROVE"})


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


def _shown(db, now=None):
    """What the Desk shows of the merges: from the ledger, then from the database (desk._merge_attention)."""
    from app import main_watch
    return [i for i in main_watch.attention(now) if i["kind"] != "main_watch"] + ex.attention(db, now)


def _tokens(now):
    return [i for i in _shown_ledger(now) if i["kind"] == "merge_token"]


def _shown_ledger(now):
    from app import main_watch
    return main_watch.attention(now)


def _actions(db):
    return [a.action for a in db.scalars(select(models.AuditLog).order_by(models.AuditLog.id))]


def test_grant_merges_head_once(ready):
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
def test_invalid_grant_never_merges(ready, case):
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


def test_only_founder_issues_grant(ready):
    db, task, _ = ready
    with pytest.raises(PermissionError):
        ex.issue_grant(db, task, SHA, SHA, founder="operator:local")
    for head, typed, ttl in ((SHA, "c" * 40, 15), ("c" * 40, "c" * 40, 15), (SHA, SHA, 31)):
        with pytest.raises(ValueError):
            ex.issue_grant(db, task, head, typed, founder=FID, ttl=timedelta(minutes=ttl))
    assert db.get(models.ControlState, ex.KEY_PREFIX + task.key) is None


def test_gate_before_spend(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)

    def refuse(*a, **k):
        raise ValueError("merge refused: no independent review")
    monkeypatch.setattr(gate, "authorize", refuse)
    out = _run(db, task, gh)
    assert out["outcome"] == "REFUSED" and gh.calls == []
    assert ex.grant_denial(db, task, SHA) is None                       # still unspent


def test_auth_failure_keeps_grant(ready):
    db, task, gh = ready
    _grant(db, task)

    def broken():
        raise stage_c_merge_app.AppAuthError("the merge App is not configured")
    out = _run(db, task, gh, mint=broken)
    assert out["outcome"] == "APP_AUTH_FAILED" and gh.calls == [] and ex.grant_denial(db, task, SHA) is None


def test_timeout_is_unknown(ready):
    db, task, _ = ready
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "UNKNOWN" and gh.revoked == ["ghs_one_merge_token"]
    assert "improvement.merge_completed" not in _actions(db)
    db, task, facts = _ready()                                          # the call itself raises
    db.commit()
    gh = GitHub(facts)

    def broken(*a):
        raise RuntimeError("no answer")
    gh.merge = broken
    for path in merge_authority.os.scandir(merge_authority.os.environ[merge_authority.DIR_ENV] + "/host"):
        if path.name.endswith(".called"):
            merge_authority.os.unlink(path)
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "UNKNOWN" and out["called"] and out["token_revoked"]


def test_other_merger_unrecorded(ready):
    db, task, _ = ready
    gh = GitHub(_ready()[2], merger="someone-else")
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNRECORDED"
    assert "improvement.merge_completed" not in _actions(db)


def test_app_login_executor_only(ready):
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


def test_disabled_host_is_seen(env, monkeypatch):   # noqa: F811
    """Before it is enabled the founder can see that the host runs and reads GitHub, without any grant; from the ledger."""
    def seen():
        r = _founder().get("/stage-c/state", headers=ASSERT).json()["merge_host"]
        return r["state"], r["running"], r["github_read"]
    assert seen() == ("disabled", False, None)
    monkeypatch.setenv(ex.FLAG, "false")
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setattr(ex, "read_token_check", lambda: ("ghs_read", FUTURE))
    monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", lambda t: None)
    assert ex.tick(None) == [] and seen() == ("disabled", True, "ok")
    _ready_db = _ready()[0]
    monkeypatch.setenv(ex.FLAG, "true")
    ex.tick(_ready_db)
    assert seen() == ("enabled", True, "ok")


def test_merge_call_bounded(monkeypatch):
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


def test_merge_route_founder_only(env):   # noqa: F811
    for label, headers, host in CALLERS:
        r = _c(host=host).post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=headers)
        assert r.status_code in (401, 403), label


def test_founder_refused_not_ready(env):   # noqa: F811
    r = _founder().post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=ASSERT)
    assert r.status_code == 422


def test_api_revoke_reports_attempt(env):   # noqa: F811
    r = _founder().post("/tasks/TASK-0045/merge/revoke", headers=ASSERT)
    assert r.status_code == 200 and r.json() == {"revoked": False, "attempt": None}


def test_others_cannot_revoke(env):   # noqa: F811
    for label, headers, host in [c for c in CALLERS if c[0] in ("anonymous", "desk token")]:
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


def test_revoke_after_spend_no_call(ready):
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


def test_expiry_after_spend_no_call(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:                                   # time passes past the expiry between spend and call
            monkeypatch.setattr(ex, "_now", lambda now, real=ex._now: real(now) + timedelta(hours=1))
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_expired" and gh.calls == []


def test_late_merge_recorded_no_recall(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN" and len(gh.calls) == 1
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)   # GitHub finished it after all
    out = _tick(db, gh)
    assert [o["outcome"] for o in out] == ["MERGED"] and len(gh.calls) == 1             # recorded, never merged again
    assert "improvement.merge_completed" in _actions(db)


def test_unknown_never_retried(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    out = _tick(db, gh)
    assert [o["outcome"] for o in out] == ["UNKNOWN"] and len(gh.calls) == 1           # read again, never called again
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"


def test_bad_grant_no_starvation(host):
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


def test_expired_grant_skipped(host):
    db, task, gh = host
    _grant(db, task, now=datetime.now(timezone.utc) - timedelta(hours=1))
    assert _tick(db, gh) == [] and gh.calls == []


# ---------------------------------------------------------------- durable attempts, fault injection, Desk visibility
def test_crash_mid_call_is_reconciled(host):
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


def test_unreadable_pr_reconciled(host):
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


def test_app_merge_needs_spent_grant(ready):
    db, task, _ = ready
    gh = GitHub({**_ready()[2], "state": "closed", "merged": True, "merged_by": BOT, "merge_commit": MERGE})
    _grant(db, task)                                          # a live, UNSPENT grant is not evidence of this merge
    out = _run(db, task, gh)
    assert out["outcome"] == "MERGED_ELSEWHERE" and gh.calls == []        # left to the worker's founder-only rule
    assert "improvement.merge_completed" not in _actions(db) and ex.attempt_of(db, task.key) is None


def test_unsettled_attempt_goes_unresolved(host):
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
    assert _shown(db, now=t0) == []                                              # still within one bounded call
    assert [a["kind"] for a in _shown(db, now=t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=1))] == ["merge_outcome"]
    late = t0 + ex.RECONCILE_WINDOW + timedelta(minutes=1)
    assert [o["outcome"] for o in ex.tick(db, facts_fn=read, merge_fn=merge, now=late)] == ["UNRESOLVED"]
    assert ex.attempt_of(db, task.key)["state"] == "UNRESOLVED" and len(gh.calls) == 1
    assert "unresolved" in _shown(db)[0]["title"]
    with pytest.raises(ValueError, match="no settled outcome"):
        _grant(db, task)                                                               # never overwrites the evidence
    down["on"] = False
    gh.facts.update(state="closed", merged=True, merged_by="semihbugrasezer", merge_commit=MERGE)  # founder merged it
    out = ex.tick(db, facts_fn=read, merge_fn=merge, now=late)                         # UNRESOLVED is still reconciled
    assert [o["outcome"] for o in out] == ["MERGED"] and len(gh.calls) == 1 and _shown(db) == []


def test_open_pr_never_assumed_unmerged(host):
    """Preflight finding on 19c7ddb: a request GitHub received may still complete, so an open PR after a timed-out call
    settles nothing; the attempt stays open (no new grant), also once the PR is closed (it can be reopened)."""
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    assert ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                      sleep=lambda s: None, now=t0)["outcome"] == "UNKNOWN"
    assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"]                        # too early to settle
    later = t0 + ex.STALE_IN_FLIGHT + ex.RECONCILE_WINDOW + timedelta(seconds=5)
    out = ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=later)
    assert [o["outcome"] for o in out] in (["UNKNOWN"], ["UNRESOLVED"]) and len(gh.calls) == 1   # still open: unsettled
    with pytest.raises(ValueError):
        _grant(db, task)                                                               # no new grant while it is open
    gh.facts["state"] = "closed"                                                       # the founder closes the PR
    out = ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=later)
    assert [o["outcome"] for o in out] == ["UNRESOLVED"] and len(gh.calls) == 1
    with pytest.raises(ValueError, match="no settled outcome"):
        _grant(db, task)


def test_exit_code_never_settles(host):
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=1, completes=False)                                   # gh failed, e.g. a lost response
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "UNKNOWN" and ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"


def test_moved_head_settles_nothing(host):
    """Binding review of 7695e99: a different head does not prove a pending request cannot complete (the branch can move
    back first). The attempt stays open, also when the PR is then closed."""
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    gh.facts["head_sha"] = "f" * 40                                                    # the branch was pushed again
    assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"]
    assert ex.attempt_of(db, task.key)["state"] in ex.ATTEMPT_OPEN
    with pytest.raises(ValueError):
        _grant(db, task)                                                               # still no new grant
    gh.facts["state"] = "closed"
    assert [o["outcome"] for o in _tick(db, gh)] == ["UNKNOWN"]


def test_failures_reach_desk_queue(host):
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


def test_refusal_after_spend_no_call(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:
            ex.revoke_grant(db, task.key, actor=FID)
        return gh.read(number)
    ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED" and gh.calls == [] and _shown(db) == []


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


def test_pg_revoke_waits_for_call():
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


def test_pg_revoke_before_call_lock():
    from sqlalchemy.orm import Session as _S
    engine = _pg_engine()
    try:
        db, task, facts = _ready(engine)
        db.commit()
        gh = GitHub(facts)
        _grant(db, task)
        fired = []
        def read(number):
            if not fired and ex.attempt_of(db, task.key):          # spent and committed; the last read before the locks
                fired.append(1)
                with _S(engine) as other:                          # the founder revokes from the Desk
                    ex.revoke_grant(other, task.key, actor=FID)
            return gh.read(number)
        out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                         sleep=lambda s: None)
        assert fired and out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_revoked" and gh.calls == []
        assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"
    finally:
        db.close()                                                         # no session may hold the tables open
        models.Base.metadata.drop_all(engine)
        engine.dispose()


def test_founder_merge_left_to_worker(ready):
    """A merge the executor did not make (no attempt: the founder's own) is never judged by it; the worker records it."""
    db, task, gh = ready
    gate.authorize(db, task, 7, SHA, gh.facts)                            # scripts/merge-pr authorizes, then the founder merges
    db.commit()
    gh.facts.update(state="closed", merged=True, merged_by=gate.FOUNDER, merge_commit=MERGE)
    _grant(db, task)
    assert _run(db, task, gh) == {"outcome": "MERGED_ELSEWHERE"} and gh.calls == []
    assert "improvement.merge_completed" not in _actions(db)


def test_app_merge_recorded_with_attempt(ready):
    db, task, gh = ready
    _grant(db, task)
    out = _run(db, task, gh)
    assert out["outcome"] == "MERGED" and out["authorized_by_grant"] is True and out["recorded"] != "BLOCKED"
    assert task.status != enums.TaskStatus.BLOCKED


def test_worker_defers_open_attempt(ready):
    from app import stage_c_worker
    db, task, _ = ready
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    assert stage_c_worker._merge_attempt_open(db, task.key) is True
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"           # nothing but the executor settles it


def test_the_worker_leaves_a_started_merge_to_the_host(host, monkeypatch):
    """The real worker pass while GitHub already shows the App's merge: it must not judge it with the founder-only rule."""
    from app import stage_c_ci, stage_c_worker
    db, task, _ = host
    gh = GitHub(_ready()[2], rc=124, completes=False)
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    monkeypatch.setattr(stage_c_worker, "admission", lambda *a, **k: None)
    monkeypatch.setattr(stage_c_ci, "gh_facts", lambda *a, **k: gh.read(7))
    assert {"task": task.key, "outcome": "WAITING", "reason": "merge_attempt_open"} in stage_c_worker.reconcile(db)
    assert db.get(models.Task, task.id).status == enums.TaskStatus.REVIEW
    assert [o["outcome"] for o in _tick(db, gh)] == ["MERGED"]


def test_a_refusal_is_not_shown_once_the_task_left_review(ready):
    """The Desk offers no Revoke then, and the host cannot use the authorization."""
    db, task, _ = ready
    _grant(db, task)
    ex._note_refusal(db, task.key, "REFUSED", "CI failed", None)
    assert [i["kind"] for i in ex.attention(db)] == ["merge_refused"]
    task.status = enums.TaskStatus.BLOCKED
    db.commit()
    assert ex.attention(db) == []


def test_api_reports_host_state(ready):
    db, task, gh = ready
    now = datetime.now(timezone.utc)
    assert ex.host_state(now) == "disabled"                          # no heartbeat: no merge will happen
    ex._heartbeat(now)
    db.commit()
    assert ex.host_state(now) == "enabled"
    assert ex.host_state(now + ex.HEARTBEAT_FRESH + timedelta(seconds=1)) == "disabled"   # a stopped host


def test_refused_grant_keeps_slot(host, monkeypatch):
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


def test_unrevoked_refused_token_shown(host):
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
    assert [a["kind"] for a in _shown(db)] == ["merge_token", "merge_refused"]    # and why nothing merged
    assert "improvement.merge_executor.token_revoke_failed" in _actions(db)
    assert ex.grant_denial(db, task, SHA) is None                          # the grant was never spent


# ---- the merge host's own GitHub reads (it holds no credential but the App key)
def test_reads_use_a_minted_read_token_only(monkeypatch):
    """The default read path: a READ-ONLY App token minted for this read, revoked after it; nothing of the process
    environment (an ambient GH_TOKEN, the database URL) reaches gh."""
    monkeypatch.setenv("GH_TOKEN", "ambient-token")
    monkeypatch.setenv("DATABASE_URL", "postgresql://secret")
    seen, revoked = [], []
    def run(cmd, **kw):
        seen.append((cmd, kw["env"], kw.get("stdin")))
        raise RuntimeError("stop after the first call")          # the env is what is under test
    def mint():
        return "ghs_read_only", FUTURE, BOT
    with pytest.raises(RuntimeError):
        ex.read_facts(7, mint_fn=mint, revoke_fn=lambda t: revoked.append(t), run=run)
    cmd, env, stdin = seen[0]
    assert cmd[:2] == ["gh", "api"] and env["GH_TOKEN"] == "ghs_read_only" and stdin is not None
    assert "ambient-token" not in env.values() and not any("secret" in v for v in env.values())
    assert set(env) <= {"PATH", "HOME", "LANG", "GH_TOKEN", "GH_PROMPT_DISABLED", "GH_NO_UPDATE_NOTIFIER", "NO_COLOR"}
    assert revoked == ["ghs_read_only"]                          # revoked on the failure path too


def test_read_mint_failure_is_unreadable_not_settled():
    def mint():
        raise stage_c_merge_app.AppAuthError("GitHub refused the App request (401/401)")
    with pytest.raises(RuntimeError, match="no GitHub read token"):
        ex.read_facts(7, mint_fn=mint, revoke_fn=lambda t: None, run=lambda *a, **k: None)


def test_read_token_requests_read_only(key_file):
    from tests.test_c6_app import Fake, NOW
    fake = Fake(permissions=dict(stage_c_merge_app.READ_PERMISSIONS))
    stage_c_merge_app.installation_token(client=fake.client(), now=NOW, permissions=stage_c_merge_app.READ_PERMISSIONS)
    post = [r for r in fake.requests if r.method == "POST"][0]
    import json as _json
    assert _json.loads(post.content)["permissions"] == {"pull_requests": "read", "actions": "read", "statuses": "read"}
    with pytest.raises(stage_c_merge_app.AppAuthError, match="other permissions"):     # a write answer is refused
        stage_c_merge_app.installation_token(client=Fake().client(), now=NOW,
                                             permissions=stage_c_merge_app.READ_PERMISSIONS)
    with pytest.raises(stage_c_merge_app.AppAuthError, match="only the merge or a read"):
        stage_c_merge_app.installation_token(client=Fake().client(), now=NOW, permissions={"administration": "write"})


def test_merge_service_has_no_github_token():
    import yaml
    svc = yaml.safe_load(open("docker-compose.yml"))["services"]["company-stage-c-merge"]
    env = svc.get("environment") or {}
    assert not {"GH_TOKEN", "GITHUB_TOKEN", "GH_PR_TOKEN", "GH_ENTERPRISE_TOKEN"} & set(env)
    assert not svc.get("env_file") and all("gh" not in str(v).split(":")[0] for v in svc.get("volumes") or [])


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
    (item,) = ex.attention(db)                                    # said, with what to do; a new grant ends it
    assert item["task"] == task.key and "used up" in item["why"] and "Authorize the merge again" in item["action"]
    assert gh.revoked == ["ghs_one_merge_token"]
    _grant(db, task)                                              # settled: the founder may grant again
    assert ex.attention(db) == []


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
def test_host_state_says_why(host, monkeypatch):
    from app import control
    db, task, gh = host
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(control, "agents_paused", lambda d: True)
    ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=now)
    assert ex.host_state(now) == "paused"
    monkeypatch.setattr(control, "agents_paused", lambda d: False)
    _grant(db, task)
    def read(number):
        raise RuntimeError("GitHub read failed")
    ex.tick(db, facts_fn=read, merge_fn=gh.merge, now=now)
    assert ex.host_state(now) == "github_unreadable" and gh.calls == []
    ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=now)
    assert ex.host_state(now) == "enabled" and len(gh.calls) == 1


def test_cooling_is_reported(host):
    db, task, gh = host
    _grant(db, task)
    def mint():
        raise stage_c_merge_app.AppAuthError("GitHub refused the App request (401/401)")
    stage_c_merge_app.installation_token = mint                    # the host fixture's monkeypatch restores it
    _tick(db, gh)
    assert ex.host_state() == "cooling"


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


def test_desk_action_follows_host_state(ready):
    db, task, gh = ready
    gh.completes, gh.rc = False, 124
    t0 = datetime.now(timezone.utc)
    _grant(db, task, now=t0)
    ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
               sleep=lambda s: None, now=t0)
    later = t0 + ex.STALE_IN_FLIGHT + timedelta(seconds=1)
    assert "merge host is disabled" in _shown(db, now=later)[0]["action"]       # no heartbeat
    ex._heartbeat(later)
    db.commit()
    action = _shown(db, now=later)[0]["action"]
    assert "disabled" not in action and "scripts/merge-pr" in action and "close it, then revoke" in action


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
    from tests.test_stage_c_merge_gate import _ready as _r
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
    assert ex.revoke_grant(db, task.key, actor=FID) is True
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
    ex.revoke_grant(db, task.key, actor=FID)
    assert _shown(db) == []                                          # a revoked grant is no longer pending


def test_read_state_recovers_when_idle(host, monkeypatch):
    """github_unreadable is not sticky: an idle host proves its read token every READ_CHECK."""
    db, task, gh = host
    now = datetime.now(timezone.utc)
    _grant(db, task)
    ex.tick(db, facts_fn=lambda n: (_ for _ in ()).throw(RuntimeError("down")), merge_fn=gh.merge, now=now)
    assert ex.host_state(now) == "github_unreadable"
    ex.revoke_grant(db, task.key, actor=FID)                                # no work left: no reads
    monkeypatch.setattr(ex, "read_token_check", lambda: ("ghs_read_only", FUTURE))
    later = now + ex.READ_CHECK + timedelta(seconds=1)
    ex.tick(db, merge_fn=gh.merge, now=later)
    assert ex.host_state(later) == "enabled" and gh.revoked == ["ghs_read_only"]
    monkeypatch.setattr(ex, "read_token_check", lambda: (_ for _ in ()).throw(RuntimeError("401")))
    much_later = later + ex.READ_CHECK + timedelta(seconds=1)
    ex.tick(db, merge_fn=gh.merge, now=much_later)
    assert ex.host_state(much_later) == "github_unreadable"


def test_unrevoked_read_token_is_shown(ready):
    db, task, gh = ready
    seen = []
    def run(cmd, **kw):
        raise RuntimeError("stop")
    with pytest.raises(RuntimeError):
        ex.read_facts(7, mint_fn=lambda: ("ghs_read_only", FUTURE, BOT), revoke_fn=lambda t: "HTTP_500", run=run,
                      on_unrevoked=lambda *a: seen.append(a))
    # GitHub's expiry is on GitHub's clock: the same margin as for a merge token
    assert seen == [((FUTURE + stage_c_merge_app.VISIBILITY_MARGIN).isoformat(), "HTTP_500", True)]
    ex._read_token_left(*seen[0])
    db.commit()
    (item,) = _shown(db)
    assert item["kind"] == "merge_token" and "read-only" in item["title"] and "can change nothing" in item["why"]


def test_broader_read_token_not_called_read_only(host, monkeypatch):
    """Preflight of 0ea0aad: a read token refused for OTHER permissions and not revoked may be write-capable. Both read
    paths say so, and a later or shorter read-only warning never replaces or hides it before it expires."""
    db, task, gh = host
    late = datetime.now(timezone.utc) + timedelta(minutes=60)
    def refused(**kw):
        err = stage_c_merge_app.AppAuthError("other permissions than requested; NOT revoked")
        err.unrevoked = {"failure": "HTTP_500", "expires_by": late.isoformat()}
        raise err
    seen = []
    with pytest.raises(RuntimeError):
        ex.read_facts(7, mint_fn=refused, on_unrevoked=lambda *a: seen.append(a))
    assert seen == [(late.isoformat(), "HTTP_500", False)]
    monkeypatch.setattr(stage_c_merge_app, "installation_token", refused)
    ex.tick(db)                                                                        # the idle check's path
    ex._read_token_left((late + timedelta(minutes=5)).isoformat(), "Timeout", True)     # read-only, and later
    ex._read_token_left((late - timedelta(minutes=20)).isoformat(), "Timeout", False)
    db.commit()
    for now in (None, late - timedelta(minutes=1)):
        (item,) = [i for i in _shown(db, now=now) if "read-only" not in i["title"]]
        assert "unverified" in item["title"] and "may be able to write" in item["why"] and late.isoformat() in item["why"]
        assert "can change nothing" not in item["why"]
    (item,) = _shown(db, now=late + timedelta(seconds=1))                        # each until its own expiry
    assert "read-only" in item["title"]
    assert _shown(db, now=late + timedelta(minutes=6)) == []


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


def test_idle_check_unrevoked_read_token_shown(host, monkeypatch):
    db, task, gh = host
    monkeypatch.setattr(ex, "read_token_check", lambda: ("ghs_read_only", FUTURE))
    monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", lambda t: "HTTP_500")
    ex.tick(db, merge_fn=gh.merge)
    assert [i["kind"] for i in _shown(db)] == ["merge_token"]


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
                    ex.issue_grant(other, t, SHA, SHA, founder=FID)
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


def _intents(db):
    return [i for i, t in merge_authority.tokens().items() if "shown_from" in t]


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


def test_operator_can_revoke_merge_grant(env):   # noqa: F811
    """Preflight finding on 19c7ddb (not a defect): FOUNDER_SCOPE only adds routes for the founder; a host operator is a
    trusted caller and reaches the revocation handler, which records the operator as the actor."""
    r = _c(host="127.0.0.1").post("/tasks/TASK-0045/merge/revoke")
    assert r.status_code == 200 and r.json() == {"revoked": False, "attempt": None}


# ---------------------------------------------------------------- only a merge settles a call; only "no call" frees a grant
def _lost_call(db, task, gh):
    """A merge call whose answer never came; GitHub does not show the merge (yet)."""
    gh.completes, gh.rc = False, 124
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "UNKNOWN" and len(gh.calls) == 1


def _refused(db, task):
    with pytest.raises(ValueError, match="no settled outcome"):
        _grant(db, task)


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


def test_grant_needs_no_call_proof(ready):
    """One test over every state (not parametrized: the release test-id budget is shared with the whole repository)."""
    db, task, _ = ready
    _grant(db, task)
    for attempt in UNPROVEN:
        row = ex._grant_row(db, task.key, lock=True)
        row.value = {**row.value, "consumed_at": "2026-01-01T00:00:00+00:00", "attempt": attempt}
        db.commit()
        _refused(db, task)
        assert ex._grant_row(db, task.key).value["attempt"] == attempt, attempt        # the evidence is untouched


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
    monkeypatch.setattr(ex, "enabled", lambda: True)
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
        assert "Authorize the merge again" in str(_shown(db)) or step not in ("spent", "read")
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
    from app import desk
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
    assert ex.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0070"
    shown = [i["title"].split(": the merge")[0] for i in _shown(db) if i["kind"] == "merge_host"]
    assert len(shown) == ex.MAX_PROBLEMS + 2 and f"{99 - ex.MAX_PROBLEMS} more" in shown and shown[-1] == "TASK-0001"
    db.query(models.ControlState).filter(models.ControlState.key.like("%:%:%")).delete()
    db.delete(bad)
    for n, value in enumerate(({"task_key": ["x"]}, "x", {"task_key": "TASK-0070", "consumed_at": 1, "attempt": {"state": "IN_FLIGHT"}},
                               {"task_key": "TASK-0070", "last_refusal": "x"})):
        db.add(models.ControlState(key=f"{ex.KEY_PREFIX}TASK-000{n}", value=value, updated_by="worker"))
    db.commit()
    assert [o["outcome"] for o in _tick(db, gh)][-1] == "MERGED" and len(gh.calls) == 1
    assert ex.KEY_PREFIX + "TASK-0000" in str(_shown(db))
    assert desk._merge_attention(db)

    def full(*a, **k):
        raise merge_authority.Unavailable("disk full")
    monkeypatch.setattr(merge_authority, "write_state", full)                          # the recording itself does not raise
    assert ex.review_pass(db, reviewers) is None and isinstance(_tick(db, gh), list)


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
    assert ex.revoke_grant(db, task.key, actor=FID) is True                            # PR open: revoked, not retired
    assert "retired_at" not in ex.attempt_of(db, task.key) and ex.ready_head(task) == SHA
    assert ex._retire(db, task.key, actor=FID, reason="x") is False                    # re-checked under the lock too
    gh.facts["state"] = "closed"
    _tick(db, gh)
    assert "does not prove" in _late(db)[0]["action"] and "Revoke the merge authorization" in _late(db)[0]["action"]
    assert ex.revoke_grant(db, task.key, actor=FID) is True                            # already revoked: now retires it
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
    assert ex.revoke_grant(db, task.key, actor=FID) is True and _late(db) == []        # acknowledged


def test_operator_cannot_retire(host):
    db, task, gh = host
    _lost_call(db, task, gh)
    gh.facts["state"] = "closed"
    _tick(db, gh)
    assert ex.revoke_grant(db, task.key, actor="operator:host") is True                # withdraws authority only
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
        ths = [threading.Thread(target=founder, args=("retire", lambda o: ex.revoke_grant(o, key, actor=FID))),
               threading.Thread(target=founder, args=("grant", lambda o: ex.issue_grant(o, o.get(models.Task, tid), SHA, SHA,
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


def test_forged_grant_never_merges(host):
    """Preflight of 9cf224b: every service shares the database credential, so a grant and its audit row can be written
    without the founder. Without the key only the API and the merge host hold, nothing about a grant can be made up or
    changed: not a whole grant, not any field the founder authorized."""
    db, task, gh = host
    real = _grant(db, task)
    assert ex._signed(real, 7) and not ex._signed(real, 8) and not ex._signed(real, None)   # the task now names another PR
    late = (datetime.now(timezone.utc) + timedelta(minutes=29)).isoformat()
    forged = [{k: v for k, v in real.items() if k != "signature"}, {**real, "signature": ""}, {**real, "signature": None},
              {**real, "signature": "0" * 64}, {**real, "expires_at": late}, {**real, "pr_number": 8},
              {**real, "issued_at": (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()}]
    for value in forged:
        row = ex._grant_row(db, task.key)
        row.value = value
        db.add(models.AuditLog(actor=FID, action="stage-c.merge-grant.issue", entity_type="control_state",
                               entity_key=row.key, after=value))                       # the audit row is forged too
        db.commit()
        assert ex.grant_denial(db, task, SHA) == "merge_grant_signature_invalid", value
        assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY"
    _tick(db, gh)
    assert gh.calls == [] and "signature" in _shown(db)[0]["why"]                # shown, not silently skipped
    db.query(models.AuditLog).filter(models.AuditLog.action == "stage-c.merge-grant.issue").delete()
    _grant(db, task)
    assert _run(db, task, gh)["outcome"] == "MERGED"


def test_grant_changed_after_spend_no_call(ready):
    """The signature is checked again under the lock held through the call: a grant extended after the spend is refused."""
    db, task, gh = ready
    real = _grant(db, task)
    reads = []
    def read(number):
        reads.append(number)
        if len(reads) == 2:
            row = ex._grant_row(db, task.key)
            row.value = {**row.value, "expires_at": (datetime.now(timezone.utc) + timedelta(hours=9)).isoformat()}
            db.commit()
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_signature_invalid" and gh.calls == []
    ex._grant_row(db, task.key).value = real                     # the spend undone in the database: still never usable
    db.commit()
    assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"
    _grant(db, task)
    def withdrawn(number):                                       # withdrawn after the spend, the database row untouched
        reads.append(number)
        if len(reads) == 4:
            ex.merge_authority.withdraw(task.key)
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=withdrawn, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["reason"] == "merge_grant_revoked" and gh.calls == []


def test_no_grant_key_no_merge(ready, monkeypatch):
    """No key (or a short one): the API issues nothing and a merge host accepts nothing. Another key verifies nothing."""
    db, task, gh = ready
    _grant(db, task)
    for key in ("", "short", "x" * 48):
        monkeypatch.setenv("STAGE_C_MERGE_GRANT_KEY", key)
        assert ex.grant_denial(db, task, SHA) == "merge_grant_signature_invalid"
        assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY" and gh.calls == []
        if len(key) < 32:
            with pytest.raises(ValueError, match="cannot be signed"):
                _grant(db, task)


def test_database_cannot_undo_authority(host, monkeypatch, tmp_path):
    """The worker's database credential restores, swaps or erases rows; the ledger it cannot write decides."""
    db, task, gh = host
    def restore(value):
        db.query(models.ControlState).filter_by(key=ex.KEY_PREFIX + task.key).delete()
        db.add(models.ControlState(key=ex.KEY_PREFIX + task.key, value=value, updated_by=FID))
        db.add(models.AuditLog(actor=FID, action="stage-c.merge-grant.issue", entity_type="control_state",
                               entity_key=ex.KEY_PREFIX + task.key, after=value))       # its audit row forged as well
        db.commit()
    revoked = _grant(db, task)
    restore({"task_key": task.key})                              # swapped away while the founder revokes
    assert ex.revoke_grant(db, task.key, actor=FID)
    restore(revoked)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"
    _tick(db, gh)
    assert gh.calls == [] and "altered" in _shown(db)[0]["why"]
    replaced, live = _grant(db, task), _grant(db, task)
    restore(replaced)                                            # the founder's newer grant withdraws the older one
    assert ex.grant_denial(db, task, SHA) == "merge_grant_revoked"
    restore(live)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", "/dev/null")   # not provisioned
    assert ex.grant_denial(db, task, SHA) == "merge_authority_unavailable"
    with pytest.raises(ValueError, match="cannot be recorded"):
        _grant(db, task)
    for _ in range(2):                                           # a retry never reads as "nothing left to revoke"
        with pytest.raises(ex.merge_authority.Unavailable):
            ex.revoke_grant(db, task.key, actor=FID)
    (tmp_path / "new/host").mkdir(parents=True)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / "new"))   # lost and recreated empty
    _reviewed()
    restore(live)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_not_issued"
    spent = _grant(db, task)
    gh.completes = False                                         # GitHub never shows the result: ambiguous
    assert _run(db, task, gh)["outcome"] == "UNKNOWN" and len(gh.calls) == 1
    restore(spent)
    assert ex.grant_denial(db, task, SHA) == "merge_grant_consumed" and _run(db, task, gh)["outcome"] == "NO_AUTHORITY"
    db.delete(ex._grant_row(db, task.key))                       # the open attempt erased
    db.commit()
    with pytest.raises(ValueError, match="may already have been made for this task"):
        _grant(db, task)
    assert len(gh.calls) == 1


def test_withdrawal_waits_for_call(ready):
    """Even with every database lock broken: a withdrawal lands before the call, or after it returned."""
    import threading
    db, task, gh = ready
    key, done, during = task.key, threading.Event(), []
    _grant(db, task)
    def merge(number, head, token):
        def founder():
            with ex.merge_authority.lock():
                ex.merge_authority.withdraw(key)
            done.set()
        t = threading.Thread(target=founder)
        t.start()
        during.append(done.wait(0.3))
        return gh.merge(number, head, token)
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "MERGED" and during == [False] and done.wait(5)


def test_issue_and_revoke_hold_ledger_lock(ready, monkeypatch):
    """Preflight of 70507bb: a grant issued between a revocation's enumeration and its return stayed live. Both now hold
    the ledger lock from before their first read until their database half is committed."""
    db, task, _ = ready
    held, commit = [], db.commit
    def committing():
        try:
            with ex.merge_authority.lock(0):
                held.append(False)
        except ex.merge_authority.Unavailable:
            held.append(True)
        commit()
    monkeypatch.setattr(db, "commit", committing)
    _grant(db, task)
    assert ex.revoke_grant(db, task.key, actor=FID) and held == [True, True]


def test_issue_taken_back(host, monkeypatch):
    """The commit of a new grant reaches the database and then fails, or fails at once: the ledger takes it back. If that
    fails too, the founder is told that it may be live."""
    from sqlalchemy.exc import OperationalError
    db, task, gh = host
    commit, withdraw = db.commit, merge_authority.withdraw
    for landed in (True, False):
        def lost():
            if landed:
                commit()
            raise OperationalError("commit", {}, Exception("connection lost"))
        monkeypatch.setattr(db, "commit", lost)
        with pytest.raises(ValueError, match="was withdrawn; nothing is authorized"):
            _grant(db, task)
        monkeypatch.setattr(db, "commit", commit)
        assert ex._grant_row(db, task.key) is not None                                  # the first one landed
        assert _tick(db, gh) == [] and gh.calls == []
    monkeypatch.setattr(db, "commit", lost)
    tries = []

    def broken(key):
        tries.append(key)
        if len(tries) == 2:
            raise merge_authority.Unavailable("disk full")
        return withdraw(key)
    monkeypatch.setattr(merge_authority, "withdraw", broken)
    with pytest.raises(ValueError, match="unknown whether this merge is authorized.*Revoke"):
        _grant(db, task)


def test_app_merge_needs_recorded_call(host, tmp_path):
    """Preflight of 70507bb: a spent grant and an open attempt in the database are no evidence that the merge host made
    the call. Everything the database holds is real here; only the ledger's record of the call is missing."""
    db, task, gh = host
    _grant(db, task)
    gh.completes = False
    assert _run(db, task, gh)["outcome"] == "UNKNOWN"
    called = next((tmp_path / "authority/host").glob("TASK-*.called"))
    called.unlink()
    gh.completes = True
    gh.merge(7, SHA, "someone else holding an App token")
    assert _run(db, task, gh)["outcome"] == "UNRECORDED"
    assert "improvement.merge_completed" not in _actions(db) and _shown(db)          # shown to the founder
    called.touch()
    row = ex._grant_row(db, task.key)                                                      # another account, named as the App
    row.value = {**row.value, "attempt": {**row.value["attempt"], "merger_login": "intruder"}}
    db.commit()
    gh.facts["merged_by"] = "intruder"
    assert _run(db, task, gh)["outcome"] == "UNRECORDED"
    row.value = {**row.value, "attempt": {**row.value["attempt"], "merger_login": BOT}}
    db.commit()
    gh.facts["merged_by"] = BOT
    assert _run(db, task, gh)["outcome"] == "MERGED"


def _drop_reviews(tmp_path):
    for f in (tmp_path / "authority/host").glob("*.review"):
        f.unlink()


def test_worker_review_rows_are_not_a_review(ready, tmp_path):
    """Blocker A: the database's approval passes the gate; without the host's own review nothing is granted or merged."""
    db, task, gh = ready
    _grant(db, task)
    _drop_reviews(tmp_path)
    out = _run(db, task, gh)
    assert out == {"outcome": "NO_AUTHORITY", "reason": "merge_review_missing"} and gh.calls == []
    with pytest.raises(ValueError, match="no approving review"):
        _grant(db, task)


def test_contract_edited_right_before_the_call(ready, monkeypatch):
    """The review is checked again under the task's row lock: another objective than the reviewed one never merges."""
    db, task, gh = ready
    _grant(db, task)
    read, n = gh.read, []

    def edits(number):
        n.append(1)
        if len(n) == 2:                                   # the read right before the call
            db.execute(models.Task.__table__.update().where(models.Task.id == task.id).values(success_criteria="any"))
            db.commit()
        return read(number)
    monkeypatch.setattr(gate, "authorize", lambda *a, **k: {"authorization_id": 1})
    gh.read = edits
    out = _run(db, task, gh)
    assert out["outcome"] == "REFUSED" and "merge_review_changed" in out["reason"] and gh.calls == []


def test_review_pass_reviews_a_ready_head_once(ready, tmp_path, monkeypatch):
    db, task, _ = ready
    _drop_reviews(tmp_path)
    asked = []

    def approve(packet):
        asked.append(packet["diff"])
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}
    reviewers = {p: approve for p in merge_review.PROVIDERS}
    read = lambda number, head: ("e" * 40, f"diff of {number} at {head}")                                   # noqa: E731
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "false")
    assert ex.review_pass(db, reviewers, diff_fn=read) is None
    monkeypatch.setenv(ex.FLAG, "true")
    assert ex.review_pass(db, reviewers, diff_fn=read)["codex"] == "APPROVE" and asked == [f"diff of 7 at {SHA}"] * 2
    assert ex.review_pass(db, reviewers, diff_fn=read) is None and len(asked) == 2
    assert merge_review.denial(task, 7, SHA) is None


def test_diff_is_read_by_commit_and_the_token_revoked():
    from types import SimpleNamespace
    import json
    cmds, revoked, shown = [], [], ["x", "y"]

    def run(cmd, **kw):
        cmds.append((cmd, kw["env"]["GH_TOKEN"]))
        body = "".join(f"diff --git a/{f} b/{f}\n" for f in shown) if "-H" in cmd else json.dumps(
            {"merge_base_commit": {"sha": "e" * 40}, "files": [{}, {}], "total_commits": 1, "commits": [{"parents": [{}]}]})
        return SimpleNamespace(returncode=0, stdout=body.encode())
    kw = dict(mint_fn=lambda: ("ghs_read", FUTURE, BOT), revoke_fn=lambda t: revoked.append(t), run=run)
    base, diff = ex.read_diff(7, SHA, **kw)
    assert base == "e" * 40 and diff.count("diff --git") == 2 and revoked == ["ghs_read"]
    assert cmds[0][0][-1].endswith(f"/compare/main...{SHA}") and cmds[0][1] == "ghs_read"      # never by PR number
    assert all(c[0][-1].endswith(f"/compare/{'e' * 40}...{SHA}") for c in cmds[1:])
    shown.pop()                                           # GitHub lists two files, the diff shows one
    with pytest.raises(RuntimeError, match="complete"):
        ex.read_diff(7, SHA, **kw)
    with pytest.raises(ValueError):
        ex.read_diff(7, "main", **kw)


def test_merge_evidence_and_acknowledge_are_the_founders(env, tmp_path):   # noqa: F811
    for label, headers, host in CALLERS:
        assert _c(host=host).get("/tasks/TASK-0045/merge", headers=headers).status_code in (401, 403), label
        r = _c(host=host).post("/main-watch/acknowledge", json={"commit": "a" * 40, "found": 5}, headers=headers)
        assert r.status_code in (401, 403), label
    assert not list((tmp_path / "authority/host").glob("main.*"))
    r = _founder().get("/tasks/TASK-0045/merge", headers=ASSERT)
    assert r.status_code == 200 and r.json()["reviews"] == [] and r.json()["calls"] == []
    assert _founder().post("/main-watch/acknowledge", json={"commit": "a" * 40, "found": 5}, headers=ASSERT).status_code == 409   # not reported
    merge_authority.write_state({"problems": [{"found": 5, "commit": "a" * 40, "what": "a direct push"}]})
    assert _founder().post("/main-watch/acknowledge", json={"commit": "a" * 12, "found": 5}, headers=ASSERT).status_code == 422
    assert _founder().post("/main-watch/acknowledge", json={"commit": "a" * 40, "found": 5}, headers=ASSERT).status_code == 200
    assert merge_authority.acknowledged() == {("a" * 40, 5)}


def test_the_call_is_on_record_before_it_is_made(ready):
    """main_watch accepts the App's merge only for a recorded PR and head, so the record precedes the call."""
    db, task, gh = ready
    _grant(db, task)
    merge, seen = gh.merge, []

    def recorded(number, head, token):
        seen.append(merge_authority.calls())
        return merge(number, head, token)
    gh.merge = recorded
    assert merge_authority.calls() == set()
    assert _run(db, task, gh)["outcome"] == "MERGED" and seen == [{(7, SHA)}]


# ---------------------------------------------------------------- independent review of ebdf069
TIP = "e" * 40                                            # main's tip, and the base the reviewers saw
RULES = [{"type": kind, "ruleset_source_type": "Repository", "ruleset_source": "Seerxo/Acthelm", "ruleset_id": 1, **more}
         for kind, more in (("deletion", {}), ("non_fast_forward", {}), ("pull_request", {"parameters": {
             "required_approving_review_count": 0, "allowed_merge_methods": ["merge"]}}), ("required_status_checks", {"parameters": {
                 "strict_required_status_checks_policy": True, "do_not_enforce_on_create": False, "required_status_checks": [
                     {"context": c, "integration_id": 15368} for c in ("python-tests", "frontend-tests", "trufflehog")]}}))]
APP_ONLY = [{**RULES[0], "type": kind, "ruleset_id": 2} for kind in ("update", "deletion", "non_fast_forward")]   # its own ruleset
UP_TO_DATE = {"base_commit": {"sha": TIP}, "merge_base_commit": {"sha": TIP}, "behind_by": 0, "status": "ahead"}
BINDING = {"id": 1, "enforcement": "active", "current_user_can_bypass": "never"}   # the strict ruleset, as GitHub shows it to the App
OPEN = {"state": "open", "base": {"ref": "main"}, "head": {"sha": SHA}}


def _strict(**changes):
    return [*RULES[:3], {**RULES[3], "parameters": {**RULES[3]["parameters"], **changes}}]


# What GitHub may answer to one of the four reads (None: no answer), and the refusal it must give.
REFUSED = [({"rules": []}, "no active ruleset"), ({"rules": RULES[:3]}, "no active ruleset"), ({"rules": {}}, "no active ruleset"),
           ({"rules": APP_ONLY}, "no active ruleset"),
           ({"rules": [{**r, "ruleset_id": None} for r in RULES]}, "no active ruleset"),
           *(({"rulesets": {**BINDING, "current_user_can_bypass": may}}, "bind the merge App")
             for may in ("always", "pull_requests_only", "exempt", None, True, "")),
           ({"rulesets": {**BINDING, "enforcement": "evaluate"}}, "bind the merge App"), ({"rulesets": None}, "did not answer rulesets"),
           ({"rules": _strict(strict_required_status_checks_policy=False)}, "no active ruleset"),
           ({"rules": _strict(required_status_checks=[])}, "no active ruleset"), ({"rules": None}, "did not answer rules"),
           ({"pulls": {**OPEN, "base": {"ref": "other"}}}, "no longer open"), ({"pulls": {**OPEN, "state": "closed"}}, "no longer open"),
           ({"pulls": {**OPEN, "head": {"sha": "c" * 40}}}, "no longer open"), ({"pulls": None}, "did not answer pulls"),
           ({"compare": {**UP_TO_DATE, "base_commit": {"sha": "d" * 40}, "behind_by": 1, "status": "diverged"}}, "main moved"),
           ({"compare": {**UP_TO_DATE, "behind_by": 1}}, "main moved"), ({"compare": None}, "did not answer compare"),
           # up to date with a main that is not the one the reviewers saw
           ({"compare": {**UP_TO_DATE, "base_commit": {"sha": "d" * 40}, "merge_base_commit": {"sha": "d" * 40}}}, "main moved")]


def _github(answers, seen=None):
    """The real read_base over GitHub's own answers: rules/branches/main, that ruleset, the PR, main...head."""
    import importlib
    import json
    from types import SimpleNamespace
    fresh = importlib.util.module_from_spec(ex.__spec__)              # the fixture replaces read_base on the module
    ex.__spec__.loader.exec_module(fresh)

    def pick(body, jq):
        def at(path):
            value = body
            for name in path.strip().lstrip(".").split("."):
                value = value[name]
            return value
        return body if jq == "." else [at(p) for p in jq.strip("[]").split(",")]

    def run(cmd, **kw):
        path, jq = cmd[4].split("/", 3)[3], cmd[6]
        if seen is not None:
            seen.append((path, kw["env"]["GH_TOKEN"], kw["timeout"]))
        body = {"rules": RULES, "rulesets": BINDING, "pulls": OPEN, "compare": UP_TO_DATE, **answers}[path.split("/")[0]]
        return SimpleNamespace(returncode=int(body is None), stdout="" if body is None else json.dumps(pick(body, jq)))
    return lambda number, head, token: fresh.read_base(number, head, token, run=run)


def test_no_call_unless_the_reviewed_change_is_merged(ready):
    """Every refusal, before the spend (the grant stays usable) and between the spend and the call (settled: no call)."""
    db, task, gh = ready

    def go(*bases):
        turn = iter(bases)
        return ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke,
                          base_fn=lambda *a: next(turn)(*a), sleep=lambda s: None)
    for answers, why in REFUSED:
        _grant(db, task)
        out = go(_github(answers))
        assert out["outcome"] == "REFUSED" and why in out["reason"] and "grant_spent" not in out, answers
        assert ex.grant_denial(db, task, SHA) is None, answers
        out = go(_github({}), _github(answers))                       # it changed after the spend
        assert out["outcome"] == "REFUSED" and why in out["reason"] and out["grant_spent"] is True, answers
        assert ex.attempt_of(db, task.key)["no_call"] is True and gh.calls == [], answers
    assert len(gh.revoked) == 2 * len(REFUSED)
    _grant(db, task)
    assert go(_github({}), _github({"rules": APP_ONLY + RULES}))["outcome"] == "MERGED" and len(gh.calls) == 1


def test_read_base_checks_the_pr_and_asks_by_commit():
    seen = []
    assert _github({}, seen)(7, SHA, "ghs_t") == TIP and {t for _, t, _ in seen} == {"ghs_t"}
    assert [p for p, _, _ in seen] == ["rules/branches/main?per_page=100", "rulesets/1", "pulls/7", f"compare/main...{SHA}"]
    assert sum(t for _, _, t in seen) + ex.MERGE_CALL_TIMEOUT + 20 < merge_authority.LOCK_WAIT


def _diff(diff=b"diff --git a/x b/x\n+a\n", **span):
    import json
    from types import SimpleNamespace
    body = {"merge_base_commit": {"sha": "e" * 40}, "files": [{}], "total_commits": 1, "commits": [{"parents": [{}]}], **span}
    return ex.read_diff(7, SHA, mint_fn=lambda: ("ghs_read", FUTURE, BOT), revoke_fn=lambda t: None, run=lambda cmd, **kw:
                        SimpleNamespace(returncode=0, stdout=diff if "-H" in cmd else json.dumps(body).encode()))[1]


def test_only_a_plain_line_of_commits_is_read():
    assert _diff()
    for span in ({"commits": [{"parents": [{}, {}]}]}, {"total_commits": 2}, {"commits": [], "total_commits": 0}):
        with pytest.raises(merge_review.Unreviewable):
            _diff(**span)


def test_the_diff_is_githubs_bytes():
    assert "a = 2\r    print" in _diff(b"diff --git a/x b/x\n+    a = 2\r    print('x')\n")       # never shown as a new line
    with pytest.raises(merge_review.Unreviewable, match="UTF-8"):
        _diff(b"diff --git a/x b/x\n+\xff\n")


def test_same_pr_and_head_never_called_for_another_task(ready):
    db, task, gh = ready
    _grant(db, task)
    merge_authority.record_call(7, SHA)                               # the call was made under another task's key
    assert _run(db, task, gh) == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_consumed"} and gh.calls == []
    with pytest.raises(ValueError, match="for this PR at this head .*close the PR and continue in a new task"):
        _grant(db, task)


def test_the_last_check_reads_the_calls_too(ready):
    db, task, gh = ready
    _grant(db, task)
    reads = []

    def read(number):
        reads.append(1)
        if len(reads) == 2:
            merge_authority.record_call(7, SHA)
        return gh.read(number)
    out = ex.execute(db, task, facts_fn=read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "REFUSED" and gh.calls == []


def test_a_revocation_is_recorded_before_it_waits(ready, monkeypatch):
    import contextlib
    db, task, _ = ready
    signature, at_lock = _grant(db, task)["signature"], []

    @contextlib.contextmanager
    def busy():
        at_lock.append(merge_authority.denial(task.key, signature, 7, SHA))
        raise merge_authority.Unavailable("the merge authority directory is locked")
        yield
    monkeypatch.setattr(merge_authority, "lock", busy)
    with pytest.raises(merge_authority.Unavailable):
        ex.revoke_grant(db, task.key, actor=FID)
    assert at_lock == ["merge_grant_revoked"]


def _locked_error():
    from sqlalchemy.exc import OperationalError
    return OperationalError("select for update", {}, Exception("lock timeout"))


def test_a_held_row_lock_means_no_call(ready, monkeypatch):
    """The row stays locked at the last check: no call, the grant is void and the token is revoked."""
    db, task, gh = ready
    _grant(db, task)
    authorize, n = gate.authorize, []

    def locked(*a, **kw):
        n.append(1)
        if len(n) == 2:
            raise _locked_error()
        return authorize(*a, **kw)
    monkeypatch.setattr(gate, "authorize", locked)
    out = _run(db, task, gh)
    assert out["outcome"] == "REFUSED" and "locked" in out["reason"] and gh.calls == [] and out["token_revoked"] is True
    assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"


def test_a_locked_grant_row_never_ends_the_pass(host, monkeypatch):
    db, task, gh = host
    _grant(db, task)
    _drop = merge_authority.withdraw(task.key)                        # live in the database, withdrawn in the ledger
    assert _drop

    def locked(*a, **kw):
        raise _locked_error()
    monkeypatch.setattr(ex, "_grant_row", locked)
    assert _tick(db, gh) == [] and gh.calls == []
    assert "merge_host" not in [i["kind"] for i in _shown_ledger(None)]        # a held note is no unusable row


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
