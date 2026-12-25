"""The founder's merge authorization: who gives it, what makes one count, and what ends it."""
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.exc import TimeoutError as PoolTimeout

from app import audit, merge_authority, merge_review, models, stage_c_merge_grant as grants, stage_c_merge_reader
from tests.test_founder_authorization import FID
from tests.test_stage_c_merge_gate import SHA, _ready, _same_repository_publishing  # noqa: F401 (autouse)

RELEASE = "7" * 40
DIFF = "f" * 64                                       # merge_review.digest of the change; the text itself is not used here


@pytest.fixture(autouse=True)
def _grant_key(monkeypatch, tmp_path):
    monkeypatch.setenv("STAGE_C_MERGE_GRANT_KEY", "k" * 48)
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", RELEASE)
    (tmp_path / "authority/host").mkdir(mode=0o700, parents=True)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / "authority"))
    _reviewed()


def _reviewed():
    """_ready()'s task, approved at SHA by the merge host's own review (merge_review)."""
    asked = {"objective": "fix", "success_criteria": "reviewed CI"}
    for p in merge_review.PROVIDERS:
        merge_authority.write_review("TASK-0070", SHA, p, {"pr": 7, "base": "e" * 40, "head": SHA, "contract": asked,
                                                           "diff": DIFF, "verdict": "APPROVE"})


@pytest.fixture
def ready():
    db, task, _ = _ready()
    db.commit()                                       # issue_grant re-reads the task under its row lock
    return db, task


def _grant(db, task, **kw):
    return grants.issue_grant(db, task, SHA, SHA, founder=FID, **kw)


def _drop_reviews(tmp_path):
    for f in (tmp_path / "authority/host").glob("*.review"):
        f.unlink()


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


def test_only_founder_issues_grant(ready):
    db, task = ready
    with pytest.raises(PermissionError):
        grants.issue_grant(db, task, SHA, SHA, founder="operator:local")
    for head, typed, ttl in ((SHA, "c" * 40, 15), ("c" * 40, "c" * 40, 15), (SHA, SHA, 31)):
        with pytest.raises(ValueError):
            grants.issue_grant(db, task, head, typed, founder=FID, ttl=timedelta(minutes=ttl))
    assert db.get(models.ControlState, grants.KEY_PREFIX + task.key) is None


@pytest.mark.parametrize("case", ["other-head", "revoked", "expired", "forged-issuer"])
def test_a_grant_that_says_something_else_does_not_count(ready, case):
    db, task = ready
    if case == "expired":
        _grant(db, task, now=datetime.now(timezone.utc) - timedelta(hours=1))
    else:
        _grant(db, task)
    row = db.get(models.ControlState, grants.KEY_PREFIX + task.key)
    if case == "other-head":
        row.value = {**row.value, "head_sha": "c" * 40}
    elif case == "forged-issuer":                     # a row edited to name someone else than the audited founder
        row.value = {**row.value, "issued_by": "founder:access:intruder@example.com"}
    elif case == "revoked":
        assert grants.revoke_grant(db, task.key, actor=FID) is True
    db.commit()
    assert grants.grant_denial(db, task, SHA) == {"other-head": "merge_grant_invalid", "forged-issuer": "merge_grant_invalid",
                                                  "revoked": "merge_grant_revoked", "expired": "merge_grant_expired"}[case]


def test_agents_that_are_paused_get_no_grant(ready, monkeypatch):
    from app import control
    db, task = ready
    monkeypatch.setattr(control, "agents_paused", lambda db: True)
    with pytest.raises(ValueError, match="agents are paused"):
        _grant(db, task)
    assert merge_authority.records(task.key) == set() and grants._grant_row(db, task.key) is None


def test_a_grant_is_live_for_its_head_only_and_replaces_the_older_one(ready):
    db, task = ready
    first = _grant(db, task)
    assert grants.grant_denial(db, task, SHA) is None and grants.grant_denial(db, task, "c" * 40) == "merge_grant_head_mismatch"
    second = _grant(db, task)
    assert merge_authority.denial(task.key, first["signature"], 7, SHA) == "merge_grant_revoked"
    assert merge_authority.denial(task.key, second["signature"], 7, SHA) is None and grants.grant_denial(db, task, SHA) is None


