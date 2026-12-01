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


def _asig(hid, sha, at, key=KEY, op="activate"):
    return key.sign(h._statement(op, id=hid, payload_sha256=sha, sent_at=at.isoformat())).hex()


def _act(hid, sha, at=None, key=KEY, renew=False):
    """A signed activation (or renewal) body, decided at `at` (now)."""
    at = at or datetime.now(timezone.utc)
    return h.canonical({"payload_sha256": sha, "sent_at": at.isoformat(), "renew": renew,
                        "signature": _asig(hid, sha, at, key, "renew" if renew else "activate")})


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
        with Session(self.sc) as s:
            s.add_all([models.Project(key="company-os", name="Company OS", status=enums.ProjectStatus.ACTIVE),
                       models.Agent(key="developer", role="dev")])
            s.commit()
        with Session(self.prod) as s:   # a production developer code task, as the materializer or Desk stores it
            dev = models.Agent(key="developer", role="dev")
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

    def transport(self, method, path, body):
        """Production's HTTP call, served by the Stage C app with the bearer and a Cloudflare service assertion."""
        self.calls.append((method, path))
        self.sent[(method, path)] = body
        with self.on("sc"):
            r = self.client().request(method, path, content=body, headers={
                "authorization": f"Bearer {TOKEN}", "cf-access-jwt-assertion": "service-assertion",
                "content-type": "application/json"})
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
    monkeypatch.setattr(h, "http_transport", lambda method, path, body: (0, b"", None))

    async def identity(token, **kw):   # a Cloudflare service-token assertion is never a founder
        return {"founder-assertion": FOUNDER}.get(token)
    monkeypatch.setattr(cloudflare_access, "verify_founder_identity", identity)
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


def _activated(w, hid):
    with Session(w.sc) as s:
        return s.scalar(select(func.count()).select_from(models.AuditLog).where(
            models.AuditLog.action == "handoff.activate", models.AuditLog.entity_key == h.KEY_PREFIX + hid))


