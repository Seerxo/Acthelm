"""C6 merge executor: the ledger outside the database, the reviews it needs, and GitHub's own rules."""
from datetime import datetime, timedelta, timezone

import pytest

from app import merge_authority, merge_review, models, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import SHA, _same_repository_publishing  # noqa: F401 (fixture)
from tests.test_c6_merge import (  # noqa: F401 (fixtures)
    BOT, FUTURE, _actions, _drop_reviews, _grant, _grant_key, _reviewed, _run, _base, _shown, _shown_ledger, _tick, host,
    ready,
)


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
REFUSED = [({"rules": []}, "no active ruleset"), ({"rules": RULES[:3]}, "no active ruleset"),
           ({"rules": [RULES[0], RULES[1], RULES[3]]}, "no active ruleset"),                    # no pull request required
           ({"rules": [{**RULES[2], "ruleset_id": 2}, RULES[3]]}, "no active ruleset"),          # required by a ruleset nobody checked
           ({"rules": {}}, "no active ruleset"),
           ({"rules": APP_ONLY}, "no active ruleset"),
           ({"rules": [{**r, "ruleset_id": None} for r in RULES]}, "no active ruleset"),
           *(({"rulesets": {**BINDING, "current_user_can_bypass": may}}, "bind the merge App")
             for may in ("always", "pull_requests_only", "exempt", None, True, "")),
           ({"rulesets": {**BINDING, "enforcement": "evaluate"}}, "bind the merge App"), ({"rulesets": None}, "did not answer rulesets"),
           ({"rules": _strict(strict_required_status_checks_policy=False)}, "no active ruleset"),
           ({"rules": _strict(required_status_checks=[])}, "no active ruleset"),
           ({"rules": _strict(required_status_checks=[{"context": "python-tests"}, {"context": "trufflehog"}])}, "no active ruleset"), ({"rules": None}, "did not answer rules"),
           ({"pulls": {**OPEN, "base": {"ref": "other"}}}, "no longer open"), ({"pulls": {**OPEN, "state": "closed"}}, "no longer open"),
           ({"pulls": {**OPEN, "head": {"sha": "c" * 40}}}, "no longer open"), ({"pulls": None}, "did not answer pulls"),
           ({"compare": {**UP_TO_DATE, "base_commit": {"sha": "d" * 40}, "behind_by": 1, "status": "diverged"}}, "main moved"),
           ({"compare": {**UP_TO_DATE, "merge_base_commit": {"sha": "d" * 40}}}, "main moved"),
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


@pytest.mark.parametrize("change, reason", [("withdrawn", "merge_grant_revoked"), ("expired", "merge_grant_expired")])
def test_the_grant_is_judged_after_the_last_database_read(ready, monkeypatch, change, reason):
    """The database can stall in any read. A grant withdrawn or expired meanwhile is never used."""
    db, task, gh = ready
    _grant(db, task)
    paused, reads = ex._paused, []

    def stalls(d):
        reads.append(1)
        if len(reads) == 2:                                   # the read right before the call
            if change == "withdrawn":
                merge_authority.withdraw(task.key)            # what a revocation writes before it waits for the lock
            else:
                later = datetime.now(timezone.utc) + timedelta(hours=1)
                monkeypatch.setattr(ex, "_now", lambda now=None: later)
        return paused(d)
    monkeypatch.setattr(ex, "_paused", stalls)
    out = _run(db, task, gh)
    assert len(reads) == 2 and out["outcome"] == "REFUSED" and out["reason"] == reason and gh.calls == []


@pytest.mark.parametrize("write", ["record_call", "record"])
def test_a_grant_that_expires_while_the_call_is_recorded_is_not_used(ready, monkeypatch, write):
    db, task, gh = ready
    _grant(db, task)
    real, later = getattr(merge_authority, write), datetime.now(timezone.utc) + timedelta(hours=1)

    def stalls(*a):
        real(*a)
        if write == "record_call" or a[2] == "called":
            monkeypatch.setattr(ex, "_now", lambda now=None: later)
    monkeypatch.setattr(merge_authority, write, stalls)
    out = _run(db, task, gh)
    assert out["outcome"] == "REFUSED" and out["reason"] == "merge_grant_expired" and gh.calls == []
    assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"


@pytest.mark.parametrize("write", ["record_call", "record"])
@pytest.mark.parametrize("change,reason", [
    ("withdrawn", "merge_grant_revoked"), ("rejected", "merge_review_rejected"), ("paused", "agents are paused"),
    ("locked", ex.LOCKED), ("malformed", "the last check failed (AttributeError)")])
def test_a_change_while_the_call_is_recorded_stops_it(ready, monkeypatch, write, change, reason):
    from sqlalchemy import update

    from app import control
    db, task, gh = ready
    db.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": False}, updated_by="founder"))
    db.commit()
    _grant(db, task)
    real = getattr(merge_authority, write)

    def stalls(*a):
        real(*a)
        if write == "record_call" or a[2] == "called":
            if change == "withdrawn":
                merge_authority.withdraw(task.key)
            elif change == "paused":                         # the row itself, behind the back of the session that read it before
                db.execute(update(models.ControlState).where(models.ControlState.key == control._PAUSE_KEY)
                           .values(value={"paused": True}).execution_options(synchronize_session=False))
            elif change == "malformed":
                db.execute(update(models.ControlState).where(models.ControlState.key == control._PAUSE_KEY)
                           .values(value=["x"]).execution_options(synchronize_session=False))
            elif change == "locked":
                def locked(d):
                    raise ex.OperationalError("x", {}, Exception("lock timeout"))
                monkeypatch.setattr(ex, "_paused", locked)
            else:
                merge_authority.write_review("TASK-0999", SHA, "codex", {"verdict": "REJECT", "head": SHA})
    monkeypatch.setattr(merge_authority, write, stalls)
    out = _run(db, task, gh)
    assert out["outcome"] == "REFUSED" and out["reason"] == reason and gh.calls == []
    assert ex.attempt_of(db, task.key)["state"] == "NOT_MERGED"


def test_a_rejection_written_during_the_last_reads_is_seen(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    paused, reads = ex._paused, []

    def rejects(d):
        reads.append(1)
        if len(reads) == 2:
            merge_authority.write_review("TASK-0999", SHA, "codex", {"verdict": "REJECT", "head": SHA})
        return paused(d)
    monkeypatch.setattr(ex, "_paused", rejects)
    out = _run(db, task, gh)
    assert out["reason"] == "merge_review_rejected" and gh.calls == []
    assert merge_authority.calls() == set()                              # refused before a call is on record


def test_a_rejection_between_the_two_review_reads_is_seen(ready, monkeypatch):
    db, task, _ = ready
    read = merge_authority.read_review
    monkeypatch.setattr(merge_review, "rejections", lambda head: [])
    monkeypatch.setattr(merge_authority, "read_review", lambda k, h, p: {**read(k, h, p), "verdict": "REJECT"})
    assert merge_review.denial(task, 7, SHA) == "merge_review_rejected"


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


def test_only_the_grant_this_pass_spent_passes_the_last_check(ready):
    db, task, _ = ready
    _grant(db, task)
    v = {**ex._grant_row(db, task.key).value, "spend_id": "s", "attempt": {"spend_id": "s", "state": "IN_FLIGHT"}}

    def late(**changes):
        return ex._late_denial({**v, **changes}, task.key, v["signature"], 7, SHA, None, "s")
    assert late() != "merge_grant_replaced"
    for changes in ({"spend_id": "t"}, {"attempt": {**v["attempt"], "spend_id": "t"}}, {"attempt": {**v["attempt"], "state": "NOT_MERGED"}},
                    {"attempt": None}, {"task_key": "TASK-0071"}, {"signature": "0" * 64}):
        assert late(**changes) == "merge_grant_replaced", changes


def test_an_authorization_that_changed_after_the_spend_stops_the_call(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    real, ids = ex.stage_c_merge_gate.authorize, iter((1, 2))
    monkeypatch.setattr(ex.stage_c_merge_gate, "authorize", lambda *a, **k: {**real(*a, **k), "authorization_id": next(ids)})
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, mint_fn=gh.mint, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["reason"] == "authorization changed" and gh.calls == []


def test_the_merge_token_is_asked_for_with_the_merge_permissions(ready, monkeypatch):
    from app import stage_c_merge_app
    db, task, gh = ready
    _grant(db, task)
    seen = []
    monkeypatch.setattr(stage_c_merge_app, "installation_token", lambda permissions: seen.append(permissions) or gh.mint())
    out = ex.execute(db, task, facts_fn=gh.read, merge_fn=gh.merge, revoke_fn=gh.revoke, sleep=lambda s: None)
    assert out["outcome"] == "MERGED" and seen == [stage_c_merge_app.MERGE_PERMISSIONS]


def test_a_paused_host_reads_and_merges_nothing(ready, monkeypatch):
    from app import control, stage_c_merge_reader
    db, task, gh = ready
    _grant(db, task)
    monkeypatch.setattr(stage_c_merge_reader, "enabled", lambda: True)
    monkeypatch.setattr(control, "agents_paused", lambda db: True)
    assert ex.tick(db, facts_fn=lambda n: pytest.fail("read"), merge_fn=gh.merge) == [] and gh.calls == []