def test_forged_grant_never_counts(ready):
    """Every service shares the database credential, so a grant and its audit row can be written
    without the founder. Without the key only the API and the merge host hold, nothing about a grant can be made up or
    changed: not a whole grant, not any field the founder authorized."""
    db, task = ready
    real = _grant(db, task)
    assert grants._signed(real, 7) and not grants._signed(real, 8) and not grants._signed(real, None)   # the task now names another PR
    late = (datetime.now(timezone.utc) + timedelta(minutes=29)).isoformat()
    forged = [{k: v for k, v in real.items() if k != "signature"}, {**real, "signature": ""}, {**real, "signature": None},
              {**real, "signature": "0" * 64}, {**real, "expires_at": late}, {**real, "pr_number": 8},
              {**real, "issued_at": (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()}]
    for value in forged:
        row = grants._grant_row(db, task.key)
        row.value = value
        db.add(models.AuditLog(actor=FID, action="stage-c.merge-grant.issue", entity_type="control_state",
                               entity_key=row.key, after=value))                       # the audit row is forged too
        db.commit()
        assert grants.grant_denial(db, task, SHA) == "merge_grant_signature_invalid", value
    db.query(models.AuditLog).filter(models.AuditLog.action == "stage-c.merge-grant.issue").delete()
    _grant(db, task)


def test_no_grant_key_no_grant(ready, monkeypatch):
    """No key (or a short one): the API issues nothing and a merge host accepts nothing. Another key verifies nothing."""
    db, task = ready
    _grant(db, task)
    for key in ("", "short", "x" * 48):
        monkeypatch.setenv("STAGE_C_MERGE_GRANT_KEY", key)
        assert grants.grant_denial(db, task, SHA) == "merge_grant_signature_invalid"
        if len(key) < 32:
            with pytest.raises(ValueError, match="cannot be signed"):
                _grant(db, task)


def test_database_cannot_undo_authority(ready, monkeypatch, tmp_path):
    """The worker's database credential restores, swaps or erases rows; the ledger it cannot write decides."""
    db, task = ready
    def restore(value):
        db.query(models.ControlState).filter_by(key=grants.KEY_PREFIX + task.key).delete()
        db.add(models.ControlState(key=grants.KEY_PREFIX + task.key, value=value, updated_by=FID))
        db.add(models.AuditLog(actor=FID, action="stage-c.merge-grant.issue", entity_type="control_state",
                               entity_key=grants.KEY_PREFIX + task.key, after=value))       # its audit row forged as well
        db.commit()
    revoked = _grant(db, task)
    restore({"task_key": task.key})                              # swapped away while the founder revokes
    assert grants.revoke_grant(db, task.key, actor=FID)
    restore(revoked)
    assert grants.grant_denial(db, task, SHA) == "merge_grant_revoked"
    replaced, live = _grant(db, task), _grant(db, task)
    restore(replaced)                                            # the founder's newer grant withdraws the older one
    assert grants.grant_denial(db, task, SHA) == "merge_grant_revoked"
    restore(live)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", "/dev/null")   # not provisioned
    assert grants.grant_denial(db, task, SHA) == "merge_authority_unavailable"
    with pytest.raises(ValueError, match="cannot be recorded"):
        _grant(db, task)
    for _ in range(2):                                           # a retry never reads as "nothing left to revoke"
        with pytest.raises(merge_authority.Unavailable):
            grants.revoke_grant(db, task.key, actor=FID)
    (tmp_path / "new/host").mkdir(parents=True)
    monkeypatch.setenv("STAGE_C_MERGE_AUTHORITY_DIR", str(tmp_path / "new"))   # lost and recreated empty
    _reviewed()
    restore(live)
    assert grants.grant_denial(db, task, SHA) == "merge_grant_not_issued"
    spent = _grant(db, task)
    for kind in ("spent", "called"):                             # as a merge host records them
        merge_authority.record(task.key, spent["signature"], kind)
    assert grants.grant_denial(db, task, SHA) == "merge_grant_consumed"
    db.delete(grants._grant_row(db, task.key))                       # and the row erased
    db.commit()
    with pytest.raises(ValueError, match="may already have been made for this task"):
        _grant(db, task)


def test_a_pr_and_head_already_called_get_no_grant(ready):
    db, task = ready
    merge_authority.record_call(7, SHA)                                  # under another task
    with pytest.raises(ValueError, match="for this PR at this head"):
        _grant(db, task)
    assert merge_authority.records(task.key) == set()


def test_issue_and_revoke_hold_ledger_lock(ready, monkeypatch):
    """A grant issued between a revocation's enumeration and its return stayed live. Both now hold
    the ledger lock from before their first read until their database half is committed."""
    db, task = ready
    held, commit = [], db.commit
    def committing():
        try:
            with merge_authority.lock(0):
                held.append(False)
        except merge_authority.Unavailable:
            held.append(True)
        commit()
    monkeypatch.setattr(db, "commit", committing)
    _grant(db, task)
    assert grants.revoke_grant(db, task.key, actor=FID) and held == [True, True]


def test_issue_taken_back(ready, monkeypatch):
    """The commit of a new grant reaches the database and then fails, or fails at once: the ledger takes it back. If that
    fails too, the founder is told that it may be live."""
    from sqlalchemy.exc import OperationalError
    db, task = ready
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
        assert grants._grant_row(db, task.key) is not None                                  # the first one landed
        assert grants.grant_denial(db, task, SHA) == "merge_grant_revoked"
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


def test_without_the_hosts_own_review_nothing_is_granted(ready, tmp_path):
    """The database's approval passes the gate; the worker could have written it."""
    db, task = ready
    _grant(db, task)
    _drop_reviews(tmp_path)
    assert grants.grant_denial(db, task, SHA) == "merge_review_missing"
    with pytest.raises(ValueError, match="no approving review"):
        _grant(db, task)


def test_a_waiting_authorization_is_refused_after_a_revocation(ready):
    """The founder authorizes, the database stalls, the founder revokes: the request that still waits authorizes nothing."""
    import time
    db, task = ready
    clicked = time.monotonic()
    assert grants.revoke_grant(db, task.key, actor=FID) is False              # nothing issued yet, and reported so
    with pytest.raises(ValueError, match="revoked.* while this request waited"):
        _grant(db, task, received=clicked)
    assert merge_authority.records(task.key) == set()                     # refused before anything is recorded
    _grant(db, task)                                                     # a new click is a new decision


def test_a_click_while_a_revocation_waits_for_the_ledger_is_refused(ready, monkeypatch):
    """The revocation is reported done only after it held the lock: it ends every request that arrived before that."""
    import contextlib
    import time
    db, task = ready
    real, clicks = merge_authority.lock, []

    @contextlib.contextmanager
    def waits(*a):
        clicks.append(time.monotonic())
        with real(*a):
            yield
    with monkeypatch.context() as m:
        m.setattr(merge_authority, "lock", waits)
        grants.revoke_grant(db, task.key, actor=FID)
    with pytest.raises(ValueError, match="revoked.* while this request waited"):
        _grant(db, task, received=clicks[0])


def test_a_revocation_that_gave_up_waiting_still_ends_a_stalled_authorization(ready, monkeypatch):
    """The authorization holds the lock while the database stalls; the revocation finds no grant yet and gives up."""
    db, task = ready
    monkeypatch.setattr(grants, "_REVOKED", {})
    real, record, refused = merge_authority.lock, audit.record, []

    def stalls(*a, **k):
        if k.get("action") == "stage-c.merge-grant.issue" and not refused:
            refused.append(1)
            with monkeypatch.context() as m, pytest.raises(merge_authority.Unavailable, match="locked"):
                m.setattr(merge_authority, "lock", lambda *_: real(0.1))
                m.setattr(merge_authority, "withdraw", lambda key: False)          # it looked before the grant was recorded
                m.setattr(grants, "_revoke_row", lambda *_, **__: False)               # the row is locked, too
                grants.revoke_grant(db, task.key, actor=FID)
        return record(*a, **k)
    monkeypatch.setattr(audit, "record", stalls)
    with pytest.raises(ValueError, match="revoked.* while this request waited"):
        _grant(db, task)
    assert refused == [1] and {kind for _, kind in merge_authority.records(task.key)} == {"issued", "void"}
    _grant(db, task)                                                                # a new click is a new decision


def test_a_revocation_without_a_database_connection_is_reported_not_done(ready, monkeypatch):
    db, task = ready
    _grant(db, task)

    def exhausted(*a, **k):
        raise PoolTimeout("QueuePool limit reached")
    monkeypatch.setattr(grants, "_revoke_row", exhausted)
    with pytest.raises(merge_authority.Unavailable, match="the database is busy"):
        grants.revoke_grant(db, task.key, actor=FID)
    assert "void" in {kind for _, kind in merge_authority.records(task.key)}         # no merge follows all the same


def test_the_time_limit_runs_from_the_founders_click(ready, monkeypatch):
    import time
    db, task = ready
    monkeypatch.setattr(grants, "_REVOKED", {})                               # this process's other tests revoked too
    with pytest.raises(ValueError, match="longer than its time limit"):
        _grant(db, task, received=time.monotonic() - 16 * 60)
    grant = _grant(db, task, received=time.monotonic() - 10 * 60)
    left = datetime.fromisoformat(grant["expires_at"]) - datetime.now(timezone.utc)
    assert timedelta(minutes=4) < left <= timedelta(minutes=5)


def test_a_revocation_is_recorded_before_it_waits(ready, monkeypatch):
    import contextlib
    db, task = ready
    signature, at_lock = _grant(db, task)["signature"], []

    @contextlib.contextmanager
    def busy():
        at_lock.append(merge_authority.denial(task.key, signature, 7, SHA))
        raise merge_authority.Unavailable("the merge authority directory is locked")
        yield
    monkeypatch.setattr(merge_authority, "lock", busy)
    with pytest.raises(merge_authority.Unavailable):
        grants.revoke_grant(db, task.key, actor=FID)
    assert at_lock == ["merge_grant_revoked"]


def test_a_revocation_bounds_its_waits_before_it_reads(ready, monkeypatch):
    db, task = ready
    order, bound, attempt = [], grants._bound_locks, grants.attempt_of
    monkeypatch.setattr(grants, "_bound_locks", lambda d: order.append("bound") or bound(d))
    monkeypatch.setattr(grants, "attempt_of", lambda *a: order.append("read") or attempt(*a))
    grants.revoke_grant(db, task.key, actor=FID)
    assert order == ["bound", "read", "bound"]


def test_a_task_renamed_while_the_founder_authorizes_it_is_refused(ready, monkeypatch):
    """The key is a database value. The founder names TASK-0071; the worker gives the row its true key back meanwhile."""
    from sqlalchemy import update
    db, task = ready
    task.key = "TASK-0071"
    db.commit()
    assert task.key == "TASK-0071"
    bound = grants._bound_locks

    def renamed(d):
        d.execute(update(models.Task).where(models.Task.id == task.id).values(key="TASK-0070")
                  .execution_options(synchronize_session=False))
        bound(d)
    with monkeypatch.context() as m:
        m.setattr(grants, "_bound_locks", renamed)
        with pytest.raises(ValueError, match="the task changed while this request waited"):
            _grant(db, task)
    db.commit()
    assert merge_authority.records("TASK-0070") == merge_authority.records("TASK-0071") == set()


def test_pg_a_held_row_cannot_hold_up_a_revocation(monkeypatch):
    """A worker holding the task row: the revocation is in the ledger at once and answers after the bounded lock wait."""
    import time as _time
    from sqlalchemy.orm import Session as _S
    monkeypatch.setattr(stage_c_merge_reader, "ROW_LOCK_WAIT", "300ms")
    engine = _pg_engine()
    try:
        db, task, _ = _ready(engine)
        db.commit()
        key = task.key
        signature = _grant(db, task)["signature"]
        with _S(engine) as worker, _S(engine) as api:
            worker.scalar(select(models.Task).where(models.Task.key == key).with_for_update())
            worker.scalar(select(models.ControlState).where(models.ControlState.key == grants.KEY_PREFIX + key).with_for_update())
            started = _time.monotonic()
            with pytest.raises(merge_authority.Unavailable, match="locked"):
                grants.revoke_grant(api, key, actor=FID)
            assert _time.monotonic() - started < 5
            assert merge_authority.denial(key, signature, 7, SHA) == "merge_grant_revoked"
            with pytest.raises(ValueError, match="locked"):
                _grant(api, api.scalar(select(models.Task).where(models.Task.key == key)))
            worker.rollback()
    finally:
        db.close()
        models.Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.mark.parametrize("api_release", ["", "7" * 7])
def test_no_grant_without_a_named_release(ready, monkeypatch, api_release):
    db, task = ready
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", api_release)
    with pytest.raises(ValueError, match="COMPANY_OS_GIT_SHA"):
        _grant(db, task)
    db.rollback()
    assert grants._grant_row(db, task.key) is None


def test_the_release_of_a_grant_is_signed(ready, monkeypatch):
    db, task = ready
    _grant(db, task)
    row = grants._grant_row(db, task.key)
    row.value = {**row.value, "release": "8" * 40}
    db.commit()
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    assert grants.grant_denial(db, task, SHA) == "merge_grant_signature_invalid"


def test_two_unnamed_releases_are_not_the_same_release(ready, monkeypatch):
    db, task = ready
    _grant(db, task)
    row = grants._grant_row(db, task.key)
    unnamed = {**row.value, "release": None}
    row.value = {**unnamed, "signature": grants._signature(unnamed)}                      # even signed and issued
    merge_authority.record_issued(task.key, row.value["signature"])
    db.commit()
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "")
    assert grants.grant_denial(db, task, SHA) == "merge_host_other_release"