def _live(w):
    """Released, imported, activated and polled once: the import is authorizable."""
    r = w.release().json()
    assert [w.sync()["requests"][0]["outcome"] for _ in range(3)] == ["IMPORTED", "ACTIVATED", "OBSERVED"]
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
        assert w.client().post("/tasks/TASK-0001/handoff", headers=ASSERT).status_code == 403
        assert w.client().get("/desk/handoffs", headers=ASSERT).json()["enabled"] is False
    with w.on("prod", **{h.SENDER_FLAG: None}), Session(w.prod) as s:
        assert h.sync(s, w.transport) == {"handoff": "disabled"} and w.calls == []
    with w.on("sc", **{h.RECEIVER_FLAG: None}):
        r = w.client().put(f"{h.API_PREFIX}{'0' * 8}-0000-4000-8000-{'0' * 12}", content=b"{}",
                           headers={"authorization": f"Bearer {TOKEN}"})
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
        assert w.client(host="api.example.invalid").get("/stage-c/state", headers=bearer).status_code == 403
        assert w.client().post(path + "/cancel", content=b"{}", headers=bearer).status_code in (401, 404, 405)
        w.mp.setenv("API_AUTH_MODE", "log")    # rollout mode never opens the machine routes
        assert w.client(host="api.example.invalid").get(path).status_code == 401
    with w.on("prod"):
        for headers in ({}, {"authorization": f"Bearer {ADMIN}"}, {"authorization": f"Bearer {TOKEN}"}):
            assert w.client(host="api.example.invalid").post("/tasks/TASK-0001/handoff",
                                                              headers=headers).status_code in (401, 403)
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
    # Phase 1 only: the import cannot be authorized or run before production's signed activation.
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha).status_code == 422
    assert _try_claim(w, imp.key) is not None
    assert w.sync()["requests"][0]["outcome"] == "ACTIVATED"
    assert imp.status == enums.TaskStatus.BACKLOG and imp.created_by == h.SERVICE
    assert imp.context["remote_stage_c"] == {"id": hid, "origin": "production", "origin_task_key": "TASK-0001",
                                             "payload_sha256": sha}
    # Founder authorization on Stage C must name this handoff and the SHA it was shown; then one claim spends it.
    assert _authorize(w, imp.key).status_code == 422
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256="0" * 64).status_code == 422
    assert _authorize(w, imp.key, sha_shown=None, handoff_id=hid, payload_sha256=sha).status_code == 422
    assert _authorize(w, imp.key, sha_shown="b" * 40, handoff_id=hid, payload_sha256=sha).status_code == 409
    assert _authorize(w, imp.key, handoff_id=hid, payload_sha256=sha).status_code == 201
    assert _claim(w, imp.key) is None
    assert _claim(w, imp.key) == "stage_c_authorization_consumed"
    # A resubmitted packet or activation (lost reply, retry, replay): same receipt, nothing new.
    status, body, _ = w.transport("PUT", h.API_PREFIX + hid, w.sent[("PUT", h.API_PREFIX + hid)])
    assert status == 200 and json.loads(body)["task_key"] == imp.key
    for _ in range(2):
        assert w.transport("POST", f"{h.API_PREFIX}{hid}/activate", _act(hid, sha))[0] == 200
    with Session(w.sc) as s:
        assert s.scalar(select(func.count()).select_from(models.Task)) == 1
        assert s.scalar(select(func.count()).select_from(models.AgentRun)) == 1
        for action in ("handoff.import", "handoff.activate"):
            assert s.scalar(select(func.count()).select_from(models.AuditLog)
                            .where(models.AuditLog.action == action)) == 1
    _pipeline(w, imp.key)
    assert w.sync()["requests"][0]["outcome"] == "OBSERVED"
    with w.on("prod"):
        [row] = w.client().get("/desk/handoffs", headers=ASSERT).json()["handoffs"]
        detail = w.client().get("/tasks/TASK-0001", headers=ASSERT).json()["remote_stage_c"]
    snap = row["handoff"]["snapshot"]
    assert row["handoff"]["freshness"] == "FRESH" and detail["snapshot"] == snap and "merge" not in snap
    assert snap["task"]["stage"] == "MERGED" and snap["task"]["pr"] == {"number": 7, "head_sha": HEAD}
    assert snap["authorization"]["status"] == "CONSUMED" and snap["task_key"] == imp.key
    assert w.prod_task().status == enums.TaskStatus.WAITING_EXTERNAL       # a report never closes production work
    with Session(w.prod) as s:
        actions = [a for (a,) in s.execute(select(models.AuditLog.action).order_by(models.AuditLog.id))]
        assert actions == ["handoff.release", "handoff.delivery", "handoff.activation", "handoff.observed"]
    with w.on("prod"):   # production never runs it; the founder closes it by hand, with evidence
        assert w.client().post("/tasks/TASK-0001/status", json={"status": "READY", "actor": "x"},
                               headers=ASSERT).status_code == 409
        r = w.client().post("/tasks/TASK-0001/status", headers=ASSERT, json={
            "status": "DONE", "actor": "founder", "evidence": f"merged {MERGE}"})
        assert r.status_code == 200, r.text
    assert w.sync()["requests"][0]["outcome"] == "ENDED"                    # closed: the lease ends once (signed)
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
                                               "released_by": FID, "delivery": "PENDING", "source_sha256": h.source_digest(task),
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
    assert out[0]["outcome"] == code and w.calls == [] and w.sc_tasks() == []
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


@pytest.mark.parametrize("change", ["high", "gated", "agent", "noscope", "closed", "wait", "project", "running"])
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


def test_act_auth(w):
    """Class A on activation: only the handoff service, and only with production's signature over this id, digest
    and decision time; a renewal never performs the first activation."""
    hid = w.release().json()["id"]
    sha = w.prod_task().context["remote_stage_c"]["payload_sha256"]
    w.sync()
    path, body = f"{h.API_PREFIX}{hid}/activate", _act(hid, sha)
    with w.on("sc"):
        for headers, peer, host, code in (({}, "172.18.0.5", SC_HOST, 401), (ASSERT, "172.18.0.5", SC_HOST, 403),
                                          ({"authorization": f"Bearer {ADMIN}"}, "172.18.0.5", "api.example.invalid", 403),
                                          ({}, "127.0.0.1", "api.example.invalid", 403)):
            assert w.client(host=host, peer=peer).post(path, content=body, headers=headers).status_code == code
    other = Ed25519PrivateKey.from_private_bytes(b"\x07" * 32)
    unknown = f"{'9' * 8}-0000-4000-8000-{'0' * 12}"
    assert w.transport("POST", path, h.canonical({"payload_sha256": sha}))[0] == 422
    assert w.transport("POST", path, body.replace(sha.encode(), b"0" * 64))[0] == 403
    assert w.transport("POST", path, _act(unknown, sha))[0] == 403
    assert w.transport("POST", path, _act(hid, sha, key=other))[0] == 403
    assert w.transport("POST", path, _act(hid, sha, renew=True))[0] == 409            # renew is not activate
    assert w.transport("POST", path, _act(hid, "0" * 64))[0] == 409
    assert w.transport("POST", f"{h.API_PREFIX}{unknown}/activate", _act(unknown, sha))[0] == 404
    assert _activated(w, hid) == 0


