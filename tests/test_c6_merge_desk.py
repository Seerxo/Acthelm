"""The merge in the Desk: its routes are the founder's, and what Needs you and the Merge panel show survives any stored value."""
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app import (api_auth, desk, enums, merge_authority, merge_authority as ledger, merge_review, models, stage_c_merge_app,
                 stage_c_merge_executor as ex, stage_c_merge_grant as grants, stage_c_merge_reader as reader, stage_c_merge_view as view)
from tests.test_c6_merge import (BOT, FUTURE, GitHub, _actions, _base, _grant, _grant_key, _pg_engine, _reviewed, _run, _shown, _tick, host,  # noqa: F401 (fixtures)
                                 ready)
from tests.test_founder_authorization import ASSERT, CALLERS, FID, _c, _founder, env  # noqa: F401 (fixture)
from tests.test_stage_c_merge_gate import MERGE, SHA, _ready, _same_repository_publishing  # noqa: F401 (fixture)

DEEP = json.loads("[" * 300 + "]" * 300)


def _row(db):
    return db.scalar(select(models.ControlState).where(models.ControlState.key == grants.KEY_PREFIX + "TASK-0070"))


def test_disabled_host_is_seen(env, monkeypatch):   # noqa: F811
    """Before it is enabled the founder can see that the host runs and reads GitHub, without any grant; from the ledger."""
    def seen():
        r = _founder().get("/stage-c/state", headers=ASSERT).json()["merge_host"]
        return r["state"], r["running"], r["github_read"]
    assert seen() == ("disabled", False, None)
    monkeypatch.setenv(reader.FLAG, "false")
    monkeypatch.setattr(stage_c_merge_app, "configured", lambda: True)
    monkeypatch.setattr(reader, "read_token_check", lambda: ("ghs_read", FUTURE))
    monkeypatch.setattr(stage_c_merge_app, "revoke_installation_token", lambda t: None)
    assert ex.tick(None) == [] and seen() == ("disabled", True, "ok")
    _ready_db = _ready()[0]
    monkeypatch.setenv(reader.FLAG, "true")
    ex.tick(_ready_db)
    assert seen() == ("enabled", True, "ok")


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
    monkeypatch.setattr(grants, "revoke_grant", lambda *a, **k: False)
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
        monkeypatch.setattr(grants, "revoke_grant", lambda *a, **k: revoked)
        for attempt_of in (lambda *a: None, fails(OperationalError("select", {}, Exception("gone")))):     # the ledger, the database
            monkeypatch.setattr(grants, "attempt_of", attempt_of)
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
    monkeypatch.setattr(grants, "issue_grant", issue)
    assert _founder().post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA}, headers=ASSERT).status_code == 422
    assert at[1] < at[0]


def test_others_cannot_revoke(env):   # noqa: F811
    for label, headers, host in [c for c in CALLERS if c[0] in ("anonymous", "desk token")]:
        r = _c(host=host).post("/tasks/TASK-0045/merge/revoke", headers=headers)
        assert r.status_code in (401, 403), label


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


def test_a_refusal_is_not_shown_once_the_task_left_review(ready):
    """The Desk offers no Revoke then, and the host cannot use the authorization."""
    db, task, _ = ready
    _grant(db, task)
    ex._note_refusal(db, task.key, "REFUSED", "CI failed", None)
    assert [i["kind"] for i in view.attention(db)] == ["merge_refused"]
    task.status = enums.TaskStatus.BLOCKED
    db.commit()
    assert view.attention(db) == []


def test_a_revocation_that_is_not_durable_is_never_said_to_be_done(env, monkeypatch):   # noqa: F811
    def down(key):
        raise merge_authority.Unavailable("disk full")
    monkeypatch.setattr(merge_authority, "withdraw", down)
    r = _founder().post("/tasks/TASK-0045/merge/revoke", headers=ASSERT)
    assert r.status_code == 503 and "not durable yet, try again: disk full" in r.json()["detail"]


def test_the_admin_credential_cannot_revoke(env):   # noqa: F811
    """It passes the API's authentication; the revocation itself refuses it."""
    (headers, host), = [c[1:] for c in CALLERS if c[0] == "admin"]
    r = _c(host=host).post("/tasks/TASK-0045/merge/revoke", headers=headers)
    assert r.status_code == 403 and "only the founder or a host operator" in r.json()["detail"]


def test_api_reports_host_state(ready):
    db, task, gh = ready
    now = datetime.now(timezone.utc)
    assert view.host_state(now) == "disabled"                          # no heartbeat: no merge will happen
    ex._heartbeat(now)
    db.commit()
    assert view.host_state(now) == "enabled"
    assert view.host_state(now + view.HEARTBEAT_FRESH + timedelta(seconds=1)) == "disabled"   # a stopped host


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