def test_the_withdrawal_at_start_waits_for_a_merge_call_under_way(ready):
    """A call that passed its last check cannot be stopped: the withdrawal is done only after it returned."""
    import threading
    db, task = ready
    _grant(db, task)
    done = threading.Event()
    with merge_authority.lock():                                                      # as the merge host holds it
        t = threading.Thread(target=lambda: (merge_authority.withdraw_unused(), done.set()))
        t.start()
        assert not done.wait(0.3)
        assert grants.grant_denial(db, task, SHA) == "merge_grant_revoked"                 # but already seen by a last check
    t.join(10)
    assert done.is_set()


def test_a_withdrawn_grant_is_said_to_be_withdrawn_on_a_recreated_host(ready, monkeypatch):
    db, task = ready
    _grant(db, task)
    merge_authority.withdraw_unused()
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    assert grants.grant_denial(db, task, SHA) == "merge_grant_revoked"


UNPROVEN = (
    None, "x", {}, {"state": "IN_FLIGHT"}, {"state": "UNRESOLVED"}, {"state": "UNRESOLVED", "pr_state": "closed"},
    {"state": "MERGED"}, {"state": "MERGED_UNRECORDED"}, {"state": "NOT_MERGED"}, {"state": "NEW_STATE", "no_call": True},
    {"state": "NOT_MERGED", "no_call": "yes"})