@pytest.mark.parametrize("reply", ["bare", "forged", "verified"])
def test_replies(w, reply):
    """Class A on replies: a refusal stops a delivery for good only when Stage C's MAC'd error body says so; a bare
    or forged 4xx (a proxy, anyone on the path) is a retryable failure."""
    w.release()
    body = h.canonical({"error": "SCOPE_REFUSED"})

    def answer(method, p, request):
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
        out = w.sync(lambda m, p, b, r=resp: r if m == "GET" else (0, b"", None), now=later)["requests"][0]
        later += timedelta(hours=1)
        assert out["outcome"] == code, (code, out)
        assert w.prod_task().artifacts["remote_stage_c"] == stored
    other = json.loads(body)
    other["payload_sha256"] = "0" * 64
    raw = h.canonical(other)
    out = w.sync(lambda m, p, b: (200, raw, h.mac("GET", h.API_PREFIX + hid, 200, None, raw)), now=later)
    assert out["requests"][0]["outcome"] == "BINDING_MISMATCH"
    later += timedelta(hours=1)
    same = h.canonical({**json.loads(body), "generated_at": later.isoformat()})
    out = w.sync(lambda m, p, b: (200, same, h.mac("GET", h.API_PREFIX + hid, 200, None, same)), now=later)
    assert out["requests"][0]["outcome"] == "UNCHANGED"
    out = w.sync(lambda m, p, b: (200, same, h.mac("GET", h.API_PREFIX + hid, 200, None, same)),
                 now=later + timedelta(minutes=2))
    assert out["requests"][0]["outcome"] == "STALE"                          # an exact replay is not fresh evidence
    with Session(w.prod) as s:
        task = s.scalar(select(models.Task).where(models.Task.key == "TASK-0001"))
        assert h.desk_view(task, later + timedelta(hours=1))["freshness"] == "UNKNOWN"


def test_backoff(w):
    w.release()
    t0 = datetime.now(timezone.utc)
    for i in range(h.MAX_DELIVERY_FAILURES):
        out = w.sync(lambda m, p, b: (0, b"", None), now=t0 + timedelta(hours=i))["requests"]
        assert out[0]["outcome"] == "UNREACHABLE"
    assert w.prod_task().context["remote_stage_c"]["delivery"] == "SUSPENDED"
    assert w.sync(now=t0 + timedelta(hours=9))["requests"] == []
    assert w.release().json()["delivery"] == "PENDING"                       # founder retry of the same packet
    assert w.sync()["requests"][0]["outcome"] == "IMPORTED"


# ------------------------------------------------------------------------------------------------ class B
def test_lease(w):
    """The lease is ACTIVATION_LEASE from production's signed decision time, never shortened: the same body replayed
    never extends it, and a decision time beyond CLOCK_SKEW ahead or a re-dated body is refused, writing nothing."""
    t0, lease = datetime.now(timezone.utc), h.ACTIVATION_LEASE
    p = _signed(_packet(t0))
    hid, sha = p["id"], p["payload_sha256"]
    with w.on("sc"), Session(w.sc) as s:
        assert h.import_packet(s, hid, p)[0] == 201

        def act(at, sent_at, sig=None, renew=False):
            h.activate_import(s, hid, sha, now=at, sent_at=sent_at, renew=renew,
                              signature=sig or _asig(hid, sha, sent_at, op="renew" if renew else "activate"))
            value = h._row(s, hid).value
            return h._utc(value.get("confirmed_until")), value

        def refused(at, sent_at, sig=None, renew=False):
            before = dict(h._row(s, hid).value)
            with pytest.raises(h.HandoffError) as e:
                act(at, sent_at, sig, renew)
            s.rollback()
            assert h._row(s, hid).value == before
            return e.value.code
        assert refused(t0, t0 + h.CLOCK_SKEW + timedelta(seconds=5)) == "CLOCK_SKEW"
        assert refused(t0, t0, sig=_asig(hid, sha, t0 + timedelta(minutes=1))) == "ACTIVATION_UNVERIFIED"
        assert refused(t0, t0, renew=True) == "NOT_ACTIVATED"
        sent = t0 + timedelta(seconds=30)
        assert act(t0, sent)[0] == sent + lease
        for later in (timedelta(seconds=10), timedelta(minutes=2), timedelta(minutes=4)):   # the same body, replayed
            assert act(t0 + later, sent)[0] == sent + lease
        assert act(t0 + timedelta(minutes=2), t0 - timedelta(hours=1), renew=True)[0] == sent + lease
        until, value = act(t0 + timedelta(minutes=20), t0 + timedelta(minutes=1), renew=True)
        assert until == t0 + timedelta(minutes=1) + lease and not h.confirmed(value, t0 + timedelta(minutes=20))


