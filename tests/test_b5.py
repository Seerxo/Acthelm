"""B5 Desk -> Stage C handoff, minimal core (app/stage_c_handoff.py), across two isolated databases: a production app
and a Stage C app (the same FastAPI code, each call routed to its own SQLite engine and environment). Breaks caught:
the handoff works while off; the bearer alone imports, activates or extends anything (A); a time read before a lock
wait lets an expired grant or lease pass (B); a grant, claim or run survives the receiver being off, content drift or
a closed task (C); a previous worker could run an import (D); a secret or read-only path crosses (E); an imported task
falls back to a standing grant; a late reply moves a handoff backwards; and the result never reaches the Desk. The
coder, launcher and reviewer are not exercised: stage_c.advance drives the pipeline. Short test ids on purpose (root
conftest byte budget)."""
import asyncio
import json
import subprocess
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import cloudflare_access, control, enums, main, models, stage_c, stage_c_handoff as h

PROD_HOST, SC_HOST = "desk.example.invalid", "stagec.example.invalid"
FOUNDER, FID = "founder@example.invalid", "founder:access:founder@example.invalid"
ASSERT = {"Cf-Access-Jwt-Assertion": "founder-assertion"}
TOKEN, ADMIN, DESK = "h" * 40, "a" * 40, "d" * 40
SHA, HEAD, MERGE = "c" * 40, "e" * 40, "f" * 40
BODY = {"title": "Fix goal rounding", "objective": "Round progress once", "success_criteria": "Tests pass",
        "paths": ["app/goals.py", "tests/test_goals.py"]}
# Production's release key (its worker only) and Stage C's copy of the public key (every side: verifying is harmless).
KEY = Ed25519PrivateKey.from_private_bytes(bytes(range(32)))
KEY_HEX, PUB_HEX = bytes(range(32)).hex(), KEY.public_key().public_bytes_raw().hex()
SIDES = {
    "prod": {"CF_ACCESS_DESK_HOST": PROD_HOST, h.SENDER_FLAG: "true", h.URL_ENV: f"https://{SC_HOST}",
             h.RECEIVER_FLAG: None, h.RELEASE_KEY_ENV: KEY_HEX, h.ACCESS_SECRET_ENV: "s" * 40},
    "sc": {"CF_ACCESS_DESK_HOST": SC_HOST, h.RECEIVER_FLAG: "true", h.SENDER_FLAG: None, h.URL_ENV: None,
           h.RELEASE_KEY_ENV: None},
}


def _reply(raw, status=200):
    """A fake Stage C reply that is MAC-valid for the request it answers: the MAC binds the method, path, status, the
    request binding (the body and the request nonce the sender sent) and the reply body."""
    def transport(method, path, body, headers=None):
        nonce = (headers or {}).get(h.REQUEST_NONCE_HEADER, "")
        return status, raw, h.mac(method, path, status, h.request_binding(body, nonce), raw)
    return transport


def _set_remote(task, **fields):
    """Test helper: write fields into the task's stored Stage C record (kept in context, where the handoff reads it)."""
    context = dict(task.context or {})
    context["remote_stage_c"] = {**(context.get("remote_stage_c") or {}), **fields}
    task.context = context


def _signed(p, by=FID, audit_id=1, key=KEY):
    """A packet as production's worker sends it: with the founder release evidence its release key signed."""
    rel = {"released_by": by, "audit_id": audit_id}
    sig = key.sign(h._statement("import", id=p["id"], payload_sha256=p["payload_sha256"], **rel)).hex()
    return {**p, "release": {**rel, "signature": sig}}


def _packet(issued, origin="TASK-0001"):
    p = {"version": 1, "id": str(uuid.uuid4()), "origin": "production", "origin_task_key": origin,
         "repository": "seerxo/acthelm", "issued_at": issued.isoformat(),
         "expires_at": (issued + timedelta(hours=1)).isoformat(), "risk": "LOW", "kind": "code_change",
         "task": dict(BODY)}
    p["payload_sha256"] = h.digest(p)
    return p


def _engine():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    models.Base.metadata.create_all(engine)
    return engine


class World:
    def __init__(self, monkeypatch):
        self.mp, self.prod, self.sc, self.calls, self.sent = monkeypatch, _engine(), _engine(), [], {}
        self.headers = {"cf-access-jwt-assertion": "service-assertion"}   # what Cloudflare Access adds for the token
        with Session(self.sc) as s:
            s.add_all([models.Project(key="company-os", name="Company OS", status=enums.ProjectStatus.ACTIVE,
                                      repository="seerxo/acthelm"),
                       models.Agent(key="developer", role="dev")])
            s.commit()
        with Session(self.prod) as s:   # a production developer code task, as the materializer or Desk stores it
            dev = models.Agent(key="developer", role="dev", enabled=True)   # production's gate: enabled
            s.add(dev)
            s.flush()
            s.add(models.Task(key="TASK-0001", title=BODY["title"], objective=BODY["objective"],
                              success_criteria=BODY["success_criteria"], status=enums.TaskStatus.BACKLOG,
                              assigned_agent_id=dev.id, context={"write": True, "stage_c": {
                                  "paths": BODY["paths"], "context": ["app/models.py"]}}))
            s.commit()
        self.side = None

    @contextmanager
    def on(self, side, **extra):
        previous = self.side
        self.use(side, **extra)
        try:
            yield
        finally:
            if previous:
                self.use(previous)

    def use(self, side, **extra):
        self.side = side
        for k, v in {**SIDES[side], **extra}.items():
            self.mp.delenv(k, raising=False) if v is None else self.mp.setenv(k, v)
        engine = self.prod if side == "prod" else self.sc

        def get_db():
            with Session(engine) as s:
                yield s
        main.app.dependency_overrides[main.get_db] = get_db

    def client(self, host=None, peer="172.18.0.5"):
        host = host or (PROD_HOST if self.side == "prod" else SC_HOST)
        return TestClient(main.app, base_url=f"https://{host}", client=(peer, 50000))

    def transport(self, method, path, body, headers=None):
        """Production's HTTP call, served by the Stage C app with the bearer and a Cloudflare service assertion."""
        self.calls.append((method, path))
        self.sent[(method, path)] = body
        with self.on("sc"):
            r = self.client().request(method, path, content=body, headers={
                "authorization": f"Bearer {TOKEN}", "content-type": "application/json", **self.headers,
                **(headers or {})})
        self.last = (r.status_code, r.content, r.headers.get(h.MAC_HEADER))
        return self.last

    def sync(self, transport=None, **kw):
        """One worker tick (withdrawals, deliveries); when it had nothing to send, one renewal pass (polls) instead.
        In the worker the renewal runs on its own thread (start_renewal); test_renewal_* drive it directly."""
        with self.on("prod"), Session(self.prod) as s:
            out = h.sync(s, transport or self.transport, **kw)
            if out.get("requests") == []:
                out["requests"] = h.renew(s, transport or self.transport, now=kw.get("now"))["requests"]
            return out

    def prod_task(self):
        with Session(self.prod) as s:
            return s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))

    def sc_tasks(self):
        with Session(self.sc) as s:
            return list(s.scalars(select(models.Task)))

    def shown(self, key="TASK-0001"):
        """The digest of the task as the Desk shows it (what the founder's release names)."""
        with Session(self.prod) as s:
            return h.view_digest(s, s.scalar(select(models.Task).where(models.Task.key == key)))

    def release(self, body=None, key="TASK-0001"):   # the task and the digest of what was shown, never content
        with self.on("prod"):
            return self.client().post(f"/tasks/{key}/handoff", json={"source_sha256": self.shown(key)}
                                      if body is None else body, headers=ASSERT)


@pytest.fixture
def w(monkeypatch):
    for k, v in {"COMPANY_API_TOKEN_ADMIN": ADMIN, "COMPANY_API_TOKEN_DESK": DESK, h.TOKEN_ENV: TOKEN,
                 "API_AUTH_MODE": "enforce", "COMPANY_OS_GIT_SHA": SHA, "API_HOST_IPS": "10.0.6.1",
                 h.RELEASE_PUBKEY_ENV: PUB_HEX}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("ENABLE_AUTONOMOUS_CODE_WRITE", raising=False)
    monkeypatch.setattr(h, "http_transport", lambda method, path, body, headers=None: (0, b"", None))

    async def identity(token, **kw):   # a Cloudflare service-token assertion is never a founder
        return {"founder-assertion": FOUNDER}.get(token)
    monkeypatch.setattr(cloudflare_access, "verify_founder_identity", identity)

    async def service(token, common_name, **kw):   # the handoff's own Access service token
        return token == "service-assertion" and common_name == "client-id"
    monkeypatch.setattr(cloudflare_access, "verify_service", service)
    monkeypatch.setenv("STAGE_C_HANDOFF_ACCESS_CLIENT_ID", "client-id")
    monkeypatch.setattr(main.worker, "worker_state",
                        lambda db: {"runtime": {"git_sha": SHA}, "autonomy": {"code_write_flag": False,
                                                                              "handoff_signing_key": True, "handoff_access": True}})
    world = World(monkeypatch)
    world.use("prod")
    yield world
    main.app.dependency_overrides.clear()


def _authorize(w, task_key, sha_shown=SHA, confirm=True, **binding):
    """The Stage C founder's grant; then (unless confirm=False) production confirms it: two status polls, the first
    reads the grant's claim nonce, the second echoes it in the signed "open" (as the renewal loop does)."""
    with w.on("sc"):
        body = {"task_key": task_key, **binding, **({"expected_source_sha": sha_shown} if sha_shown else {})}
        r = w.client().post("/stage-c/authorization", json=body, headers=ASSERT)
    if r.status_code == 201 and confirm:
        for _ in range(2):
            _poll_now(w)
    return r


def _poll_now(w, transport=None):
    """One renewal pass now: every delivered release made due first (production's renewal loop, without waiting)."""
    with Session(w.prod) as s:
        for t in s.scalars(select(models.Task)):
            if isinstance(t.context, dict) and isinstance(t.context.get("remote_stage_c"), dict):
                t.context = {**t.context, "remote_stage_c": {**t.context["remote_stage_c"], "next_attempt_at": None}}
        s.commit()
    with w.on("prod"), Session(w.prod) as s:
        return h.renew(s, transport or w.transport)["requests"]


def _try_claim(w, key, at=None, keep=False):
    """The worker's claim step on Stage C (stage_c_worker.execute): a STARTED run and the real consume."""
    with w.on("sc"), Session(w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == key))
        run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True})
        s.add(run)
        s.flush()
        denial = control.consume_write_authorization(s, task, SHA, run.id, now=at)
        s.commit() if keep and denial is None else s.rollback()
        return denial


def _claim(w, key):
    return _try_claim(w, key, keep=True)


def _rid(w, imp):
    """The newest run of the Stage C task (after _claim: the run that consumed its grant), or None."""
    with Session(w.sc) as s:
        return s.scalars(select(models.AgentRun.id).where(models.AgentRun.task_id == imp.id)
                         .order_by(models.AgentRun.id.desc())).first()


def _pipeline(w, key, upto="MERGED"):
    """Fake coder/reviewer/CI/founder merge: the recorded lifecycle the real pipeline writes."""
    evidence = {"TESTING": {"checks_passed": True}, "PR_OPEN": {"pr": "https://github.com/seerxo/acthelm/pull/7",
                                                                "commit": HEAD},
                "CI": {"ci_state": "passed", "commit": HEAD},
                "MERGED": {"merged_by": "semihbugrasezer", "merge_commit": MERGE, "commit": HEAD}}
    with Session(w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == key))
        for stage in stage_c.STAGES[:stage_c.STAGES.index(upto) + 1]:
            actor = "founder (github:semihbugrasezer)" if stage == "MERGED" else "company-worker"
            stage_c.advance(s, task, stage, actor, evidence.get(stage))
        s.commit()


def _live(w):
    """Released, imported and polled once: the import is authorizable by the Stage C founder."""
    r = w.release().json()
    assert [w.sync()["requests"][0]["outcome"] for _ in range(2)] == ["IMPORTED", "OBSERVED"]
    [imp] = w.sc_tasks()
    return r, imp


def _expire(w):
    """Production's clock past the lease (OPEN_WINDOW + CLOCK_SKEW after its last signed "open"): one tick then
    applies a pending close (finalize_closing), the only way a close is applied."""
    return w.sync(now=datetime.now(timezone.utc) + h.OPEN_WINDOW + h.CLOCK_SKEW + timedelta(seconds=5))


def _hv(w, hid, **changes):
    with Session(w.sc) as s:
        row = s.get(models.ControlState, h.KEY_PREFIX + hid)
        if changes:
            row.value = {**row.value, **changes}
            s.commit()
        return dict(row.value)


def _main_ci(w, key, result):
    """Stage C's read of main CI on the merge commit (stage_c_worker.reconcile for an imported task at MERGED)."""
    with Session(w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == key))
        h.record_main_ci(task, MERGE, result)
        s.commit()


def _runs(w, engine, sha):
    """`engine`'s own runtime runs `sha`: its watchdog host report (API + worker) and this process's SHA."""
    from app import watchdog
    w.mp.setenv("COMPANY_OS_GIT_SHA", sha)
    with Session(engine) as s:
        watchdog.record_host_metrics(s, {"cpu_used_pct": 1, "collected_at": datetime.now(timezone.utc).isoformat(),
                                         "runtime": {"api_sha": sha, "worker_sha": sha}})


def _poll(w):
    """The next due status poll at the real clock (freshness is judged honestly)."""
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        _set_remote(task, next_attempt_at=None)
        s.commit()
    return w.sync()["requests"][0]["outcome"]


def _done(w):
    with w.on("prod"):
        return w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
            "status": "DONE", "actor": "founder", "evidence": f"merged {MERGE}"})


# ------------------------------------------------------------------------------------------------ off by default
def test_off(w, monkeypatch):
    for k in (h.SENDER_FLAG, h.RECEIVER_FLAG):
        monkeypatch.delenv(k, raising=False)
    w.side = "prod"
    with w.on("prod", **{h.SENDER_FLAG: None}):
        assert w.client().post("/tasks/TASK-0001/handoff", json={"source_sha256": "0" * 64},
                               headers=ASSERT).status_code == 403
        assert w.client().get("/desk/handoffs", headers=ASSERT).json()["enabled"] is False
    with w.on("prod", **{h.SENDER_FLAG: None}), Session(w.prod) as s:
        assert h.sync(s, w.transport) == {"handoff": "disabled"} and w.calls == []
    with w.on("sc", **{h.RECEIVER_FLAG: None}):
        r = w.client().put(f"{h.API_PREFIX}{'0' * 8}-0000-4000-8000-{'0' * 12}", content=b"{}",
                           headers={"authorization": f"Bearer {TOKEN}", **w.headers})
        assert r.status_code == 403 and w.sc_tasks() == []
    for extra in ({h.RECEIVER_FLAG: "true"}, {h.TOKEN_ENV: "short"}, {h.URL_ENV: f"http://{SC_HOST}"},
                  {"ENABLE_AUTONOMOUS_CODE_WRITE": "true"}):
        with w.on("prod", **extra):
            assert not h.sender_enabled(), extra
    for extra in ({h.SENDER_FLAG: "true"}, {h.RELEASE_PUBKEY_ENV: None}, {h.RELEASE_PUBKEY_ENV: "0" * 63},
                  {h.RELEASE_KEY_ENV: KEY_HEX}):   # the receiver verifies only: never with the private key
        with w.on("sc", **extra):
            assert not h.receiver_enabled(), extra
    with w.on("prod", **{h.RELEASE_KEY_ENV: None}), Session(w.prod) as s:   # nothing is sent without the key
        assert h.sync(s, w.transport)["handoff"] != "enabled" and w.calls == []
    assert w.prod_task().status == enums.TaskStatus.BACKLOG


# ------------------------------------------------------------------------------------------------ authentication
def test_auth(w):
    assert w.release().status_code == 201
    w.sync()
    path = w.calls[0][1]
    with w.on("sc"):
        callers = [({}, "172.18.0.5", SC_HOST, 401), ({"authorization": f"Bearer {ADMIN}"}, "172.18.0.5", "api", 403),
                   ({}, "127.0.0.1", "api", 403), ({"authorization": f"Bearer {DESK}"}, "172.18.0.5", "api", 403),
                   (ASSERT, "172.18.0.5", SC_HOST, 403), ({"authorization": f"Bearer {DESK}"}, "172.18.0.5", SC_HOST, 401)]
        for headers, peer, host, code in callers:
            for method in ("GET", "PUT"):
                r = w.client(host=None if host == SC_HOST else "api.example.invalid", peer=peer).request(
                    method, path, content=b"{}", headers=headers)
                assert r.status_code == code, (headers, peer, host, method, r.text)
        bearer = {"authorization": f"Bearer {TOKEN}"}
        assert w.client().get("/stage-c/state", headers=bearer).status_code == 401
        assert w.client(host="api.example.invalid").get("/stage-c/state", headers=bearer).status_code == 401
        assert w.client().post(path + "/cancel", content=b"{}", headers=bearer).status_code in (401, 404, 405)
        w.mp.setenv("API_AUTH_MODE", "log")    # rollout mode never opens the machine routes
        assert w.client(host="api.example.invalid").get(path).status_code == 401
        # Off its routes the handoff bearer is anonymous: it never skips verifying an Access assertion sent with it.
        assert w.client(host="api.example.invalid").get("/tasks", headers={
            **bearer, "cf-access-jwt-assertion": "forged"}).status_code == 401
    with w.on("prod"):
        for headers in ({}, {"authorization": f"Bearer {ADMIN}"}, {"authorization": f"Bearer {TOKEN}"}):
            assert w.client(host="api.example.invalid").post(
                "/tasks/TASK-0001/handoff", json={"source_sha256": "0" * 64}, headers=headers).status_code in (401, 403)
            assert w.client(host="api.example.invalid").get("/desk/handoffs", headers=headers).status_code in (401, 403)
    assert len(w.sc_tasks()) == 1


