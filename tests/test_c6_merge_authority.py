"""C6 merge executor: the ledger outside the database, the reviews it needs, and GitHub's own rules."""
from datetime import datetime, timedelta, timezone

import pytest

from app import enums, merge_authority, merge_review, models, stage_c_merge_app, stage_c_merge_executor as ex, stage_c_merge_gate as gate
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import SHA, _same_repository_publishing  # noqa: F401 (fixture)
from tests.test_c6_merge import (  # noqa: F401 (fixtures)
    BOT, FUTURE, _actions, _drop_reviews, _grant, _grant_key, _reviewed, _run, _shown, _shown_ledger, _tick, host,
    ready,
)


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


def test_an_old_verdict_does_not_end_the_review_pass(ready, tmp_path, monkeypatch):
    """TASK-0070 has one verdict and its other reviewer has no quota: the next head is reviewed in the same pass."""
    db, task, _ = ready
    _drop_reviews(tmp_path)
    db.add(models.Task(key="TASK-0071", title="later", objective="other", success_criteria="reviewed CI",
                       context={**task.context}, status=enums.TaskStatus.REVIEW, priority=enums.Priority.P1))
    db.commit()
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    quota = []

    def approve(packet):
        return {"verdict": "APPROVE", "fingerprint": packet["fingerprint"]}

    def codex(packet):
        if not quota:
            raise RuntimeError("no quota")
        return approve(packet)
    reviewers = {**{p: approve for p in merge_review.PROVIDERS}, "codex": codex}
    read = lambda number, head: ("e" * 40, "diff")                                                          # noqa: E731
    assert ex.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0070"        # Claude's verdict
    merge_authority.write_try("TASK-0071", SHA, {"at": "2099-01-01T00:00:00+00:00"})  # TASK-0070 is tried first again
    quota.append(1)
    assert ex.review_pass(db, reviewers, diff_fn=read)["task"] == "TASK-0071"


def test_the_review_pass_writes_a_kept_rejection_when_the_ledger_is_back(ready, tmp_path, monkeypatch):
    """Its head is no longer waiting for a review, and no other head is: the pass itself must write it."""
    db, task, _ = ready
    _drop_reviews(tmp_path)
    monkeypatch.setattr(merge_review, "_UNWRITTEN", {})
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(ex.FLAG, "true")
    asked = []

    def reject(packet):
        asked.append(1)
        return {"verdict": "REJECT", "fingerprint": packet["fingerprint"], "findings": ["why"]}

    def full(*a):
        raise merge_authority.Unavailable("disk full")
    reviewers, read = {p: reject for p in merge_review.PROVIDERS}, lambda number, head: ("e" * 40, "diff")
    with monkeypatch.context() as m:
        m.setattr(merge_authority, "write_review", full)
        ex.review_pass(db, reviewers, diff_fn=read)
        ex.review_pass(db, reviewers, diff_fn=read)                      # still full: the pass goes on, nobody is asked again
    assert asked == [1] and merge_authority.head_reviews(SHA) == []
    ex.review_pass(db, reviewers, diff_fn=read)
    assert [r[2]["verdict"] for r in merge_authority.head_reviews(SHA)] == ["REJECT"] and merge_review._UNWRITTEN == {}
    assert asked == [1] and merge_review.denial(task, 7, SHA) == "merge_review_rejected"


def test_the_route_authorizes_only_the_task_it_names(ready, monkeypatch):
    from types import SimpleNamespace

    from fastapi import HTTPException

    from app import approval_identity, main
    db, task, _ = ready
    monkeypatch.setattr(approval_identity, "require_founder", lambda r: SimpleNamespace(id=FID))
    monkeypatch.setattr(main, "_by_key", lambda *a: task)
    body = SimpleNamespace(head_sha=SHA, typed_head=SHA, minutes=15)
    with pytest.raises(HTTPException, match="another task"):
        main.merge_task("TASK-0071", body, SimpleNamespace(state=SimpleNamespace(received=None)), db)
    assert merge_authority.records(task.key) == set()


def test_a_waiting_authorization_is_refused_after_a_revocation(ready):
    """The founder authorizes, the database stalls, the founder revokes: the request that still waits authorizes nothing."""
    import time
    db, task, gh = ready
    clicked = time.monotonic()
    assert ex.revoke_grant(db, task.key, actor=FID) is False              # nothing issued yet, and reported so
    with pytest.raises(ValueError, match="revoked, .* while this request waited"):
        _grant(db, task, received=clicked)
    assert merge_authority.records(task.key) == set()                     # refused before anything is recorded
    assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY" and gh.calls == []
    _grant(db, task)                                                     # a new click is a new decision
    assert _run(db, task, gh)["outcome"] == "MERGED"