def test_lock_time(w):
    """Class B: the decision time is read after the row locks are held, never before a lock wait. The clock jumps
    past the confirmation lease at the first locked read (as a lock wait would): authorize, claim and a first
    activation all refuse, where a time read before the locks would have allowed them."""
    from sqlalchemy import event
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    p = _signed(_packet(datetime.now(timezone.utc), origin="TASK-0009"))
    with w.on("sc"), Session(w.sc) as s:
        assert h.import_packet(s, p["id"], p)[0] == 201
    later = {"lease": h._utc(_hv(w, old["id"])["confirmed_until"]) + timedelta(seconds=1),
             "expiry": h._utc(_hv(w, p["id"])["expires_at"]) + timedelta(seconds=1)}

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
            armed["to"] = later["lease"]
            with pytest.raises(ValueError, match="unconfirmed"):
                control.authorize_pilot(s, imp.key, SHA, founder=FID, handoff_id=old["id"],
                                        payload_sha256=old["payload_sha256"])
            s.rollback()
            Clock.at, armed["to"] = None, later["lease"]
            task = s.get(models.Task, imp.id)
            run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED, tool_calls={"stage_c": True})
            s.add(run)
            s.flush()
            assert control.consume_write_authorization(s, task, SHA, run.id) == "stage_c_handoff_unconfirmed"
            s.rollback()
            Clock.at, armed["to"] = None, later["expiry"]
            at = datetime.now(timezone.utc)
            with pytest.raises(h.HandoffError) as e:
                h.activate_import(s, p["id"], p["payload_sha256"], sent_at=at, signature=_asig(p["id"], p["payload_sha256"], at))
            assert e.value.code == "EXPIRED"
    finally:
        event.remove(w.sc, "before_cursor_execute", jump)


def test_late_reply(w):
    """A delivery reply that returns after another tick already moved the handoff on never moves it backwards."""
    w.release()

    def slow(method, path, body):
        out = w.transport(method, path, body)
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
        def probe(method, path, body):
            seen.append(s.in_transaction())
            return w.transport(method, path, body)
        assert [h.sync(s, probe)["requests"][0]["outcome"] for _ in range(3)] == ["IMPORTED", "ACTIVATED", "OBSERVED"]
    assert seen == [False] * 4


def test_off_loop(w):
    """The async receiver routes run their database work (queries, row locks, commits) off the event loop."""
    on_loop = []
    for name in ("import_packet", "activate_import"):
        def spy(*a, _real=getattr(h, name), **kw):
            try:
                asyncio.get_running_loop()
                on_loop.append(True)
            except RuntimeError:
                on_loop.append(False)
            return _real(*a, **kw)
        w.mp.setattr(h, name, spy)
    w.release()
    assert [w.sync()["requests"][0]["outcome"] for _ in range(2)] == ["IMPORTED", "ACTIVATED"]
    assert on_loop == [False, False]


# ------------------------------------------------------------------------------------------------ class C
def test_receiver_off(w):
    """Class C: with the receiver off, an import gets no grant, no claim and no run, even inside a live lease."""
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