# ------------------------------------------------------------------------------------------------ end to end
def test_e2e(w):
    r = w.release()
    assert r.status_code == 201 and r.json()["delivery"] == "PENDING", r.text
    hid, sha = r.json()["id"], r.json()["payload_sha256"]
    assert w.release().json()["id"] == hid                                  # repeat click: same release
    assert w.release({"source_sha256": w.shown(), "objective": "x"}).status_code == 422   # never client content
    assert w.prod_task().context["remote_stage_c"]["packet"]["task"] == BODY   # stored task; no read-only paths
    assert w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL
    assert w.sync()["requests"][0]["outcome"] == "IMPORTED"
    [imp] = w.sc_tasks()
    assert _try_claim(w, imp.key) is not None                                # nothing runs without the founder's grant
    assert imp.status == enums.TaskStatus.BACKLOG and imp.created_by == h.SERVICE
    assert imp.context["remote_stage_c"] == {"id": hid, "origin": "production", "origin_task_key": "TASK-0001",
                                             "payload_sha256": sha}
    # No grant before production's first signed "open" statement (it rides on the first status poll).
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha).status_code == 422
    assert w.sync()["requests"][0]["outcome"] == "OBSERVED"
    # Founder authorization on Stage C must name this handoff and the SHA it was shown; then one claim spends it.
    assert _authorize(w, imp.key).status_code == 422
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256="0" * 64).status_code == 422
    assert _authorize(w, imp.key, sha_shown=None, handoff_id=hid, payload_sha256=sha).status_code == 422
    assert _authorize(w, imp.key, sha_shown="b" * 40, handoff_id=hid, payload_sha256=sha).status_code == 409
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha).status_code == 201
    # The worker's own gate admits the READY import (stored without `autonomous`): no needs_human_gate.
    from app import stage_c_worker, worker
    w.mp.setattr(worker, "ENABLE_AUTONOMOUS_CODE_WRITE", True)
    w.mp.setattr(stage_c_worker, "runtime_ready", lambda db: True)      # host readiness: not under test here
    w.mp.setattr(stage_c_worker, "launcher_cooling", lambda db: False)
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        task.status = enums.TaskStatus.READY
        s.commit()
        s.get(models.Agent, task.assigned_agent_id).enabled = True
        s.commit()
        assert worker._admission_gate(s, task, {"developer": "spec"}) == (None, "spec")
    assert _claim(w, imp.key) is None
    assert _claim(w, imp.key) == "stage_c_authorization_consumed"
    # A resubmitted packet (lost reply, retry, replay): same receipt, nothing new.
    status, body, _ = w.transport("PUT", h.API_PREFIX + hid, w.sent[("PUT", h.API_PREFIX + hid)])
    assert status == 200 and json.loads(body)["task_key"] == imp.key
    with Session(w.sc) as s:
        assert s.scalar(select(func.count()).select_from(models.Task)) == 1
        assert s.scalar(select(func.count()).select_from(models.AgentRun)) == 1
        for action in ("handoff.import",):
            assert s.scalar(select(func.count()).select_from(models.AuditLog)
                            .where(models.AuditLog.action == action)) == 1
    _pipeline(w, imp.key)
    assert w.sync(now=datetime.now(timezone.utc) + timedelta(seconds=61))["requests"][0]["outcome"] == "OBSERVED"
    with w.on("prod"):
        [row] = w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"]
        detail = w.client().get("/tasks/TASK-0001", headers=ASSERT).json()["remote_stage_c"]
    snap = row["handoff"]["snapshot"]
    assert row["handoff"]["freshness"] == "FRESH" and detail["snapshot"] == snap
    assert set(snap) == {"version", "id", "payload_sha256", "task_key", "generated_at", "authorization", "task",
                         "merge", "production_open", "claim_nonce", "closure"} and \
        snap["production_open"] == "CURRENT"
    assert snap["merge"] == {"state": "MERGED", "commit": MERGE, "at": snap["merge"]["at"], "main_ci": None}
    assert snap["authorization"] == {"status": "CONSUMED", "expires_at": None}   # a status code, no internals
    assert snap["task"]["stage"] == "MERGED" and snap["task"]["pr"] == {"number": 7, "head_sha": HEAD}
    assert snap["task_key"] == imp.key
    assert w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL       # a report never closes production work
    with Session(w.prod) as s:
        actions = [a for (a,) in s.execute(select(models.AuditLog.action).order_by(models.AuditLog.id))]
        assert actions[:2] == ["handoff.release", "handoff.delivery"]
        assert set(actions[2:]) == {"handoff.observed", "handoff.claim_permit"}   # the grant's claim, committed
        assert w.client().post("/tasks/TASK-0001/status", json={"status": "READY", "actor": "x"},
                               headers=ASSERT).status_code == 409
    assert _done(w).status_code == 409                                     # merged is not verified
    _main_ci(w, imp.key, "success")
    _runs(w, w.prod, MERGE)                                                # production itself runs the merge
    assert _poll(w) == "OBSERVED"
    r = _done(w)
    assert r.status_code == 200, r.text
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"               # closed: its import is withdrawn (signed)
    before = len(w.calls)
    assert w.sync()["requests"] == [] and len(w.calls) == before            # then nothing more is read or sent


# ------------------------------------------------------------------------------------------------ release checks
def test_done_guard(w):
    w.release()
    w.sync()
    with w.on("prod"):
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT,
                            json={"status": "DONE", "actor": "founder", "evidence": "trust me"})
    assert r.status_code == 409 and w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL


def test_verified(w):
    """G1 + G4: MERGED, VERIFIED and DONE are distinct. Stage C reports the founder's merge and main CI on it, never
    VERIFIED; production verifies only from its own runtime. Breaks caught: DONE accepted at merge (before main CI),
    accepted while production does not run the merge commit although Stage C's own host does, a main-CI result
    bound to another commit, and a Stage C report claiming VERIFIED."""
    w.release()
    w.sync()
    w.sync()
    [imp] = w.sc_tasks()
    _pipeline(w, imp.key)
    assert _poll(w) == "OBSERVED"
    with w.on("prod"):
        [row] = w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"]
    view = row["handoff"]
    assert view["snapshot"]["merge"]["state"] == "MERGED" and view["verification"]["state"] == "NOT_VERIFIED"
    r = _done(w)
    assert r.status_code == 409 and "main CI" in r.text, r.text
    # Main CI red on the merge commit: still not verified (Stage C blocks the task too, stage_c_verify.step).
    _main_ci(w, imp.key, "failure")
    assert _poll(w) == "OBSERVED" and _done(w).status_code == 409
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(s, task)["verification"]["reason"].endswith("failing")
    # Main CI green; Stage C's OWN host runs the merge commit, production does not: still not verified.
    _main_ci(w, imp.key, "success")
    _runs(w, w.sc, MERGE)
    w.mp.setenv("COMPANY_OS_GIT_SHA", SHA)
    assert _poll(w) == "OBSERVED"
    r = _done(w)
    assert r.status_code == 409 and "production" in r.text, r.text
    assert w.prod_task().artifacts["remote_stage_c"]["production_verified"] is None
    # Production's watchdog reports M but this API process runs another SHA: not verified either.
    _runs(w, w.prod, MERGE)
    assert _poll(w) in ("OBSERVED", "UNCHANGED")
    proof = w.prod_task().artifacts["remote_stage_c"]["production_verified"]
    assert proof["commit"] == MERGE and proof["api_sha"] == proof["worker_sha"] == MERGE
    w.mp.setenv("COMPANY_OS_GIT_SHA", SHA)
    assert _done(w).status_code == 409
    w.mp.setenv("COMPANY_OS_GIT_SHA", MERGE)
    with w.on("prod"):
        [row] = w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"]
    assert row["handoff"]["verification"]["state"] == "VERIFIED" and row["status"] == "WAITING_EXTERNAL"
    with Session(w.prod) as s:
        verifications = [a.after for a in s.scalars(select(models.AuditLog).where(
            models.AuditLog.action == "handoff.production_verification"))]
    assert [v["state"] for v in verifications] == ["VERIFIED"] and verifications[0]["commit"] == MERGE
    assert _done(w).status_code == 200                                     # DONE: the founder, only now
    _expire(w)   # a handed-off DONE is a close, applied once the lease has expired (finalize_closing)
    assert w.prod_task().status == enums.TaskStatus.DONE


def test_bound(w):
    """A signed report whose main CI names another commit, that claims VERIFIED, or MERGED without a commit is
    refused and changes nothing."""
    hid = w.release().json()["id"]
    w.sync()
    w.sync()
    [imp] = w.sc_tasks()
    _pipeline(w, imp.key)
    _main_ci(w, imp.key, "success")
    assert _poll(w) == "OBSERVED"
    stored = w.prod_task().artifacts["remote_stage_c"]
    good = json.loads(w.last[1])
    for change in ("ci", "claim", "nil"):
        data = json.loads(json.dumps(good))
        data["generated_at"] = datetime.now(timezone.utc).isoformat()   # a newer report: the integration orders by time
        if change == "ci":
            data["merge"]["main_ci"]["sha"] = "1" * 40
        elif change == "claim":
            data["merge"]["state"] = "VERIFIED"
        else:
            data["merge"]["commit"] = None
            data["merge"]["main_ci"] = None
        raw = h.canonical(data)
        with Session(w.prod) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
            _set_remote(task, next_attempt_at=None)
            s.commit()
        out = w.sync(_reply(raw))["requests"][0]
        assert out["outcome"] == ("BAD_RESPONSE" if change == "claim" else "BINDING_MISMATCH"), (change, out)
        after = w.prod_task().artifacts["remote_stage_c"]
        assert after["snapshot"] == stored["snapshot"] and after["generated_at"] == stored["generated_at"], change


# ------------------------------------------------------------------------------------------------ re-verification
@pytest.mark.parametrize("change", ["edited", "forged", "expired", "retitled_audit"])
def test_reverify(w, change):
    """The founder's release is re-checked under the task lock before anything is signed or sent."""
    if change == "forged":   # a hand-written release with no founder audit row
        with Session(w.prod) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
            pkt = _packet(datetime.now(timezone.utc))
            task.context = {"remote_stage_c": {"id": pkt["id"], "payload_sha256": pkt["payload_sha256"], "packet": pkt,
                                               "released_by": FID, "delivery": "PENDING", "source_sha256": h.source_digest(s, task),
                                               "expires_at": pkt["expires_at"]}}
            task.status = enums.TaskStatus.WAITING_EXTERNAL
            s.commit()
        code = "RELEASE_NOT_AUTHORIZED"
    else:
        assert w.release().status_code == 201
        with Session(w.prod) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
            if change == "edited":
                task.objective = "something the founder never saw"
            if change == "retitled_audit":
                row = s.scalar(select(models.AuditLog).where(models.AuditLog.action == "handoff.release"))
                row.actor = "operator:host"
            s.commit()
        code = {"edited": "TASK_CHANGED", "expired": "RELEASE_EXPIRED", "retitled_audit": "RELEASE_NOT_AUTHORIZED"}[change]
    now = datetime.now(timezone.utc) + (timedelta(hours=25) if change == "expired" else timedelta(0))
    out = w.sync(now=now)["requests"]
    if code == "RELEASE_NOT_AUTHORIZED":   # not the founder's audited release (_remote): never a release, never sent
        with Session(w.prod) as s:
            assert out == [] and w.calls == [] and not h.released(s, w.prod_task())
        return
    # An expired release is probed first (a read-only GET by id): Stage C may hold an import whose receipt was lost.
    assert out[0]["outcome"] == code and w.sc_tasks() == []
    path = h.API_PREFIX + w.prod_task().context["remote_stage_c"]["id"]
    assert w.calls == ([("GET", path)] if change == "expired" else [])
    assert w.prod_task().context["remote_stage_c"]["delivery"] == "REFUSED"
    assert w.sync(now=now)["requests"] == []                                 # a refusal is not retried


def _depend(w, status):
    with Session(w.prod) as s:
        main_task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        dep = s.scalar(select(models.Task).where(models.Task.key == "TASK-0002"))
        if dep is None:
            dep = models.Task(key="TASK-0002", title="prerequisite", success_criteria="done", status=status)
            s.add(dep)
            s.flush()
            s.add(models.TaskDependency(task_id=main_task.id, depends_on_id=dep.id))
        dep.status = status
        s.commit()


def test_deps(w):
    _depend(w, enums.TaskStatus.READY)
    r = w.release()
    assert r.status_code == 409 and "DEPENDENCIES_OPEN" in r.text and w.calls == []
    _depend(w, enums.TaskStatus.DONE)
    assert w.release().status_code == 201
    _depend(w, enums.TaskStatus.IN_PROGRESS)                      # reopened after the founder's release
    assert w.sync()["requests"][0]["outcome"] == "DEPENDENCIES_OPEN" and w.calls == [] and w.sc_tasks() == []


@pytest.mark.parametrize("change", ["high", "gated", "agent", "noscope", "closed", "wait", "project", "running",
                                    "repository", "branch"])
def test_eligible(w, change):
    """Production releases only an ungated LOW-risk developer code task with a valid scope, in an open status and an
    active project, with no external-wait condition (class D) and no run of its own going."""
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        if change == "high":
            task.risk_level = enums.RiskLevel.HIGH
        elif change == "gated":
            task.approval_required = True
        elif change == "agent":
            other = models.Agent(key="research", role="r")
            s.add(other)
            s.flush()
            task.assigned_agent_id = other.id
        elif change == "noscope":
            task.context = {"write": True}
        elif change == "wait":
            task.context = {**task.context, "external_wait": {"source": "x"}}
        elif change == "project":
            project = models.Project(key="p", name="p", status=enums.ProjectStatus.PAUSED)
            s.add(project)
            s.flush()
            task.project_id = project.id
        elif change == "running":
            s.add(models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED))
        elif change in ("repository", "branch"):   # Stage C works only on its own repository and branch
            task.context = {**task.context, change: "other"}
        else:
            task.status = enums.TaskStatus.CANCELLED
        s.commit()
    assert w.release().status_code in (409, 422)
    assert "remote_stage_c" not in (w.prod_task().context or {}) and w.sync()["requests"] == []


# ------------------------------------------------------------------------------------------------ class E
@pytest.mark.parametrize("where", ["objective", "path"])
def test_private(w, where):
    """Class E: text a secret scanner would redact never leaves production, a credential hidden in a path-shaped
    write scope is refused, and no read-only path list is ever sent."""
    secret = "sk-live-" + "x" * 32
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        if where == "objective":
            task.objective = f"use password={secret} to log in"
        else:
            task.context = {**task.context, "stage_c": {"paths": [f"app/password={secret}.py"]}}
        s.commit()
    r = w.release()
    assert r.status_code == 422 and ("PRIVATE_CONTENT" if where == "objective" else "SCOPE_REFUSED") in r.text
    assert w.calls == [] and "remote_stage_c" not in w.prod_task().context


def test_bind(w):
    """Stage C's own Desk shows an imported task's binding; only the founder may approve, naming it exactly."""
    hid = w.release().json()["id"]
    sha = w.prod_task().context["remote_stage_c"]["payload_sha256"]
    w.sync()
    [imp] = w.sc_tasks()
    with w.on("sc"):
        view = w.client().get(f"/tasks/{imp.key}", headers=ASSERT).json()["stage_c_handoff"]
        # Exact binding (id, digest, origin); the denial names why the import is not authorizable yet: production has
        # not renewed its signed "open" (no poll yet). The integration's view has no activation or cancelled fields.
        assert view == {"id": hid, "payload_sha256": sha, "origin_task_key": "TASK-0001",
                        "denial": "stage_c_handoff_open_stale"}
    w.sync()   # activation
    body = {"task_key": imp.key, "handoff_id": hid, "payload_sha256": sha}
    with w.on("sc"):
        for headers, host in (({}, SC_HOST), ({"authorization": f"Bearer {ADMIN}"}, "api.example.invalid"),
                              ({"authorization": f"Bearer {TOKEN}"}, "api.example.invalid")):
            assert w.client(host=host).post("/stage-c/authorization", json=body,
                                            headers=headers).status_code in (401, 403), headers
        bound = w.client().get(f"/tasks/{imp.key}", headers=ASSERT).json()["stage_c_handoff"]
        assert bound["id"] == hid and bound["payload_sha256"] == sha and bound["origin_task_key"] == "TASK-0001"
    assert _authorize(w, imp.key, handoff_id=hid).status_code == 422
    assert _authorize(w, imp.key, handoff_id=str(uuid.uuid4()), payload_sha256=sha).status_code == 422
    assert _authorize(w, imp.key, **{k: v for k, v in body.items() if k != "task_key"}).status_code == 201


def test_no_standing(w):
    """An imported task never rides a standing grant, even one that covers its files."""
    hid = w.release().json()["id"]
    w.sync()
    [imp] = w.sc_tasks()
    with Session(w.sc) as s:
        control.issue_standing(s, BODY["paths"], SHA, founder=FID)
        task = s.get(models.Task, imp.id)
        assert control.write_authorization_denial(s, task, SHA) == "stage_c_authorization_missing"
    assert _claim(w, imp.key) == "stage_c_authorization_missing"
    with Session(w.sc) as s:   # a plain (unbound) grant for it does not count either
        task = s.get(models.Task, imp.id)
        s.add(models.Task(key="TASK-0099", title="other", success_criteria="s"))
        s.commit()
        control.authorize_pilot(s, "TASK-0099", SHA, founder=FID)
        row = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        row.value = {**row.value, "task_key": imp.key}
        s.commit()
        assert control.write_authorization_denial(s, task, SHA) == "stage_c_authorization_invalid"
    assert hid


# ------------------------------------------------------------------------------------------------ reports back
def test_reports_snapshot_fields(w):
    """Stage C reports are authenticated and monotonic: tampered, unsigned, stale or replayed ones change nothing."""
    hid = w.release().json()["id"]
    t0 = datetime.now(timezone.utc)
    w.sync(now=t0)
    w.sync(now=t0)
    [imp] = w.sc_tasks()
    assert w.sync(now=t0 + h.POLL_EVERY)["requests"][0]["outcome"] == "UNCHANGED"   # the BACKLOG snapshot was observed at import; the same content again is UNCHANGED
    old = w.last
    _pipeline(w, imp.key)
    assert w.sync(now=t0 + 2 * h.POLL_EVERY)["requests"][0]["outcome"] == "OBSERVED"
    stored = w.prod_task().artifacts["remote_stage_c"]
    assert stored["snapshot"]["merge"]["state"] == "MERGED"

    def fixed(resp):
        return lambda method, path, body, headers=None: resp
    later = t0 + 3 * h.POLL_EVERY   # due: the last poll was at t0 + 2 x POLL_EVERY
    status, body, sig = w.last
    tampered = body.replace(b'"MERGED"', b'"NOT_OBSERVED"')
    # A replayed reply is bound to its old request nonce, so the MAC refuses it before staleness is judged.
    for resp, code in (((status, tampered, sig), "BAD_MAC"), ((status, body, None), "BAD_MAC"),
                       ((status, body, h.mac("GET", h.API_PREFIX + "x", status, None, body)), "BAD_MAC"),
                       (old, "BAD_MAC"), ((500, b"", None), "HTTP_500"), ((0, b"", None), "UNREACHABLE")):
        with Session(w.prod) as s_:   # each case is a real poll: due now, whatever the previous failure's backoff
            _set_remote(s_.scalar(select(models.Task).where(models.Task.key == "TASK-0001")), next_attempt_at=None)
            s_.commit()
        out = w.sync(fixed(resp), now=later)["requests"][0]
        later += timedelta(hours=1)
        assert out["outcome"] == code, (code, out)
        assert w.prod_task().artifacts["remote_stage_c"] == stored
    # A correctly signed report that is not about this handoff is refused too.
    other = json.loads(body)
    other["payload_sha256"] = "0" * 64
    raw = h.canonical(other)
    out = w.sync(_reply(raw), now=later)["requests"][0]
    assert out["outcome"] == "BINDING_MISMATCH" and w.prod_task().artifacts["remote_stage_c"] == stored
    # A newer report at the same seq only refreshes freshness (no audit row); an exact replay is stale, so an old
    # verified-merge report can never renew the freshness that DONE needs.
    later += timedelta(hours=1)
    same = {**json.loads(body), "generated_at": later.isoformat()}
    raw = h.canonical(same)
    out = w.sync(_reply(raw), now=later)["requests"][0]
    assert out["outcome"] == "UNCHANGED"
    assert w.prod_task().artifacts["remote_stage_c"]["generated_at"] == later.isoformat()
    # One consistent report time: the nested snapshot (what the Desk derives freshness from) moves too.
    nested = w.prod_task().artifacts["remote_stage_c"]["snapshot"]["generated_at"]
    assert datetime.fromisoformat(nested.replace("Z", "+00:00")) == later
    out = w.sync(_reply(raw), now=later + timedelta(hours=1))
    assert out["requests"][0]["outcome"] == "STALE"
    # Same seq, different content (a change no audit row labels, e.g. a grant expiring by time): the fresh report
    # replaces the stored projection instead of being kept as UNCHANGED forever.
    later += timedelta(hours=2)
    moved = {**same, "generated_at": later.isoformat(),
             "authorization": {**same["authorization"], "status": "EXPIRED"}}
    raw = h.canonical(moved)
    out = w.sync(_reply(raw), now=later)["requests"][0]
    assert out["outcome"] == "OBSERVED", out
    assert w.prod_task().artifacts["remote_stage_c"]["snapshot"]["authorization"]["status"] == "EXPIRED"


def test_scope_view():
    """GET /tasks/{key} shows a task's Stage C scope only when it passes the release's own check: a credential
    disguised as a repository path, free text, absolute or unknown paths are refused outright (class E)."""
    from app import stage_c_worker
    from app.desk import _context_view
    ok = {"write": True, "stage_c": {"paths": ["app/packaging.py"], "context": ["app/models.py"]}}
    assert _context_view(ok)["stage_c"] == {"paths": ["app/packaging.py"]}   # read-only context is never returned
    secret = "sk-live-" + "x" * 32
    for bad in ({"paths": ["app/packaging.py"], "context": [f"app/password={secret}.py"]},
                {"paths": ["app/packaging.py"], "context": [f"note: password={secret}"]},
                {"paths": ["/etc/passwd"]}, {"paths": ["app/packaging.py"], "context": ["/root/.env"]},
                {"paths": ["app/unknown.py"]}, {"paths": ["app/packaging.py"], "notes": secret}, {"paths": secret}):
        view = _context_view({"write": True, "stage_c": bad}) or {}
        assert "stage_c" not in view and secret not in repr(view), bad
        assert stage_c_worker.scope_refused(bad, set(stage_c_worker.SAFE_FILES)), bad