def _refused(db, task):
    with pytest.raises(ValueError, match="no settled outcome"):
        _grant(db, task)


def test_grant_needs_no_call_proof(ready):
    """One test over every state (not parametrized: the release test-id budget is shared with the whole repository)."""
    db, task = ready
    _grant(db, task)
    for attempt in UNPROVEN:
        row = grants._grant_row(db, task.key, lock=True)
        row.value = {**row.value, "consumed_at": "2026-01-01T00:00:00+00:00", "attempt": attempt}
        db.commit()
        _refused(db, task)
        assert grants._grant_row(db, task.key).value["attempt"] == attempt, attempt        # the evidence is untouched


def test_a_task_that_is_not_ready_at_that_head_gets_no_grant(ready):
    db, task = ready
    for change in ({"status": "BLOCKED"}, {"context": {**task.context, "improvement": {**task.context["improvement"], "stage": "CI"}}}):
        before = {k: getattr(task, k) for k in change}
        for k, v in change.items():
            setattr(task, k, v)
        db.commit()
        with pytest.raises(ValueError, match="not READY_TO_MERGE for that exact head"):
            _grant(db, task)
        for k, v in before.items():
            setattr(task, k, v)
        db.commit()
    _grant(db, task)


def test_a_process_of_another_release_does_not_accept_the_grant(ready, monkeypatch):
    db, task = ready
    _grant(db, task)
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    assert "merge_host_other_release" == grants.grant_denial(db, task, SHA)


