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
             h.RECEIVER_FLAG: None, h.RELEASE_KEY_ENV: KEY_HEX},
    "sc": {"CF_ACCESS_DESK_HOST": SC_HOST, h.RECEIVER_FLAG: "true", h.SENDER_FLAG: None, h.URL_ENV: None,
           h.RELEASE_KEY_ENV: None},
}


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
        with self.on("prod"), Session(self.prod) as s:
            return h.sync(s, transport or self.transport, **kw)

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
                                                                              "handoff_signing_key": True}})
    world = World(monkeypatch)
    world.use("prod")
    yield world
    main.app.dependency_overrides.clear()


def _authorize(w, task_key, sha_shown=SHA, **binding):
    with w.on("sc"):
        body = {"task_key": task_key, **binding, **({"expected_source_sha": sha_shown} if sha_shown else {})}
        return w.client().post("/stage-c/authorization", json=body, headers=ASSERT)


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


def _hv(w, hid, **changes):
    with Session(w.sc) as s:
        row = s.get(models.ControlState, h.KEY_PREFIX + hid)
        if changes:
            row.value = {**row.value, **changes}
            s.commit()
        return dict(row.value)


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
                         "production_open"} and snap["production_open"] == "CURRENT"
    assert snap["authorization"] == {"status": "CONSUMED", "expires_at": None}   # a status code, no internals
    assert snap["task"]["stage"] == "MERGED" and snap["task"]["pr"] == {"number": 7, "head_sha": HEAD}
    assert snap["task_key"] == imp.key
    assert w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL       # a report never closes production work
    with Session(w.prod) as s:
        actions = [a for (a,) in s.execute(select(models.AuditLog.action).order_by(models.AuditLog.id))]
        assert actions == ["handoff.release", "handoff.delivery", "handoff.observed", "handoff.observed"]
    with w.on("prod"):   # production never runs it; the founder closes it by hand, with evidence
        assert w.client().post("/tasks/TASK-0001/status", json={"status": "READY", "actor": "x"},
                               headers=ASSERT).status_code == 409
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
            "status": "DONE", "actor": "founder", "evidence": f"merged {MERGE}"})
        assert r.status_code == 200, r.text
    assert w.sync()["requests"][0]["outcome"] == "WITHDRAWN"               # closed: its import is withdrawn (signed)
    before = len(w.calls)
    assert w.sync()["requests"] == [] and len(w.calls) == before            # then nothing more is read or sent


# ------------------------------------------------------------------------------------------------ release checks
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
    # An expired release is probed first (a read-only GET by id): Stage C may hold an import whose receipt was lost.
    # Not found: that id is withdrawn (signed PUT) before the release is refused for renewal (test_renew_race).
    assert out[0]["outcome"] == code and w.sc_tasks() == []
    path = h.API_PREFIX + w.prod_task().context["remote_stage_c"]["id"]
    assert w.calls == ([("GET", path), ("PUT", path)] if change == "expired" else [])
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
               "verified": h.mac(method, p, 409, request, body)}[reply]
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
                       ((status, body, h.mac("GET", h.API_PREFIX + hid, 201, None, body)), "BAD_MAC"),
                       (old, "STALE"), ((500, b"", None), "HTTP_500"), ((0, b"", None), "UNREACHABLE")):
        out = w.sync(lambda m, p, b, hd=None, r=resp: r if m == "GET" else (0, b"", None), now=later)["requests"][0]
        later += timedelta(hours=1)
        assert out["outcome"] == code, (code, out)
        assert w.prod_task().artifacts["remote_stage_c"] == stored
    other = json.loads(body)
    other["payload_sha256"] = "0" * 64
    raw = h.canonical(other)
    out = w.sync(lambda m, p, b, hd=None: (200, raw, h.mac("GET", h.API_PREFIX + hid, 200, None, raw)), now=later)
    assert out["requests"][0]["outcome"] == "BINDING_MISMATCH"
    later += timedelta(hours=1)
    same = h.canonical({**json.loads(body), "generated_at": later.isoformat()})
    out = w.sync(lambda m, p, b, hd=None: (200, same, h.mac("GET", h.API_PREFIX + hid, 200, None, same)), now=later)
    assert out["requests"][0]["outcome"] == "UNCHANGED"
    out = w.sync(lambda m, p, b, hd=None: (200, same, h.mac("GET", h.API_PREFIX + hid, 200, None, same)),
                 now=later + timedelta(minutes=2))
    assert out["requests"][0]["outcome"] == "STALE"                          # an exact replay is not fresh evidence
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(task, later + timedelta(hours=1))["freshness"] == "UNKNOWN"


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
        assert [h.sync(s, probe)["requests"][0]["outcome"] for _ in range(2)] == ["IMPORTED", "OBSERVED"]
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
        assert not h.runnable_import(s, task) and h.run_denial(s, task) == "stage_c_handoff_receiver_off"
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
    denial = _try_claim(w, imp.key)
    assert denial in ("stage_c_handoff_content_changed", "stage_c_handoff_authorization_mismatch"), denial
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) is not None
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
                                                          "autonomy": {"code_write_flag": False, "handoff_signing_key": True}})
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