# ------------------------------------------------------------------------------------------------ class A
def test_receiver(w):
    """Class A on import: only a packet production's release key signed, for a founder and a release audit row, is
    imported; one import per production task; replays answer from the stored record."""
    hid = w.release().json()["id"]
    packet = w.prod_task().context["remote_stage_c"]["packet"]
    path = h.API_PREFIX + hid
    other = Ed25519PrivateKey.from_private_bytes(b"\x07" * 32)
    forged = [_signed(packet, key=other), _signed(packet, by="operator:host"),
              {**_signed(packet), "release": {**_signed(packet)["release"], "audit_id": 2}}]
    assert w.transport("PUT", path, h.canonical(packet))[0] == 422                      # unsigned
    assert [w.transport("PUT", path, h.canonical(f))[0] for f in forged] == [403] * 3 and w.sc_tasks() == []
    for bad in ({**packet, "extra": 1}, {**packet, "id": "22222222-2222-4222-8222-222222222222"},
                {**packet, "task": {**packet["task"], "context": ["app/models.py"]}}):
        assert w.transport("PUT", path, h.canonical(_signed(bad)))[0] == 422
    assert w.transport("PUT", path, h.canonical(_signed(packet)))[0] == 201
    with Session(w.sc) as s:
        row = s.scalar(select(models.AuditLog).where(models.AuditLog.action == "handoff.import"))
        assert (row.after["released_by"], row.after["release_audit_id"]) == (FID, 1)
    assert w.transport("PUT", path, h.canonical(_signed(packet)))[0] == 200
    changed = {**packet, "task": {**packet["task"], "objective": "changed"}}
    changed["payload_sha256"] = h.digest(changed)
    assert w.transport("PUT", path, h.canonical(_signed(changed)))[0] == 409          # same id, other text
    second = _packet(datetime.now(timezone.utc))                                       # same production task
    assert w.transport("PUT", h.API_PREFIX + second["id"], h.canonical(_signed(second)))[0] == 409
    old = {**_packet(datetime.now(timezone.utc) - timedelta(hours=3), origin="TASK-0007")}
    old["expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    old["payload_sha256"] = h.digest(old)
    assert w.transport("PUT", h.API_PREFIX + old["id"], h.canonical(_signed(old)))[0] == 410
    for change in ({"risk": "HIGH"}, {"kind": "operations"}):
        bad = {**_packet(datetime.now(timezone.utc), origin="TASK-0008"), **change}
        bad["payload_sha256"] = h.digest(bad)
        assert w.transport("PUT", h.API_PREFIX + bad["id"], h.canonical(_signed(bad)))[0] == 422, change
    assert len(w.sc_tasks()) == 1


@pytest.mark.parametrize("reply", ["bare", "forged", "verified"])
def test_replies(w, reply):
    """Class A on replies: a refusal stops a delivery for good only when Stage C's MAC'd error body says so; a bare
    or forged 4xx (a proxy, anyone on the path) is a retryable failure."""
    w.release()
    body = h.canonical({"error": "SCOPE_REFUSED"})

    def answer(method, p, request, headers=None):
        sig = {"bare": None, "forged": "0" * 64,
               "verified": h.mac(method, p, 409, h.request_binding(request, (headers or {}).get(h.REQUEST_NONCE_HEADER)), body)}[reply]
        return 409, body, sig
    out = w.sync(answer)["requests"][0]
    remote = w.prod_task().context["remote_stage_c"]
    if reply == "verified":
        assert out["outcome"] == "SCOPE_REFUSED" and remote["delivery"] == "REFUSED"
    else:
        assert out["outcome"] == "HTTP_409" and remote["delivery"] == "PENDING"


def test_reports(w):
    """Reports are authenticated (bound to the request and status) and only a newer one replaces the stored one."""
    hid = w.release().json()["id"]
    t0 = datetime.now(timezone.utc)
    w.sync(now=t0)
    [imp] = w.sc_tasks()
    assert w.sync(now=t0)["requests"][0]["outcome"] == "OBSERVED"
    old = w.last
    _pipeline(w, imp.key)
    assert w.sync(now=t0 + timedelta(minutes=2))["requests"][0]["outcome"] == "OBSERVED"
    stored = w.prod_task().artifacts["remote_stage_c"]
    status, body, sig = w.last
    later = datetime.now(timezone.utc) + timedelta(minutes=4)
    for resp, code in (((status, body.replace(b'"MERGED"', b'"CI"'), sig), "BAD_MAC"), ((status, body, None), "BAD_MAC"),
                       ((status, body, h.mac("GET", h.API_PREFIX + hid, 201, h.request_binding(None, ""), body)), "BAD_MAC"),
                       (old, "BAD_MAC"),   # a replayed older reply: its MAC answers another request's nonce
                       ((500, b"", None), "HTTP_500"), ((0, b"", None), "UNREACHABLE")):
        out = w.sync(lambda m, p, b, hd=None, r=resp: r if m == "GET" else (0, b"", None), now=later)["requests"][0]
        later += timedelta(hours=1)
        assert out["outcome"] == code, (code, out)
        assert w.prod_task().artifacts["remote_stage_c"] == stored
    other = json.loads(body)
    other["payload_sha256"] = "0" * 64
    raw = h.canonical(other)
    out = w.sync(lambda m, p, b, hd=None: (200, raw, h.mac("GET", h.API_PREFIX + hid, 200, h.request_binding(None, (hd or {}).get(h.REQUEST_NONCE_HEADER)), raw)), now=later)
    assert out["requests"][0]["outcome"] == "BINDING_MISMATCH"
    later += timedelta(hours=1)
    same = h.canonical({**json.loads(body), "generated_at": later.isoformat()})
    out = w.sync(lambda m, p, b, hd=None: (200, same, h.mac("GET", h.API_PREFIX + hid, 200, h.request_binding(None, (hd or {}).get(h.REQUEST_NONCE_HEADER)), same)), now=later)
    assert out["requests"][0]["outcome"] == "UNCHANGED"
    out = w.sync(lambda m, p, b, hd=None: (200, same, h.mac("GET", h.API_PREFIX + hid, 200, h.request_binding(None, (hd or {}).get(h.REQUEST_NONCE_HEADER)), same)),
                 now=later + timedelta(minutes=2))
    assert out["requests"][0]["outcome"] == "STALE"                          # an exact replay is not fresh evidence
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(s, task, later + timedelta(hours=1))["freshness"] == "UNKNOWN"


def test_backoff(w):
    w.release()
    t0 = datetime.now(timezone.utc)
    for i in range(h.MAX_DELIVERY_FAILURES):
        out = w.sync(lambda m, p, b, hd=None: (0, b"", None), now=t0 + timedelta(hours=i))["requests"]
        assert out[0]["outcome"] == "UNREACHABLE"
    assert w.prod_task().context["remote_stage_c"]["delivery"] == "SUSPENDED"
    assert w.sync(now=t0 + timedelta(hours=9))["requests"] == []
    assert w.release().json()["delivery"] == "PENDING"                       # founder retry of the same packet
    assert w.sync()["requests"][0]["outcome"] == "IMPORTED"


# ------------------------------------------------------------------------------------------------ class B
def test_lock_time(w):
    """Class B: the decision time is read after the row locks, never before a lock wait. The clock jumps past the
    grant's expiry at the first locked read (as a lock wait would): the claim refuses, where a time read before the
    locks would have spent the grant."""
    from sqlalchemy import event
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    with Session(w.sc) as s:
        late = h._utc(s.get(models.ControlState, control.PILOT_AUTHORIZATION).value["expires_at"]) + timedelta(seconds=1)

    class Clock(datetime):
        at = None

        @classmethod
        def now(cls, tz=None):
            return cls.at or datetime.now(tz)
    w.mp.setattr(control, "datetime", Clock)
    armed = {"to": None}

    def jump(conn, cursor, statement, *args):   # the first read of a lockable row: the wait is over
        if armed["to"] and "control_state" in statement:
            Clock.at, armed["to"] = armed["to"], None
    event.listen(w.sc, "before_cursor_execute", jump)
    try:
        with w.on("sc"), Session(w.sc) as s:
            armed["to"] = late
            task = s.get(models.Task, imp.id)
            run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True})
            s.add(run)
            s.flush()
            assert control.consume_write_authorization(s, task, SHA, run.id) == "stage_c_authorization_expired"
    finally:
        event.remove(w.sc, "before_cursor_execute", jump)


def test_late_reply(w):
    """A delivery reply that returns after another tick already moved the handoff on never moves it backwards."""
    w.release()

    def slow(method, path, body, headers=None):
        out = w.transport(method, path, body, headers)
        if method == "PUT":   # meanwhile another tick (this one's reservation lapsed) reserved its own attempt
            with Session(w.prod) as s:
                task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
                task.context = {**task.context, "remote_stage_c": {**task.context["remote_stage_c"],
                                                                     "attempt": "other"}}
                s.commit()
        return out
    assert w.sync(slow)["requests"][0]["outcome"] == "SKIPPED"
    remote = w.prod_task().context["remote_stage_c"]
    assert (remote["delivery"], remote["attempt"]) == ("PENDING", "other")   # the other attempt's record, untouched


def test_no_lock(w):
    """No request of any kind runs inside a production DB transaction."""
    w.release()
    seen = []
    with w.on("prod"), Session(w.prod) as s:
        def probe(method, path, body, headers=None):
            seen.append(s.in_transaction())
            return w.transport(method, path, body, headers)
        assert [h.sync(s, probe)["requests"][0]["outcome"], h.renew(s, probe)["requests"][0]["outcome"]] == [
            "IMPORTED", "OBSERVED"]
    assert seen == [False] * 2


def test_off_loop(w):
    """The async receiver routes run their database work (queries, row locks, commits) off the event loop."""
    on_loop = []
    for name in ("import_packet",):
        def spy(*a, _real=getattr(h, name), **kw):
            try:
                asyncio.get_running_loop()
                on_loop.append(True)
            except RuntimeError:
                on_loop.append(False)
            return _real(*a, **kw)
        w.mp.setattr(h, name, spy)
    w.release()
    assert w.sync()["requests"][0]["outcome"] == "IMPORTED"
    assert on_loop == [False]


# ------------------------------------------------------------------------------------------------ class C
def test_receiver_off(w):
    """Class C: with the receiver off, an import gets no grant, no claim and no run."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _try_claim(w, imp.key) is None
    with w.on("sc", **{h.RECEIVER_FLAG: None}), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert not h.runnable_import(s, task) and h.run_denial(s, task, _rid(w, imp)) == "stage_c_handoff_receiver_off"
    w.mp.setitem(SIDES["sc"], h.RECEIVER_FLAG, None)
    assert _try_claim(w, imp.key) == "stage_c_handoff_receiver_off"
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 422


@pytest.mark.parametrize("drift", ["objective", "description", "scope", "risk", "autonomous", "repository",
                                   "context", "marker"])
def test_drift(w, drift):
    """Class C: an import whose text, scope, gates or review-contract context changed on Stage C, or whose mutable
    context marker was removed, is never granted, claimed or run (and never falls back to a standing grant)."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _try_claim(w, imp.key) is None
    with Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        if drift == "objective":
            task.objective = "something the founder never released"
        elif drift == "description":
            task.description = "another description"
        elif drift == "scope":
            task.context = {**task.context, "stage_c": {"paths": ["app/goals.py"]}}
        elif drift == "risk":
            task.risk_level = enums.RiskLevel.HIGH
        elif drift == "context":
            task.context = {**task.context, "stage_c": {**task.context["stage_c"], "context": ["app/models.py"]}}
        elif drift == "marker":
            task.context = {k: v for k, v in task.context.items() if k != "remote_stage_c"}
            control.issue_standing(s, BODY["paths"], SHA, founder=FID)
        else:
            task.context = {**task.context, drift: True if drift == "autonomous" else "other/repo"}
        s.commit()
    with Session(w.sc) as s:   # the probe claim above rolled back: the grant is still unused, so the claim below
        assert s.get(models.ControlState, control.PILOT_AUTHORIZATION).value["consumed_at"] is None   # reaches the check
    denial = _try_claim(w, imp.key)
    assert denial in ("stage_c_handoff_content_changed", "stage_c_handoff_authorization_mismatch"), denial
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) is not None
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 422


def test_shown(w):
    """Fix 1: the release names the digest of what the founder was shown; missing or stale is refused (409)."""
    with w.on("prod"):
        assert w.client().post("/tasks/TASK-0001/handoff", json={}, headers=ASSERT).status_code == 422   # required
    seen = w.shown()
    with Session(w.prod) as s:
        s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")).objective = "edited after it was shown"
        s.commit()
    r = w.release({"source_sha256": seen})
    assert r.status_code == 409 and "SOURCE_CHANGED" in r.text and "remote_stage_c" not in w.prod_task().context
    assert w.release().status_code == 201


def test_project_pause(w):
    """Fix 2: a project paused after the release stops delivery, activation and renewal."""
    with Session(w.prod) as s:
        project = models.Project(key="company-os", name="Company OS", status=enums.ProjectStatus.ACTIVE,
                                 repository="seerxo/acthelm")
        s.add(project)
        s.flush()
        s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")).project_id = project.id
        s.commit()
    assert w.release().status_code == 201
    with Session(w.prod) as s:
        s.scalar(select(models.Project)).status = enums.ProjectStatus.PAUSED
        s.commit()
    assert w.sync()["requests"][0]["outcome"] == "PROJECT_NOT_ACTIVE" and w.calls == []


def test_opt_ins(w):
    """Fix 3: at release the task's local scheduling opt-ins move into the record, so a previous worker (which knows
    nothing of the handoff) can never claim or release it locally."""
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {**task.context, "autonomous": True, "release_on_dependencies": True}
        s.commit()
    assert w.release().status_code == 201
    ctx = w.prod_task().context
    assert "autonomous" not in ctx and "release_on_dependencies" not in ctx
    assert ctx["remote_stage_c"]["local_opt_ins"] == {"autonomous": True, "release_on_dependencies": True}


def test_no_key(w):
    """Fix 6: no release while the worker cannot sign, and a worker without the key says so on the record."""
    w.mp.setattr(main.worker, "worker_state",
                 lambda db: {"runtime": {"git_sha": SHA}, "autonomy": {"code_write_flag": False}})
    r = w.release()
    assert r.status_code == 503 and "HANDOFF_DISABLED" in r.text and "remote_stage_c" not in w.prod_task().context
    w.mp.setattr(main.worker, "worker_state", lambda db: {"runtime": {"git_sha": SHA},
                                                          "autonomy": {"code_write_flag": False, "handoff_signing_key": True, "handoff_access": True}})
    assert w.release().status_code == 201
    with w.on("prod", **{h.RELEASE_KEY_ENV: None}), Session(w.prod) as s:   # reports it; writes nothing unlocked
        before = dict(w.prod_task().context["remote_stage_c"])
        assert h.sync(s, w.transport) == {"handoff": "no_signing_key"}
    assert w.prod_task().context["remote_stage_c"] == before and w.calls == []


def test_lock_order(w):
    """authorize_pilot reads its time after the handoff row lock (the last lock), not after the grant lock: after a
    wait there, production's "open" statement is judged at the time read then (stale), not at a time read before."""
    old, imp = _live(w)
    late = h._utc(_hv(w, old["id"])["expires_at"]) + timedelta(seconds=1)

    class Clock(datetime):
        at = None

        @classmethod
        def now(cls, tz=None):
            return cls.at or datetime.now(tz)
    w.mp.setattr(control, "datetime", Clock)
    real = h._row

    def row(db, hid, lock=False):   # the handoff row lock is granted only after a wait past the expiry
        out = real(db, hid, lock)
        if lock:
            Clock.at = late
        return out
    w.mp.setattr(h, "_row", row)
    with w.on("sc"), Session(w.sc) as s:
        with pytest.raises(ValueError, match="stage_c_handoff_open_stale"):
            control.authorize_pilot(s, imp.key, SHA, founder=FID, handoff_id=old["id"],
                                    payload_sha256=old["payload_sha256"])


def test_g2(w):
    """A consumed grant is never replaced while its run is STARTED, however old (recover_stale ends lost runs)."""
    old, imp = _live(w)
    auth = lambda: _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"])  # noqa: E731
    assert auth().status_code == 201 and _claim(w, imp.key) is None
    with Session(w.sc) as s:
        for run in s.scalars(select(models.AgentRun)):
            run.started_at = datetime.now(timezone.utc) - timedelta(hours=2)
        s.commit()
    assert auth().status_code == 422
    with Session(w.sc) as s:
        for run in s.scalars(select(models.AgentRun)):
            run.status = enums.AgentRunStatus.SUCCEEDED
        s.commit()
    assert auth().status_code == 201