def test_the_row_alone_can_end_a_grant_but_not_make_one(ready):
    """The ledger says live; what the row says against it still counts."""
    db, task = ready
    value = _grant(db, task)
    row = grants._grant_row(db, task.key)
    for change, why in (({"revoked_at": "x"}, "merge_grant_revoked"), ({"consumed_at": "x"}, "merge_grant_consumed")):
        row.value = {**value, **change}
        db.commit()
        assert grants.grant_denial(db, task, SHA) == why
    row.value, row.updated_by = value, "worker"
    db.commit()
    assert "merge_grant_invalid" == grants.grant_denial(db, task, SHA)


def test_a_pr_that_was_opened_again_is_not_retired(ready):
    """revoke_grant looked before the row was locked; the decision is made under the lock."""
    db, task = ready
    _spent(db, task, {"state": "UNRESOLVED", "head": SHA, "pr_state": "open"})
    assert grants._retire(db, task.key, actor=FID, reason="x") is False
    assert "retired_at" not in grants.attempt_of(db, task.key)


def test_a_proven_missing_call_frees_the_task(ready):
    db, task = ready
    _spent(db, task, {"state": "NOT_MERGED", "no_call": True, "head": SHA})
    _grant(db, task)
    assert grants.grant_denial(db, task, SHA) is None