def test_no_standing(w):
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
    monkeypatch.setattr(h, "DEADLINE_S", 0.5, raising=False)

    def drip():
        for _ in range(25):
            time.sleep(0.2)
            yield b" "
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, content=drip())),
        **{k: v for k, v in kw.items() if k != "verify"}))
    t0 = time.monotonic()
    status, body, _ = h.http_transport("GET", h.API_PREFIX + "x", None)
    assert status == 0 and body == b"" and time.monotonic() - t0 < 2.5
    import threading
    for _ in range(50):   # not joined: the abandoned thread ends at its next chunk (deadline) on its own
        if not [t for t in threading.enumerate() if t.name.startswith("ThreadPoolExecutor")]:
            break
        time.sleep(0.05)
    assert [t for t in threading.enumerate() if t.name.startswith("ThreadPoolExecutor")] == []


def test_dl_headers(monkeypatch):
    """A reply that never sends its headers cannot hold the tick past the deadline: the thread is not joined."""
    import threading
    import time

    import httpx
    monkeypatch.setenv(h.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(h.URL_ENV, f"https://{SC_HOST}")
    monkeypatch.setattr(h, "DEADLINE_S", 0.5, raising=False)
    gate = threading.Event()

    def stall(request):
        gate.wait(10)
        return httpx.Response(200, content=b"{}")
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(stall), **{k: v for k, v in kw.items() if k != "verify"}))
    t0 = time.monotonic()
    try:
        assert h.http_transport("GET", h.API_PREFIX + "x", None) == (0, b"", None)
        assert time.monotonic() - t0 < 1.5
    finally:
        gate.set()