def test_close(w):
    """Fix 5: the founder closes the production task by hand; production sends one signed lease end, so Stage C
    refuses a new claim and stops a run at once (not only when the last lease runs out), and never accepts an
    activation or renewal of that import again."""
    old, imp = _live(w)
    assert _authorize(w, imp.key, handoff_id=old["id"], payload_sha256=old["payload_sha256"]).status_code == 201
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) is None                # a run going is fine before
    with w.on("prod"):
        assert w.client().post("/tasks/TASK-0001/status", headers=ASSERT,
                               json={"status": "CANCELLED", "actor": "founder"}).status_code == 200
    w.calls.clear()
    assert w.sync()["requests"][0]["outcome"] == "ENDED" and w.calls == [("POST", f"{h.API_PREFIX}{old['id']}/activate")]
    assert _try_claim(w, imp.key) == "stage_c_handoff_unconfirmed"              # no new claim, right now
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) == "stage_c_handoff_unconfirmed"   # no continued run
    for renew in (False, True):
        assert w.transport("POST", f"{h.API_PREFIX}{old['id']}/activate",
                           _act(old["id"], old["payload_sha256"], renew=renew))[0] == 410
    assert _try_claim(w, imp.key) == "stage_c_handoff_unconfirmed"
    w.calls.clear()
    assert w.sync()["requests"] == [] and w.calls == []                            # ended once, then nothing


def test_lease_lapse(w):
    """Fix 5: a run in progress also stops when production stops confirming and the lease runs out."""
    old, imp = _live(w)
    _hv(w, old["id"], confirmed_until=(datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    with w.on("sc"), Session(w.sc) as s:
        assert h.run_denial(s, s.get(models.Task, imp.id)) == "stage_c_handoff_unconfirmed"


def test_shown(w):
    """Fix 1: the release names the digest of what the founder was shown; missing or stale is refused (409)."""
    with w.on("prod"):
        assert w.client().post("/tasks/TASK-0001/handoff", json={}, headers=ASSERT).status_code == 409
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
        project = models.Project(key="company-os", name="Company OS", status=enums.ProjectStatus.ACTIVE)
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
    with w.on("prod", **{h.RELEASE_KEY_ENV: None}), Session(w.prod) as s:
        assert h.sync(s, w.transport) == {"handoff": "no_signing_key"}
    assert w.prod_task().context["remote_stage_c"]["last_error_code"] == "SIGNING_KEY_MISSING" and w.calls == []


def test_lock_order(w):
    """Fix 4: authorize_pilot reads its time after the handoff row lock (the last lock), not after the grant lock."""
    old, imp = _live(w)
    late = h._utc(_hv(w, old["id"])["confirmed_until"]) + timedelta(seconds=1)

    class Clock(datetime):
        at = None

        @classmethod
        def now(cls, tz=None):
            return cls.at or datetime.now(tz)
    w.mp.setattr(control, "datetime", Clock)
    real = h._row

    def row(db, hid, lock=False):   # the handoff row lock is granted only after a wait past the lease
        out = real(db, hid, lock)
        if lock:
            Clock.at = late
        return out
    w.mp.setattr(h, "_row", row)
    with w.on("sc"), Session(w.sc) as s:
        with pytest.raises(ValueError, match="unconfirmed"):
            control.authorize_pilot(s, imp.key, SHA, founder=FID, handoff_id=old["id"],
                                    payload_sha256=old["payload_sha256"])


def test_renew_checks(w):
    """A renewal is signed only while the release still stands: paused, changed or a reopened dependency stops it."""
    old, _ = _live(w)
    act, get = ("POST", f"{h.API_PREFIX}{old['id']}/activate"), ("GET", h.API_PREFIX + old["id"])
    t = datetime.now(timezone.utc)

    def tick(n):
        w.calls.clear()
        w.sync(now=t + timedelta(seconds=61 * n))
        return w.calls
    assert tick(1) == [act, get]
    with Session(w.prod) as s:   # paused after the tick read it: re-read under the row lock, no renewal signed
        s.add(models.ControlState(key=control._PAUSE_KEY, value={"paused": True}, updated_by="founder"))
        s.commit()
    assert tick(2) == [get]
    with Session(w.prod) as s:
        s.get(models.ControlState, control._PAUSE_KEY).value = {"paused": False}
        s.commit()
    _depend(w, enums.TaskStatus.BACKLOG)
    assert tick(3) == [get]
    _depend(w, enums.TaskStatus.DONE)
    with Session(w.prod) as s:
        s.scalar(select(models.Task).where(models.Task.key == "TASK-0001")).objective = "edited"
        s.commit()
    assert tick(4) == [get]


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
    with w.on("sc"), Session(w.sc) as s:
        assert worker._admission_gate(s, s.get(models.Task, imp.id), {})[0] == "stage_c_handoff_not_runnable"
    w.sync()
    with w.on("sc"), Session(w.sc) as s:
        assert worker._admission_gate(s, s.get(models.Task, imp.id), {})[0] not in (
            "stage_c_handoff_not_runnable", "not_opted_in")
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