def test_other_grant(w):
    """A native authorization never replaces a live handoff grant (one outstanding handoff grant at a time)."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    with Session(w.sc) as s:
        s.add(models.Task(key="TASK-0900", title="native", objective="o", success_criteria="s"))
        s.commit()
    assert _authorize(w, "TASK-0900").status_code == 422
    assert _claim(w, imp.key) is None
    assert _authorize(w, "TASK-0900").status_code == 422                     # in flight
    with Session(w.sc) as s:
        for run in s.scalars(select(models.AgentRun)):
            run.status = enums.AgentRunStatus.SUCCEEDED
        s.commit()
    assert _authorize(w, "TASK-0900").status_code == 201


def test_no_standing_when_scope_covered(w):
    """An imported task never rides a standing grant, even one that covers its files."""
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        control.issue_standing(s, BODY["paths"], SHA, founder=FID)
        assert control.write_authorization_denial(s, s.get(models.Task, imp.id), SHA) == "stage_c_authorization_missing"
    assert _try_claim(w, imp.key) == "stage_c_authorization_missing"


# ------------------------------------------------------------------------------------------------ class D
def test_rollback(w):
    """Class D: an import is stored without `autonomous`, so a previous worker (whose admission requires it) never
    claims one; this worker admits it only while its durable record allows it."""
    from app import worker
    old = w.release().json()
    w.sync()
    [imp] = w.sc_tasks()
    assert "autonomous" not in imp.context                                   # previous admission: not_opted_in
    with w.on("sc"), Session(w.sc) as s:   # no signed "open" from production yet: not admitted
        assert worker._admission_gate(s, s.get(models.Task, imp.id), {})[0] == "stage_c_handoff_not_runnable"
    w.sync()
    with w.on("sc"), Session(w.sc) as s:
        assert worker._admission_gate(s, s.get(models.Task, imp.id), {})[0] not in (
            "stage_c_handoff_not_runnable", "not_opted_in")
    with w.on("sc", **{h.RECEIVER_FLAG: None}), Session(w.sc) as s:   # receiver off: not admitted
        assert worker._admission_gate(s, s.get(models.Task, imp.id), {})[0] == "stage_c_handoff_not_runnable"
    assert old["id"]


def test_status(w):
    """Production never runs a released task; it does not claim or release it either."""
    from app import worker
    w.release()
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {**task.context, "release_on_dependencies": True, "autonomous": True}
        s.commit()
        assert worker._admission_gate(s, task, {})[0] == "handed_off_to_stage_c"
        assert worker.release_dependency_waits(s) == []
    with w.on("prod"):
        for status in ("BLOCKED", "BACKLOG", "REVIEW", "FAILED", "READY"):
            assert w.client().post("/tasks/TASK-0001/status", headers=ASSERT,
                                   json={"status": status, "actor": "founder"}).status_code == 409, status
    with Session(w.prod) as s:
        rows = s.scalars(select(models.AuditLog.after)).all() + s.scalars(select(models.AuditLog.before)).all()
        assert '"packet"' not in json.dumps(rows)


# ------------------------------------------------------------------------------------------------ transport
def test_dl(monkeypatch):
    """The whole request has one deadline; a reply that drips one chunk at a time cannot hold the tick open."""
    import time

    import httpx
    monkeypatch.setenv(h.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(h.URL_ENV, f"https://{SC_HOST}")
    monkeypatch.setenv(h.ACCESS_ID_ENV, "client-id")
    monkeypatch.setenv(h.ACCESS_SECRET_ENV, "s" * 40)
    monkeypatch.setattr(h, "DEADLINE_S", 0.5, raising=False)
    called = []

    def drip():
        for _ in range(25):
            time.sleep(0.2)
            yield b" "
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda request: (called.append(request), httpx.Response(200, content=drip()))[1]),
        **{k: v for k, v in kw.items() if k != "verify"}))
    t0 = time.monotonic()
    status, body, _ = h.http_transport("GET", h.API_PREFIX + "x", None)
    assert status == 0 and body == b"" and time.monotonic() - t0 < 2.5
    assert len(called) == 1 and called[0].headers["cf-access-client-id"] == "client-id"   # really sent
    import threading
    for _ in range(50):   # not joined: the abandoned thread ends at its next chunk (deadline) on its own
        if h._HTTP_FREE._value == h.HTTP_SLOTS:   # its slot is released only when the request thread's call ended
            break
        time.sleep(0.05)
    assert [t for t in threading.enumerate() if t.name.startswith("stage-c-handoff-http")]   # the real pool's threads
    assert h._HTTP_FREE._value == h.HTTP_SLOTS                                            # and the request ended


def test_dl_headers(monkeypatch):
    """A reply that never sends its headers cannot hold the tick past the deadline: the thread is not joined."""
    import threading
    import time

    import httpx
    monkeypatch.setenv(h.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(h.URL_ENV, f"https://{SC_HOST}")
    monkeypatch.setenv(h.ACCESS_ID_ENV, "client-id")
    monkeypatch.setenv(h.ACCESS_SECRET_ENV, "s" * 40)
    monkeypatch.setattr(h, "DEADLINE_S", 0.5, raising=False)
    gate, called = threading.Event(), threading.Event()

    def stall(request):
        called.set()
        gate.wait(10)
        return httpx.Response(200, content=b"{}")
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(stall), **{k: v for k, v in kw.items() if k != "verify"}))
    t0 = time.monotonic()
    try:
        assert h.http_transport("GET", h.API_PREFIX + "x", None) == (0, b"", None)
        assert time.monotonic() - t0 < 1.5 and called.is_set()   # the request really reached the transport
    finally:
        gate.set()


@pytest.mark.parametrize("reply", ["big", "gzip"])
def test_cap(monkeypatch, reply):
    """A reply past the cap is refused before the byte past it is kept, and an encoded reply is refused outright."""
    import httpx
    monkeypatch.setenv(h.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(h.URL_ENV, f"https://{SC_HOST}")
    monkeypatch.setenv(h.ACCESS_ID_ENV, "client-id")
    monkeypatch.setenv(h.ACCESS_SECRET_ENV, "s" * 40)
    called = []
    response = (httpx.Response(200, content=b"x" * (h.MAX_RESPONSE_BYTES + 1)) if reply == "big"
                else httpx.Response(200, stream=httpx.ByteStream(b"{}"), headers={"content-encoding": "gzip"}))
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda request: (called.append(request), response)[1]),
        **{k: v for k, v in kw.items() if k != "verify"}))
    assert h.http_transport("GET", h.API_PREFIX + "x", None) == (0, b"", None) and len(called) == 1


def test_compose_handoff_env():
    """The host .env reaches the containers; defaults are off. The release key (and the Access secret) go only to the
    worker, never to an API; the Stage C worker gets the receiver flag and public key its grant checks need."""
    import yaml
    from pathlib import Path
    services = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())["services"]
    api, worker = services["company-api"]["environment"], services["company-worker"]["environment"]
    for env in (h.SENDER_FLAG, h.RECEIVER_FLAG, h.TOKEN_ENV, h.URL_ENV, h.RELEASE_PUBKEY_ENV):
        assert env in api, env
    for env in (h.SENDER_FLAG, h.RECEIVER_FLAG, h.TOKEN_ENV, h.URL_ENV, h.ACCESS_ID_ENV, h.ACCESS_SECRET_ENV,
                h.RELEASE_KEY_ENV, h.RELEASE_PUBKEY_ENV):
        assert env in worker, env
    assert h.ACCESS_SECRET_ENV not in api and h.RELEASE_KEY_ENV not in api
    for env in (api, worker):
        assert env[h.SENDER_FLAG].endswith(":-false}") and env[h.RECEIVER_FLAG].endswith(":-false}")


def test_view_repo():
    """The digests the founder's release is bound to cover the task's repository and branch too."""
    base = models.Task(key="TASK-0001", title="t", objective="o", success_criteria="s",
                       context={"write": True, "stage_c": {"paths": ["app/goals.py"]}})
    other = models.Task(key="TASK-0001", title="t", objective="o", success_criteria="s",
                        context={**base.context, "repository": "x/y", "branch": "dev"})

    class Db:
        def get(self, *a):
            return None
    assert h.view_digest(Db(), base) != h.view_digest(Db(), other)
    assert h.source_digest(Db(), base) != h.source_digest(Db(), other)


@pytest.mark.parametrize("assertion", ["valid", "invalid"])
def test_service_assertion(w, assertion):
    """A present Access assertion on the machine routes must verify as the handoff's service token; only an absent
    one is accepted with the bearer alone."""
    async def service(token, common_name, **kw):
        return token == "good" and common_name == "client-id"
    w.mp.setattr(cloudflare_access, "verify_service", service)
    w.mp.setenv("STAGE_C_HANDOFF_ACCESS_CLIENT_ID", "client-id")
    w.headers = {"cf-access-jwt-assertion": "good" if assertion == "valid" else "forged"}
    w.release()
    out = w.sync()["requests"][0]["outcome"]
    assert out == ("IMPORTED" if assertion == "valid" else "HTTP_401"), out
    assert len(w.sc_tasks()) == (1 if assertion == "valid" else 0)


@pytest.mark.parametrize("assertion", ["none", "valid", "invalid"])
def test_service_required(w, assertion):
    """With the handoff's Access client id configured, the machine routes require its valid service assertion; the
    bearer alone (no assertion) is refused there."""
    async def service(token, common_name, **kw):
        return token == "good" and common_name == "client-id"
    w.mp.setattr(cloudflare_access, "verify_service", service)
    w.mp.setenv("STAGE_C_HANDOFF_ACCESS_CLIENT_ID", "client-id")
    w.headers = {} if assertion == "none" else {"cf-access-jwt-assertion": "good" if assertion == "valid" else "x"}
    w.release()
    out = w.sync()["requests"][0]["outcome"]
    assert out == ("IMPORTED" if assertion == "valid" else "HTTP_401"), out


@pytest.mark.parametrize("change", ["closed", "paused"])
def test_close_in_put(w, change):
    """A founder close (or pause) that commits while the PUT is on the wire never discards the import Stage C made:
    production records it, visible and marked; nothing more is sent for a closed task."""
    w.release()

    def put(method, path, body, headers=None):
        out = w.transport(method, path, body, headers)
        with Session(w.prod) as s:
            if change == "closed":
                s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")).status = enums.TaskStatus.CANCELLED
            else:
                s.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
            s.commit()
        return out
    assert w.sync(put)["requests"][0]["outcome"] == "IMPORTED"
    remote = w.prod_task().context["remote_stage_c"]
    assert remote["delivery"] == "DELIVERED" and remote["remote_task_key"] == w.sc_tasks()[0].key
    assert remote["last_error_code"] == ("CLOSED_DURING_DELIVERY" if change == "closed" else None)


def test_no_send_after_change(w):
    """The state is re-checked under the lock right before the reservation: a task paused meanwhile is not sent."""
    w.release()
    with Session(w.prod) as s:
        s.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        s.commit()
    with w.on("prod"), Session(w.prod) as s:
        assert h._deliver(s, w.prod_task().id, w.transport, None)["outcome"] == "PAUSED"
    assert w.calls == [] and w.sc_tasks() == []


def test_slots(w):
    """Deliveries go before polls: a pending release is sent in the first tick even with REQUESTS_PER_TICK polls due."""
    with Session(w.prod) as s:
        dev = s.scalar(select(models.Agent))
        for n in range(h.REQUESTS_PER_TICK):
            s.add(models.Task(key=f"TASK-02{n:02d}", title="t", success_criteria="s", assigned_agent_id=dev.id,
                              status=enums.TaskStatus.WAITING_EXTERNAL, context={"remote_stage_c": {
                                  "id": str(uuid.uuid4()), "payload_sha256": "0" * 64, "delivery": "DELIVERED"}}))
        s.commit()
    w.release()
    out = w.sync(lambda m, p, b, hd=None: w.transport(m, p, b, hd) if m == "PUT" else (0, b"", None))["requests"]
    assert out[0]["outcome"] == "IMPORTED"


def test_desk_fresh(w):
    """The Desk's FRESH only for a valid report about exactly this record; a release clears any old report; CI is
    success only for a PR's own head."""
    old, imp = _live(w)
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(s, task)["freshness"] == "FRESH"
        stored = task.artifacts["remote_stage_c"]
        for bad in ({**stored["snapshot"], "id": str(uuid.uuid4())}, {**stored["snapshot"], "payload_sha256": "0" * 64},
                    {**stored["snapshot"], "extra": 1}):
            task.artifacts = {**task.artifacts, "remote_stage_c": {**stored, "snapshot": bad}}
            view = h.desk_view(s, task)
            assert view["freshness"] == "UNKNOWN" and view["snapshot"] is None, bad
    with Session(w.prod) as s:   # a released task never shows a report from before its release
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {k: v for k, v in task.context.items() if k != "remote_stage_c"}
        task.status = enums.TaskStatus.BACKLOG
        s.commit()
    assert w.release().status_code == 201
    assert "remote_stage_c" not in (w.prod_task().artifacts or {})


@pytest.mark.parametrize("pr", ["none", "no_number", "no_head"])
def test_ci_success(w, pr):
    """CI SUCCESS is accepted only with a PR number and equal, non-null head SHAs; otherwise the report is refused."""
    old, imp = _live(w)
    _pipeline(w, imp.key, upto="CI")
    stored = w.prod_task().artifacts["remote_stage_c"]["snapshot"]
    snap = {**stored, "generated_at": (datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat(),
            "task": {**stored["task"], "ci": {"state": "SUCCESS", "sha": HEAD if pr != "no_head" else None},
                     "pr": {"none": None, "no_number": {"number": None, "head_sha": HEAD},
                            "no_head": {"number": 7, "head_sha": None}}[pr]}}
    raw = h.canonical(snap)
    path = h.API_PREFIX + old["id"]
    out = w.sync(lambda m, p, b, hd=None: (200, raw, h.mac("GET", path, 200, h.request_binding(None, (hd or {}).get(h.REQUEST_NONCE_HEADER)), raw)),
                 now=datetime.now(timezone.utc) + timedelta(minutes=2))
    assert out["requests"][0]["outcome"] == "BINDING_MISMATCH"


def _close(w, status="CANCELLED"):
    with w.on("prod"):
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT,
                            json={"status": status, "actor": "founder", "evidence": "x"})
    assert r.status_code == 200, r.text


def test_withdraw(w):
    """A task the founder closed in production can never be approved or run on Stage C afterwards: production sends
    a signed withdrawal of the import, retries until Stage C answers (the Desk says not confirmed until then), and
    Stage C refuses grant, claim and a running step for good; a later "open" statement or import never undoes it."""
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {**task.context, "autonomous": True}
        s.commit()
    old, imp = _live(w)
    auth = lambda: _authorize(w, imp.key, confirm=False, handoff_id=old["id"],  # noqa: E731
                              payload_sha256=old["payload_sha256"])
    assert auth().status_code == 201   # granted on Stage C; production closes before it confirms the grant
    _close(w)
    t0 = datetime.now(timezone.utc)
    assert w.sync(lambda m, p, b, hd=None: (0, b"", None), now=t0)["requests"][0]["outcome"] == "UNREACHABLE"
    with Session(w.prod) as s:   # not confirmed by Stage C: never shown as cancelled/safe
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(s, task)["withdrawal"] == "PENDING" and "autonomous" not in task.context
    assert w.sync(now=t0)["requests"] == []                                    # backs off
    # Stage C has not heard of the close and its lease is still current, yet the claim is refused: production never
    # confirmed this grant while open, and never polls (confirms) a closed task (R105_CLOSE_WITHDRAW_DESIGN.md).
    assert _hv(w, old["id"])["last_open_at"] and _poll_now(w) == []
    assert _try_claim(w, imp.key) == "stage_c_handoff_awaiting_production"
    assert w.sync(now=t0 + timedelta(hours=1))["requests"][0]["outcome"] == "WITHDRAWN"
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(s, task)["withdrawal"] == "CONFIRMED" and task.context["autonomous"] is True
    with Session(w.sc) as s:   # the withdrawal invalidated the unused grant in the same transaction
        assert s.get(models.ControlState, control.PILOT_AUTHORIZATION) is None
    assert _try_claim(w, imp.key) == "stage_c_authorization_missing" and auth().status_code == 422
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) == "stage_c_handoff_withdrawn"
        at = datetime.now(timezone.utc)   # a later (even validly signed) "open" statement changes nothing
        sig = KEY.sign(h._statement("open", id=old["id"], payload_sha256=old["payload_sha256"],
                                    sent_at=at.isoformat(), nonce="")).hex()
        assert h.confirm_open(s, old["id"], at.isoformat(), sig) is False
        hv = h._row(s, old["id"]).value   # a NEWER, higher-sequence, validly signed answer confirming the old grant
        nonce, seq, later = hv.get("claim_nonce"), int(hv.get("seq") or 0) + 5, at + timedelta(seconds=1)
        sig = KEY.sign(h._statement("open", id=old["id"], payload_sha256=old["payload_sha256"],
                                    sent_at=later.isoformat(), nonce=nonce, seq=seq)).hex()
        assert h.confirm_open(s, old["id"], later.isoformat(), sig, nonce=nonce, seq=seq) is False   # terminal
        assert h._row(s, old["id"]).value.get("open_nonce") != nonce
    assert _try_claim(w, imp.key) == "stage_c_authorization_missing"
    assert w.sync(now=t0 + timedelta(hours=2))["requests"] == []               # confirmed once, then nothing


def test_withdraw_signed(w):
    """Only production's release key withdraws; a withdrawn id is never imported, even one Stage C never saw."""
    hid = w.release().json()["id"]
    packet = w.prod_task().context["remote_stage_c"]["packet"]
    sha, path = packet["payload_sha256"], h.API_PREFIX + hid
    other = Ed25519PrivateKey.from_private_bytes(b"\x07" * 32)

    def body(key):
        return h.canonical({"version": 1, "id": hid, "withdrawn": True, "payload_sha256": sha,
                            "signature": key.sign(h._statement("withdraw", id=hid, payload_sha256=sha)).hex()})
    assert w.transport("PUT", path, body(other))[0] == 403
    assert w.transport("PUT", path, h.canonical({"version": 1, "id": hid, "withdrawn": True,
                                                  "payload_sha256": sha}))[0] == 422
    assert w.transport("PUT", path, h.canonical(_signed(packet)))[0] == 201     # not withdrawn by either
    [imp] = w.sc_tasks()
    assert [w.transport("PUT", path, body(KEY))[0] for _ in range(2)] == [200, 200]   # idempotent
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert h._import_denial(s, task, h.import_record(s, task)[1], datetime.now(timezone.utc)) \
            == "stage_c_handoff_withdrawn"
    late = _packet(datetime.now(timezone.utc), origin="TASK-0050")              # withdrawn before it ever arrived
    wbody = h.canonical({"version": 1, "id": late["id"], "withdrawn": True, "payload_sha256": late["payload_sha256"],
                         "signature": KEY.sign(h._statement("withdraw", id=late["id"],
                                                            payload_sha256=late["payload_sha256"])).hex()})
    assert w.transport("PUT", h.API_PREFIX + late["id"], wbody)[0] == 200
    assert w.transport("PUT", h.API_PREFIX + late["id"], h.canonical(_signed(late)))[0] == 410
    assert len(w.sc_tasks()) == 1


def test_open(w):
    """Stage C grants and claims only within OPEN_WINDOW of production's newest signed "open" statement: a replay or
    an older one never advances it, a forged or future-dated one changes nothing, and production sends none while
    paused, so the window runs out (the report then says production_open STALE)."""
    old, imp = _live(w)
    hid, sha = old["id"], old["payload_sha256"]
    first = h._utc(_hv(w, hid)["last_open_at"])
    get = ("GET", h.API_PREFIX + hid)
    assert w.sent[get] is None
    assert _authorize(w, imp.key, confirm=False, handoff_id=hid, payload_sha256=sha).status_code == 201   # open
    with w.on("sc"), Session(w.sc) as s:   # an ACTIVE grant is reported with its end time, never without
        grant = h.snapshot(s, hid)["authorization"]
        assert grant["status"] == "ACTIVE" and h._utc(grant["expires_at"]) > datetime.now(timezone.utc)
    sign = lambda at, key=KEY: key.sign(h._statement("open", id=hid, payload_sha256=sha,   # noqa: E731
                                                     sent_at=at.isoformat(), nonce="")).hex()
    with w.on("sc"), Session(w.sc) as s:
        for at, sig in ((first - timedelta(minutes=3), None), (first + timedelta(hours=1), None),
                        (first + timedelta(seconds=5), "0" * 128),
                        (first + timedelta(seconds=5), sign(first + timedelta(seconds=5),
                                                            Ed25519PrivateKey.from_private_bytes(b"\x07" * 32)))):
            h.confirm_open(s, hid, at.isoformat(), sig or sign(at))
            assert h._utc(h._row(s, hid).value["last_open_at"]) == first, at   # older, future, forged: unchanged
    late = first + h.OPEN_WINDOW + timedelta(seconds=1)
    assert _try_claim(w, imp.key, at=late) == "stage_c_handoff_open_stale"
    with w.on("sc"), Session(w.sc) as s:
        assert h.snapshot(s, hid, now=late)["production_open"] == "STALE"
        assert h.import_view(s, s.get(models.Task, imp.id))["denial"] is None
    with Session(w.prod) as s:   # production paused: the poll carries no "open" statement
        s.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        s.commit()
    seen = []
    w.sync(lambda m, p, b, hd=None: (seen.append(hd), w.transport(m, p, b, hd))[1],
           now=datetime.now(timezone.utc) + timedelta(seconds=61))
    assert [hd.get(h.OPEN_SIG_HEADER) for hd in seen] == [None] and h._utc(_hv(w, hid)["last_open_at"]) == first


def test_damaged_mark(w):
    """A durable import mark with a missing id is a damaged import (denied), never a native task with a standing grant."""
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        s.get(models.ControlState, h.TASK_PREFIX + imp.key).value = {"id": None}
        task = s.get(models.Task, imp.id)
        task.context = {**{k: v for k, v in task.context.items() if k != "remote_stage_c"}, "autonomous": True}
        control.issue_standing(s, BODY["paths"], SHA, founder=FID)
        s.commit()
        assert h.imported(s, task) and h.import_record(s, task) == ("", {})
    assert _try_claim(w, imp.key) is not None


def test_bad_mac_header(w):
    """A non-ASCII (or otherwise malformed) MAC header is a mismatch, never an exception; and any exception in a
    delivery still advances its failure counter, so it is SUSPENDED at the limit like any other failure."""
    w.release()
    t0 = datetime.now(timezone.utc)
    out = w.sync(lambda m, p, b, hd=None: (201, b"{}", "\u00e9" * 64), now=t0)["requests"][0]
    assert out["outcome"] == "BAD_MAC" and w.prod_task().context["remote_stage_c"]["attempts"] == 1

    def boom(m, p, b, hd=None):
        raise RuntimeError("transport bug")
    for i in range(1, h.MAX_DELIVERY_FAILURES):
        assert w.sync(boom, now=t0 + timedelta(hours=i))["requests"][0]["outcome"] == "ERROR"
    remote = w.prod_task().context["remote_stage_c"]
    assert remote["attempts"] == h.MAX_DELIVERY_FAILURES and remote["delivery"] == "SUSPENDED"


def test_desk_host_needs_client_id(w):
    """Fail closed on every host: the machine routes are off unless the handoff's Access client id is configured,
    and the bearer alone is never accepted, whatever the Host header (r4a2l: no Host-based exemption)."""
    hid = w.release().json()["id"]
    path, bearer = h.API_PREFIX + hid, {"authorization": f"Bearer {TOKEN}"}
    with w.on("sc"):
        w.mp.delenv("STAGE_C_HANDOFF_ACCESS_CLIENT_ID")
        for headers in (bearer, {**bearer, **w.headers}):
            assert w.client().get(path, headers=headers).status_code == 401          # Desk host: off
        internal = w.client(host="api.example.invalid")
        assert internal.get(path, headers=bearer).status_code == 401                 # any host: bearer alone refused
        assert internal.get(path, headers={**bearer, **w.headers}).status_code == 401   # not configured: closed
        w.mp.setenv("STAGE_C_HANDOFF_ACCESS_CLIENT_ID", "client-id")
        assert internal.get(path, headers=bearer).status_code == 401
        assert internal.get(path, headers={**bearer, "cf-access-jwt-assertion": "forged"}).status_code == 401
        assert internal.get(path, headers={**bearer, **w.headers}).status_code == 404   # the legitimate service path