def _spent(db, task, attempt):
    _grant(db, task)
    row = grants._grant_row(db, task.key)
    row.value = {**row.value, "consumed_at": "2026-01-01T00:00:00+00:00", "attempt": attempt}
    db.commit()


@pytest.mark.parametrize("why,attempt,actor", [
    ("retired", {"pr_state": "closed"}, FID), ("open PR", {"pr_state": "open"}, FID), ("operator", {"pr_state": "closed"}, "operator:host"),
    ("settled", {"pr_state": "closed", "state": "NOT_MERGED"}, FID), ("merged", {"pr_state": "closed", "merged_on_github": True}, FID)])
def test_only_the_founder_retires_an_open_attempt_of_a_closed_pr(ready, why, attempt, actor):
    db, task = ready
    _spent(db, task, {"state": "UNRESOLVED", "head": SHA, **attempt})
    assert grants.revoke_grant(db, task.key, actor=actor) is True             # withdrawn in every case
    a = grants.attempt_of(db, task.key)
    assert (a.get("retired_at") is not None) == (why == "retired")
    assert task.context["improvement"]["stage"] == ("ABANDONED" if why == "retired" else "READY_TO_MERGE")
    assert a["state"] == ("MERGED_UNRECORDED" if why == "merged" else attempt.get("state", "UNRESOLVED"))    # nothing is claimed
    with pytest.raises(ValueError):
        _grant(db, task)


@pytest.mark.parametrize("actor", ["worker", "", None])
def test_only_the_founder_or_an_operator_revokes(ready, actor):
    db, task = ready
    _grant(db, task)
    with pytest.raises(PermissionError):
        grants.revoke_grant(db, task.key, actor=actor)
    assert grants.grant_denial(db, task, SHA) is None


def test_revoking_goes_on_when_the_task_is_malformed(ready):
    db, task = ready
    _grant(db, task)
    row = grants._grant_row(db, task.key)
    row.value = {**row.value, "consumed_at": "x", "attempt": {"state": "UNRESOLVED", "head": SHA, "pr_state": "closed"}}
    task.context = ["x"]
    db.commit()
    assert grants.revoke_grant(db, "TASK-0070", actor=FID) is True and grants._grant_row(db, "TASK-0070").value["revoked_at"]


def test_a_grant_recorded_while_a_revocation_waits_for_the_lock_is_withdrawn(ready, monkeypatch):
    """The withdrawal before the lock cannot see it; the one under the lock does."""
    import contextlib
    db, task = ready
    monkeypatch.setattr(grants, "_revoke_row", lambda *a, **k: False)
    real, late = merge_authority.lock, "b" * 64

    @contextlib.contextmanager
    def after_another():
        with real():
            merge_authority.record_issued(task.key, late)
            yield
    monkeypatch.setattr(merge_authority, "lock", after_another)
    assert grants.revoke_grant(db, task.key, actor=FID) is True
    assert (late, "void") in merge_authority.records(task.key)


def test_a_grant_for_more_than_30_minutes_does_not_count(ready, monkeypatch):
    """Whatever issued it: the merge host judges the limit itself."""
    db, task = ready
    with monkeypatch.context() as m:
        m.setattr(grants, "GRANT_MAX_TTL", timedelta(hours=2))
        _grant(db, task, ttl=timedelta(minutes=31))
        assert grants.grant_denial(db, task, SHA) is None                             # nothing else is wrong with it
    assert grants.grant_denial(db, task, SHA) == grants.INVALID