def test_a_click_while_a_revocation_waits_for_the_ledger_is_refused(ready, monkeypatch):
    """The revocation is reported done only after it held the lock: it ends every request that arrived before that."""
    import contextlib
    import time
    db, task, gh = ready
    real, clicks = merge_authority.lock, []

    @contextlib.contextmanager
    def waits(*a):
        clicks.append(time.monotonic())
        with real(*a):
            yield
    with monkeypatch.context() as m:
        m.setattr(merge_authority, "lock", waits)
        ex.revoke_grant(db, task.key, actor=FID)
    with pytest.raises(ValueError, match="revoked, .* while this request waited"):
        _grant(db, task, received=clicks[0])
    assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY" and gh.calls == []


def test_a_revocation_that_gave_up_waiting_still_ends_a_stalled_authorization(ready, monkeypatch):
    """The authorization holds the lock while the database stalls; the revocation finds no grant yet and gives up."""
    db, task, gh = ready
    monkeypatch.setattr(ex, "_REVOKED", {})
    real, record, refused = merge_authority.lock, ex.audit.record, []

    def stalls(*a, **k):
        if k.get("action") == "stage-c.merge-grant.issue" and not refused:
            refused.append(1)
            with monkeypatch.context() as m, pytest.raises(merge_authority.Unavailable, match="locked"):
                m.setattr(merge_authority, "lock", lambda *_: real(0.1))
                m.setattr(merge_authority, "withdraw", lambda key: False)          # it looked before the grant was recorded
                m.setattr(ex, "_revoke_row", lambda *_, **__: False)               # the row is locked, too
                ex.revoke_grant(db, task.key, actor=FID)
        return record(*a, **k)
    monkeypatch.setattr(ex.audit, "record", stalls)
    with pytest.raises(ValueError, match="revoked, .* while this request waited"):
        _grant(db, task)
    assert refused == [1] and {kind for _, kind in merge_authority.records(task.key)} == {"issued", "void"}
    assert _run(db, task, gh)["outcome"] != "MERGED" and gh.calls == []
    _grant(db, task)                                                                # a new click is a new decision
    assert _run(db, task, gh)["outcome"] == "MERGED"


def test_a_task_renamed_while_the_founder_authorizes_it_is_refused(ready, monkeypatch):
    """The key is a database value. The founder names TASK-0071; the worker gives the row its true key back meanwhile."""
    from sqlalchemy import update
    db, task, gh = ready
    task.key = "TASK-0071"
    db.commit()
    assert task.key == "TASK-0071"
    bound = ex._bound_locks

    def renamed(d):
        d.execute(update(models.Task).where(models.Task.id == task.id).values(key="TASK-0070")
                  .execution_options(synchronize_session=False))
        bound(d)
    with monkeypatch.context() as m:
        m.setattr(ex, "_bound_locks", renamed)
        with pytest.raises(ValueError, match="the task changed while this request waited"):
            _grant(db, task)
    db.commit()
    assert merge_authority.records("TASK-0070") == merge_authority.records("TASK-0071") == set()
    assert _run(db, task, gh)["outcome"] == "NO_AUTHORITY" and gh.calls == []


def test_a_revocation_without_a_database_connection_is_reported_not_done(ready, monkeypatch):
    db, task, _ = ready
    _grant(db, task)

    def exhausted(*a, **k):
        raise ex.PoolTimeout("QueuePool limit reached")
    monkeypatch.setattr(ex, "_revoke_row", exhausted)
    with pytest.raises(merge_authority.Unavailable, match="the database is busy"):
        ex.revoke_grant(db, task.key, actor=FID)
    assert "void" in {kind for _, kind in merge_authority.records(task.key)}         # no merge follows all the same


def test_a_revocation_bounds_its_waits_before_it_reads(ready, monkeypatch):
    db, task, _ = ready
    order, bound, attempt = [], ex._bound_locks, ex.attempt_of
    monkeypatch.setattr(ex, "_bound_locks", lambda d: order.append("bound") or bound(d))
    monkeypatch.setattr(ex, "attempt_of", lambda *a: order.append("read") or attempt(*a))
    ex.revoke_grant(db, task.key, actor=FID)
    assert order == ["bound", "read", "bound"]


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


def test_the_time_limit_runs_from_the_founders_click(ready, monkeypatch):
    import time
    db, task, _ = ready
    monkeypatch.setattr(ex, "_REVOKED", {})                               # this process's other tests revoked too
    with pytest.raises(ValueError, match="longer than its time limit"):
        _grant(db, task, received=time.monotonic() - 16 * 60)
    grant = _grant(db, task, received=time.monotonic() - 10 * 60)
    left = datetime.fromisoformat(grant["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(minutes=4) < left <= timedelta(minutes=5)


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