@pytest.mark.parametrize("reply", ["big", "gzip"])
def test_cap(monkeypatch, reply):
    """A reply past the cap is refused before the byte past it is kept, and an encoded reply is refused outright."""
    import httpx
    monkeypatch.setenv(h.TOKEN_ENV, TOKEN)
    monkeypatch.setenv(h.URL_ENV, f"https://{SC_HOST}")
    response = (httpx.Response(200, content=b"x" * (h.MAX_RESPONSE_BYTES + 1)) if reply == "big"
                else httpx.Response(200, stream=httpx.ByteStream(b"{}"), headers={"content-encoding": "gzip"}))
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(lambda request: response),
                                                           **{k: v for k, v in kw.items() if k != "verify"}))
    assert h.http_transport("GET", h.API_PREFIX + "x", None) == (0, b"", None)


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
        assert h.desk_view(task)["freshness"] == "FRESH"
        stored = task.artifacts["remote_stage_c"]
        for bad in ({**stored["snapshot"], "id": str(uuid.uuid4())}, {**stored["snapshot"], "payload_sha256": "0" * 64},
                    {**stored["snapshot"], "extra": 1}):
            task.artifacts = {**task.artifacts, "remote_stage_c": {**stored, "snapshot": bad}}
            view = h.desk_view(task)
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
    out = w.sync(lambda m, p, b, hd=None: (200, raw, h.mac("GET", path, 200, None, raw)),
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
    auth = lambda: _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"])  # noqa: E731
    assert auth().status_code == 201
    _close(w)
    t0 = datetime.now(timezone.utc)
    assert w.sync(lambda m, p, b, hd=None: (0, b"", None), now=t0)["requests"][0]["outcome"] == "UNREACHABLE"
    with Session(w.prod) as s:   # not confirmed by Stage C: never shown as cancelled/safe
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(task)["withdrawal"] == "PENDING" and "autonomous" not in task.context
    assert w.sync(now=t0)["requests"] == []                                    # backs off
    assert _try_claim(w, imp.key) is None                                      # Stage C has not heard yet
    assert w.sync(now=t0 + timedelta(hours=1))["requests"][0]["outcome"] == "WITHDRAWN"
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(task)["withdrawal"] == "CONFIRMED" and task.context["autonomous"] is True
    assert _try_claim(w, imp.key) == "stage_c_handoff_withdrawn" and auth().status_code == 422
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) == "stage_c_handoff_withdrawn"
        at = datetime.now(timezone.utc)   # a later (even validly signed) "open" statement changes nothing
        sig = KEY.sign(h._statement("open", id=old["id"], payload_sha256=old["payload_sha256"],
                                    sent_at=at.isoformat())).hex()
        assert h.confirm_open(s, old["id"], at.isoformat(), sig) is False
    assert _try_claim(w, imp.key) == "stage_c_handoff_withdrawn"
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
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha).status_code == 201       # open is current
    with w.on("sc"), Session(w.sc) as s:   # an ACTIVE grant is reported with its end time, never without
        grant = h.snapshot(s, hid)["authorization"]
        assert grant["status"] == "ACTIVE" and h._utc(grant["expires_at"]) > datetime.now(timezone.utc)
    sign = lambda at, key=KEY: key.sign(h._statement("open", id=hid, payload_sha256=sha,   # noqa: E731
                                                     sent_at=at.isoformat())).hex()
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
    assert seen == [None] and h._utc(_hv(w, hid)["last_open_at"]) == first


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


@pytest.mark.parametrize("imported", [True, False])
def test_expired(w, imported):
    """A release that expired before production recorded a receipt: production asks Stage C by id first. A lost
    receipt is recovered (the import is tracked). Never imported: REFUSED, and the founder's retry is a NEW release
    (new id, expiry, audit row) of the task as shown now, which is then delivered."""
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
    new = w.release().json()
    assert new["id"] != old["id"] and new["payload_sha256"] != old["payload_sha256"] and new["delivery"] == "PENDING"
    with Session(w.prod) as s:
        rows = s.scalars(select(models.AuditLog).where(models.AuditLog.action == "handoff.release")
                         .order_by(models.AuditLog.id)).all()
        assert len(rows) == 2 and rows[1].before["replaces"] == old["id"] and rows[1].after["id"] == new["id"]
    assert w.sync()["requests"][0]["outcome"] == "IMPORTED"
    assert [t.context["remote_stage_c"]["id"] for t in w.sc_tasks()] == [new["id"]]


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
    """Fail closed: on the Desk hostname the machine routes are off unless the handoff's Access client id is
    configured; the bearer alone is accepted only off the Desk hostname (and an assertion sent there must verify)."""
    hid = w.release().json()["id"]
    path, bearer = h.API_PREFIX + hid, {"authorization": f"Bearer {TOKEN}"}
    with w.on("sc"):
        w.mp.delenv("STAGE_C_HANDOFF_ACCESS_CLIENT_ID")
        for headers in (bearer, {**bearer, **w.headers}):
            assert w.client().get(path, headers=headers).status_code == 401          # Desk host: off
        internal = w.client(host="api.example.invalid")
        assert internal.get(path, headers=bearer).status_code == 404                 # internal host: bearer alone
        assert internal.get(path, headers={**bearer, **w.headers}).status_code == 401   # unverifiable assertion