def test_the_reason_shown_is_the_apis_text_and_stays_after_the_expiry(ready, monkeypatch):   # noqa: F811
    from datetime import datetime, timedelta, timezone
    db, task, _ = ready
    monkeypatch.setattr(view, "host_state", lambda now=None: "paused")
    _grant(db, task)
    ex._note_refusal(db, task.key, "merge_grant_revoked", "WORKER TEXT", None)
    (item,) = view.attention(db)
    assert "withdrawn" in item["why"] and "WORKER" not in item["why"] and item["action"].startswith("Authorize the merge again")
    ex._note_refusal(db, task.key, "GITHUB_UNREADABLE", "timeout", None)
    (item,) = view.attention(db)
    assert item["action"].startswith("The merge host is paused: no merge is made") and "retries until" in item["action"]
    (item,) = view.attention(db, datetime.now(timezone.utc) + timedelta(hours=1))
    assert "expired unused" in item["why"] and "timeout" in item["why"] and item["action"].startswith("Authorize the merge again")


@pytest.mark.parametrize("value", [DEEP, "\ud800", {"a": 1}, 5], ids=["deep", "surrogate", "object", "number"])
def test_no_value_in_a_record_fails_the_desk(ready, value):   # noqa: F811
    db, task, _ = ready
    _grant(db, task)
    for name in (merge_authority.STATE, merge_authority.HOST_STATE, merge_authority.REVIEWS_STATE):
        merge_authority.write_state({"at": value, "checked_at": value, "enabled": True, "problems": [
            {"row": "r", "why": value, "at": value, "commit": "a" * 40, "found": 1, "what": value}]}, name)
    row = _row(db)
    row.value = {**row.value, "consumed_at": "x", "attempt": {"state": "UNRESOLVED", "head": SHA, "started_at": value}}
    db.commit()
    items = desk._merge_attention(db)
    json.dumps(items, ensure_ascii=False).encode()
    assert len(items) >= 4 and all(i["since"] is None for i in items)


def test_a_malformed_review_record_is_a_refusal_and_no_crash(ready, monkeypatch):   # noqa: F811
    from app import main
    db, task, _ = ready
    monkeypatch.setattr(main.approval_identity, "require_founder", lambda r: SimpleNamespace(id=FID))
    merge_authority.write_try("TASK-0099", SHA, {"asks": ["x"]})
    assert merge_review.denial(task, 7, SHA) == "merge_authority_unavailable"
    with pytest.raises(ValueError):
        _grant(db, task)
    merge_authority.write_try("TASK-0070", SHA, {"asks": {}, "out": {"claude": DEEP}})
    json.dumps(main.merge_evidence("TASK-0070", None, db), ensure_ascii=False).encode()
    merge_authority.record_call(7, "e" * 40)
    merge_authority.write_state({"merges": ["x"]})
    with pytest.raises(main.HTTPException) as refused:
        main.merge_evidence("TASK-0070", None, db)
    assert refused.value.status_code == 503


def test_the_merge_view_names_a_live_authorization_and_no_other(ready, monkeypatch):   # noqa: F811
    """A page that did not issue it (a reload, a lost answer) shows it, so that the founder can withdraw it."""
    from app import main
    db, task, _ = ready
    monkeypatch.setattr(main.approval_identity, "require_founder", lambda r: SimpleNamespace(id=FID))
    until = lambda: main.merge_evidence("TASK-0070", None, db)["authorized_until"]
    assert until() is None
    _grant(db, task)
    live = _row(db).value["expires_at"]
    assert until() == live
    with monkeypatch.context() as m:                              # expired
        m.setattr(grants, "_now", lambda now: datetime.now(timezone.utc) + timedelta(hours=1))
        assert until() is None
    assert grants.authorized_until(db, task, "b" * 40) is None and grants.authorized_until(db, task, None) is None
    merge_authority.withdraw_unused()                             # what a pause and an API start do; the row still looks live
    assert not _row(db).value.get("revoked_at") and until() is None


def test_the_merge_routes_are_enforce_always():
    for path in ("/tasks/TASK-0070/merge", "/tasks/TASK-0070/merge/revoke", "/main-watch/acknowledge", "/main-watch/baseline", "/main-watch/call"):
        assert api_auth._match(api_auth.ENFORCE_ALWAYS, "POST", path)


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
    monkeypatch.setattr(view, "attention", broken)
    items = desk._merge_attention(db)
    assert [i["title"] for i in items] == ["ledger", "The merge records in the database are malformed"]
    monkeypatch.setattr(view, "attention", lambda db: db.execute(text("select no_such_column")))       # refused by the database
    assert [i["title"] for i in desk._merge_attention(db)] == [i["title"] for i in items]
    items[1]["since"] = "2026-12-22T00:00:00+00:00"                  # a number beside a text never breaks the list
    assert len([i for i in desk.needs_you([], [], [], {}, None, False, merge_attention=items) if i["kind"] == "SECURITY"]) == 2