def test_changed_before_put(w):
    """A close that commits between the reservation and the send is seen by the last look before the PUT."""
    w.release()
    real_paused, n = control.agents_paused, []

    def paused(db):   # the second look (after the reservation commit) finds the pause the founder just set
        n.append(1)
        return len(n) > 1 or real_paused(db)
    w.mp.setattr(control, "agents_paused", paused)
    assert w.sync()["requests"][0]["outcome"] == "CHANGED" and w.calls == []


def test_closed_stays(w):
    """The founder's close makes the task CLOSING, not closed: no "open" statement or grant confirmation is sent from
    then on, nothing but the close itself is accepted, and the task is closed only once Stage C has recorded the
    withdrawal (so a closed task can never get a new claim: R105_CLOSE_WITHDRAW_DESIGN.md)."""
    old, imp = _live(w)
    _close(w)
    task = w.prod_task()
    assert task.status == enums.TaskStatus.WAITING_EXTERNAL and task.context["remote_stage_c"]["withdrawal"] == "PENDING"
    with w.on("prod"):
        for status in ("WAITING_EXTERNAL", "READY", "DONE"):
            assert w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
                "status": status, "actor": "founder", "evidence": "x"}).status_code == 409, status
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h._release_denial(s, task, h._remote(s, task)) == "RELEASE_WITHDRAWN"
    seen = []
    later = datetime.now(timezone.utc) + timedelta(seconds=61)
    assert _poll_now(w, lambda m, p, b, hd=None: (seen.append((m, hd)), (0, b"", None))[1]) == []   # no poll at all
    w.sync(lambda m, p, b, hd=None: (seen.append((m, hd)), (0, b"", None))[1], now=later)
    assert [m for m, _ in seen] == ["PUT"] and all(h.OPEN_SIG_HEADER not in hd for _, hd in seen)
    assert w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL            # not confirmed: still closing
    assert w.sync(now=later + timedelta(hours=1))["requests"][0]["outcome"] == "WITHDRAWN"
    assert w.prod_task().status == enums.TaskStatus.CANCELLED and w.prod_task().completed_at is not None


def test_withdraw_race(w, monkeypatch):
    """An import that commits between withdraw_import's peek and its row lock: the withdrawal starts over and takes
    the task lock first (the lock a claim holds), instead of updating the import with its task unlocked."""
    old, imp = _live(w)
    real, peeks = h._row, []

    def row(db, hid, lock=False):
        if not lock and not peeks:   # the first peek misses the import that is committing
            peeks.append(hid)
            return None
        return real(db, hid, lock)
    monkeypatch.setattr(h, "_row", row)
    body = {"version": 1, "id": old["id"], "withdrawn": True, "payload_sha256": old["payload_sha256"],
            "signature": KEY.sign(h._statement("withdraw", id=old["id"], payload_sha256=old["payload_sha256"])).hex()}
    with w.on("sc"), Session(w.sc) as s:
        assert h.withdraw_import(s, old["id"], body) == (200, {"id": old["id"], "withdrawn": True})
        entry = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "handoff.withdraw")).one()
        assert entry.task_id == imp.id and entry.after["task_key"] == imp.key   # retried with the task locked


def test_errored_late(w, monkeypatch):
    """An exception after an item's reply was applied never rewrites the newer result (attempt token + phase)."""
    w.release()
    real = h._deliver

    def deliver_then_raise(*a, **k):
        real(*a, **k)
        raise RuntimeError("late bug")
    monkeypatch.setattr(h, "_deliver", deliver_then_raise)
    assert w.sync()["requests"][0]["outcome"] == "ERROR"
    remote = w.prod_task().context["remote_stage_c"]
    assert remote["delivery"] == "DELIVERED" and remote["attempts"] == 0 and remote["remote_task_key"]


def test_expired_unauthorized(w):
    """An import never authorized before it expired can never be: Stage C reports it EXPIRED (not NONE), so the
    production Desk shows why; the founder closes that task and releases a new one."""
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        assert h.snapshot(s, old["id"])["authorization"]["status"] == "NONE"
    _hv(w, old["id"], expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    with w.on("sc"), Session(w.sc) as s:
        assert h.snapshot(s, old["id"])["authorization"] == {"status": "EXPIRED", "expires_at": None}


def test_repo(w):
    """Only a task whose project is configured for Stage C's repository is released, and the release binds that
    repository: changing it afterwards voids the release."""
    with Session(w.prod) as s:
        project = models.Project(key="company-os", name="c", status=enums.ProjectStatus.ACTIVE, repository="x/other")
        s.add(project)
        s.flush()
        s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")).project_id = project.id
        s.commit()
    assert w.release().status_code == 409
    with Session(w.prod) as s:
        s.scalar(select(models.Project)).repository = "https://github.com/Seerxo/Acthelm.git"
        s.commit()
    assert w.release().status_code == 201
    with Session(w.prod) as s:
        s.scalar(select(models.Project)).repository = "x/other"
        s.commit()
    assert w.sync()["requests"][0]["outcome"] == "TASK_CHANGED" and w.sc_tasks() == []


@pytest.mark.parametrize("field,value", [("objective", "   "), ("success_criteria", "  short   ")])
def test_text(w, field, value):
    """Text Stage C's own quality gate would hold (empty objective, success criteria under 10 characters after
    trimming) is refused at release, never parked in WAITING_EXTERNAL."""
    with Session(w.prod) as s:
        setattr(s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")), field, value)
        s.commit()
    assert w.release().status_code == 422
    assert w.prod_task().status == enums.TaskStatus.BACKLOG and "remote_stage_c" not in w.prod_task().context


@pytest.mark.parametrize("held", ["agent", "unit"])
def test_gate(w, held):
    """Production's own admission gate (dispatch.skip_reason) holds the handoff too: a disabled developer or a
    paused business unit is refused at release, and a release whose gate closes later is neither sent nor renewed."""
    def hold(on):
        with Session(w.prod) as s:
            task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
            if held == "agent":
                s.get(models.Agent, task.assigned_agent_id).enabled = not on
            else:
                if task.business_unit_id is None:
                    unit = models.BusinessUnit(key="bu", name="bu", status=enums.BusinessUnitStatus.ACTIVE)
                    s.add(unit)
                    s.flush()
                    task.business_unit_id = unit.id
                s.get(models.BusinessUnit, task.business_unit_id).status = (
                    enums.BusinessUnitStatus.PAUSED if on else enums.BusinessUnitStatus.ACTIVE)
            s.commit()
    hold(True)
    assert w.release().status_code == 409
    hold(False)
    assert w.release().status_code == 201
    hold(True)
    assert w.sync()["requests"][0]["outcome"] == "GATE_HELD" and w.sc_tasks() == []


def test_read_only_reconcile(w):
    """The execution lease gates writes only: with it stale, an import is refused for execution but its published
    work is still tracked read-only (reconcile's admission)."""
    from app import stage_c_worker
    old, imp = _live(w)
    _hv(w, old["id"], last_open_at=(datetime.now(timezone.utc) - h.OPEN_WINDOW - timedelta(seconds=1)).isoformat())
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert stage_c_worker.admission(s, task) == "needs_human_gate"
        assert stage_c_worker.admission(s, task, read_only=True) != "needs_human_gate"


def test_invalid_rows_no_slot(w):
    """Invalid legacy rows (a UUID alone) take no slot: a genuine due renewal is still polled."""
    old, imp = _live(w)
    with Session(w.prod) as s:
        for n in range(h.REQUESTS_PER_TICK + 1):
            s.add(models.Task(key=f"TASK-04{n:02d}", title="t", success_criteria="s",
                              status=enums.TaskStatus.WAITING_EXTERNAL, context={"remote_stage_c": {
                                  "id": str(uuid.uuid4()), "delivery": "DELIVERED"}}))
        s.commit()
    out = w.sync(now=datetime.now(timezone.utc) + timedelta(seconds=61))["requests"]
    assert [x["kind"] for x in out] == ["poll"] and out[0]["outcome"] != "SKIPPED"


def test_stale_worker(w, monkeypatch):
    """A stale (or never seen) worker heartbeat is not a current signing capability: the release is refused and the
    task is left as it was."""
    for status in ("STALE", "NO_DATA"):
        monkeypatch.setattr(main.worker, "worker_state", lambda db, st=status: {
            "status": st, "autonomy": {"code_write_flag": False, "handoff_signing_key": True, "handoff_access": True}})
        assert w.release().status_code == 503
    assert w.prod_task().status == enums.TaskStatus.BACKLOG and "remote_stage_c" not in w.prod_task().context


def test_revoke_in_flight(w):
    """Revoking a grant whose run is still STARTED keeps its consumed run binding (the in-flight guard reads it) and
    marks it revoked: the running import stops at its next step, and no replacement grant is issued meanwhile."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None                                          # a run STARTED, the grant consumed
    with w.on("sc"), Session(w.sc) as s:
        assert control.revoke_pilot_authorization(s, actor=FID)
        value = s.get(models.ControlState, control.PILOT_AUTHORIZATION).value
        assert value["revoked_at"] and value["consumed_by_run_id"]
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) == "stage_c_authorization_revoked"
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 422
    with Session(w.sc) as s:   # the run ends: the revoked grant still never re-activates
        for run in s.scalars(select(models.AgentRun)):
            run.status = enums.AgentRunStatus.FAILED
        s.commit()
    assert _try_claim(w, imp.key) == "stage_c_authorization_revoked"


def _copy(w, key):
    """Another production developer code task like TASK-0001 (same text and scope), BACKLOG."""
    with Session(w.prod) as s:
        src = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        s.add(models.Task(key=key, title=src.title, objective=src.objective, success_criteria=src.success_criteria,
                          status=enums.TaskStatus.BACKLOG, assigned_agent_id=src.assigned_agent_id,
                          context={"write": True, "stage_c": {"paths": BODY["paths"]}}))
        s.commit()


def _open_now(w, hid, sha, at, nonce=None, seq=None):
    """Stage C receives production's signed answer sent at `at` (next sequence), echoing the current grant's nonce."""
    hv = _hv(w, hid)
    nonce = hv.get("claim_nonce") or "" if nonce is None else nonce
    seq = int(hv.get("seq") or 0) + 1 if seq is None else seq
    with w.on("sc"), Session(w.sc) as s:
        sig = KEY.sign(h._statement("open", id=hid, payload_sha256=sha, sent_at=at.isoformat(), nonce=nonce,
                                    seq=seq)).hex()
        return h.confirm_open(s, hid, at.isoformat(), sig, now=at, nonce=nonce, seq=seq)


@pytest.mark.parametrize("imported", [True, False])
def test_expired(w, imported):
    """A release that expired before production recorded a receipt: production asks Stage C by id first. A lost
    receipt is recovered (the import is tracked). Never imported: REFUSED; a repeat release returns that same record
    (renewal is R4a-2b), and the founder's close withdraws that id on Stage C."""
    old = w.release().json()
    lost = lambda m, p, b, hd=None: (w.transport(m, p, b, hd), (0, b"", None))[1] if imported else (0, b"", None)  # noqa: E731
    t0 = datetime.now(timezone.utc)
    assert w.sync(lost, now=t0)["requests"][0]["outcome"] == "UNREACHABLE"
    out = w.sync(now=t0 + timedelta(hours=25))["requests"][0]
    remote = w.prod_task().context["remote_stage_c"]
    if imported:
        assert out["outcome"] == "IMPORTED" and remote["delivery"] == "DELIVERED"
        assert remote["remote_task_key"] == w.sc_tasks()[0].key
        return
    assert out["outcome"] == "RELEASE_EXPIRED" and remote["delivery"] == "REFUSED" and w.sc_tasks() == []
    assert w.release().json() == {"id": old["id"], "payload_sha256": old["payload_sha256"], "delivery": "REFUSED"}
    _close(w)
    assert w.sync(now=t0 + timedelta(hours=26))["requests"][0]["outcome"] == "WITHDRAWN"
    assert _hv(w, old["id"])["withdrawn_at"]   # stored even for an id never imported: a late PUT can never import


def test_recreate(w):
    """Interim close-and-recreate (until R4a-2b): the old import is withdrawn and its grant stays unusable; the new
    task is a new import that the old grant never covers."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _copy(w, "TASK-0002")
    new = w.release(key="TASK-0002").json()
    assert w.sync()["requests"][0]["outcome"] == "IMPORTED"
    imp2 = next(t for t in w.sc_tasks() if t.id != imp.id)
    with Session(w.sc) as s:   # the withdrawal deleted the old, unused grant: no manual revoke needed
        assert s.get(models.ControlState, control.PILOT_AUTHORIZATION) is None
    assert _try_claim(w, imp.key) is not None and _try_claim(w, imp2.key) is not None
    assert _authorize(w, imp2.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 422
    _poll_now(w)                                                               # the new import's first lease
    assert _authorize(w, imp2.key, handoff_id=new["id"], payload_sha256=new["payload_sha256"]).status_code == 201
    assert _try_claim(w, imp2.key) is None and new["id"] != old["id"]          # the replacement runs, with its grant


def test_forged_withdraw(w):
    """Caller-written handoff state is refused at the boundary, and a legacy row (written before it) is not a release
    (_remote: no founder release audit): it is never scheduled, signed for or withdrawn."""
    old, imp = _live(w)
    forged = {"id": old["id"], "payload_sha256": old["payload_sha256"], "withdrawal": "PENDING",
              "released_by": FID, "delivery": "DELIVERED", "packet": {"id": old["id"]}}
    with w.on("prod"):
        r = w.client(host="api.example.invalid").post("/tasks", headers={"authorization": f"Bearer {ADMIN}"}, json={
            "title": "x", "success_criteria": "not founder's", "status": "CANCELLED",
            "context": {"remote_stage_c": forged}})
    assert r.status_code == 422, r.text
    with Session(w.prod) as s:
        for key, ctx in (("TASK-0300", forged), ("TASK-0301", {**forged, "id": "../stage-c/state"}),
                         ("TASK-0302", {"id": str(uuid.uuid4())})):
            s.add(models.Task(key=key, title="x", success_criteria="s", status=enums.TaskStatus.CANCELLED,
                              context={"remote_stage_c": ctx}))
        s.commit()
        assert not any(h.released(s, t) for t in s.scalars(select(models.Task).where(models.Task.key >= "TASK-0300")))
    before = len(w.calls)
    w.sync(now=datetime.now(timezone.utc) + timedelta(hours=1))
    assert all(m != "PUT" for m, _ in w.calls[before:]) and not _hv(w, old["id"]).get("withdrawn_at")


def test_run_lease(w):
    """A run stops once production's lease is stale, and a lapsed lease is never revived for it: a later "open"
    starts a NEW lease that neither the run's consumed grant nor a grant issued before the lapse can use."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) is None
    since = _hv(w, old["id"])["lease_since"]
    stale = datetime.now(timezone.utc) - h.OPEN_WINDOW - timedelta(seconds=1)
    _hv(w, old["id"], last_open_at=stale.isoformat())
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) == "stage_c_handoff_open_stale"
    assert _open_now(w, old["id"], old["payload_sha256"], datetime.now(timezone.utc))   # production is back
    assert _hv(w, old["id"])["lease_since"] != since
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) == "stage_c_handoff_lease_lapsed"


def test_lease_epoch_grant(w):
    """A grant issued under one lease is refused after the lease lapsed and a new one began (a worker crash and a
    restart beyond OPEN_WINDOW); a restart within the window keeps the same lease and the grant."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    t = datetime.now(timezone.utc)
    assert _open_now(w, old["id"], old["payload_sha256"], t + timedelta(minutes=2))      # within the window
    assert _try_claim(w, imp.key, at=t + timedelta(minutes=2)) is None
    _open_now(w, old["id"], old["payload_sha256"], t + timedelta(minutes=10))            # after a lapse
    assert _try_claim(w, imp.key, at=t + timedelta(minutes=10)) == "stage_c_handoff_lease_lapsed"


def test_renewal_budget(w):
    """Lease renewals have their own budget: one renew() pass polls every live release (more than REQUESTS_PER_TICK),
    while the tick sends only withdrawals and deliveries; release() keeps at most MAX_POLLS releases live."""
    keys = [f"TASK-00{n:02d}" for n in range(2, h.MAX_POLLS + 1)]
    for key in keys:
        _copy(w, key)
    assert w.release().status_code == 201
    for key in keys:
        assert w.release(key=key).status_code == 201
    with w.on("prod"), Session(w.prod) as s:
        while any(x["kind"] == "deliver" for x in h.sync(s, w.transport)["requests"]):
            pass
        later = datetime.now(timezone.utc) + timedelta(seconds=61)
        assert all(x["kind"] != "poll" for x in h.sync(s, w.transport, now=later)["requests"])
        out = h.renew(s, w.transport, now=later)["requests"]
    assert len(out) == h.MAX_POLLS > h.REQUESTS_PER_TICK and {x["outcome"] for x in out} == {"OBSERVED"}
    _copy(w, "TASK-0099")
    assert w.release(key="TASK-0099").status_code == 409                       # HANDOFF_CAPACITY


def _wait(cond, limit=10.0):
    import time
    end = time.monotonic() + limit
    while not cond() and time.monotonic() < end:
        time.sleep(0.02)
    return cond()


def test_renewal_thread(w, monkeypatch):
    """The worker's renewal thread keeps the lease current while the tick is blocked (a model call longer than the
    lease); it stops renewing a closed task; a crash stops it (the lease runs out) and a restart after a lapse starts
    a new lease. While it runs the main thread reads Stage C rows only (the transport switches app and env)."""
    import time
    monkeypatch.setattr(h, "RENEW_EVERY", timedelta(seconds=0.05))
    monkeypatch.setattr(h, "POLL_EVERY", timedelta(0))
    old, imp = _live(w)
    stale = (datetime.now(timezone.utc) - h.OPEN_WINDOW - timedelta(seconds=1)).isoformat()
    _hv(w, old["id"], last_open_at=stale)
    since = _hv(w, old["id"])["lease_since"]
    with w.on("prod"):
        stop = h.start_renewal(w.prod, transport=w.transport)
    time.sleep(0.3)                                  # the tick is blocked in a long call; renewal goes on
    assert _wait(lambda: _hv(w, old["id"])["last_open_at"] != stale)
    stop.set()                                       # the worker crashed
    time.sleep(0.2)
    assert _hv(w, old["id"])["lease_since"] != since  # renewed after a lapse: a new lease, nothing revived
    _close(w)                                        # closed: renew() never polls it again
    with w.on("prod"), Session(w.prod) as s:
        assert h.renew(s, w.transport)["requests"] == []


def test_released_needs_audit(w):
    """A record of a release's shape without the founder's release audit is not a release: it holds no task, the
    status route ignores it, and a release replaces it with an audited one (never a KeyError)."""
    hid = str(uuid.uuid4())
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {**task.context, "remote_stage_c": {"id": hid, "packet": {"id": hid}, "released_by": FID,
                                                           "delivery": "DELIVERED", "withdrawal": "NONE"}}
        s.commit()
        assert h._record(task) is not None and h._remote(s, task) is None and not h.released(s, task)
        assert h.status_refusal(s, task, enums.TaskStatus.READY) is None
    r = w.release()
    assert r.status_code == 201 and r.json()["id"] != hid
    with Session(w.prod) as s:
        assert h.released(s, s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")))


def test_close_audit(w):
    """The close is audited correctly: the founder's close is one transition (withdrawal NONE -> PENDING, close_to),
    Stage C's acknowledgement another (withdrawal PENDING -> CONFIRMED), and the close applied at lease expiry a third
    (status WAITING_EXTERNAL -> CANCELLED)."""
    _live(w)
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _expire(w)
    with Session(w.prod) as s:
        rows = {e.action: e for e in s.scalars(select(models.AuditLog).order_by(models.AuditLog.id))}
        close, ack, done = rows["handoff.close"], rows["handoff.withdrawn"], rows["handoff.closed"]
        assert close.actor == FID and (close.before["withdrawal"], close.after["withdrawal"]) == ("NONE", "PENDING")
        assert close.after["close_to"] == "CANCELLED"
        assert (ack.before["withdrawal"], ack.after["withdrawal"]) == ("PENDING", "CONFIRMED")
        assert (done.before["status"], done.after["status"]) == ("WAITING_EXTERNAL", "CANCELLED")


def test_transition_atomic(w):
    """A state change and its audit row commit or roll back together, and a re-executed delivery (lost reply) yields
    one import and one delivery transition."""
    w.release()
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        n = s.scalar(select(func.count()).select_from(models.AuditLog))
        h._transition(s, task, delivery="SUSPENDED")
        s.rollback()                                                           # half done: neither survives
        assert s.scalar(select(func.count()).select_from(models.AuditLog)) == n
        assert w.prod_task().context["remote_stage_c"]["delivery"] == "PENDING"
    t0 = datetime.now(timezone.utc)
    lost = lambda m, p, b, hd=None: (w.transport(m, p, b, hd), (0, b"", None))[1]  # noqa: E731
    assert w.sync(lost, now=t0)["requests"][0]["outcome"] == "UNREACHABLE"     # imported, reply lost
    assert w.sync(now=t0 + timedelta(minutes=5))["requests"][0]["outcome"] == "IMPORTED"   # replay: 200
    with Session(w.prod) as s:
        rows = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "handoff.delivery")).all()
        assert len(rows) == 1 and (rows[0].before["delivery"], rows[0].after["delivery"]) == ("PENDING", "DELIVERED")
    assert len(w.sc_tasks()) == 1


def test_access_missing(w, monkeypatch):
    """A sender without its Access service-token credentials (the receiver requires the assertion on every host): the
    release is refused before any state change, and the worker sends nothing."""
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {**task.context, "autonomous": True}
        s.commit()
    monkeypatch.setattr(main.worker, "worker_state", lambda db: {
        "status": "HEALTHY", "autonomy": {"code_write_flag": False, "handoff_signing_key": True,
                                          "handoff_access": False}})
    assert w.release().status_code == 503
    task = w.prod_task()
    assert task.status == enums.TaskStatus.BACKLOG and task.context.get("autonomous") is True
    assert "remote_stage_c" not in task.context
    with Session(w.prod) as s:
        assert not s.scalars(select(models.AuditLog).where(models.AuditLog.action.like("handoff.%"))).all()
    w.mp.delenv(h.ACCESS_SECRET_ENV)
    with Session(w.prod) as s:
        assert h.sync(s, w.transport) == {"handoff": "no_access_credentials"} and w.calls == []
        assert h.http_transport("GET", h.API_PREFIX + str(uuid.uuid4()), None) == (0, b"", None)


def test_transport_bounded(monkeypatch):
    """Requests stuck past their deadline (a stalled name lookup no socket timeout covers) hold at most HTTP_SLOTS
    threads: further calls are refused at once (retried later), and the thread count never grows."""
    import threading
    import time
    import httpx
    for k, v in {h.URL_ENV: "https://stagec.example.invalid", h.TOKEN_ENV: "t" * 40, h.ACCESS_ID_ENV: "id",
                 h.ACCESS_SECRET_ENV: "secret"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(h, "DEADLINE_S", 0.05)
    gate = threading.Event()

    def stuck(self, *a, **k):
        gate.wait(10)
        raise httpx.ConnectError("lookup stalled")
    monkeypatch.setattr(httpx.Client, "stream", stuck)
    before = threading.active_count()
    try:
        assert [h.http_transport("GET", "/x", None) for _ in range(20)] == [(0, b"", None)] * 20
        assert threading.active_count() - before <= h.HTTP_SLOTS
        assert sum(t.name.startswith("stage-c-handoff-http") for t in threading.enumerate()) <= h.HTTP_SLOTS
    finally:
        gate.set()
    end = time.monotonic() + 5   # the stuck requests end: every slot is free again
    while time.monotonic() < end and h._HTTP_FREE._value < h.HTTP_SLOTS:
        time.sleep(0.01)
    assert h._HTTP_FREE._value == h.HTTP_SLOTS


def test_presend_close(w, monkeypatch):
    """A poll whose "open" (with the grant confirmation) was signed and reserved before a close committed is sent
    without it: production re-checks right before sending, so a pre-reserved poll never confirms after a close."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, confirm=False, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    _poll_now(w)                                     # production has read the grant's claim nonce
    real = h._reserve

    def reserve_then_close(db, task, now, held=None):
        token = real(db, task, now, held)
        with Session(w.prod) as other:               # the founder's close commits meanwhile
            t = other.get(models.Task, task.id)
            t.status = enums.TaskStatus.CANCELLED
            t.context = {**t.context, "remote_stage_c": {**t.context["remote_stage_c"], "withdrawal": "PENDING"}}
            other.commit()
        return token
    monkeypatch.setattr(h, "_reserve", reserve_then_close)
    seen = []
    _poll_now(w, lambda m, p, b, hd=None: (seen.append(hd), w.transport(m, p, b, hd))[1])
    assert [hd.get(h.OPEN_SIG_HEADER) for hd in seen] == [None]
    assert _hv(w, old["id"]).get("open_nonce") != _hv(w, old["id"])["claim_nonce"]
    assert _try_claim(w, imp.key) == "stage_c_handoff_awaiting_production"


