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
    assert [o["outcome"] for o in out] == ["NO_AUTHORITY"] and len(gh.calls) == 1      # a spent grant authorizes nothing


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