@pytest.mark.parametrize("task_key", [{"a": 1}, ["x"], 7, None])
def test_a_malformed_task_key_leaves_the_ledgers_warnings(ready, monkeypatch, task_key):
    from app import desk, main_watch
    db, task, _ = ready
    db.add(models.ControlState(key=ex.KEY_PREFIX + "TASK-0998", updated_by="x", value={
        "task_key": task_key, "consumed_at": "x", "attempt": {"state": "NOT_MERGED", "no_call": True}}))
    db.commit()
    monkeypatch.setattr(main_watch, "attention", lambda now=None: [{"kind": "ledger warning"}])
    assert [i["kind"] for i in desk._merge_attention(db)] == ["ledger warning"]


def test_operator_can_revoke_merge_grant(env):   # noqa: F811
    """Preflight finding on 19c7ddb (not a defect): FOUNDER_SCOPE only adds routes for the founder; a host operator is a
    trusted caller and reaches the revocation handler, which records the operator as the actor."""
    r = _c(host="127.0.0.1").post("/tasks/TASK-0045/merge/revoke")
    assert r.status_code == 200 and r.json() == {"revoked": False, "attempt": None}


def test_host_state_says_why(host, monkeypatch):
    from app import control
    db, task, gh = host
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(control, "agents_paused", lambda d: True)
    ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=now)
    assert view.host_state(now) == "paused"
    monkeypatch.setattr(control, "agents_paused", lambda d: False)
    _grant(db, task)
    def read(number):
        raise RuntimeError("GitHub read failed")
    ex.tick(db, facts_fn=read, merge_fn=gh.merge, now=now)
    assert view.host_state(now) == "github_unreadable" and gh.calls == []
    ex.tick(db, facts_fn=gh.read, merge_fn=gh.merge, now=now)
    assert view.host_state(now) == "enabled" and len(gh.calls) == 1


def test_cooling_is_reported(host):
    db, task, gh = host
    _grant(db, task)
    def mint(**kw):
        raise stage_c_merge_app.AppAuthError("GitHub refused the App request (401/401)")
    stage_c_merge_app.installation_token = mint                    # the host fixture's monkeypatch restores it
    _tick(db, gh)
    assert view.host_state() == "cooling"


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


def test_read_state_recovers_when_idle(host, monkeypatch):
    """github_unreadable is not sticky: an idle host proves its read token every READ_CHECK."""
    db, task, gh = host
    now = datetime.now(timezone.utc)
    _grant(db, task)
    ex.tick(db, facts_fn=lambda n: (_ for _ in ()).throw(RuntimeError("down")), merge_fn=gh.merge, now=now)
    assert view.host_state(now) == "github_unreadable"
    grants.revoke_grant(db, task.key, actor=FID)                                # no work left: no reads
    monkeypatch.setattr(reader, "read_token_check", lambda: ("ghs_read_only", FUTURE))
    later = now + reader.READ_CHECK + timedelta(seconds=1)
    ex.tick(db, merge_fn=gh.merge, now=later)
    assert view.host_state(later) == "enabled" and gh.revoked == ["ghs_read_only"]
    monkeypatch.setattr(reader, "read_token_check", lambda: (_ for _ in ()).throw(RuntimeError("401")))
    much_later = later + reader.READ_CHECK + timedelta(seconds=1)
    ex.tick(db, merge_fn=gh.merge, now=much_later)
    assert view.host_state(much_later) == "github_unreadable"


def test_a_row_nested_too_deep_hides_no_ledger_warning(ready, monkeypatch):   # noqa: F811
    db = ready[0]
    ledger.record_call(7, "e" * 40)

    def deep(*a):
        raise RecursionError
    monkeypatch.setattr(view, "attention", deep)
    titles = [i["title"] for i in desk._merge_attention(db)]
    assert any("PR #7" in t for t in titles) and "The merge records in the database are malformed" in titles


@pytest.mark.parametrize("value", [json.loads("[" * 300 + "]" * 300), "\ud800", {"\ud800": 1}], ids=["deep", "surrogate", "surrogate-key"])
def test_no_finding_of_a_review_fails_the_merge_panel(ready, value):   # noqa: F811
    db, task, _ = ready
    ledger.write_review("TASK-0070", "e" * 40, "claude", {"verdict": "REJECT", "findings": [value]})
    from app import main_watch
    view = main_watch.merge_view(task, 7, "e" * 40)
    json.dumps(view, ensure_ascii=False).encode()
    nested, depth = view["reviews"][0]["findings"], 0
    while isinstance(nested, list) and nested:
        nested, depth = nested[0], depth + 1
    assert view["reviews"][0]["verdict"] == "REJECT" and depth < 10