def test_errored_token(w):
    """An old request's error never clears a newer request's reservation: cleanup is bound to the request's own
    reservation token (its reply would otherwise be discarded)."""
    w.release()
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        live = (datetime.now(timezone.utc) + timedelta(seconds=40)).isoformat()
        h._transition(s, task, attempt="b" * 32, next_attempt_at=live)   # the newer request's live reservation
        s.commit()
        h._errored(s, task.id, "deliver", None, "a" * 32)                # the old request (expired token) fails
        remote = s.scalar(select(models.Task).where(models.Task.id == task.id)).context["remote_stage_c"]
        assert remote["attempt"] == "b" * 32 and remote.get("attempts") == 0
        h._errored(s, task.id, "deliver", None, None)                    # raised before reserving: not its slot
        remote = s.scalar(select(models.Task).where(models.Task.id == task.id)).context["remote_stage_c"]
        assert remote["attempt"] == "b" * 32 and remote.get("attempts") == 0
        h._errored(s, task.id, "deliver", None, "b" * 32)                # its own: counted, cleared
        remote = s.scalar(select(models.Task).where(models.Task.id == task.id)).context["remote_stage_c"]
        assert remote["attempt"] is None and remote["attempts"] == 1


def test_withdraw_grant(w):
    """A withdrawal reaching Stage C while the grant's run is going keeps that consumed grant revoked (the run stops at
    its next step), in the same transaction; nothing re-activates it."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None                                          # a run STARTED, grant consumed
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    with w.on("sc"), Session(w.sc) as s:
        value = s.get(models.ControlState, control.PILOT_AUTHORIZATION).value
        assert value["revoked_at"] and value["consumed_by_run_id"]
        assert h.run_denial(s, s.get(models.Task, imp.id), _rid(w, imp)) == "stage_c_handoff_withdrawn"
        rows = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "stage-c.authorization.revoke")).all()
        assert len(rows) == 1 and rows[0].after["revoked_at"]
    assert _try_claim(w, imp.key) == "stage_c_authorization_revoked"


def test_delayed_answer(w):
    """A delayed or replayed signed answer (sequence not above the newest) is refused, whatever its content."""
    old, imp = _live(w)
    hv = _hv(w, old["id"])
    at = datetime.now(timezone.utc)
    assert not _open_now(w, old["id"], old["payload_sha256"], at, seq=int(hv["seq"]))                # replay
    assert not _open_now(w, old["id"], old["payload_sha256"], at, seq=int(hv["seq"]) - 1)            # older
    assert _open_now(w, old["id"], old["payload_sha256"], at, seq=int(hv["seq"]) + 1)


def test_publication_off(w):
    """R4a-2b automatic publication is OFF by default (ENABLE_STAGE_C_AUTO_PUBLISH unset): no grant can be armed for
    it, Stage C's report carries none of its fields (byte-for-byte #105), no run asks for or gets a permit, production
    issues none and its signed answer carries none even when a stored report asks for one, and nothing is cleaned up.
    The close is applied at lease expiry as in #105."""
    from app import stage_c_worker
    assert not h.auto_publish_enabled()
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                      auto_publish=True).status_code == 422                       # cannot be armed while off
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert not h.auto_publish_armed(s, task, _rid(w, imp))
        assert h.publication_permit(s, task, _rid(w, imp), "d" * 40, lambda _: pytest.fail("never waits")) == \
            h.PUBLICATION_OFF
        assert not {"publish_request", "cleanup"} & set(h.snapshot(s, old["id"]))
    assert _hv(w, old["id"]).get("publish_request") is None
    with Session(w.prod) as s:   # a stored report that asks for a permit anyway
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        snap = task.artifacts["remote_stage_c"]["snapshot"]
        task.artifacts = {**task.artifacts, "remote_stage_c": {**task.artifacts["remote_stage_c"], "snapshot": {
            **snap, "publish_request": {"nonce": "b" * 32, "change": "d" * 40}}}}
        s.commit()
    sent = []
    _poll_now(w, lambda m, p, b, hd=None: (sent.append(hd), w.transport(m, p, b, hd))[1])
    signed = [hd for hd in sent if hd and h.OPEN_SIG_HEADER in hd]
    assert signed and not [k for hd in signed for k in hd if "publish" in k or "change" in k]
    remote = w.prod_task().context["remote_stage_c"]
    assert not {"publish_permit", "publication_permitted"} & set(remote)
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _hv(w, old["id"], publish_used=[{"kind": "pr", "outcome": "UNKNOWN", "change": "d" * 40}])   # as if published
    with w.on("sc"), Session(w.sc) as s:
        assert h.cleanup_withdrawn(s, lambda b, c: pytest.fail("never closes a PR")) == []
    assert stage_c_worker.pr_closer is not None
    _expire(w)
    task = w.prod_task()   # nothing published, nothing to clean up: the close is applied at lease expiry
    assert task.status == enums.TaskStatus.CANCELLED and task.context["remote_stage_c"]["close_state"] == "CLOSED"


def test_lease_expiry_close(w):
    """Stage C's authority also ends when the lease runs out with no withdrawal acknowledgement (production signs
    nothing while closing): the close is then applied."""
    _live(w)
    _close(w)
    down = lambda m, p, b, hd=None: (0, b"", None)  # noqa: E731
    t = datetime.now(timezone.utc)
    w.sync(down, now=t)
    assert w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL   # within the lease: still CLOSING
    w.sync(down, now=t + h.OPEN_WINDOW + h.CLOCK_SKEW + timedelta(seconds=5))
    task = w.prod_task()
    assert task.status == enums.TaskStatus.CANCELLED and task.context["remote_stage_c"]["close_state"] == "CLOSED"
    assert task.context["remote_stage_c"]["withdrawal"] == "PENDING"   # still retried until Stage C answers


@pytest.mark.parametrize("case", ["withdrawn", "lease_lapsed", "receiver_off", "grant_expired", "standing"])
def test_withdrawn_merge_gate(w, case):
    """An import's work passes the merge gate (stage_c_ci._eligibility, used by scripts/merge-pr via
    stage_c_merge_gate.authorize and by READY_TO_MERGE) only while its handoff stands: withdrawn, a lapsed lease (a
    close Stage C never heard of) or the receiver off refuse it. An expired grant does not: the delivery evidence was
    made while the grant held (test_merge_binding)."""
    from app import stage_c_ci
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    assert _reviewed(w, imp, commit=HEAD) is None
    now = datetime.now(timezone.utc)
    if case == "withdrawn":
        _close(w)
        assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    elif case == "lease_lapsed":
        _hv(w, old["id"], last_open_at=(now - h.OPEN_WINDOW - timedelta(seconds=1)).isoformat())
    elif case == "grant_expired":
        with Session(w.sc) as s:
            grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
            grant.value = {**grant.value, "expires_at": (now - timedelta(seconds=1)).isoformat()}
            s.commit()
    env = {h.RECEIVER_FLAG: None} if case == "receiver_off" else {}
    with w.on("sc", **env), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        decision = stage_c_ci._eligibility(s, task, task.context or {}, {"head_sha": HEAD}, "seerxo/acthelm", "main",
                                           ())
        handoff = [r for r in decision.reasons if "production handoff" in r]
        assert (handoff == []) == (case in ("standing", "grant_expired")), (case, decision.reasons)


def test_deliver_close_race(w, monkeypatch):
    """A close that commits after the delivery's reservation but before its send decision always wins: the send
    decision re-checks the release (withdrawal included) under the task lock, so no packet is sent."""
    w.release()
    real, calls = h._locked, []

    def locked(db, task_id):   # the founder's close commits after the reservation, before the send decision
        calls.append(task_id)
        if len(calls) == 2:
            with Session(w.prod) as other:
                t = other.get(models.Task, task_id)
                t.context = {**t.context, "remote_stage_c": {**t.context["remote_stage_c"], "withdrawal": "PENDING"}}
                other.commit()
        return real(db, task_id)
    monkeypatch.setattr(h, "_locked", locked)
    out = w.sync()["requests"]
    assert out[0]["outcome"] == "CHANGED" and ("PUT", h.API_PREFIX + w.prod_task().context["remote_stage_c"]["id"]) \
        not in w.calls and w.sc_tasks() == []


def _verified(w):
    """Released, imported, merged by the founder, main CI green on the merge commit, and production running it: the
    only state in which the founder's DONE is accepted (production VERIFIED)."""
    _, imp = _live(w)
    _pipeline(w, imp.key)
    assert _poll(w) == "OBSERVED"
    _main_ci(w, imp.key, "success")
    _runs(w, w.prod, MERGE)
    assert _poll(w) == "OBSERVED"
    return imp


def test_done_evidence(w):
    """A handed-off task closed DONE keeps the founder's completion evidence: recorded with the close and applied
    with the state change, in the same transition."""
    _verified(w)
    with w.on("prod"):
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
            "status": "DONE", "actor": "founder", "result": "merged as PR 7", "evidence": "CI green on e" * 1})
    assert r.status_code == 200
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _expire(w)
    task = w.prod_task()
    assert task.status == enums.TaskStatus.DONE and task.result == "merged as PR 7"
    with Session(w.prod) as s:
        done = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "handoff.closed")).one()
        assert done.after["result"] == "merged as PR 7" and done.after["evidence"] and done.after["status"] == "DONE"


def _reviewed(w, imp, run_id=None, commit=None):
    """DELIVERY_READY as the worker writes it: the immutable delivery evidence (record_delivery, written only while
    the run holds the grant it consumed) and the task's artifacts. Returns record_delivery's denial."""
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        run = run_id or s.scalars(select(models.AgentRun).where(models.AgentRun.task_id == imp.id)
                                  .order_by(models.AgentRun.id.desc())).first().id
        denial = h.record_delivery(s, task, run, commit, {"base": SHA, "fingerprint": "f" * 64}) if commit else None
        task.artifacts = {**(task.artifacts or {}), "run_id": run, **({"commit": commit} if commit else {})}
        s.commit()
        return denial


def _end_runs(w):
    with Session(w.sc) as s:
        for run in s.scalars(select(models.AgentRun)):
            run.status = enums.AgentRunStatus.SUCCEEDED
        s.commit()


@pytest.mark.parametrize("case", ["reviewed", "grant_expired", "replacement", "other_task", "revoked", "withdrawn",
                                  "other_run", "other_commit", "no_evidence", "no_head", "foreign_evidence"])
def test_merge_binding(w, case):
    """The merge gate reads the immutable delivery evidence written at DELIVERY_READY by the run that held its grant,
    never the live singleton grant: the grant expiring, a replacement grant or another task's authorization later
    change nothing. A revocation of that grant or a withdrawal after the delivery still refuses it (append-only
    records), as do evidence never written (another run), another commit or a missing head."""
    from app import stage_c_ci
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    if case == "other_run":
        assert _reviewed(w, imp, run_id=10_000, commit=HEAD) == "stage_c_handoff_run_grant_mismatch"
    else:
        assert _reviewed(w, imp, commit=None if case == "no_evidence" else HEAD) is None
    _end_runs(w)
    if case == "grant_expired":
        with Session(w.sc) as s:
            grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
            grant.value = {**grant.value, "expires_at": (datetime.now(timezone.utc) - timedelta(1)).isoformat()}
            s.commit()
    elif case == "replacement":
        assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    elif case == "other_task":   # the singleton grant row is overwritten by another task's authorization
        with w.on("sc"), Session(w.sc) as s:
            s.add(models.Task(key="TASK-0900", title="other", objective="other", success_criteria="another task",
                              status=enums.TaskStatus.READY))
            s.commit()
            control.authorize_pilot(s, "TASK-0900", SHA, founder=FID)
    elif case == "revoked":
        with w.on("sc"), Session(w.sc) as s:
            assert control.revoke_pilot_authorization(s, actor=FID)
    elif case == "withdrawn":
        _close(w)
        assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    elif case == "foreign_evidence":   # newest evidence for this task names another handoff (and repository)
        from app import audit
        with Session(w.sc) as s:
            ev = s.scalars(select(models.AuditLog).where(models.AuditLog.action == h.DELIVERY_EVIDENCE)).one()
            audit.record(s, actor="company-worker", action=h.DELIVERY_EVIDENCE, entity_type="task",
                         entity_key=imp.key, task_id=imp.id, after={**ev.after, "handoff_id": str(uuid.uuid4()),
                                                                    "repository": "other/repo"})
            s.commit()
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        facts = {"head_sha": MERGE if case == "other_commit" else HEAD} if case != "no_head" else {}
        decision = stage_c_ci._eligibility(s, task, task.context or {}, facts, "seerxo/acthelm", "main", ())
        handoff = [r for r in decision.reasons if "production handoff" in r]
    assert (handoff == []) == (case in ("reviewed", "grant_expired", "replacement", "other_task")), \
        (case, decision.reasons)


def test_close_evidence_redacted(w):
    """The founder's close reason, result and evidence pass the audit redaction before they are stored in the task
    context, the close audit events or the task result: a credential typed into them never persists."""
    secret = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    _verified(w)
    with w.on("prod"):
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
            "status": "DONE", "actor": "founder", "result": f"done; token {secret}", "evidence": f"log {secret}",
            "reason": f"why {secret}"})
    assert r.status_code == 200
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    _expire(w)
    task = w.prod_task()
    assert task.status == enums.TaskStatus.DONE and secret not in json.dumps(task.context) and secret not in task.result
    with Session(w.prod) as s:
        rows = s.scalars(select(models.AuditLog)).all()
        assert rows and all(secret not in json.dumps([a.before, a.after, a.reason], default=str) for a in rows)