def test_changed_before_put(w):
    """A close that commits between the reservation and the send is seen by the last look before the PUT."""
    w.release()
    real_paused, n = control.agents_paused, []

    def paused(db):   # the second look (after the reservation commit) finds the pause the founder just set
        n.append(1)
        return len(n) > 1 or real_paused(db)
    w.mp.setattr(control, "agents_paused", paused)
    assert w.sync()["requests"][0]["outcome"] == "CHANGED" and w.calls == []


def test_forged_withdraw(w):
    """A task whose caller-written context names a real import (POST /tasks takes status and context) never makes the
    worker sign a withdrawal: only the founder's audited release and close of that very task do."""
    old, imp = _live(w)
    forged = {"id": old["id"], "payload_sha256": old["payload_sha256"], "withdrawal": "PENDING",
              "released_by": FID, "delivery": "DELIVERED", "packet": {"id": old["id"]}}
    with w.on("prod"):   # the trust boundary: callers never write handoff state (an admin bearer, not the founder)
        r = w.client(host="api.example.invalid").post("/tasks", headers={"authorization": f"Bearer {ADMIN}"}, json={
            "title": "x", "success_criteria": "not founder's", "status": "CANCELLED",
            "context": {"remote_stage_c": forged}})
    assert r.status_code == 422, r.text
    with Session(w.prod) as s:   # a row from before the boundary is still never signed for; a non-UUID id is ignored
        s.add(models.Task(key="TASK-0300", title="x", success_criteria="s", status=enums.TaskStatus.CANCELLED,
                          context={"remote_stage_c": forged}))
        s.add(models.Task(key="TASK-0301", title="x", success_criteria="s", status=enums.TaskStatus.WAITING_EXTERNAL,
                          context={"remote_stage_c": {**forged, "id": "../stage-c/state"}}))
        s.commit()
        assert not h.released(s, s.scalar(select(models.Task).where(models.Task.key == "TASK-0301")))
        s.add(models.Task(key="TASK-0302", title="x", success_criteria="s", status=enums.TaskStatus.BACKLOG,
                          context={"remote_stage_c": {"id": str(uuid.uuid4())}}))   # legacy: a UUID alone
        s.commit()
        assert not h.released(s, s.scalar(select(models.Task).where(models.Task.key == "TASK-0302")))
    before = len(w.calls)
    outcomes = [x["outcome"] for x in w.sync(now=datetime.now(timezone.utc) + timedelta(seconds=61))["requests"]]
    assert "RELEASE_NOT_AUTHORIZED" in outcomes and ("PUT", h.API_PREFIX + old["id"]) not in w.calls[before:]
    assert not _hv(w, old["id"]).get("withdrawn_at")
    assert all(x["kind"] != "withdraw" for x in w.sync(now=datetime.now(timezone.utc) + timedelta(hours=1))["requests"])


def test_closed_stays(w):
    """A closed task stays closed until its withdrawal is delivered, and no "open" is signed meanwhile."""
    old, imp = _live(w)
    _close(w)
    with w.on("prod"):
        assert w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
            "status": "WAITING_EXTERNAL", "actor": "founder"}).status_code == 409
    with Session(w.prod) as s:   # even if it got there another way, no "open" while the withdrawal is pending
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.status = enums.TaskStatus.WAITING_EXTERNAL
        s.commit()
        assert h._release_denial(s, task, h._remote(task)) == "RELEASE_WITHDRAWN"
    seen = []
    w.sync(lambda m, p, b, hd=None: (seen.append(hd), (0, b"", None))[1],
           now=datetime.now(timezone.utc) + timedelta(seconds=61))
    assert seen == [None]


def test_run_lease(w):
    """A run already going stops once production's signed "open" lease is stale (not only at grant and claim)."""
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) is None
    stale = datetime.now(timezone.utc) - h.OPEN_WINDOW - timedelta(seconds=1)
    _hv(w, old["id"], last_open_at=stale.isoformat())
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) == "stage_c_handoff_open_stale"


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