def test_a_row_naming_a_task_that_does_not_exist_is_shown(ready, monkeypatch):   # noqa: F811
    from tests.test_c6_merge import _shown, _tick
    db, _, gh = ready
    monkeypatch.setattr(reader, "enabled", lambda: True)
    db.add(models.ControlState(key=ex.KEY_PREFIX + "TASK-0999", value={"task_key": "TASK-0999"}, updated_by="worker"))
    db.commit()
    _tick(db, gh)
    assert [i for i in _shown(db) if "TASK-0999" in i["title"] and "not an authorization" in i["why"]] and gh.calls == []


def test_times_of_any_type_can_be_ordered():
    items = [{"task": None, "kind": "k", "title": "t", "why": "w", "since": since, "action": "a"} for since in (5, "2026-12-01", None)]
    assert len([i for i in desk.needs_you([], [], [], {}, None, False, merge_attention=items) if i["title"] == "t"]) == 3


def test_the_route_passes_the_minutes_the_founder_chose(env, monkeypatch):   # noqa: F811
    asked = []

    def issue(db, task, head, typed, **kw):
        asked.append(kw["ttl"])
        raise ValueError("enough")
    monkeypatch.setattr(grants, "issue_grant", issue)
    for minutes in ({}, {"minutes": 5}):
        assert _founder().post("/tasks/TASK-0045/merge", json={"head_sha": SHA, "typed_head": SHA, **minutes}, headers=ASSERT).status_code == 422
    assert asked == [timedelta(minutes=15), timedelta(minutes=5)]


@pytest.mark.parametrize("state,said", [("UNRESOLVED", "RETIRED"), ("MERGED_UNRECORDED", "MERGED_UNRECORDED")])
def test_api_revoke_says_that_an_open_attempt_was_retired(env, monkeypatch, state, said):   # noqa: F811
    monkeypatch.setattr(grants, "revoke_grant", lambda *a, **k: True)
    monkeypatch.setattr(grants, "attempt_of", lambda *a: {"state": state, "retired_at": "2026-12-25T00:00:00+00:00"})
    assert _founder().post("/tasks/TASK-0045/merge/revoke", headers=ASSERT).json() == {"revoked": True, "attempt": said}


def _refused(db, task, **changes):
    """A live authorization with the refusal of the merge host's last try."""
    _grant(db, task)
    row = grants._grant_row(db, task.key)
    row.value = {**row.value, "last_refusal": {"outcome": "REFUSED", "reason": "CI failed", "at": "2026-12-25T00:00:00+00:00"}, **changes}
    db.commit()


def test_a_refusal_with_a_call_on_record_advises_no_new_authorization(ready):
    db, task, _ = ready
    _refused(db, task)
    assert view.attention(db)[0]["action"].endswith("or revoke it")
    merge_authority.record_call(7, SHA)
    assert view.attention(db)[0]["action"] == view.CLOSE


def test_a_refusal_is_shown_when_the_calls_cannot_be_read(ready, monkeypatch):
    db, task, _ = ready
    _refused(db, task)

    def down():
        raise merge_authority.Unavailable("disk")
    monkeypatch.setattr(merge_authority, "calls", down)
    assert [i["kind"] for i in view.attention(db)] == ["merge_refused"]


def test_a_refusal_for_another_head_is_not_shown(ready):
    """The task can no longer be merged at the head of that authorization."""
    db, task, _ = ready
    _refused(db, task, head_sha="b" * 40)
    assert view.attention(db) == []


def test_a_failed_read_of_the_merge_rows_leaves_a_usable_session(ready, monkeypatch):
    """PostgreSQL refuses every later statement of a transaction in which one failed."""
    from sqlalchemy.exc import OperationalError
    db, ended = ready[0], []

    def fails(session):
        raise OperationalError("x", {}, Exception("refused"))
    monkeypatch.setattr(view, "attention", fails)
    monkeypatch.setattr(db, "rollback", lambda: ended.append(1))
    assert "The merge records in the database are malformed" in [i["title"] for i in desk._merge_attention(db)] and ended == [1]


def test_the_state_reports_only_known_reads_of_the_merge_host(ready):
    from app import stage_c_state
    now = datetime.now(timezone.utc)
    for said, shown in (("ok", "ok"), ("failed", "failed"), ("a text", None)):
        merge_authority.write_state({"at": now.isoformat(), "github_read": said}, merge_authority.HOST_STATE)
        assert stage_c_state._merge_host(now)["github_read"] == shown
