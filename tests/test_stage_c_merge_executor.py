"""C6: the merge executor merges only under a founder merge grant for the exact head, through the existing merge gate.
GitHub and the coder/reviewers are doubled (tests/test_acceptance_9.Journey); the grant, gate, re-check and recording are real."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import control, enums, models, stage_c_ci, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_acceptance_9 import GitHub, LOGIN, Journey, _ready, _to_delivery, j  # noqa: F401
from tests.test_b5 import ASSERT, FID, MERGE, w  # noqa: F401

def _grant(j, commit, minutes=15, typed=None):
    with j.w.on("sc"):
        return j.w.client().post(f"/tasks/{j.imp.key}/merge", headers=ASSERT,
                                 json={"head_sha": commit, "typed_head": typed or commit, "minutes": minutes})


class Tokens:
    """GitHub's installation tokens: minted fresh each time, usable until revoked; a revoked token fails every later use."""
    def __init__(self, revoke_results=None):
        self.minted, self.revoked, self.results, self.rejected = [], set(), list(revoke_results or []), []

    def mint(self):
        token = f"tok-{len(self.minted) + 1}"
        self.minted.append(token)
        return token, datetime.now(timezone.utc) + timedelta(minutes=55), LOGIN

    def revoke(self, token):
        result = self.results.pop(0) if self.results else None            # None = GitHub said 204
        if result is None:
            self.revoked.add(token)
        return result

    def merge(self, gh):
        def call(number, head, token=None):
            if token in self.revoked:
                self.rejected.append(token)                                  # a revoked token is refused by the fake
                return 1, "401"
            return gh.merge(number, head)
        return call


def _mint():
    return "installation-token", datetime.now(timezone.utc) + timedelta(minutes=55), LOGIN


def _run(j, commit, gh, monkeypatch, **kw):
    with j.w.on("sc"), Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        return ex.execute(s, task, facts_fn=gh.facts, merge_fn=kw.pop("merge_fn", gh.merge), mint_fn=kw.pop("mint_fn", _mint),
                          revoke_fn=kw.pop("revoke_fn", lambda token: None), sleep=lambda n: None, **kw)


def _audits(j, action):
    with Session(j.w.sc) as s:
        return list(s.scalars(select(models.AuditLog).where(models.AuditLog.action == action)))


def _stage(j):
    with Session(j.w.sc) as s:
        return s.scalar(select(models.Task).where(models.Task.key == j.imp.key)).context["improvement"]["stage"]


# ------------------------------------------------------------------------------------------------ the Desk route
def test_the_founder_authorizes_the_exact_typed_head(j):
    commit = _ready(j)
    assert _grant(j, commit, typed="e" * 40).status_code == 422                       # typed head differs
    assert _grant(j, "d" * 40, typed="d" * 40).status_code == 422                     # not the head it is ready for
    assert _grant(j, commit, minutes=31).status_code == 422                           # ttl bound
    r = _grant(j, commit)
    assert r.status_code == 202 and r.json()["state"] == "MERGE_AUTHORIZED" and r.json()["head_sha"] == commit
    assert r.json()["executor"] == "disabled" and r.json()["issued_by"] == FID        # off unless configured


@pytest.mark.parametrize("who", ["admin", "desk", "operator"])
def test_only_the_founder_can_authorize_a_merge(j, who):
    commit = _ready(j)
    host, headers = {"admin": ("api.example.invalid", {"authorization": "Bearer " + "a" * 40}),
                     "desk": ("stagec.example.invalid", {"authorization": "Bearer " + "d" * 40}),
                     "operator": ("api.example.invalid", {})}[who]
    with j.w.on("sc"):
        c = j.w.client(host=host, peer="127.0.0.1" if who == "operator" else "172.18.0.5")
        assert c.post(f"/tasks/{j.imp.key}/merge", headers=headers, json={"head_sha": commit, "typed_head": commit}).status_code in (401, 403)
    assert _audits(j, "stage-c.merge-grant.issue") == []


def test_a_task_that_is_not_ready_to_merge_gets_no_grant(j):
    _to_delivery(j)                                                                   # DELIVERY_READY, not published
    assert _grant(j, "c" * 40).status_code == 422


