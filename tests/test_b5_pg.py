"""B5 handoff on real PostgreSQL: concurrent first imports of one production task leave exactly one import, and a
decision that waited on a row lock is made with the time read after the wait (class B). Breaks caught: two imports
for one production task both commit, or an authorization or claim that waited past the confirmation lease is still
granted.

The fixture drops and recreates every table, so it runs only on a local disposable database the caller opted into:
the disposable database name, a localhost host, and B5_PG_TEST_DROP=1; otherwise it skips (CI sets all three)."""
import os
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from app import control, enums, models, stage_c_handoff as h

BODY = {"title": "Fix goal rounding", "objective": "Round progress once", "success_criteria": "Tests pass",
        "paths": ["app/goals.py", "tests/test_goals.py"]}
FID = "founder:access:founder@example.invalid"
KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))   # production's release key (Stage C: its public key)


def _signed(p):
    rel = {"released_by": FID, "audit_id": 1}
    sig = KEY.sign(h._statement("import", id=p["id"], payload_sha256=p["payload_sha256"], **rel)).hex()
    return {**p, "release": {**rel, "signature": sig}}


def _packet(issued):
    p = {"version": 1, "id": str(uuid.uuid4()), "origin": "production", "origin_task_key": "TASK-0001",
         "repository": "seerxo/acthelm", "issued_at": issued.isoformat(),
         "expires_at": (issued + timedelta(hours=1)).isoformat(), "risk": "LOW", "kind": "code_change",
         "task": dict(BODY)}
    p["payload_sha256"] = h.digest(p)
    return _signed(p)


def disposable_url(url: str):
    """The URL the fixture may drop tables in, rebuilt only from checked parts (driver, user, password, a localhost
    host, port, the disposable database); anything else is refused (None): query parameters, and any libpq PG*
    environment variable (PGHOST, PGSERVICE, PGSERVICEFILE, PGOPTIONS, ...) that could redirect or reshape the
    connection."""
    parsed = make_url(url)
    if any(k.startswith("PG") for k in os.environ) or (parsed.database != "company_external_release_test" or parsed.host not in ("localhost", "127.0.0.1")
            or parsed.query or parsed.drivername not in ("postgresql", "postgresql+psycopg")):
        return None
    return URL.create(parsed.drivername, username=parsed.username, password=parsed.password, host=parsed.host,
                      port=parsed.port, database=parsed.database)


def test_pg_guard():
    """Only a localhost disposable database, rebuilt from its checked parts; query parameters are refused."""
    ok = "postgresql+psycopg://u:p@127.0.0.1:5432/company_external_release_test"
    assert disposable_url(ok).render_as_string(hide_password=False) == ok
    for bad in (ok + "?host=prod.example.invalid", ok + "?options=-csearch_path%3Dpublic",
                ok.replace("127.0.0.1", "db.example.invalid"), ok.replace("company_external_release_test", "prod")):
        assert disposable_url(bad) is None, bad
    for env in ("PGHOST", "PGSERVICE", "PGSERVICEFILE", "PGOPTIONS"):
        os.environ[env] = "x"
        try:
            assert disposable_url(ok) is None, env
        finally:
            del os.environ[env]


def test_pg_serialized(request):
    """These tests drop and recreate the shared disposable database's tables: under CI's `-n 4 --dist loadgroup` they
    run on one worker with every other shared-PostgreSQL test (tests/conftest.py groups them), never concurrently."""
    assert [m.args for m in request.node.iter_markers("xdist_group")] == [("shared-postgres",)]


@pytest.fixture
def engine(monkeypatch):
    url = os.environ.get("EXTERNAL_RELEASE_TEST_DATABASE_URL")
    if not url or os.environ.get("B5_PG_TEST_DROP") != "1":
        pytest.skip("drops tables: needs the disposable PostgreSQL URL and B5_PG_TEST_DROP=1")
    target = disposable_url(url)
    if target is None:
        pytest.skip("only the local disposable external-release test database is ever dropped")
    from app import worker
    monkeypatch.setattr(worker, "worker_state", lambda db: {})
    for k, v in {h.RELEASE_PUBKEY_ENV: KEY.public_key().public_bytes_raw().hex(), h.RECEIVER_FLAG: "true",
                 h.TOKEN_ENV: "h" * 40}.items():
        monkeypatch.setenv(k, v)
    for k in (h.SENDER_FLAG, h.RELEASE_KEY_ENV):
        monkeypatch.delenv(k, raising=False)
    engine = create_engine(target)
    models.Base.metadata.drop_all(engine)
    models.Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all([models.Project(key="company-os", name="Company OS", status=enums.ProjectStatus.ACTIVE,
                                  repository="seerxo/acthelm"),
                   models.Agent(key="developer", role="dev")])
        s.commit()
    yield engine
    models.Base.metadata.drop_all(engine)
    engine.dispose()