def test_poll_slot(w):
    """Due withdrawals never starve the lease renewal: one slot per tick is kept for the oldest due poll."""
    _live(w)
    with Session(w.prod) as s:
        for n in range(h.REQUESTS_PER_TICK):
            s.add(models.Task(key=f"TASK-03{n:02d}", title="t", success_criteria="s",
                              status=enums.TaskStatus.CANCELLED, context={"remote_stage_c": {
                                  "id": (i := str(uuid.uuid4())), "payload_sha256": "0" * 64, "withdrawal": "PENDING",
                                  "packet": {"id": i}, "released_by": FID}}))
        s.commit()
    out = w.sync(now=datetime.now(timezone.utc) + timedelta(seconds=61))["requests"]
    assert [x["kind"] for x in out].count("poll") == 1 and len(out) == h.REQUESTS_PER_TICK


def test_expired_unauthorized(w):
    """An import never authorized before it expired can never be: Stage C reports it EXPIRED (not NONE), so the
    production Desk shows why; the founder closes that task and releases a new one."""
    old, imp = _live(w)
    with w.on("sc"), Session(w.sc) as s:
        assert h.snapshot(s, old["id"])["authorization"]["status"] == "NONE"
    _hv(w, old["id"], expires_at=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    with w.on("sc"), Session(w.sc) as s:
        assert h.snapshot(s, old["id"])["authorization"] == {"status": "EXPIRED", "expires_at": None}


def _wait(cond, limit=10.0):
    end = datetime.now(timezone.utc) + timedelta(seconds=limit)
    while not cond() and datetime.now(timezone.utc) < end:
        import time
        time.sleep(0.02)
    return cond()


def test_renewal(w, monkeypatch):
    """A production worker call longer than the lease: renewing() keeps Stage C's lease current meanwhile, so the
    run goes on without a new founder grant. A failed renewal, or the founder's close, still stops it."""
    monkeypatch.setattr(h, "RENEW_EVERY", timedelta(seconds=0.05))
    monkeypatch.setattr(h, "POLL_EVERY", timedelta(0))   # every renewal tick polls (production: 60 s, lease 5 min)
    old, imp = _live(w)
    stale = (datetime.now(timezone.utc) - h.OPEN_WINDOW - timedelta(seconds=1)).isoformat()

    def denial():
        with w.on("sc"), Session(w.sc) as s:
            return h.run_denial(s, s.get(models.Task, imp.id))
    # While the renewer runs, the main thread only reads Stage C rows directly (no app or environment switch: the
    # renewer's transport switches them).
    renewed = lambda: _hv(w, old["id"]).get("last_open_at") != stale   # noqa: E731
    _hv(w, old["id"], last_open_at=stale)            # the call has run past the lease
    with w.on("prod"), h.renewing(w.prod, transport=w.transport):
        assert _wait(renewed)                        # renewed during the call: no re-authorization needed
    assert denial() is None
    _hv(w, old["id"], last_open_at=stale)
    with w.on("prod"), h.renewing(w.prod, transport=lambda m, p, b, hd=None: (0, b"", None)):
        _wait(lambda: False, 0.3)                    # renewal attempts fail: nothing renewed, the run stops
    assert denial() == "stage_c_handoff_open_stale"
    _close(w)                                        # the founder closes during the call: the renewer withdraws
    with w.on("prod"), h.renewing(w.prod, transport=w.transport):
        assert _wait(lambda: bool(_hv(w, old["id"]).get("withdrawn_at")))
    assert denial() == "stage_c_handoff_withdrawn"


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


def test_renew_race(w):
    """An import that commits after Stage C answered NOT_FOUND for the expired release: production withdraws that
    id before renewing, so the late import is withdrawn (never runs), and the renewal still imports."""
    old = w.release().json()
    sent = {}
    w.sync(lambda m, p, b, hd=None: (sent.setdefault("body", b), (0, b"", None))[1])   # the PUT is in flight

    def late(m, p, b, hd=None):
        out = w.transport(m, p, b, hd)
        if m == "GET":   # Stage C said NOT_FOUND; the in-flight import (decided before expiry) commits now
            with w.on("sc"), Session(w.sc) as s:
                h.import_packet(s, old["id"], json.loads(sent["body"]), now=datetime.now(timezone.utc))
        return out
    out = w.sync(late, now=datetime.now(timezone.utc) + timedelta(hours=25))["requests"][0]
    assert out["outcome"] == "RELEASE_EXPIRED" and _hv(w, old["id"]).get("withdrawn_at")
    new = w.release().json()
    assert new["id"] != old["id"] and w.sync()["requests"][0]["outcome"] == "IMPORTED"
    assert sorted(t.context["remote_stage_c"]["id"] for t in w.sc_tasks()) == sorted([old["id"], new["id"]])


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


def test_lost_withdraw_ack(w):
    """The expiry withdrawal committed on Stage C but its acknowledgement was lost: production never probes that id
    again (a withdrawn import is never recorded DELIVERED); it resends the idempotent withdrawal, reaches REFUSED
    and the renewal imports."""
    old = w.release().json()
    t0 = datetime.now(timezone.utc)
    w.sync(lambda m, p, b, hd=None: (0, b"", None), now=t0)
    lose = lambda m, p, b, hd=None: (w.transport(m, p, b, hd), (0, b"", None) if m == "PUT" else w.last)[1]  # noqa: E731
    assert w.sync(lose, now=t0 + timedelta(hours=25))["requests"][0]["outcome"] == "UNREACHABLE"
    assert _hv(w, old["id"]).get("withdrawn_at") and w.prod_task().context["remote_stage_c"]["delivery"] == "PENDING"
    before = len(w.calls)
    assert w.sync(now=t0 + timedelta(hours=26))["requests"][0]["outcome"] == "RELEASE_EXPIRED"
    assert [m for m, _ in w.calls[before:]] == ["PUT"]                    # no GET of the withdrawn id
    assert w.release().json()["id"] != old["id"] and w.sync()["requests"][0]["outcome"] == "IMPORTED"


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
            "status": st, "autonomy": {"code_write_flag": False, "handoff_signing_key": True}})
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
        assert h.run_denial(s, s.get(models.Task, imp.id)) == "stage_c_authorization_revoked"
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 422