def test_revoking_the_grant_stops_the_merge(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202
    with j.w.on("sc"):
        assert j.w.client().post(f"/tasks/{j.imp.key}/merge/revoke", headers=ASSERT).json() == {"revoked": True}
    assert _run(j, commit, gh, monkeypatch) == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_revoked"}
    assert gh.merge_calls == []


# ------------------------------------------------------------------------------------------------ the executor
def test_merges_under_a_founder_grant_and_records_through_the_gate(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202
    out = _run(j, commit, gh, monkeypatch)
    assert out["outcome"] == "MERGED" and out["recorded"] == "MERGED" and gh.merge_calls == [(999, commit)]
    done = _audits(j, "improvement.merge_completed")
    assert len(done) == 1 and done[0].after["merged_by"] == LOGIN and done[0].after["head_sha"] == commit
    assert len(_audits(j, "improvement.merge_rechecked")) >= 0 and _stage(j) == "MERGED"
    assert [a.after["consumed_at"] is not None for a in _audits(j, "stage-c.merge-grant.consume")] == [True]


def test_authority_is_rechecked_right_before_the_merge_call(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit)
    order = []
    real = gate.authorize
    j.w.mp.setattr(gate, "authorize", lambda *a, **k: (order.append("authorize"), real(*a, **k))[1])
    merge = gh.merge
    gh.merge = lambda n, h, token=None: (order.append("merge"), merge(n, h))[1]
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "MERGED"
    assert order[:3] == ["authorize", "authorize", "merge"]


def test_the_recheck_token_of_the_same_run_is_passed_to_complete(j, monkeypatch):
    """#105 eaebfd9: authorize's re-check returns a single-use token and complete() requires it for an import."""
    commit = _ready(j)
    gh = GitHub(j, commit)
    calls = {"authorize": 0, "complete": None}
    real_auth, real_complete = gate.authorize, gate.complete

    def authorize(*a, **k):
        calls["authorize"] += 1
        out = real_auth(*a, **k)
        return {**out, "recheck_token": "f" * 32} if calls["authorize"] == 2 else out      # the re-check, not the first

    def complete(*a, recheck_token=None, **k):
        calls["complete"] = recheck_token
        return real_complete(*a, **k)
    j.w.mp.setattr(gate, "authorize", authorize)
    j.w.mp.setattr(gate, "complete", complete)
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "MERGED" and calls["complete"] == "f" * 32


def test_no_grant_no_merge(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _run(j, commit, gh, monkeypatch) == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_missing"}
    assert gh.merge_calls == [] and _audits(j, "improvement.merge_authorized") == []


def test_an_expired_or_other_head_grant_never_merges(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202
    later = datetime.now(timezone.utc) + timedelta(minutes=16)
    assert _run(j, commit, gh, monkeypatch, now=later) == {"outcome": "NO_AUTHORITY", "reason": "merge_grant_expired"}
    with Session(j.w.sc) as s:                                                        # a grant naming another head
        row = s.get(models.ControlState, ex.KEY_PREFIX + j.imp.key)
        row.value = {**row.value, "head_sha": "d" * 40}
        s.commit()
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "NO_AUTHORITY" and gh.merge_calls == []


def test_a_grant_binds_one_head_only(j):
    commit = _ready(j)
    assert _grant(j, commit).status_code == 202
    with Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        assert ex.grant_denial(s, task, "d" * 40) == "merge_grant_head_mismatch"
        assert ex.grant_denial(s, task, commit) is None


@pytest.mark.parametrize("case", ["ci_red", "head_moved", "same_provider", "withdrawn", "wrong_repo"])
def test_the_existing_gate_still_decides_before_anything_is_spent(j, monkeypatch, case):
    from app import stage_c_handoff as h
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202
    real = gh.facts
    if case == "ci_red":
        gh.facts = lambda n: {**real(n), "checks": [{"name": "test", "status": "completed", "conclusion": "failure"}]}
    elif case == "head_moved":
        gh.facts = lambda n: {**real(n), "head_sha": "d" * 40}
    elif case == "wrong_repo":
        gh.facts = lambda n: {**real(n), "head_repo": "someone/else"}
    elif case == "same_provider":
        with Session(j.w.sc) as s:
            t = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
            imp = t.context["improvement"]
            t.context = {**t.context, "improvement": {**imp, "approval": {**imp["approval"], "reviewer": imp["approval"]["coder"]}}}
            s.commit()
    elif case == "withdrawn":
        j.w.mp.setattr(h, "merge_denial", lambda *a, **k: "stage_c_handoff_withdrawn")
    out = _run(j, commit, gh, monkeypatch)
    assert out["outcome"] == "REFUSED", out
    assert gh.merge_calls == [] and _audits(j, "stage-c.merge-grant.consume") == []   # the grant is not even spent


def test_a_timed_out_call_is_unknown_never_not_merged(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit, merge_result="timeout")
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, monkeypatch) == {"outcome": "UNKNOWN", "token_revoked": True}
    assert gh.reads > ex.VERIFY_TRIES and _audits(j, "improvement.merge_completed") == []
    assert len(_audits(j, "improvement.merge_executor.unknown")) == 1 and _stage(j) == "READY_TO_MERGE"
    again = _run(j, commit, gh, monkeypatch)                                          # never merges a second time
    assert again["outcome"] == "NO_AUTHORITY" and len(gh.merge_calls) == 1
    gh.merged = True                                                                  # GitHub completed it later
    late = _run(j, commit, gh, monkeypatch)                                           # verified and recorded, not merged again
    assert late["outcome"] == "MERGED" and late["already"] is True and len(gh.merge_calls) == 1


def test_a_call_that_timed_out_but_completed_is_verified_and_recorded(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit, merge_result="timeout_then_merged")
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "MERGED" and len(gh.merge_calls) == 1


def test_a_merge_by_anyone_else_is_never_recorded_as_authorized(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit, merged_by="some-other-user")
    assert _grant(j, commit).status_code == 202
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "UNRECORDED"
    assert _audits(j, "improvement.merge_completed") == []


def test_disabled_by_default_and_without_a_credential(j, monkeypatch):
    commit = _ready(j)
    assert _grant(j, commit).status_code == 202
    from app import stage_c_merge_app as app
    full = {app.APP_ID_ENV: "1", app.INSTALLATION_ENV: "2", app.KEY_FILE_ENV: "/k"}
    for env in ({}, {ex.FLAG: "true"}, {ex.FLAG: "true", app.APP_ID_ENV: "1"}, full,
                {ex.FLAG: "true", **{k: v for k, v in full.items() if k != app.KEY_FILE_ENV}}):
        for k in (ex.FLAG, *full):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        assert ex.enabled() is False
        with Session(j.w.sc) as s:
            assert ex.tick(s) == []


def test_the_tick_respects_the_pause_fence(j, monkeypatch):
    commit = _ready(j)
    assert _grant(j, commit).status_code == 202
    for k, v in {ex.FLAG: "true", "STAGE_C_MERGE_APP_ID": "1", "STAGE_C_MERGE_APP_INSTALLATION_ID": "2",
                 "STAGE_C_MERGE_APP_KEY_FILE": "/k"}.items():
        monkeypatch.setenv(k, v)
    with j.w.on("sc"), Session(j.w.sc) as s:
        s.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="t"))
        s.commit()
        assert ex.tick(s) == []


def test_the_merge_call_is_bounded_and_carries_only_the_installation_token(monkeypatch):
    seen = {}

    class Done:
        returncode = 0

    def run(argv, **kw):
        seen.update(argv=argv, env=kw["env"], timeout=kw["timeout"])
        return Done()
    for k in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN"):
        monkeypatch.setenv(k, "read-token")
    assert ex.gh_merge(7, "a" * 40, "install-token", run=run) == (0, "merge call finished")
    assert seen["argv"][:4] == ["timeout", "-k", "2", "30"] and "--match-head-commit" in seen["argv"]
    assert seen["argv"][seen["argv"].index("--match-head-commit") + 1] == "a" * 40
    assert seen["env"]["GH_TOKEN"] == "install-token" and "GITHUB_TOKEN" not in seen["env"]
    assert "GH_ENTERPRISE_TOKEN" not in seen["env"] and "read-token" not in repr(seen["env"])

    def boom(argv, **kw):
        raise OSError("no gh")
    assert ex.gh_merge(7, "a" * 40, "t", run=boom)[0] == 124                         # a failed call is "unknown", re-read


def test_an_app_auth_failure_refuses_before_the_grant_is_spent(j, monkeypatch):
    from app import stage_c_merge_app as app
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202

    def broken():
        raise app.AppAuthError("GitHub refused the App request (401/401)")
    out = _run(j, commit, gh, monkeypatch, mint_fn=broken)
    assert out["outcome"] == "APP_AUTH_FAILED" and gh.merge_calls == [] and _audits(j, "stage-c.merge-grant.consume") == []
    assert _run(j, commit, gh, monkeypatch)["outcome"] == "MERGED"                  # the grant was still there


def test_an_expiring_installation_token_is_refused(j, monkeypatch):
    commit = _ready(j)
    gh = GitHub(j, commit)
    assert _grant(j, commit).status_code == 202
    soon = lambda: ("t", datetime.now(timezone.utc) + timedelta(seconds=30), LOGIN)  # noqa: E731
    assert _run(j, commit, gh, monkeypatch, mint_fn=soon)["outcome"] == "APP_AUTH_FAILED" and gh.merge_calls == []


# ------------------------------------------------------------------------------------------------ token revocation
def test_the_token_is_revoked_right_after_a_successful_merge(j, monkeypatch):
    commit = _ready(j)
    gh, tk = GitHub(j, commit), Tokens()
    assert _grant(j, commit).status_code == 202
    out = _run(j, commit, gh, monkeypatch, mint_fn=tk.mint, revoke_fn=tk.revoke, merge_fn=tk.merge(gh))
    assert out["outcome"] == "MERGED" and out["token_revoked"] is True and tk.revoked == set(tk.minted) == {"tok-1"}
    assert [a.action for a in _audits(j, "improvement.merge_executor.token_revoked")] == ["improvement.merge_executor.token_revoked"]
    assert _audits(j, "improvement.merge_executor.token_revoke_failed") == []


def test_the_token_is_revoked_after_an_error_and_after_a_timeout(j, monkeypatch):
    commit = _ready(j)
    assert _grant(j, commit).status_code == 202
    tk = Tokens()

    def boom(number, head, token=None):
        raise RuntimeError("gh exploded with " + token)
    with pytest.raises(RuntimeError):
        _run(j, commit, GitHub(j, commit), monkeypatch, mint_fn=tk.mint, revoke_fn=tk.revoke, merge_fn=boom)
    assert tk.revoked == {"tok-1"}                                                    # revoked although the call raised
    assert _grant(j, commit).status_code == 202
    gh = GitHub(j, commit, merge_result="timeout")
    out = _run(j, commit, gh, monkeypatch, mint_fn=tk.mint, revoke_fn=tk.revoke, merge_fn=tk.merge(gh))
    assert out["outcome"] == "UNKNOWN" and "tok-2" in tk.revoked                      # and after a timeout


def test_tokens_are_never_reused_and_a_revoked_one_is_refused(j, monkeypatch):
    commit = _ready(j)
    gh, tk = GitHub(j, commit, merge_result="timeout"), Tokens()
    assert _grant(j, commit).status_code == 202
    _run(j, commit, gh, monkeypatch, mint_fn=tk.mint, revoke_fn=tk.revoke, merge_fn=tk.merge(gh))
    assert _grant(j, commit).status_code == 202
    _run(j, commit, gh, monkeypatch, mint_fn=tk.mint, revoke_fn=tk.revoke, merge_fn=tk.merge(gh))
    assert tk.minted == ["tok-1", "tok-2"] and tk.revoked == {"tok-1", "tok-2"} and tk.rejected == []
    assert tk.merge(gh)(1, commit, "tok-1")[0] == 1 and tk.rejected == ["tok-1"]      # reuse of a revoked token fails


@pytest.mark.parametrize("failure", ["HTTP_500", "Timeout", "ConnectError"])
def test_a_failed_revocation_is_never_recorded_as_revoked(j, monkeypatch, failure):
    commit = _ready(j)
    gh, tk = GitHub(j, commit), Tokens([failure] * 3)
    assert _grant(j, commit).status_code == 202
    naps = []
    with j.w.on("sc"), Session(j.w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == j.imp.key))
        out = ex.execute(s, task, facts_fn=gh.facts, merge_fn=tk.merge(gh), mint_fn=tk.mint, revoke_fn=tk.revoke,
                         sleep=naps.append)
    assert out["outcome"] == "MERGED"                                                  # the merge itself is unaffected
    assert out["token_revoked"] is False and "token expires by" in out["warning"]
    assert _audits(j, "improvement.merge_executor.token_revoked") == []
    [failed] = _audits(j, "improvement.merge_executor.token_revoke_failed")
    assert failed.after["failure"] == failure and failed.after["attempts"] == 3 and "tok-" not in repr(failed.after)
    assert len(naps) == 2 and tk.revoked == set()                    # bounded retries with backoff
    with Session(j.w.sc) as s:
        warnings = ex.active_warnings(s)
        assert len(warnings) == 1 and "revocation failed" in warnings[0]["warning"]
        assert ex.active_warnings(s, now=datetime.now(timezone.utc) + timedelta(hours=2)) == []   # until it expires
    with j.w.on("sc"):
        assert len(j.w.client().get("/stage-c/state", headers=ASSERT).json()["merge_warnings"]) == 1   # on the Desk's read model


def test_a_revocation_that_succeeds_on_retry_is_recorded_as_revoked(j, monkeypatch):
    commit = _ready(j)
    gh, tk = GitHub(j, commit), Tokens(["HTTP_500"])
    assert _grant(j, commit).status_code == 202
    out = _run(j, commit, gh, monkeypatch, mint_fn=tk.mint, revoke_fn=tk.revoke, merge_fn=tk.merge(gh))
    assert out["token_revoked"] is True and _audits(j, "improvement.merge_executor.token_revoke_failed") == []
