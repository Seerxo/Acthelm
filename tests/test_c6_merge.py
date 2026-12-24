"""C6 merge executor: it merges a READY_TO_MERGE Stage C PR only under a live founder merge grant for that exact head,
through the existing merge gate, with a short-lived App token that is revoked on every path; off by default. The other tests/test_c6_merge_*.py use the fixtures defined here."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app import enums, merge_authority, merge_review, models, stage_c_merge_app, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (autouse)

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


def _intents(db):
    return [i for i, t in merge_authority.tokens().items() if "shown_from" in t]


def _drop_reviews(tmp_path):
    for f in (tmp_path / "authority/host").glob("*.review"):
        f.unlink()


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
    assert seen["cmd"][:4] == ["timeout", "-k", "2", "30"]
    # Both the target branch and the commit are named: a PR retargeted after the last read cannot take the merge elsewhere.
    assert seen["cmd"][4:-2] == ["gh", "api", "--method", "POST", f"repos/{ex.stage_c_merge_gate.REPOSITORY}/merges", "-f", "base=main", "-f", f"head={SHA}"]
    assert seen["cmd"][-1].startswith("commit_message=Merge pull request #7 ")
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


def test_api_revoke_reports_a_call_only_the_ledger_knows(env, monkeypatch):   # noqa: F811
    """A worker that deleted or restored the row does not turn a merge call into "nothing was started"."""
    monkeypatch.setattr(merge_authority, "records", lambda key: {("s" * 64, "called")})
    monkeypatch.setattr(ex, "revoke_grant", lambda *a, **k: False)
    r = _founder().post("/tasks/TASK-0045/merge/revoke", headers=ASSERT)
    assert r.json() == {"revoked": False, "attempt": "IN_FLIGHT"}


def test_api_revoke_says_revoked_when_the_attempt_cannot_be_read(env, monkeypatch):   # noqa: F811
    """The revocation is durable by then: a database or ledger that fails afterwards does not turn it into an error, nor
    into "before any merge started"."""
    from sqlalchemy.exc import OperationalError

    def fails(exc):
        return lambda *a: (_ for _ in ()).throw(exc)
    monkeypatch.setattr(merge_authority, "records", fails(merge_authority.Unavailable("disk")))
    for revoked in (True, False):
        monkeypatch.setattr(ex, "revoke_grant", lambda *a, **k: revoked)
        for attempt_of in (lambda *a: None, fails(OperationalError("select", {}, Exception("gone")))):     # the ledger, the database
            monkeypatch.setattr(ex, "attempt_of", attempt_of)
            r = _founder().post("/tasks/TASK-0045/merge/revoke", headers=ASSERT)
            assert (r.status_code, r.json()) == (200, {"revoked": revoked, "attempt": "UNKNOWN"})


def test_the_route_passes_the_arrival_of_the_request(env, monkeypatch):   # noqa: F811
    """Taken before the route's first database read, which can stall."""
    import time
    from app import main
    at = []
    real = main._by_key

    def reads(*a):
        at.append(time.monotonic())
        return real(*a)

    def issue(*a, received, **k):
        at.append(received)
        raise ValueError("x")
    monkeypatch.setattr(main, "_by_key", reads)
    monkeypatch.setattr(ex, "issue_grant", issue)
    assert _founder().post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=ASSERT).status_code == 422
    assert at[1] < at[0]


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