def test_pg_or(engine, monkeypatch):
    """Two first imports of one production task with different ids, interleaved: the origin row serializes them, so
    exactly one is imported and the other is refused (one import per production task)."""
    now = datetime.now(timezone.utc)
    p1, p2 = _packet(now - timedelta(minutes=1)), _packet(now)
    out, start = {}, threading.Barrier(2)

    def run(p):
        with Session(engine) as s:
            start.wait()
            try:
                out[p["id"]] = h.import_packet(s, p["id"], p)[0]
            except h.HandoffError as e:
                s.rollback()
                out[p["id"]] = e.code
    threads = [threading.Thread(target=run, args=(p,)) for p in (p1, p2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive()
    assert sorted(out.values(), key=str) == sorted([201, "ORIGIN_ALREADY_IMPORTED"], key=str)
    with Session(engine) as s:
        assert len(list(s.scalars(select(models.Task)))) == 1


def test_pg_wait(engine):
    """Class B on real locks: a first authorization that waited on the task's row lock past the release's expiry is
    refused, because its decision time is read after the locks, not before."""
    p = _packet(datetime.now(timezone.utc))
    with Session(engine) as s:
        _, receipt = h.import_packet(s, p["id"], p)
        key = receipt["task_key"]
        row = h._row(s, p["id"])   # the release expires 1.5 s from now
        at = datetime.now(timezone.utc).isoformat()
        row.value = {**row.value, "expires_at": (datetime.now(timezone.utc) + timedelta(seconds=1.5)).isoformat(),
                     "last_open_at": at, "lease_since": at}   # production's "open" lease is current
        s.commit()
    errors = []

    def authorize():
        with Session(engine) as s:
            try:
                control.authorize_pilot(s, key, "c" * 40, founder=FID, handoff_id=p["id"],
                                        payload_sha256=p["payload_sha256"])
            except ValueError as e:
                errors.append(str(e))
    with Session(engine) as holder:
        holder.scalar(select(models.Task).where(models.Task.key == key).with_for_update())
        t = threading.Thread(target=authorize)
        t.start()
        time.sleep(2.5)                       # the release expires while the authorization waits on the lock
        assert t.is_alive()
        holder.commit()
    t.join(30)
    assert not t.is_alive() and errors and "expired before its first authorization" in errors[0]
    with Session(engine) as s:
        assert s.get(models.ControlState, control.PILOT_AUTHORIZATION) is None


def test_pg_capacity(engine, monkeypatch):
    """Concurrent releases of DIFFERENT production tasks cannot exceed MAX_POLLS: every release locks the capacity
    row in the database before counting live (audited) releases, so exactly one of two takes the last slot."""
    for k, v in {h.SENDER_FLAG: "true", h.URL_ENV: "https://stagec.example.invalid", h.RELEASE_KEY_ENV: "00" * 32,
                 h.ACCESS_ID_ENV: "id", h.ACCESS_SECRET_ENV: "secret"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv(h.RECEIVER_FLAG, raising=False)
    monkeypatch.setattr(h, "MAX_POLLS", 1)
    with Session(engine) as s:
        dev = s.scalar(select(models.Agent).where(models.Agent.key == "developer"))
        dev.enabled = True
        for key in ("TASK-0001", "TASK-0002"):
            s.add(models.Task(key=key, title=BODY["title"], objective=BODY["objective"],
                              success_criteria=BODY["success_criteria"], status=enums.TaskStatus.BACKLOG,
                              assigned_agent_id=dev.id, context={"write": True, "stage_c": {"paths": BODY["paths"]}}))
        s.commit()
    out, start = {}, threading.Barrier(2)

    def run(key):
        with Session(engine) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == key))
            shown = h.view_digest(s, task)
            s.commit()
            start.wait()
            try:
                out[key] = h.release(s, task, founder=FID, shown_sha256=shown)["delivery"]
            except h.HandoffError as e:
                s.rollback()
                out[key] = e.code
    threads = [threading.Thread(target=run, args=(k,)) for k in ("TASK-0001", "TASK-0002")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive()
    assert sorted(out.values()) == ["HANDOFF_CAPACITY", "PENDING"], out
    with Session(engine) as s:
        assert sum(h.released(s, t) for t in s.scalars(select(models.Task))) == 1


def test_pg_withdraw_claim(engine):
    """Withdrawal and claim race on real locks (task -> grant -> handoff row): whichever wins, the result is
    consistent. A claim that won keeps its grant only as revoked and its run is refused at its next step; a claim
    that lost is refused. The import ends withdrawn and no live grant remains."""
    from app import stage_c_handoff
    p = _packet(datetime.now(timezone.utc))
    with Session(engine) as s:
        _, receipt = h.import_packet(s, p["id"], p)
        key = receipt["task_key"]
        now = datetime.now(timezone.utc).isoformat()
        row = h._row(s, p["id"])
        row.value = {**row.value, "last_open_at": now, "lease_since": now}
        s.commit()
        control.authorize_pilot(s, key, "c" * 40, founder=FID, handoff_id=p["id"], payload_sha256=p["payload_sha256"])
        row = h._row(s, p["id"])
        row.value = {**row.value, "open_nonce": row.value["claim_nonce"]}   # production confirmed the grant
        s.commit()
    w = {"version": 1, "id": p["id"], "withdrawn": True, "payload_sha256": p["payload_sha256"],
         "signature": KEY.sign(h._statement("withdraw", id=p["id"], payload_sha256=p["payload_sha256"])).hex()}
    out, start = {}, threading.Barrier(2)

    def claim():
        with Session(engine) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == key))
            run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True})
            s.add(run)
            s.flush()
            start.wait()
            out["claim"] = control.consume_write_authorization(s, task, "c" * 40, run.id)
            s.commit() if out["claim"] is None else s.rollback()

    def withdraw():
        with Session(engine) as s:
            start.wait()
            out["withdraw"] = stage_c_handoff.withdraw_import(s, p["id"], w)[0]
    threads = [threading.Thread(target=f) for f in (claim, withdraw)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
        assert not t.is_alive()
    assert out["withdraw"] == 200
    with Session(engine) as s:
        grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        task = s.scalar(select(models.Task).where(models.Task.key == key))
        if out["claim"] is None:   # the claim won: its grant is kept revoked and the run is stopped
            assert grant is not None and grant.value["revoked_at"] and grant.value["consumed_by_run_id"]
            assert h.run_denial(s, task, grant.value["consumed_by_run_id"]) == "stage_c_handoff_withdrawn"
        else:                      # the withdrawal won: the unused grant is gone and the claim was refused
            assert grant is None and out["claim"] in ("stage_c_handoff_withdrawn", "stage_c_authorization_missing")
        assert h._row(s, p["id"]).value["withdrawn_at"]


def _prod_released(engine, monkeypatch, key):
    """Production side on the same PostgreSQL: a released, delivered task whose stored Stage C report asks for a
    claim (and, invalidly, a publication permit, which production never issues)."""
    for k, v in {h.SENDER_FLAG: "true", h.URL_ENV: "https://stagec.example.invalid", h.RELEASE_KEY_ENV: "00" * 32,
                 h.ACCESS_ID_ENV: "id", h.ACCESS_SECRET_ENV: "secret"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv(h.RECEIVER_FLAG, raising=False)
    monkeypatch.setattr(h, "MAX_POLLS", 100)
    with Session(engine) as s:
        dev = s.scalar(select(models.Agent).where(models.Agent.key == "developer"))
        dev.enabled = True
        task = models.Task(key=key, title=BODY["title"], objective=BODY["objective"],
                           success_criteria=BODY["success_criteria"], status=enums.TaskStatus.BACKLOG,
                           assigned_agent_id=dev.id, context={"write": True, "stage_c": {"paths": BODY["paths"]}})
        s.add(task)
        s.commit()
        h.release(s, task, founder=FID, shown_sha256=h.view_digest(s, task))
        task = s.scalar(select(models.Task).where(models.Task.key == key))
        h._transition(s, task, delivery="DELIVERED", remote_task_key="TASK-0001")
        task.artifacts = {"remote_stage_c": {"snapshot": {"claim_nonce": "a" * 32,
                                                          "publish_request": {"nonce": "b" * 32, "change": "c" * 40}}}}
        s.commit()
        return task.id


@pytest.mark.parametrize("order", ["close_first", "permit_first", "concurrent"])
def test_pg_permit_close(engine, monkeypatch, order):
    """Claim permits and the founder's close are linearized on production's task row: after a close commits, no claim
    permit is ever recorded or signed (any permit's audit row precedes the close). No publication permit ever is."""
    task_id = _prod_released(engine, monkeypatch, "TASK-0101")
    sent, start = [], threading.Barrier(2)

    def permit():
        with Session(engine) as s:
            if order == "concurrent":
                start.wait()
            h._poll(s, task_id, lambda m, p, b, hd=None: (sent.append(hd), (0, b"", None))[1], None)

    def close():
        with Session(engine) as s:
            if order == "concurrent":
                start.wait()
            task = s.scalar(select(models.Task).where(models.Task.id == task_id).with_for_update())
            assert h.closed(s, task, enums.TaskStatus.CANCELLED, FID)
            s.commit()
    steps = {"close_first": [close, permit], "permit_first": [permit, close], "concurrent": [permit, close]}[order]
    if order == "concurrent":
        threads = [threading.Thread(target=f) for f in steps]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
            assert not t.is_alive()
    else:
        for f in steps:
            f()
    with Session(engine) as s:
        rows = {a.action: a.id for a in s.scalars(select(models.AuditLog).order_by(models.AuditLog.id))}
        close_id = rows["handoff.close"]
        assert rows.get("handoff.claim_permit", 0) < close_id, order
        assert "handoff.publish_permit" not in rows
        signed = [hd for hd in sent if hd and hd.get(h.OPEN_SIG_HEADER)]
        assert not [k for hd in signed for k in hd if "publish" in k or "change" in k]
        if order == "close_first":
            assert "handoff.claim_permit" not in rows and signed == []
        if order == "permit_first":   # the claim permit only: there is no publication permit in the first delivery
            assert signed and signed[0][h.OPEN_NONCE_HEADER] == "a" * 32


def test_pg_claim_wait(engine, monkeypatch):
    """Class B on the claim: a claim that waited on the handoff row lock past its grant's expiry is refused, because
    every check (grant expiry included) uses the time read after the last lock. (A grant this short is below the
    import minimum, MIN_GRANT_TTL: lifted here only to make the lock wait outlast it.)"""
    monkeypatch.setattr(h, "MIN_GRANT_TTL", timedelta(0))
    p = _packet(datetime.now(timezone.utc))
    with Session(engine) as s:
        _, receipt = h.import_packet(s, p["id"], p)
        key = receipt["task_key"]
        now = datetime.now(timezone.utc).isoformat()
        row = h._row(s, p["id"])
        row.value = {**row.value, "last_open_at": now, "lease_since": now}
        s.commit()
        control.authorize_pilot(s, key, "c" * 40, founder=FID, handoff_id=p["id"], payload_sha256=p["payload_sha256"],
                                ttl=timedelta(seconds=1.5))
        row = h._row(s, p["id"])
        row.value = {**row.value, "open_nonce": row.value["claim_nonce"]}
        s.commit()
    out = {}

    def claim():
        with Session(engine) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == key))
            run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True})
            s.add(run)
            s.flush()
            out["claim"] = control.consume_write_authorization(s, task, "c" * 40, run.id)
            s.rollback()
    with Session(engine) as holder:
        holder.scalar(select(models.ControlState).where(models.ControlState.key == h.KEY_PREFIX + p["id"])
                      .with_for_update())
        t = threading.Thread(target=claim)
        t.start()
        time.sleep(2.5)                      # the grant expires while the claim waits on the handoff row lock
        assert t.is_alive()
        holder.commit()
    t.join(30)
    assert not t.is_alive() and out["claim"] == "stage_c_authorization_expired", out
