"""C6 merge executor: held rows, the review pass, a pause, and grants across releases and API starts."""
import secrets
import time

import pytest
from sqlalchemy import select

from app import merge_authority, merge_review, models, stage_c_merge_app, stage_c_merge_executor as ex, stage_c_merge_view as view, stage_c_merge_grant as grants, stage_c_merge_reader as reader
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)
from tests.test_c6_merge import (  # noqa: F401 (fixtures)
    BOT, GitHub, RELEASE, _drop_reviews, _grant, _grant_key, _intents, _pg_engine, _base, _run, _tick, host, ready,
)


def test_pg_held_row_never_stops_the_host(monkeypatch):
    """The worker holds rows the host needs: at the gate, and after the call. The host's own connections wait a bounded time
    in every transaction; the pass goes on, the token is revoked and the call stays known."""
    import time as _time
    from sqlalchemy import text
    from sqlalchemy.orm import Session as _S
    from app import stage_c_merge_host
    monkeypatch.setattr(reader, "ROW_LOCK_WAIT", "300ms")
    monkeypatch.setattr(reader, "enabled", lambda: True)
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


def test_a_spent_grant_of_another_task_does_not_replace_a_revoked_one(ready):
    """Both grants are real, for one PR and head; the worker copies this pass's spend id onto the other task's grant."""
    import copy
    db, task, gh = ready
    twin = models.Task(**{**{c.name: copy.deepcopy(getattr(task, c.name)) for c in models.Task.__table__.columns
                             if c.name not in ("id", "key", "dedupe_key")}, "key": "TASK-0099"})
    db.add(twin)
    db.commit()
    for p in merge_review.PROVIDERS:
        merge_authority.write_review("TASK-0099", SHA, p, {"pr": 7, "base": "e" * 40, "head": SHA, "diff": "f" * 64, "verdict": "APPROVE",
                                                            "contract": merge_review.contract(twin)})
    other = dict(grants.issue_grant(db, twin, SHA, SHA, founder=FID))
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
    (item,) = [i for i in view.attention(db) if i["kind"] == "merge_refused"]
    assert "Recreate the merge host" in item["why"]
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", RELEASE)                                 # recreated: the same grant is used
    _tick(db, gh)
    assert len(gh.calls) == 1


def test_a_host_of_another_release_still_records_its_earlier_merge(ready, monkeypatch):
    db, task, gh = ready
    _grant(db, task)
    gh.completes = False                                                              # the call is made, its outcome unknown
    _run(db, task, gh)
    assert ex.attempt_of(db, task.key)["state"] == "IN_FLIGHT"
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "8" * 40)
    gh.facts.update(state="closed", merged=True, merged_by=BOT, merge_commit=MERGE)
    assert _run(db, task, gh)["outcome"] == "MERGED" and len(gh.calls) == 1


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


@pytest.mark.parametrize("second, denial", [("APPROVE", None), ("REJECT", "merge_review_rejected")])
def test_the_hosts_own_reviewers_settle_codexs_quota_before_the_change_is_shown(ready, tmp_path, monkeypatch, second, denial):
    """The wiring of the merge host itself, up to what a merge is judged by."""
    import re
    from app import providers, stage_c_merge_host as host
    db, task, _ = ready
    _drop_reviews(tmp_path)
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setenv(reader.FLAG, "true")
    asked = []

    class Remote:
        def __init__(self, name, url):
            self.name = name

        def run(self, prompt, schema, **kw):
            probe = prompt == providers.PROBE
            asked.append((self.name, probe))
            if self.name == "codex":
                return providers.ProviderResult("codex", providers.Health.QUOTA_EXHAUSTED, error="subscription usage limit reached")
            shown = sum(1 for a in asked if a == ("claude", False))
            return providers.ProviderResult("claude", providers.Health.AVAILABLE, output={
                "verdict": second if shown == 2 else "APPROVE", "fingerprint": re.search(r'"fingerprint": "([0-9a-f]{64})"', prompt).group(1), "findings": []})
    held = {}
    with monkeypatch.context() as m:
        m.setattr(host.providers, "RemoteProvider", Remote)
        m.setattr(reader, "review_pass", lambda db, reviewers: held.update(reviewers))
        m.setattr(host.time, "sleep", lambda s: (_ for _ in ()).throw(KeyboardInterrupt))
        with pytest.raises(KeyboardInterrupt):
            host._reviews()
    out = reader.review_pass(db, held, diff_fn=lambda n, h: ("e" * 40, "diff"))
    assert asked == [("claude", False), ("codex", True), ("claude", False)] and out["claude-reviewer"] == second
    assert merge_review.denial(task, reader._number(task), out["head"]) == denial