@pytest.mark.parametrize("case", ["consumed", "other_run", "replacement", "unrecorded", "no_run"])
def test_run_grant(w, case):
    """A running import's every step (run_denial, also the merge gate's) needs the grant that run actually consumed:
    the pilot grant consumed by this run with the claim nonce recorded at its claim. A later-created unused grant,
    another run's grant, a grant with no recorded consumption or no run is refused."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    run = _rid(w, imp)
    if case == "replacement":   # the run is still going; a new, unused grant was issued after it ended elsewhere
        with Session(w.sc) as s:
            s.get(models.AgentRun, run).status = enums.AgentRunStatus.SUCCEEDED
            s.commit()
        assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    elif case == "unrecorded":
        _hv(w, old["id"], consumed=None)
    with w.on("sc"), Session(w.sc) as s:
        got = h.run_denial(s, s.get(models.Task, imp.id), {"other_run": run + 1000, "no_run": None}.get(case, run))
    assert got == (None if case == "consumed" else "stage_c_handoff_run_grant_mismatch"), (case, got)


# ---------------------------------------------------------------- handoff lifecycle invariants (r4a2r)
def test_close_waits_for_lease(w):
    """Invariant: production never marks a task closed while Stage C may still take an authorized step. Stage C's
    (bearer-MAC'd) acknowledgement of the withdrawal only ends the retries; the close is applied only once production's
    last signed "open" is older than OPEN_WINDOW + CLOCK_SKEW. Meanwhile the task is CLOSING: a second founder close is
    not applied either, and any other status is refused."""
    _live(w)
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    w.sync()
    task = w.prod_task()
    assert task.status == enums.TaskStatus.WAITING_EXTERNAL and task.context["remote_stage_c"]["withdrawal"] == \
        "CONFIRMED" and task.context["remote_stage_c"].get("close_state") is None
    with Session(w.prod) as s:
        assert h.desk_view(s, s.get(models.Task, task.id))["close_state"] == "CLOSING"
    _close(w)                                                                   # a second close: still closing
    with w.on("prod"):
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={"status": "DONE", "actor": "founder",
                                                                           "evidence": "x"})
    assert r.status_code == 409 and w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL
    _expire(w)
    task = w.prod_task()
    assert task.status == enums.TaskStatus.CANCELLED and task.context["remote_stage_c"]["close_state"] == "CLOSED"


@pytest.mark.parametrize("off", ["sender_off", "no_key", "no_access"])
def test_close_offline(w, off):
    """Invariant: every terminal state is reachable without network, key or credentials. A pending close is applied
    locally at lease expiry even when the sender is disabled or lost its release key or Access credentials; nothing
    is sent then."""
    _live(w)
    _close(w)
    env = {"sender_off": {h.SENDER_FLAG: None}, "no_key": {h.RELEASE_KEY_ENV: None},
           "no_access": {h.ACCESS_ID_ENV: None}}[off]
    w.calls.clear()
    with w.on("prod", **env), Session(w.prod) as s:
        out = h.sync(s, w.transport, now=datetime.now(timezone.utc) + h.OPEN_WINDOW + h.CLOCK_SKEW
                     + timedelta(seconds=5))
    assert out.get("requests") is None and w.calls == []
    assert w.prod_task().status == enums.TaskStatus.CANCELLED


def test_receiver_sync_writes_nothing(w):
    """The worker tick's sync on Stage C (receiver side, sender off) finalizes and writes nothing: an import record
    (origin production) is never a release there."""
    _live(w)
    with Session(w.sc) as s:
        before = s.scalar(select(func.count()).select_from(models.AuditLog))
    with w.on("sc"), Session(w.sc) as s:
        assert h.sync(s, w.transport) == {"handoff": "disabled"}
    with Session(w.sc) as s:
        assert s.scalar(select(func.count()).select_from(models.AuditLog)) == before


def test_deliver_expiry_race(w, monkeypatch):
    """Invariant: nothing private leaves production after the release expired. The send decision re-checks expiry
    under the task lock at a time read after it: a lock wait past the deadline sends no packet."""
    w.release()
    real_locked, real_now, calls = h._locked, h._now, []

    def locked(db, task_id):
        calls.append(task_id)
        return real_locked(db, task_id)
    monkeypatch.setattr(h, "_locked", locked)
    monkeypatch.setattr(h, "_now", lambda now: real_now(now) + (timedelta(days=3) if len(calls) >= 2 else timedelta()))
    out = w.sync()["requests"]
    assert out[0]["outcome"] == "CHANGED" and not [c for c in w.calls if c[0] == "PUT"] and w.sc_tasks() == []


def test_grant_outlives_confirmation(w):
    """Invariant: an import's grant is claimable on production's real renewal schedule, never only when tests force
    polls. Its minimum lifetime (MIN_GRANT_TTL) covers the worst-case confirmation (two renewal gaps: one poll reads the
    claim nonce, the next echoes it) plus OPEN_WINDOW to claim; a shorter grant is refused at authorization."""
    gap = h.POLL_EVERY + h.RENEW_EVERY + h.MAX_POLLS * timedelta(seconds=h.DEADLINE_S)   # worst case between polls
    assert h.MIN_GRANT_TTL >= 2 * gap + h.OPEN_WINDOW
    old, imp = _live(w)
    short = _authorize(w, imp.key, confirm=False, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                       minutes=int(h.MIN_GRANT_TTL.total_seconds() // 60) - 1)
    assert short.status_code == 422 and "at least" in short.text
    assert _authorize(w, imp.key, confirm=False, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                      minutes=int(h.MIN_GRANT_TTL.total_seconds() // 60)).status_code == 201
    t = datetime.now(timezone.utc)
    assert _open_now(w, old["id"], old["payload_sha256"], t + gap, nonce="")   # the next poll: reads the nonce only
    confirmed = t + 2 * gap                                   # the one after echoes it: the worst case, no forcing
    assert _open_now(w, old["id"], old["payload_sha256"], confirmed, nonce=_hv(w, old["id"])["claim_nonce"])
    assert _try_claim(w, imp.key, at=confirmed + h.OPEN_WINDOW - timedelta(seconds=1)) is None


# ------------------------------------------------------------------------------- first Desk chain, end to end
def _chain_worker(w, tmp_path):
    """Stage C's real worker (stage_c_worker.execute, stage_c_runner.publish with its privacy scan) on the Stage C
    database, against local git doubles: the mirror, the coder, the checks, the reviewers and a bare publish remote
    (tests/test_stage_c_worker.pipeline). The grant, claim, delivery evidence and handoff checks are not mocked."""
    from app import repo_guardian_github, stage_c_runner, stage_c_worker
    from tests.test_stage_c_worker import pipeline
    fork = repo_guardian_github.publish_repository(repo_guardian_github.load_policy(stage_c_worker.POLICY),
                                                   stage_c_worker.REPOSITORY)
    hooks = {"opened": []}
    remote = pipeline(w.mp, tmp_path, hooks, mock_authorization=False, publish_repository=fork)
    w.mp.setattr(stage_c_worker, "launcher_cooling", lambda db: False)
    scans = []
    gate = stage_c_runner._privacy_gate
    def scan(wt, base, sha, *a, **k):   # the real scan; hooks["during_scan"] acts while it runs
        scans.append(sha)
        found = gate(wt, base, sha, *a, **k)
        return hooks.get("during_scan", lambda found: found)(found)
    w.mp.setattr(stage_c_runner, "_privacy_gate", scan)
    git = stage_c_runner._git
    def git_hooked(repo, *args, **kw):   # hooks["after_push"] acts right after the push returns
        if args and args[0] in ("push", "ls-remote") or "push" in args:
            hooks.setdefault("events", []).append("push" if "push" in args else "ls-remote")
        out = git(repo, *args, **kw)
        if "push" in args and hooks.get("after_push"):
            hooks["after_push"]()
        if args and args[0] == "ls-remote" and hooks.get("after_ls_remote"):
            hooks.pop("after_ls_remote")()
        return out
    w.mp.setattr(stage_c_runner, "_git", git_hooked)
    check = h.publication_denial
    def checked(*a, **k):   # the import's authority check, in the order of external calls
        hooks.setdefault("events", []).append("check")
        return check(*a, **k)
    w.mp.setattr(h, "publication_denial", checked)
    hooks["during_open_pr"] = lambda db, task: hooks.setdefault("events", []).append("open_pr")
    # GitHub's PR lookup for a recovered publication: no PR exists yet for the branch.
    w.mp.setattr(stage_c_runner, "gh_pr_lookup", lambda *a: lambda branch, head: None)
    w.mp.setattr(stage_c_runner, "gh_pr_absent", lambda *a: lambda branch: True)
    return fork, remote, hooks, scans


def _run(w):
    """The founder makes the import READY again (Stage C founder status route), then one worker tick."""
    from app import worker
    from tests.test_stage_c_worker import Reviewer
    from tests.test_worker import SPECS
    from app import stage_c_worker
    w.mp.setattr(main.worker, "worker_state", lambda db: {"runtime": {"git_sha": SHA}, "autonomy": {
        "code_write_flag": True, "handoff_signing_key": True, "handoff_access": True}})   # the worker's own report
    w.mp.setattr(stage_c_worker, "host_ready", lambda db: None)          # host acceptance: not under test here
    with w.on("sc"), Session(w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key != "TASK-0900"))
        s.get(models.Agent, task.assigned_agent_id).enabled = True
        s.commit()
        r = w.client().post(f"/tasks/{task.key}/status", headers=ASSERT,
                            json={"status": "READY", "actor": "founder", "evidence": "run it"})
        assert r.status_code == 200, r.text
        s.expire_all()
        return worker.run_once(s, {n: Reviewer(n) for n in ("claude", "codex")}, SPECS)


def _run_error(w, imp):
    with Session(w.sc) as s:
        return s.get(models.AgentRun, _rid(w, imp)).error


def _stages(w, key):
    with Session(w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == key))
        return [x["stage"] for x in (task.context.get("improvement") or {}).get("history", [])]


@pytest.mark.parametrize("case", ["merge", "other_head", "revoked", "withdrawn", "private", "revoke_mid",
                                  "publish_first", "unrecorded", "reset_head", "revoke_after_push",
                                  "recover_revoked", "merged_withdrawn", "blocked_withdrawn", "late_ui",
                                  "late_rerun", "late_before_ready", "observed_late", "observed_revoked",
                                  "observed_lapsed", "replaced_head", "reconcile_only", "publish_short"])
def test_first_desk_chain(w, tmp_path, case):
    """The whole first-Desk chain, nothing written by hand past the founder's own acts (no direct PR_OPEN, no stage
    advance): Desk release -> signed import on Stage C -> founder coding grant (confirmed by production) -> claim and
    run -> DELIVERY_READY + immutable evidence, nothing pushed -> founder publication grant for exactly that commit ->
    publish() (privacy scan of the commit, push, PR, PR_OPEN record) -> CI -> merge gate (scripts/merge-pr: identify,
    authorize, complete). The merge gate passes for that head with the founder's merge, and refuses another head, a
    revocation after publication, or a production withdrawal. Attended Herdr dispatch and run reports refuse the
    import throughout. Before it: a publication grant never codes (publish_first); a privacy finding in the delivery
    commit blocks the push and keeps that commit (private); a revocation during publication stops the push
    (revoke_mid); a local commit without recorded delivery evidence is never published (unrecorded); a worktree reset
    to the base is never re-committed and pushed (reset_head); a revocation after the push stops the PR creation
    (revoke_after_push), also when an already pushed commit is recovered (recover_revoked). A lapse of production's
    lease while CI is green only waits, then merges once renewed (merge). Acthelm does not attribute a merge to an
    invocation (GitHub cannot tell merge-pr from the founder's UI): Stage C records what it observes, once, the same
    way from merge-pr's merge-complete and from the reconcile: the authorization issued for the head and whether the
    authority stood at that observation. Observed with it standing: recorded plainly (merge, late_ui, reconcile_only;
    a retry after a close only re-confirms, merged_withdrawn). Observed after a withdrawal (observed_late, late_rerun,
    blocked_withdrawn), a revocation (observed_revoked) or a lease lapse (observed_lapsed): recorded with the durable
    MERGE_AFTER_AUTHORITY flag for the founder; and one before READY_TO_MERGE never gets that stage after the fact
    (late_before_ready)."""
    from app import repo_guardian_github, stage_c_ci, stage_c_merge_gate, stage_c_runner, stage_c_state
    with Session(w.prod) as s:   # a Desk task whose write scope the local coder double edits
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {"write": True, "stage_c": {"paths": ["tests/test_metrics.py"]}}
        s.commit()
    fork, remote, hooks, scans = _chain_worker(w, tmp_path)
    rel, imp = _live(w)                                                     # 1-2. Desk release, signed import
    hid, sha = rel["id"], rel["payload_sha256"]
    with w.on("sc"):                                                         # Herdr never gets an import (handler 3)
        bearer = {"authorization": f"Bearer {ADMIN}"}   # the API host's admin caller (Herdr side), not the Desk
        r = w.client(host="api.example.invalid").get(f"/tasks/{imp.key}/dispatch", headers=bearer)
        assert r.status_code == 409 and "handoff-bound claim" in r.text, r.text
        r = w.client().post(f"/tasks/{imp.key}/run-report", headers=ASSERT, json={
            "herdr_state": {"state": "running", "created_at": "2026-12-01T00:00:00Z"}, "reported_by": "x"})
        assert r.status_code == 409 and "handoff-bound claim" in r.text, r.text
    assert _authorize(w, imp.key, publish_commit="d" * 40).status_code == 422   # publication: imports only
    if case == "publish_first":   # a publication grant with no delivery: refused before any coder or reviewer call
        assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha, publish_commit="d" * 40).status_code == 201
        out = _run(w)
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and out["model_calls"] == 0, out
        assert _run_error(w, imp) == "stage_c_publish_needs_delivery" and _stages(w, imp.key) == []
        return
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha).status_code == 201   # 3. coding grant
    if case == "unrecorded":   # the delivery commit is made, but its evidence is refused at the final check
        real = h.record_delivery
        w.mp.setattr(h, "record_delivery", lambda *a: "stage_c_authorization_revoked")
        out = _run(w)   # refused: never reported as a delivery
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and _run_error(w, imp) == "stage_c_authorization_revoked"
        w.mp.setattr(h, "record_delivery", real)
        wt = tmp_path / "jobs" / imp.key / "worktrees" / imp.key
        commit = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True, text=True,
                                check=True).stdout.strip()
        assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha, publish_commit=commit).status_code == 201
        out = _run(w)
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and _run_error(w, imp) == "stage_c_handoff_delivery_unrecorded"
        assert hooks["opened"] == [] and subprocess.run(["git", "--git-dir", str(remote), "for-each-ref"],
                                                        capture_output=True, text=True, check=True).stdout == ""
        return
    out = _run(w)                                                            # 4-5. claim, run, DELIVERY_READY
    assert out["verdict"] == "DELIVERY_READY", out
    with Session(w.sc) as s:
        [ev] = s.scalars(select(models.AuditLog).where(models.AuditLog.action == h.DELIVERY_EVIDENCE)).all()
        commit = ev.after["commit"]
        assert ev.after["run_id"] == _rid(w, imp) and ev.after["handoff_id"] == hid
    assert "PR_OPEN" not in _stages(w, imp.key) and hooks["opened"] == [] and scans == []
    ls = lambda: subprocess.run(["git", "--git-dir", str(remote), "for-each-ref", "--format=%(refname) %(objectname)"],
                                capture_output=True, text=True, check=True).stdout.split("\n")
    assert ls() == [""]                                                     # nothing pushed on Stage C's own
    with w.on("sc"):   # the commit the founder names is the one the Stage C task shows
        shown = w.client().get(f"/tasks/{imp.key}", headers=ASSERT).json()
        assert shown["status"] == "REVIEW" and shown["artifacts"]["commit"] == commit, shown
    with w.on("sc"):                                                         # dispatch/run skips it, never plans it
        with Session(w.sc) as s:   # listed as READY work for a moment (fixture), then back to REVIEW
            s.scalar(select(models.Task).where(models.Task.key == imp.key)).status = enums.TaskStatus.READY
            s.commit()
            r = w.client(host="api.example.invalid").post("/dispatch/run", headers={"authorization": f"Bearer {ADMIN}"})
            assert r.status_code == 200 and {"task": imp.key, "reason": "stage_c_import"} in r.json()["skipped"], r.text
            s.expire_all()
            s.scalar(select(models.Task).where(models.Task.key == imp.key)).status = enums.TaskStatus.REVIEW
            s.commit()
    # 6. The founder's publication grant names exactly the delivery commit; publish() scans and pushes that commit.
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha, publish_commit=commit).status_code == 201
    def revoke(found=None):
        with w.on("sc"), Session(w.sc) as s:
            assert control.revoke_pilot_authorization(s, actor=FID)
        return found
    with Session(w.sc) as s:
        wt = s.scalar(select(models.Task).where(models.Task.key == imp.key)).artifacts["delivery"]["worktree"]
    git = lambda *a: subprocess.run(["git", "-C", wt, *a], capture_output=True, text=True,  # noqa: E731
                                    check=True).stdout.strip()
    if case == "replaced_head":   # after the HEAD check, HEAD becomes an equivalent commit (same parent and tree)
        hooks["after_ls_remote"] = lambda: git("-c", "user.name=x", "-c", "user.email=x@localhost", "commit", "-q",
                                               "--amend", "--no-edit", "--date=2001-01-01T00:00:00")
        out = _run(w)
        assert out["verdict"] == stage_c_runner.PRIVACY_ERROR and ls() == [""] and hooks["opened"] == [], out
        return
    if case == "reset_head":   # same tree, HEAD back at the base: never a new commit of it
        git("reset", "-q", "--soft", "HEAD^")
        assert _run(w)["verdict"] == "DRIFT" and ls() == [""] and hooks["opened"] == []
        return
    if case == "publish_short":   # the lease has less left than the push needs: no write starts, retried later
        hooks["during_scan"] = lambda found: (_hv(w, hid, last_open_at=(
            datetime.now(timezone.utc) - h.OPEN_WINDOW + h.PUBLISH_LEASE_MARGIN["push"]
            - timedelta(seconds=5)).isoformat()), found)[1]
        out = _run(w)
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and _run_error(w, imp) == "stage_c_handoff_lease_short", out
        assert ls() == [""] and hooks["opened"] == []
        return
    if case == "revoke_after_push":
        hooks["after_push"] = revoke
        out = _run(w)
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and _run_error(w, imp) == "stage_c_authorization_revoked"
        assert ls() == [f"refs/heads/task/{imp.key} {commit}", ""] and hooks["opened"] == []
        assert "PR_OPEN" not in _stages(w, imp.key)
        return
    if case == "recover_revoked":   # already pushed (an earlier attempt died before the PR): recovery opens it
        git("push", "-q", str(remote), f"{commit}:refs/heads/task/{imp.key}")
        hooks["during_scan"] = revoke
        out = _run(w)
        assert out["verdict"] == "PUBLISHED_PR_REFUSED" and _run_error(w, imp) == "stage_c_authorization_revoked"
        assert hooks["opened"] == [] and "PR_OPEN" not in _stages(w, imp.key)
        return
    if case == "private":   # the scan finds private task text in the delivery commit
        hooks["during_scan"] = lambda found: ([{"category": "private_task_text", "path": "tests/test_metrics.py",
                                                "line": 1}], found[1])
    elif case == "revoke_mid":   # the founder revokes after the first check, before the push
        hooks["during_scan"] = revoke
    out = _run(w)
    if case in ("private", "revoke_mid"):
        assert out["verdict"] == (stage_c_runner.PRIVACY_BLOCKED if case == "private" else "PUBLISHED_PR_REFUSED"), out
        assert case == "private" or _run_error(w, imp) == "stage_c_authorization_revoked"
        assert ls() == [""] and hooks["opened"] == [] and "PR_OPEN" not in _stages(w, imp.key)
        assert git("rev-parse", "HEAD") == commit   # the recorded delivery commit is kept, never reset and re-made
        return
    assert out["verdict"] == "PR_OPEN", out
    assert scans and set(scans) == {commit}                                 # the privacy scan saw the pushed commit
    assert ls() == [f"refs/heads/task/{imp.key} {commit}", ""]             # the delivery commit, never re-made
    assert [o[0] for o in hooks["opened"]] == [f"task/{imp.key}"] and hooks["opened"][0][3] == commit
    assert _stages(w, imp.key)[-1] == "PR_OPEN"
    ev = hooks["events"]   # the authority check is the last step before the push and before the PR creation
    assert ev[ev.index("push") - 1] == "check" and ev[ev.index("open_pr") - 1] == "check", ev
    # 7. CI on the exact head, then the merge gate (scripts/merge-pr) with the founder's merge.
    policy = stage_c_merge_gate._policy()
    _, contexts = repo_guardian_github.merge_statuses(policy)
    facts = {"state": "open", "merged": False, "draft": False, "head_sha": commit, "head_ref": f"task/{imp.key}",
             "head_repo": fork, "base_ref": "main", "checks_complete": True, "statuses_complete": True,
             "statuses": {c: "success" for c in contexts}, "status_problems": [],
             "checks": [{"name": "test", "status": "completed", "conclusion": "success"}]}
    with w.on("sc"), Session(w.sc) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == imp.key))
        with pytest.MonkeyPatch.context() as mp:   # production's lease lapsed (renewal outage): it only waits
            mp.setattr(h, "open_current", lambda hv, now: False)
            assert stage_c_ci.ingest(s, task, facts, repository=stage_c_merge_gate.REPOSITORY, tracked_branch="main",
                                     required_statuses=contexts, head_repository=fork)["outcome"] == "WAITING"
            assert task.status == enums.TaskStatus.REVIEW and _stages(w, imp.key)[-1] != "READY_TO_MERGE"
        if case != "late_before_ready":
            assert stage_c_ci.ingest(s, task, facts, repository=stage_c_merge_gate.REPOSITORY, tracked_branch="main",
                                     required_statuses=contexts, head_repository=fork)["outcome"] == "READY_TO_MERGE"
        s.commit()
    if case == "revoked":
        with w.on("sc"), Session(w.sc) as s:
            assert control.revoke_pilot_authorization(s, actor=FID)
    elif case == "withdrawn":
        _close(w)
        assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"
    head = "d" * 40 if case == "other_head" else commit
    with w.on("sc"), Session(w.sc) as s:
        assert stage_c_merge_gate.identify_pr(s, 999) == {"stage_c": True, "pr_number": 999, "task_key": imp.key}
        task = stage_c_merge_gate.task_for_pr(s, 999, {**facts, "head_sha": head})
        if case == "late_before_ready":   # never READY_TO_MERGE: closed, then merged in the founder's GitHub UI
            _withdraw_now(w)
            s.expire_all()
            merged = {**facts, "state": "closed", "merged": True, "merged_by": stage_c_merge_gate.FOUNDER,
                      "merge_commit": MERGE, "merged_at": datetime.now(timezone.utc).isoformat(),
                      "ci_completed_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()}
            out = stage_c_ci.ingest(s, task, merged, repository=stage_c_merge_gate.REPOSITORY, tracked_branch="main",
                                    founder_login=stage_c_merge_gate.FOUNDER, required_statuses=contexts,
                                    head_repository=fork)
            assert out["outcome"] == "MERGE_UNVERIFIED", out   # no READY_TO_MERGE after the fact: the founder decides
            assert "READY_TO_MERGE" not in _stages(w, imp.key) and task.status == enums.TaskStatus.BLOCKED
            assert task.error == (stage_c_ci.MERGE_NOT_RECORDED + stage_c_ci.LATE_BEFORE_READY
                                  + " (stage_c_handoff_withdrawn)")
            assert stage_c_state._failure(task) == "MERGE_AFTER_AUTHORITY"   # the truth, on the Desk
            task.error = "a later, unrelated error"   # the durable record (audit) still says it
            assert stage_c_state._task(s, task, [])["failure_category"] == "MERGE_AFTER_AUTHORITY"
            assert s.scalars(select(models.AuditLog).where(
                models.AuditLog.action == "improvement.merge_after_authority")).one().reason == \
                "stage_c_handoff_withdrawn"
            return
        if case not in ("merge", "merged_withdrawn", "blocked_withdrawn", "late_ui", "late_rerun", "observed_late",
                        "observed_revoked", "observed_lapsed", "reconcile_only"):
            reason = {"other_head": "stage_c_handoff_merge_commit_mismatch", "revoked": "stage_c_authorization_revoked",
                      "withdrawn": "stage_c_handoff_withdrawn"}[case]
            with pytest.raises(ValueError, match=f"production handoff of this task does not stand: {reason}"):
                stage_c_merge_gate.authorize(s, task, 999, head, {**facts, "head_sha": head})
            return
        last = _hv(w, hid)["last_open_at"]   # current, but with less life left than the merge call needs
        _hv(w, hid, last_open_at=(datetime.now(timezone.utc) - h.OPEN_WINDOW + h.MERGE_LEASE_MARGIN
                                  - timedelta(seconds=5)).isoformat())
        with pytest.raises(ValueError, match="stage_c_handoff_lease_short"):
            stage_c_merge_gate.authorize(s, task, 999, commit, facts)
        assert stage_c_ci.ingest(s, task, facts, repository=stage_c_merge_gate.REPOSITORY, tracked_branch="main",
                                 required_statuses=contexts, head_repository=fork)["outcome"] == "WAITING"
        assert task.status == enums.TaskStatus.REVIEW                     # a short lease waits, never blocks
        _hv(w, hid, last_open_at=last)
        receipt = stage_c_merge_gate.authorize(s, task, 999, commit, facts)   # before the founder's prompt
        merged = {**facts, "state": "closed", "merged": True, "merged_by": stage_c_merge_gate.FOUNDER,
                  "merge_commit": MERGE, "merged_at": datetime.now(timezone.utc).isoformat()}
        if case not in ("late_ui", "observed_late", "observed_revoked", "observed_lapsed"):
            # merge-pr's re-check right before its bounded merge call: the same receipt (preventive gate)
            assert stage_c_merge_gate.authorize(s, task, 999, commit, facts) == receipt
        complete = lambda: stage_c_merge_gate.complete(s, task, 999, commit, receipt["authorization_id"],  # noqa: E731
                                                       merged)
        # GitHub merges now (merge-pr, or the founder's UI with the same account). Before Stage C observes it:
        if case in ("merge", "merged_withdrawn"):   # merge-pr's merge-complete observes it at once
            assert complete()["observed_with_authority_standing"] is True
        if case in ("merged_withdrawn", "observed_late", "late_rerun", "blocked_withdrawn"):
            s.commit()
            _withdraw_now(w)
            s.expire_all()
            task = stage_c_merge_gate.task_for_pr(s, 999, merged)
            with pytest.raises(ValueError, match="stage_c_handoff_withdrawn"):   # no new merge is ever authorized
                stage_c_merge_gate.authorize(s, task, 999, commit, facts)
            s.rollback()
            task = stage_c_merge_gate.task_for_pr(s, 999, merged)
        elif case == "observed_revoked":
            s.commit()
            with w.on("sc"), Session(w.sc) as s2:
                assert control.revoke_pilot_authorization(s2, actor=FID)
            s.expire_all()
            task = stage_c_merge_gate.task_for_pr(s, 999, merged)
        elif case == "observed_lapsed":   # production's lease lapsed before Stage C observed the merge
            _hv(w, hid, last_open_at=(datetime.now(timezone.utc) - h.OPEN_WINDOW - timedelta(seconds=1)).isoformat())
            s.expire_all()
        if case == "merged_withdrawn":   # merge-pr's retry of its completion after the close only re-confirms it
            again = complete()
            assert again["completed"] and again["observed_with_authority_standing"] is True
        if case == "late_rerun":   # UNKNOWN, then merged; merge-pr's re-run after the close records what it observes
            assert stage_c_merge_gate.authorize(s, task, 999, commit, merged) == receipt
            assert complete()["observed_with_authority_standing"] is False
            assert complete()["observed_with_authority_standing"] is False   # a retry still reports the flag
        if case == "blocked_withdrawn":   # a task an earlier build left BLOCKED (MERGE_NOT_RECORDED) for that merge
            now = datetime.now(timezone.utc)
            merged = {**merged, "ci_completed_at": (now - timedelta(minutes=5)).isoformat(),
                      "merged_at": (now + timedelta(minutes=1)).isoformat()}
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(h, "merge_denial", lambda *a, **k: "stage_c_handoff_withdrawn")
                mp.setattr(h, "merge_observation", lambda *a, **k: None)   # an earlier build: no observation yet
                assert stage_c_ci.ingest(s, task, merged, repository=stage_c_merge_gate.REPOSITORY,
                                         tracked_branch="main", founder_login=stage_c_merge_gate.FOUNDER,
                                         required_statuses=contexts, head_repository=fork)["outcome"] == "MERGE_UNVERIFIED"
            assert task.status == enums.TaskStatus.BLOCKED and task.error.startswith(stage_c_ci.MERGE_NOT_RECORDED)
        out = stage_c_ci.ingest(s, task, merged, repository=stage_c_merge_gate.REPOSITORY, tracked_branch="main",
                                founder_login=stage_c_merge_gate.FOUNDER, required_statuses=contexts,
                                head_repository=fork)
        s.commit()
        merged_ev = next(x["evidence"] for x in reversed(task.context["improvement"]["history"]) if x["stage"] == "MERGED")
        # Facts only: the authorization issued for this head (never "performed by" an invocation) and whether the
        # authority stood when Stage C first observed the merge.
        assert merged_ev["authorization_issued"] == receipt["authorization_id"] and merged_ev["merge_authorization_id"] is None
        flagged = {"observed_late": "stage_c_handoff_withdrawn", "late_rerun": "stage_c_handoff_withdrawn",
                   "blocked_withdrawn": "stage_c_handoff_withdrawn", "observed_revoked": "stage_c_authorization_revoked",
                   "observed_lapsed": "stage_c_handoff_open_stale"}
        if case not in flagged:   # observed while the authority stood: merge-pr's, a UI merge (late_ui), a crash
            assert out == {"outcome": "MERGED"} and task.status == enums.TaskStatus.REVIEW and not task.error, out
            assert merged_ev["observed_with_authority_standing"] is True and "merge_after_authority" not in merged_ev
        else:   # observed after the authority ended: recorded, with the detective flag
            why = flagged[case]
            assert out == {"outcome": "MERGED", "merge_after_authority": why}, out
            assert merged_ev["merge_after_authority"] == why and merged_ev["observed_with_authority_standing"] is False
            assert task.error.startswith(stage_c_ci.MERGE_AFTER_AUTHORITY)
            assert stage_c_state._failure(task) == "MERGE_AFTER_AUTHORITY"   # on the Desk
            assert s.scalars(select(models.AuditLog).where(
                models.AuditLog.action == "improvement.merge_after_authority")).one().reason == why
            row = stage_c_state._task(s, task, [])   # the founder must look at it, though the task is not BLOCKED
            assert task.status == enums.TaskStatus.REVIEW and row["needs_founder"] is True
            # Durable: a later step that overwrites task.error (main CI failing on the merge commit) never hides it.
            from app import stage_c_verify
            assert stage_c_verify.step(s, task, {"main_ci": "failure"})["outcome"] == "MAIN_CI_FAILED"
            s.commit()
            assert not task.error.startswith(stage_c_ci.MERGE_AFTER_AUTHORITY)
            row = stage_c_state._task(s, task, [])
            assert row["failure_category"] == "MERGE_AFTER_AUTHORITY" and row["needs_founder"] is True
        assert len(s.scalars(select(models.AuditLog).where(models.AuditLog.action == h.MERGE_OBSERVED)).all()) == 1
        assert _stages(w, imp.key)[-1] == "MERGED"


def _withdraw_now(w):
    _close(w)
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"


def test_released_never_dispatched(w):
    """A production task handed to Stage C gets no attended Herdr plan on production either."""
    w.release()
    with w.on("prod"):
        r = w.client(host="api.example.invalid").get("/tasks/TASK-0001/dispatch",
                                                      headers={"authorization": f"Bearer {ADMIN}"})
    assert r.status_code == 409 and "handed to Stage C" in r.text, r.text


def test_publish_commit_bound(w):
    """The commit a publication grant names is part of the founder's audited issue record: a grant row whose commit
    was changed after issue is never claimable."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                      publish_commit="d" * 40).status_code == 201
    with Session(w.sc) as s:
        grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        grant.value = {**grant.value, "publish_commit": "e" * 40}
        s.commit()
    assert _try_claim(w, imp.key) == "stage_c_handoff_authorization_mismatch"
    with w.on("sc"), Session(w.sc) as s:   # never for a native task: publication is an import's founder step only
        s.add(models.Task(key="TASK-0900", title="other", objective="other", success_criteria="native task",
                          status=enums.TaskStatus.READY))
        s.commit()
        with pytest.raises(ValueError, match="publication grant"):
            control.authorize_pilot(s, "TASK-0900", SHA, founder=FID, publish_commit="d" * 40)


def test_idle_tick_commits_nothing(w):
    """A worker tick with nothing to close commits nothing when the sender is off (a no-op): finalize_closing reads its
    candidates without ending the transaction. An extra empty commit per tick shifted every commit the crash-recovery
    harness numbers (tests/test_worker_crash_recovery_postgres.py, crash_at=10)."""
    _live(w)
    commits = []
    with w.on("prod", **{h.SENDER_FLAG: None}), Session(w.prod) as s:
        w.mp.setattr(s, "commit", lambda: commits.append(1))
        assert h.sync(s) == {"handoff": "disabled"}
    assert commits == []


@pytest.mark.parametrize("url", ["https://10.0.0.5", "https://[2001:db8::1]:8443", "https://[::ffff:10.0.0.5]",
                                 "https://stagec.example.invalid"], ids=["ipv4", "ipv6", "mapped-v4", "hostname"])
def test_origin_host_only(monkeypatch, url):
    """The Stage C origin is a host name: an IPv4 or (bracketed) IPv6 literal is refused, since its rebuilt origin
    loses the brackets the transport needs; a host name passes unchanged."""
    monkeypatch.setenv(h.URL_ENV, url)
    assert h.stage_c_origin() == (url if url.endswith(".invalid") else None)


def test_publish_lease_margin(w):
    """A push or PR creation of an import starts only with PUBLISH_LEASE_MARGIN[kind] of the lease left: the clock skew
    plus the write's own hard bound plus a pad, so the write ends before production's earliest close."""
    assert h.PUBLISH_LEASE_MARGIN["push"] >= h.CLOCK_SKEW + h.PUSH_BOUND
    assert h.PUBLISH_LEASE_MARGIN["pr"] >= h.CLOCK_SKEW + h.PR_CREATE_BOUND
    from app import stage_c_runner
    assert h.PUSH_BOUND.total_seconds() == 120 and h.PR_CREATE_BOUND.total_seconds() == 60
    import inspect
    assert "timeout=120" in inspect.getsource(stage_c_runner._git)
    assert "timeout=60" in inspect.getsource(stage_c_runner.gh_pr_opener)
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        for kind, left, ok in (("pr", h.PUBLISH_LEASE_MARGIN["pr"] + timedelta(seconds=5), True),
                               ("pr", h.PUBLISH_LEASE_MARGIN["pr"] - timedelta(seconds=5), False),
                               ("push", h.PUBLISH_LEASE_MARGIN["pr"] + timedelta(seconds=5), False)):
            hv = dict(h._row(s, old["id"]).value)
            row = h._row(s, old["id"], lock=True)
            row.value = {**hv, "last_open_at": (datetime.now(timezone.utc) - h.OPEN_WINDOW + left).isoformat()}
            s.flush()
            denial = h.merge_denial(s, task, head="d" * 40, margin=h.PUBLISH_LEASE_MARGIN[kind])
            assert (denial != "stage_c_handoff_lease_short") == ok, (kind, left, denial)


def _revoke_task(w, key, headers=ASSERT, **body):
    with w.on("sc"):
        return w.client().post(f"/stage-c/tasks/{key}/revoke-authority", headers=headers,
                               json={"reason": "founder stop", **body})


def test_task_revocation(w):
    """A founder's per-task revocation is persistent and task-scoped: it refuses that task's merge and publication of
    a delivery made before it, also after another task's authorization replaced the singleton grant; only a NEW audited
    issuance or delivery after it is unaffected; a head-scoped one blocks only that head. Non-founders are refused."""
    from app import stage_c_ci
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    assert _reviewed(w, imp, commit=HEAD) is None
    _end_runs(w)
    with w.on("sc"):   # non-founders: the API-host admin token, the Desk token, an operator
        api = w.client(host="api.example.invalid")
        for headers in ({"authorization": f"Bearer {ADMIN}"}, {"authorization": f"Bearer {DESK}"}):
            r = api.post(f"/stage-c/tasks/{imp.key}/revoke-authority", headers=headers, json={"reason": "x"})
            assert r.status_code in (401, 403), r.text
    assert _revoke_task(w, imp.key, delivery_head="d" * 40).status_code == 201   # another head only
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert h.merge_denial(s, task, head=HEAD, margin=timedelta(0)) is None
        assert h.task_revoked(s, task, 0, "d" * 40) and not h.task_revoked(s, task, 0, HEAD)
    from app import audit
    with w.on("sc"), Session(w.sc) as s:   # a revocation row written by anyone but the founder counts for nothing
        task = s.get(models.Task, imp.id)
        audit.record(s, actor="operator:host-root", action=h.TASK_REVOKE, entity_type="task", entity_key=task.key,
                     task_id=task.id, after={"task_key": task.key, "delivery_head": None})
        s.commit()
        assert not h.task_revoked(s, task, 0, HEAD)
        with pytest.raises(PermissionError):   # the function itself, whatever route calls it: the founder only
            h.revoke_task_authority(s, task, founder="operator:host-root", reason="x")
        s.rollback()
    r = _revoke_task(w, imp.key)
    assert r.status_code == 201 and r.json()["task_key"] == imp.key
    with w.on("sc"), Session(w.sc) as s:   # this task's own grant no longer claims or runs
        task = s.get(models.Task, imp.id)
        gv = s.get(models.ControlState, control.PILOT_AUTHORIZATION).value
        assert h.task_revoked(s, task, h._grant_issue_id(s, gv))
        assert h.run_denial(s, task, _rid(w, imp)) == h.TASK_REVOKED
    with w.on("sc"), Session(w.sc) as s:   # another task's authorization replaces the singleton grant
        s.add(models.Task(key="TASK-0900", title="other", objective="other", success_criteria="another task",
                          status=enums.TaskStatus.READY))
        s.commit()
        control.authorize_pilot(s, "TASK-0900", SHA, founder=FID)
    with w.on("sc"), Session(w.sc) as s:   # a fresh session: persisted (a restart reads the same rows)
        task = s.get(models.Task, imp.id)
        assert h.merge_denial(s, task, head=HEAD, margin=timedelta(0)) == h.TASK_REVOKED
        decision = stage_c_ci._eligibility(s, task, task.context or {}, {"head_sha": HEAD}, "seerxo/acthelm", "main", ())
        assert any(h.TASK_REVOKED in r for r in decision.reasons)
    # Only a new founder issuance after the revocation lets the task run again (its old delivery stays refused).
    with w.on("sc"), Session(w.sc) as s:
        assert control.revoke_pilot_authorization(s, actor=FID)            # the other task's grant, out of the way
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        gv = s.get(models.ControlState, control.PILOT_AUTHORIZATION).value
        assert h.grant_denial(s, task, gv) != h.TASK_REVOKED
        assert h.merge_denial(s, task, head=HEAD, margin=timedelta(0)) == h.TASK_REVOKED


def test_task_revocation_in_flight(w):
    """A revocation while an external operation is in flight never restarts it: the run is recorded pending-unknown
    and the reconcile reads GitHub for the delivery commit's PRs and records the facts once."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _claim(w, imp.key) is None
    assert _reviewed(w, imp, commit=HEAD) is None
    run = _rid(w, imp)                                                      # still STARTED: a push may be in flight
    r = _revoke_task(w, imp.key)
    assert r.status_code == 201 and r.json()["pending_unknown_runs"] == [run]
    with w.on("sc"), Session(w.sc) as s:
        assert s.get(models.AgentRun, run).status == enums.AgentRunStatus.STARTED   # not restarted, not touched
        task = s.get(models.Task, imp.id)
        assert h.run_denial(s, task, run) == h.TASK_REVOKED                # its next step stops
        assert h.investigate_revoked(s, lambda b: None) == []              # GitHub unreadable: retried
        found = h.investigate_revoked(s, lambda b: [{"number": 5, "state": "open", "head_sha": HEAD},
                                                    {"number": 6, "state": "open", "head_sha": "a" * 40}])
        assert found == [{"task": imp.key, "prs": [{"number": 5, "state": "open", "head_sha": HEAD}]}]
        assert h.investigate_revoked(s, lambda b: pytest.fail("recorded once")) == []


def test_publish_commit_audited(w):
    """The commit a publication grant names comes from the founder's audited issue record: a live grant row edited
    after the claim never moves publication to another commit; publication is refused while they disagree."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"],
                      publish_commit=HEAD).status_code == 201
    assert _claim(w, imp.key) is None
    run = _rid(w, imp)
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        assert h.publish_grant(s, task, run) == HEAD
        grant = s.get(models.ControlState, control.PILOT_AUTHORIZATION)
        grant.value = {**grant.value, "publish_commit": "d" * 40}           # edited after the claim
        s.commit()
        assert h.publish_grant(s, task, run) == HEAD                         # still the founder's audited commit
        assert h.publication_denial(s, task, run, HEAD) == "stage_c_handoff_publish_commit_mismatch"
        assert h.publication_denial(s, task, run, "d" * 40) == "stage_c_handoff_publish_commit_mismatch"


def test_unknown_standing_never_standing(w):
    """A merge observation whose standing is missing or unknown is never treated as standing or authorized."""
    from app import audit, stage_c_merge_gate
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        task = s.get(models.Task, imp.id)
        audit.record(s, actor="company-worker", action=h.MERGE_OBSERVED, entity_type="task", entity_key=task.key,
                     task_id=task.id, after={"head_sha": HEAD, "authorization_issued": None})   # no standing recorded
        s.commit()
        assert h.merge_after_authority(s, task, HEAD) == "observed_after_authority_ended"
        assert stage_c_merge_gate._observed(h.merge_observation(s, task, HEAD)) == {
            "handoff": True, "observed_with_authority_standing": False}


def test_task_revocation_blocks_claim(w):
    """A grant issued before the founder's per-task revocation can no longer be claimed."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    assert _revoke_task(w, imp.key).status_code == 201
    assert _try_claim(w, imp.key) == h.TASK_REVOKED