def test_released_needs_audit(w):
    """A record of the release's exact shape without the founder's release audit is not a release: it holds no task
    (scheduling or status), even with the handoff off."""
    w.mp.delenv(h.SENDER_FLAG)
    hid = str(uuid.uuid4())
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        task.context = {**task.context, "remote_stage_c": {"id": hid, "packet": {"id": hid}, "released_by": FID,
                                                           "delivery": "DELIVERED", "withdrawal": "NONE"}}
        s.commit()
        assert h._remote(task) is not None and not h.released(s, task)
        assert h.status_refusal(s, task, enums.TaskStatus.READY) is None


def test_renew_clears_expiry_withdrawal(w):
    """The renewal clears expiry_withdrawal: a replacement import whose receipt is lost is recovered at its own
    expiry (probe by id), never withdrawn unprobed."""
    old = w.release().json()
    t0 = datetime.now(timezone.utc)
    w.sync(lambda m, p, b, hd=None: (0, b"", None), now=t0)
    assert w.sync(now=t0 + timedelta(hours=25))["requests"][0]["outcome"] == "RELEASE_EXPIRED"
    new = w.release().json()
    assert new["id"] != old["id"] and not w.prod_task().context["remote_stage_c"].get("expiry_withdrawal")
    lost = lambda m, p, b, hd=None: (w.transport(m, p, b, hd), (0, b"", None))[1]  # noqa: E731
    assert w.sync(lost)["requests"][0]["outcome"] == "UNREACHABLE"            # imported, receipt lost
    out = w.sync(now=datetime.now(timezone.utc) + timedelta(hours=25))["requests"][0]
    assert out["outcome"] == "IMPORTED" and not _hv(w, new["id"]).get("withdrawn_at")
