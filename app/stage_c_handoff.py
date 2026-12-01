"""B5: production Desk -> isolated Stage C task handoff, the minimal core (artifacts/handoff-design-2026-11-09).

Production releases one stored task to Stage C, Stage C imports it and runs it on its existing pipeline (coder,
independent reviewer, CI), and production reads a bounded status report back for the Desk. Nothing else crosses: no
cancel, renewal or merge closing. The founder closes the production task by hand (DONE or CANCELLED on the Desk);
a closed task is never confirmed again, so Stage C refuses every grant and claim for it within ACTIVATION_LEASE. A run
already going is stopped with Stage C's own revoke and pause controls. Off by default on both sides:

- sender (production):  ENABLE_STAGE_C_HANDOFF=true, STAGE_C_HANDOFF_URL=https://<stage-c host>,
                        COMPANY_API_TOKEN_HANDOFF (>= 32 chars); the worker also holds STAGE_C_HANDOFF_RELEASE_KEY,
                        the Ed25519 private key that signs each release and confirmation (nothing is sent without it).
                        Production ENABLE_AUTONOMOUS_CODE_WRITE stays false: the sender refuses to run with it on.
- receiver (Stage C):   ENABLE_STAGE_C_HANDOFF_RECEIVER=true, the same token, and STAGE_C_HANDOFF_RELEASE_PUBKEY (the
                        public key only: a receiver process that holds the private key is disabled).
A process with both flags on, a missing/short token or key, or a non-https origin is disabled (fail closed).

Trust, by class:
- A. The bearer only admits a caller to the machine routes and the read-only report. Every Stage C state change (the
  import, the activation, each renewal) needs production's release-key signature over exactly that change, so a
  bearer holder can neither create nor activate nor extend an import. Stage C's replies carry a MAC keyed from the
  shared bearer: it proves transport integrity to a bearer holder, not Stage C's authority, so production derives no
  authority from a reply (a receipt or acknowledgement only advances production's own sending schedule; Stage C's
  grant and claim checks decide, from its own signed records). A reply never hard-stops a delivery unless its error
  body carries that MAC.
- B. Every decision that depends on time or state is made after the row locks are held, with the time read then.
- C. Every grant, claim and renewal re-checks: receiver on, the import's durable record, its content against the
  released digest, the task still open, the confirmation lease live, the first grant before the release expires.
- D. No migration. Imports are stored without `autonomous`, so a previous worker never claims one (not_opted_in);
  this one admits an import only while its durable record allows it (runnable_import).
- E. Only the task's title, objective, success criteria and write paths cross; text a secret scanner would redact is
  refused at release, and no read-only path list is sent.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Callable, Literal
from urllib.parse import urlsplit

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import approval_identity, audit, control, enums, keys, models
from app.redact import redact

log = logging.getLogger("company.stage_c_handoff")

VERSION = 1
SERVICE = "service:handoff"          # approval_identity.from_caller("handoff"): a credential, never a person
TOKEN_ENV = "COMPANY_API_TOKEN_HANDOFF"
SENDER_FLAG, RECEIVER_FLAG = "ENABLE_STAGE_C_HANDOFF", "ENABLE_STAGE_C_HANDOFF_RECEIVER"
URL_ENV = "STAGE_C_HANDOFF_URL"
ACCESS_ID_ENV, ACCESS_SECRET_ENV = "STAGE_C_HANDOFF_ACCESS_CLIENT_ID", "STAGE_C_HANDOFF_ACCESS_CLIENT_SECRET"
RELEASE_KEY_ENV = "STAGE_C_HANDOFF_RELEASE_KEY"         # production worker only: Ed25519 private key, 64 hex
RELEASE_PUBKEY_ENV = "STAGE_C_HANDOFF_RELEASE_PUBKEY"   # Stage C only: the matching public key, 64 hex
_SIG_LABEL = b"acthelm-b5-release-v1\n"
MAC_HEADER = "x-acthelm-handoff-mac"
_MAC_LABEL = b"acthelm-b5-response-mac-v2"
KEY_PREFIX = "handoff:"              # + handoff id: Stage C's record of one import
ORIGIN_PREFIX = "handoff-origin:"    # + production task key: the one import a production task may have
TASK_PREFIX = "handoff-task:"        # + Stage C task key: the durable mark that a task is an import
API_PREFIX = "/stage-c/handoff-api/"
MAX_TTL = timedelta(hours=24)
MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES = 32 * 1024, 64 * 1024
TIMEOUT_S = 5.0          # per network operation (connect, each read)
DEADLINE_S = 15.0        # the whole request: a reply that drips bytes cannot hold a worker tick open
REQUESTS_PER_TICK = 3
MAX_DELIVERY_FAILURES = 5
POLL_EVERY = timedelta(seconds=60)
STALE_AFTER = timedelta(seconds=180)
# An activated import may be authorized or claimed only while production's confirmation is live on Stage C: the
# activation, then a signed renewal with every status poll (POLL_EVERY), each valid for ACTIVATION_LEASE from the
# production time it was decided at, never shortened. Production confirms nothing for a task that is no longer
# WAITING_EXTERNAL (closed by the founder), paused, changed or blocked by a reopened dependency.
ACTIVATION_LEASE = timedelta(minutes=5)
CLOCK_SKEW = timedelta(seconds=60)   # a confirmation dated further ahead of Stage C's clock is refused, not leased
MAX_BACKOFF = timedelta(minutes=15)
RELEASABLE = (enums.TaskStatus.BACKLOG, enums.TaskStatus.READY, enums.TaskStatus.BLOCKED)
CLOSED = (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED, enums.TaskStatus.FAILED)
HARD_STOP = (401, 403, 404, 409, 410, 422)   # founder-approved watchdog rule: auth/absence/conflict never retry
UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
_SHA40, _SHA64, _KEY = r"^[0-9a-f]{40}$", r"^[0-9a-f]{64}$", r"^[A-Z]+-\d{1,6}$"
_CODE = r"^[A-Z0-9_]{1,40}$"


class HandoffError(Exception):
    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status, self.code = status, code


def _now(now: datetime | None) -> datetime:
    """Class B: the decision time, read after the caller's row locks are held (control.after_locks)."""
    return control.after_locks(now)


# --------------------------------------------------------------------------- configuration (fail closed)
def _on(name: str) -> bool:
    return os.environ.get(name, "false").strip().lower() == "true"


def _token() -> str | None:
    token = os.environ.get(TOKEN_ENV, "")
    return token if len(token) >= 32 else None


def stage_c_origin() -> str | None:
    """The one configured Stage C origin: https, a host name, no credentials, path, query or fragment."""
    raw = os.environ.get(URL_ENV, "").strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.path not in ("", "/") or parts.query or parts.fragment):
        return None
    return f"https://{parts.hostname}" + (f":{port}" if port else "")


def sender_enabled() -> bool:
    return (_on(SENDER_FLAG) and not _on(RECEIVER_FLAG) and _token() is not None and stage_c_origin() is not None
            and os.environ.get("ENABLE_AUTONOMOUS_CODE_WRITE", "false").lower() != "true")


def receiver_enabled() -> bool:
    """Stage C verifies releases with the public key only: a process that also holds the private key is disabled."""
    return (_on(RECEIVER_FLAG) and not _on(SENDER_FLAG) and _token() is not None and _verify_key() is not None
            and not os.environ.get(RELEASE_KEY_ENV))


def _hex_key(name: str) -> bytes | None:
    raw = os.environ.get(name, "").strip()
    return bytes.fromhex(raw) if re.fullmatch(r"[0-9a-f]{64}", raw) else None


def _signing_key() -> Ed25519PrivateKey | None:
    raw = _hex_key(RELEASE_KEY_ENV)
    return Ed25519PrivateKey.from_private_bytes(raw) if raw is not None else None


def _verify_key() -> Ed25519PublicKey | None:
    raw = _hex_key(RELEASE_PUBKEY_ENV)
    try:
        return Ed25519PublicKey.from_public_bytes(raw) if raw is not None else None
    except ValueError:
        return None


# --------------------------------------------------------------------------- integrity
def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(packet: dict) -> str:
    """SHA-256 of every packet field but the digest itself and its release signature (`release`, added by the worker
    at delivery). Integrity/idempotency binding; authentication is the release signature over this digest."""
    return hashlib.sha256(canonical({k: v for k, v in packet.items()
                                     if k not in ("payload_sha256", "release")})).hexdigest()


def _statement(op: str, **fields) -> bytes:
    return _SIG_LABEL + canonical({"op": op, **fields})


def sign(op: str, **fields) -> str:
    """Production's release signature over one statement ("import", "activate" or "renew"). Only the worker holds
    the key."""
    key = _signing_key()
    if key is None:
        raise HandoffError(403, "HANDOFF_DISABLED")
    return key.sign(_statement(op, **fields)).hex()


def signed_by_production(signature, op: str, **fields) -> bool:
    """Stage C: did production's release key sign exactly this statement? Any doubt is False."""
    key = _verify_key()
    if key is None or not isinstance(signature, str) or not re.fullmatch(r"[0-9a-f]{128}", signature):
        return False
    try:
        key.verify(bytes.fromhex(signature), _statement(op, **fields))
    except InvalidSignature:
        return False
    return True


def source_digest(task: models.Task) -> str:
    """The production task's own text and gates at release: an edit afterwards voids the release."""
    ctx = task.context if isinstance(task.context, dict) else {}
    risk = task.risk_level.value if hasattr(task.risk_level, "value") else task.risk_level
    return hashlib.sha256(canonical({"title": task.title, "description": task.description,
                                     "objective": task.objective, "success_criteria": task.success_criteria,
                                     "stage_c": ctx.get("stage_c"), "write": ctx.get("write"), "risk": risk,
                                     "approval_required": task.approval_required, "project": task.project_id,
                                     "agent": task.assigned_agent_id})).hexdigest()


def mac(method: str, path: str, status: int, request: bytes | None, body: bytes, token: str | None = None) -> str:
    """Stage C's reply MAC: the method, path, HTTP status, the SHA-256 of the request body it answers, and the reply
    body. Proves the reply came from a holder of the handoff secret for exactly that request; it authorizes nothing
    (the report is shown on the Desk, never acted on)."""
    token = token or _token()
    if token is None:
        raise HandoffError(403, "HANDOFF_DISABLED")
    key = hmac.new(token.encode(), _MAC_LABEL, hashlib.sha256).digest()
    head = f"{method.upper()} {path} {status} {hashlib.sha256(request or b'').hexdigest()}\n".encode()
    return hmac.new(key, head + body, hashlib.sha256).hexdigest()


def _utc(value) -> datetime | None:
    at = control._utc(value) if isinstance(value, str) else value if isinstance(value, datetime) else None
    return at.astimezone(timezone.utc) if at is not None and at.tzinfo is not None else None


# --------------------------------------------------------------------------- wire schemas (unknown fields refused)
class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PacketTask(_Strict):
    """What crosses: the text and the write scope. No read-only path list (class E)."""
    title: str = Field(min_length=3, max_length=200)
    objective: str = Field(min_length=3, max_length=2000)
    success_criteria: str = Field(min_length=3, max_length=2000)
    paths: list[str] = Field(min_length=1, max_length=20)


class Release(_Strict):
    """Production's founder-release evidence for one packet, signed by its release key (sign("import", ...))."""
    released_by: str = Field(max_length=approval_identity.MAX_ID)
    audit_id: int = Field(ge=1)          # production's handoff.release audit row
    signature: str = Field(pattern=r"^[0-9a-f]{128}$")


class Packet(_Strict):
    version: Literal[1]
    id: str = Field(pattern=UUID_RE)
    origin: Literal["production"]
    origin_task_key: str = Field(pattern=_KEY, max_length=32)
    repository: Literal["seerxo/acthelm"]
    issued_at: datetime
    expires_at: datetime
    # Declared by production; Stage C imports only "LOW" / "code_change" and refuses anything else (import_packet).
    risk: str = Field(max_length=16)
    kind: str = Field(max_length=32)
    task: PacketTask
    payload_sha256: str = Field(pattern=_SHA64)
    release: Release


class Receipt(_Strict):
    version: Literal[1]
    id: str = Field(pattern=UUID_RE)
    payload_sha256: str = Field(pattern=_SHA64)
    task_key: str = Field(pattern=_KEY, max_length=32)
    status: enums.TaskStatus


class ActivationAck(_Strict):
    id: str = Field(pattern=UUID_RE)
    activation: Literal["ACTIVATED", "ENDED"]
    task_key: str = Field(pattern=_KEY, max_length=32)


class _Runtime(_Strict):
    api_sha: str | None = Field(pattern=_SHA40)
    worker_sha: str | None = Field(pattern=_SHA40)
    write_enabled: bool | None


class _Grant(_Strict):
    status: Literal["NONE", "ACTIVE", "CONSUMED", "EXPIRED", "INVALID"]
    source_sha: str | None = Field(pattern=_SHA40)
    expires_at: datetime | None


class _PR(_Strict):
    number: int | None = Field(ge=1, le=9_999_999_999)
    head_sha: str | None = Field(pattern=_SHA40)


class _CI(_Strict):
    state: Literal["SUCCESS", "FAILURE", "PENDING", "MERGED_OBSERVED", "STALE"] | None
    sha: str | None = Field(pattern=_SHA40)


class _Step(_Strict):
    stage: str = Field(pattern=_CODE)
    at: datetime | None


class _RemoteTask(_Strict):
    status: enums.TaskStatus
    stage: str | None = Field(pattern=_CODE)
    test_verdict: Literal["PASSED", "FAILED"] | None
    reviewer_verdict: Literal["APPROVED", "UNVERIFIED", "REJECTED"] | None
    tested_fingerprint: str | None = Field(pattern=_SHA64)
    reviewed_fingerprint: str | None = Field(pattern=_SHA64)
    fingerprint_match: bool | None
    pr: _PR | None
    ci: _CI | None
    failure_category: str | None = Field(pattern=_CODE)
    needs_founder: bool | None
    history: list[_Step] = Field(max_length=12)


class Snapshot(_Strict):
    """Stage C's report for the Desk. Shown, never acted on: no production state changes because of it."""
    version: Literal[1]
    id: str = Field(pattern=UUID_RE)
    payload_sha256: str = Field(pattern=_SHA64)
    task_key: str | None = Field(pattern=_KEY, max_length=32)
    generated_at: datetime
    runtime: _Runtime
    authorization: _Grant
    task: _RemoteTask | None
    activation: Literal["IMPORTED", "ACTIVATED"] | None


# =========================================================================== production (sender)
def _remote(task: models.Task) -> dict | None:
    ctx = task.context if isinstance(task.context, dict) else {}
    remote = ctx.get("remote_stage_c")
    return remote if isinstance(remote, dict) and remote.get("origin") is None else None


def released(task: models.Task) -> bool:
    """A production task released to Stage C: production never runs, claims or auto-releases it."""
    return _remote(task) is not None


def _set_remote(task: models.Task, **changes) -> dict:
    remote = {**(_remote(task) or {}), **changes}
    task.context = {**(task.context or {}), "remote_stage_c": remote}
    return remote


def _eligible_text(db: Session, task: models.Task) -> dict:
    """The transfer text, built only from what is STORED on the task, after the server-side eligibility checks: a
    LOW-risk developer code task with no approval gate, no external-wait condition and no run of its own, in an
    active project, with a valid Stage C write scope, open dependencies all DONE, and text no secret scanner would
    redact (class E: a credential typed into a task never leaves production)."""
    from app import stage_c_worker   # late: stage_c_worker imports control, which imports this lazily
    agent = db.get(models.Agent, task.assigned_agent_id) if task.assigned_agent_id else None
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    ctx = task.context if isinstance(task.context, dict) else {}
    scope = ctx.get("stage_c") if isinstance(ctx.get("stage_c"), dict) else None
    if (agent is None or agent.key != "developer" or ctx.get("write") is not True or scope is None
            or task.risk_level != enums.RiskLevel.LOW or task.approval_required or "external_wait" in ctx
            or (task.project_id is not None and (project is None or project.status != enums.ProjectStatus.ACTIVE))):
        raise HandoffError(409, "NOT_ELIGIBLE")
    if db.scalar(select(func.count()).select_from(models.AgentRun).where(
            models.AgentRun.task_id == task.id, models.AgentRun.status == enums.AgentRunStatus.STARTED)):
        raise HandoffError(409, "RUN_IN_PROGRESS")
    if stage_c_worker.scope_refused({"paths": scope.get("paths")}, set(stage_c_worker.SAFE_FILES)):
        raise HandoffError(422, "SCOPE_REFUSED")
    if _open_dependencies(db, task):
        raise HandoffError(409, "DEPENDENCIES_OPEN")
    title, objective, criteria = " ".join((task.title or "").split()), task.objective or "", task.success_criteria or ""
    if any(redact(text) != text for text in (title, objective, criteria)):
        raise HandoffError(422, "PRIVATE_CONTENT")
    try:
        text = PacketTask(title=title, objective=objective, success_criteria=criteria, paths=list(scope["paths"]))
    except ValidationError:
        raise HandoffError(422, "TASK_INCOMPLETE")
    return text.model_dump()


def _open_dependencies(db: Session, task: models.Task) -> bool:
    """Stage C imports the task without its dependency records, so production holds it back until every task it
    depends on is DONE: at release, and again at delivery, activation and every renewal."""
    return db.scalar(select(func.count()).select_from(models.TaskDependency)
                     .join(models.Task, models.Task.id == models.TaskDependency.depends_on_id)
                     .where(models.TaskDependency.task_id == task.id,
                            models.Task.status != enums.TaskStatus.DONE)) > 0


def view_digest(db: Session, task: models.Task) -> str:
    """The digest of what the founder sees before releasing (the Desk computes the same from the task detail): the
    title, objective, success criteria, write scope and project, as stored."""
    ctx = task.context if isinstance(task.context, dict) else {}
    scope = ctx.get("stage_c") if isinstance(ctx.get("stage_c"), dict) else {}
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    return hashlib.sha256(canonical({"title": task.title, "objective": task.objective,
                                     "success_criteria": task.success_criteria, "paths": scope.get("paths"),
                                     "project": project.key if project is not None else None})).hexdigest()


def release(db: Session, task: models.Task, *, founder: str, shown_sha256: str | None,
            now: datetime | None = None) -> dict:
    """The founder releases `task` exactly as it was shown: `shown_sha256` (view_digest of what the Desk displayed) must
    equal the task as stored, re-derived under its row lock, else nothing is released (409 SOURCE_CHANGED, also when
    absent). The packet is built from the task under that lock and the release audit row records its digest and the
    task's source digest. One release per task: a repeat returns it (and restarts a SUSPENDED or REFUSED delivery of
    that exact packet, which delivery re-verifies). Caller handles commit failures; this commits on success."""
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only the verified founder may release a task to Stage C")
    if not sender_enabled():
        raise HandoffError(403, "HANDOFF_DISABLED")
    db.refresh(task, with_for_update=True)
    now = _now(now)
    if not isinstance(shown_sha256, str) or not hmac.compare_digest(shown_sha256, view_digest(db, task)):
        raise HandoffError(409, "SOURCE_CHANGED")
    remote = _remote(task)
    if remote is not None:
        if remote.get("delivery") in ("SUSPENDED", "REFUSED") and task.status == enums.TaskStatus.WAITING_EXTERNAL:
            _set_remote(task, delivery="PENDING", attempts=0, next_attempt_at=None, last_error_code=None)
            audit.record(db, actor=founder, action="handoff.retry", entity_type="task", entity_key=task.key,
                         task_id=task.id, after={"id": remote.get("id"), "payload_sha256": remote.get("payload_sha256")})
        db.commit()
        remote = _remote(task)
        return {"id": remote["id"], "payload_sha256": remote["payload_sha256"], "delivery": remote["delivery"]}
    if task.status not in RELEASABLE:
        raise HandoffError(409, "TASK_NOT_RELEASABLE")
    text = _eligible_text(db, task)
    packet = {"version": VERSION, "id": str(uuid.uuid4()), "origin": "production", "origin_task_key": task.key,
              "repository": control.AUTH_REPOSITORY, "issued_at": now.isoformat(),
              "expires_at": (now + MAX_TTL).isoformat(), "risk": "LOW", "kind": "code_change", "task": text}
    packet["payload_sha256"] = digest(packet)
    if len(canonical({**packet, "release": {"released_by": founder, "audit_id": 10 ** 12, "signature": "0" * 128}})) \
            > MAX_REQUEST_BYTES:
        raise HandoffError(422, "TASK_TOO_LARGE")   # never parked with a packet the receiver would refuse
    previous = task.status
    # Rollback safety (class D): the local scheduling opt-ins are kept in the record and cleared on the task, so a
    # previous worker (which knows nothing of the handoff) can never claim or release the task locally.
    ctx = dict(task.context or {})
    local = {k: ctx.pop(k) for k in ("autonomous", "release_on_dependencies") if k in ctx}
    task.context = ctx
    remote = _set_remote(task, local_opt_ins=local, id=packet["id"], payload_sha256=packet["payload_sha256"],
                         source_sha256=source_digest(task), packet=packet, released_by=founder,
                         released_at=now.isoformat(), expires_at=packet["expires_at"], delivery="PENDING",
                         attempts=0, attempt=None, next_attempt_at=None, last_attempt_at=None, last_success_at=None,
                         last_error_code=None, remote_task_key=None, poll_failures=0)
    task.status = enums.TaskStatus.WAITING_EXTERNAL
    audit.record(db, actor=founder, action="handoff.release", entity_type="task", entity_key=task.key,
                 task_id=task.id, before={"status": previous.value},
                 after={"status": task.status.value, **_release_fields(remote)})
    db.commit()
    return {"id": remote["id"], "payload_sha256": remote["payload_sha256"], "delivery": "PENDING"}


def _release_fields(remote: dict) -> dict:
    return {k: remote.get(k) for k in ("id", "payload_sha256", "source_sha256", "expires_at", "released_by")}


def _release_entry(db: Session, task: models.Task, remote: dict) -> models.AuditLog | None:
    """The founder's newest release audit row for the task, if it is exactly this record's release."""
    released_by = remote.get("released_by")
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "handoff.release", models.AuditLog.entity_key == task.key,
        models.AuditLog.task_id == task.id).order_by(models.AuditLog.id.desc()).limit(1)).first()
    after = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    if (entry is None or not approval_identity.is_founder_id(released_by) or entry.actor != released_by
            or any(after.get(k) != v for k, v in _release_fields(remote).items())):
        return None
    return entry


def _release_denial(db: Session, task: models.Task, remote: dict) -> str | None:
    """Does the founder's release still stand? Checked under the task lock before any signature is made: the packet
    and its audited release, the task still waiting on Stage C (not closed by the founder), its text unchanged, its
    dependencies DONE and agents not paused."""
    packet = remote.get("packet") if remote else None
    if not isinstance(packet, dict) or remote.get("payload_sha256") != packet.get("payload_sha256") \
            or digest(packet) != packet.get("payload_sha256") or packet.get("id") != remote.get("id") \
            or packet.get("origin_task_key") != task.key:
        return "PACKET_INVALID"
    if _release_entry(db, task, remote) is None:
        return "RELEASE_NOT_AUTHORIZED"
    if task.status != enums.TaskStatus.WAITING_EXTERNAL:
        return "RELEASE_WITHDRAWN"
    if source_digest(task) != remote.get("source_sha256"):
        return "TASK_CHANGED"
    if _open_dependencies(db, task):
        return "DEPENDENCIES_OPEN"
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    if task.project_id is not None and (project is None or project.status != enums.ProjectStatus.ACTIVE):
        return "PROJECT_NOT_ACTIVE"
    if control.agents_paused(db):
        return "PAUSED"
    return None


def delivery_denial(db: Session, task: models.Task, now: datetime) -> str | None:
    """Before delivery and the first activation: the release stands and has not expired."""
    denial = _release_denial(db, task, _remote(task))
    if denial:
        return denial
    expires = _utc(_remote(task)["packet"].get("expires_at"))
    return "RELEASE_EXPIRED" if expires is None or now >= expires else None


def renewal_denial(db: Session, task: models.Task) -> str | None:
    """Before each confirmation renewal: the release stands and production recorded its activation. Expiry bounds
    only the first coding authorization (Stage C), not a task already authorized."""
    remote = _remote(task)
    if remote is None or remote.get("delivery") != "DELIVERED" or not _activation_recorded(db, task, remote["id"]):
        return "NOT_ACTIVATED"
    return _release_denial(db, task, remote)


def _activation_recorded(db: Session, task: models.Task, hid: str) -> bool:
    rows = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "handoff.activation", models.AuditLog.entity_key == task.key,
        models.AuditLog.task_id == task.id))
    return any(isinstance(r.after, dict) and r.after.get("id") == hid for r in rows)


def status_refusal(task: models.Task, status: enums.TaskStatus) -> str | None:
    """What the founder's status route may not do to a handed-off task: production never runs it. The founder closes
    it by hand (DONE or CANCELLED): renewals stop, so Stage C refuses new grants and claims within ACTIVATION_LEASE."""
    if _remote(task) is None or status in (enums.TaskStatus.CANCELLED, enums.TaskStatus.DONE,
                                            enums.TaskStatus.WAITING_EXTERNAL):
        return None
    return "a task handed to Stage C stays WAITING_EXTERNAL until the founder closes it (DONE or CANCELLED)"


# ---------------------------------------------------------------------------- transport
Transport = Callable[[str, str, bytes | None], tuple[int, bytes, str | None]]


def http_transport(method: str, path: str, body: bytes | None) -> tuple[int, bytes, str | None]:
    """One HTTPS request to the configured Stage C origin: certificate verification on, no redirects, no proxy
    environment, no content encoding, the response size bounded before any byte past it is kept, TIMEOUT_S per
    operation and DEADLINE_S for the whole request (at the deadline the client is closed). Transport errors are
    status 0, never raised."""
    import httpx
    origin, token = stage_c_origin(), _token()
    if origin is None or token is None:
        return 0, b"", None
    headers = {"authorization": f"Bearer {token}", "accept": "application/json", "accept-encoding": "identity"}
    if body is not None:
        headers["content-type"] = "application/json"
    if os.environ.get(ACCESS_ID_ENV) and os.environ.get(ACCESS_SECRET_ENV):
        headers["cf-access-client-id"] = os.environ[ACCESS_ID_ENV]
        headers["cf-access-client-secret"] = os.environ[ACCESS_SECRET_ENV]
    deadline, client = time.monotonic() + DEADLINE_S, None

    def call() -> tuple[int, bytes, str | None]:
        with client.stream(method, origin + path, content=body, headers=headers) as r:
            if r.headers.get("content-encoding", "identity") != "identity":
                return 0, b"", None
            data = b""
            for chunk in r.iter_raw():
                if len(data) + len(chunk) > MAX_RESPONSE_BYTES or time.monotonic() > deadline:
                    return 0, b"", None
                data += chunk
            return r.status_code, data, r.headers.get(MAC_HEADER)
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        client = httpx.Client(trust_env=False, follow_redirects=False, verify=True, timeout=TIMEOUT_S)
        return pool.submit(call).result(timeout=DEADLINE_S)
    except Exception:  # noqa: BLE001 - any transport failure or the deadline is a retryable "unreachable"
        log.warning("stage c handoff transport failed: %s %s", method, path)
        return 0, b"", None
    finally:
        if client is not None:
            client.close()          # also aborts a request still running past the deadline
        pool.shutdown(wait=False)


def _verified(method: str, path: str, status: int, request: bytes | None, body: bytes, sig: str | None) -> dict | None:
    """The reply JSON when its MAC proves it answers exactly this request with exactly this status."""
    if (not sig or len(body) > MAX_RESPONSE_BYTES
            or not hmac.compare_digest(sig, mac(method, path, status, request, body))):
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


# ---------------------------------------------------------------------------- sync (production worker tick)
def _locked(db: Session, task_id: int) -> models.Task | None:
    return db.scalar(select(models.Task).where(models.Task.id == task_id).with_for_update()
                     .execution_options(populate_existing=True))


def _due(remote: dict, now: datetime) -> bool:
    at = _utc(remote.get("next_attempt_at"))
    return at is None or at <= now


def _backoff(failures: int) -> timedelta:
    return min(timedelta(seconds=30 * 2 ** min(max(failures - 1, 0), 10)), MAX_BACKOFF)   # exponent capped


def sync(db: Session, transport: Transport | None = None, *, paused: bool = False,
         now: datetime | None = None) -> dict:
    """Deterministic, model-free, bounded: at most REQUESTS_PER_TICK work items, renewing polls first (a lease must not
    starve behind deliveries), then activations, then deliveries. Only tasks still waiting on Stage C are read. Each
    item re-checks pause and its release under its own row lock; no lock or transaction is held across a request."""
    if not sender_enabled():
        return {"handoff": "disabled"}
    if _signing_key() is None:   # only a process holding the release key sends anything: say so on the record
        for task in db.scalars(select(models.Task).where(
                models.Task.status == enums.TaskStatus.WAITING_EXTERNAL,
                models.Task.context["remote_stage_c"]["id"].as_string().is_not(None))):
            if released(task) and _remote(task).get("last_error_code") != "SIGNING_KEY_MISSING":
                _set_remote(task, last_error_code="SIGNING_KEY_MISSING")
        db.commit()
        return {"handoff": "no_signing_key"}
    transport = transport or http_transport
    rows = db.execute(select(models.Task.id, models.Task.status, models.Task.context).where(
        models.Task.status.in_((enums.TaskStatus.WAITING_EXTERNAL, enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED)),
        models.Task.context["remote_stage_c"]["id"].as_string().is_not(None)).order_by(models.Task.id)).all()
    db.commit()  # end the read transaction before any network call
    at = _now(now)
    ends, polls, activations, deliveries = [], [], [], []
    for task_id, status, ctx in rows:
        remote = ctx.get("remote_stage_c") if isinstance(ctx, dict) else None
        if not isinstance(remote, dict) or remote.get("origin") is not None:
            continue
        if status != enums.TaskStatus.WAITING_EXTERNAL:
            # Closed by the founder: Stage C may hold an import of it; end its lease once (signed), then nothing.
            # Its own schedule (end_next_at): the poll schedule never delays it, failures back off.
            if (remote.get("delivery") in ("IMPORTED", "DELIVERED") and not remote.get("ended")
                    and _due({"next_attempt_at": remote.get("end_next_at")}, at)):
                ends.append(task_id)
            continue
        if not _due(remote, at):
            continue
        if remote.get("delivery") == "DELIVERED":
            polls.append((remote.get("last_attempt_at") or "", task_id))
        elif remote.get("delivery") == "IMPORTED" and not paused:
            activations.append(task_id)
        elif remote.get("delivery") == "PENDING" and not paused:
            deliveries.append(task_id)
    work = [("end", i) for i in ends] + [("poll", i) for _, i in sorted(polls)] + \
           [("activate", i) for i in activations] + [("deliver", i) for i in deliveries]
    done = []
    for kind, task_id in work[:REQUESTS_PER_TICK]:
        try:
            done.append({"end": _end, "poll": _poll, "activate": _activate, "deliver": _deliver}[kind](
                db, task_id, transport, now))
        except Exception:  # noqa: BLE001 - one bad row must not stop the others or the worker tick
            db.rollback()
            log.exception("stage c handoff %s failed for task id %s", kind, task_id)
            done.append({"task_id": task_id, "kind": kind, "outcome": "ERROR"})
    return {"handoff": "enabled", "requests": done}


def _reserve(task: models.Task, now: datetime) -> str:
    """Reserve one request on the record (caller holds the lock, commits): its reply is applied only while the record
    still names this attempt in the same phase, so a late reply never moves the handoff backwards."""
    token = uuid.uuid4().hex
    _set_remote(task, attempt=token, next_attempt_at=(now + timedelta(seconds=DEADLINE_S + 30)).isoformat())
    return token


def _reclaim(db: Session, task_id: int, token: str, phase: str) -> tuple[models.Task | None, dict | None]:
    task = _locked(db, task_id)
    remote = _remote(task) if task is not None else None
    if (remote is None or remote.get("attempt") != token or remote.get("delivery") != phase
            or task.status != enums.TaskStatus.WAITING_EXTERNAL):
        db.commit()
        return None, None
    return task, remote


def _fail(db, task, remote, code: str, *, hard: bool, now: datetime, delivery: bool, retry: str = "PENDING") -> dict:
    attempts = int(remote.get("attempts") or 0) + 1 if delivery else int(remote.get("attempts") or 0)
    polls = int(remote.get("poll_failures") or 0) + (0 if delivery else 1)
    state = remote.get("delivery")
    if delivery:
        state = "REFUSED" if hard else ("SUSPENDED" if attempts >= MAX_DELIVERY_FAILURES else retry)
    _set_remote(task, delivery=state, attempts=attempts, poll_failures=polls, last_error_code=code, attempt=None,
                last_attempt_at=now.isoformat(), next_attempt_at=(now + _backoff(attempts if delivery else polls)).isoformat())
    if delivery:
        audit.record(db, actor="company-worker", action="handoff.delivery_failed", entity_type="task",
                     entity_key=task.key, task_id=task.id,
                     after={"id": remote.get("id"), "code": code, "delivery": state, "attempts": attempts})
    db.commit()
    return {"task": task.key, "kind": "deliver" if delivery else "poll", "outcome": code}


def _refusal(method: str, path: str, status: int, request: bytes | None, body: bytes, sig: str | None) -> str | None:
    """A hard refusal only when Stage C itself said so: a MAC-verified error reply with a HARD_STOP status. An
    unauthenticated status (a proxy, an attacker on the path) is always a retryable failure."""
    data = _verified(method, path, status, request, body, sig) if status in HARD_STOP else None
    code = data.get("error") if data else None
    return code if isinstance(code, str) and re.fullmatch(_CODE, code) else None


def _deliver(db: Session, task_id: int, transport: Transport, now: datetime | None) -> dict:
    task = _locked(db, task_id)
    remote = _remote(task) if task is not None else None
    at = _now(now)
    if remote is None or remote.get("delivery") != "PENDING" or not _due(remote, at):
        db.commit()
        return {"task_id": task_id, "kind": "deliver", "outcome": "SKIPPED"}
    denial = delivery_denial(db, task, at)
    if denial == "PAUSED":
        db.commit()
        return {"task": task.key, "kind": "deliver", "outcome": "PAUSED"}
    if denial:
        return _fail(db, task, remote, denial, hard=True, now=at, delivery=True)
    entry, hid, sha, by = _release_entry(db, task, remote), remote["id"], remote["payload_sha256"], remote["released_by"]
    body = canonical({**remote["packet"], "release": {"released_by": by, "audit_id": entry.id, "signature": sign(
        "import", id=hid, payload_sha256=sha, released_by=by, audit_id=entry.id)}})
    token = _reserve(task, at)
    db.commit()   # release the row lock before the network call
    path = API_PREFIX + hid
    status, reply, sig = transport("PUT", path, body)
    task, remote = _reclaim(db, task_id, token, "PENDING")
    if task is None:
        return {"task_id": task_id, "kind": "deliver", "outcome": "SKIPPED"}
    at = _now(now)
    data = _verified("PUT", path, status, body, reply, sig) if status in (200, 201) else None
    try:
        receipt = Receipt.model_validate(data) if data is not None else None
    except ValidationError:
        receipt = None
    if receipt is None or receipt.id != hid or receipt.payload_sha256 != sha:
        refused = _refusal("PUT", path, status, body, reply, sig)
        code = refused or (("BAD_RESPONSE" if data is not None else "BAD_MAC") if status in (200, 201)
                           else _transport_code(status))
        return _fail(db, task, remote, code, hard=refused is not None, now=at, delivery=True)
    # Phase 1 only: Stage C holds the import as IMPORTED, which can never be authorized or run.
    _set_remote(task, delivery="IMPORTED", remote_task_key=receipt.task_key, attempts=0, attempt=None,
                last_error_code=None, last_attempt_at=at.isoformat(), last_success_at=at.isoformat(),
                next_attempt_at=None)
    audit.record(db, actor="company-worker", action="handoff.delivery", entity_type="task", entity_key=task.key,
                 task_id=task.id, after={"id": hid, "payload_sha256": sha, "remote_task_key": receipt.task_key,
                                         "http": status})
    db.commit()
    return {"task": task.key, "kind": "deliver", "outcome": "IMPORTED"}


def _transport_code(status: int) -> str:
    return "UNREACHABLE" if status == 0 else f"HTTP_{status}"


def _confirmation(hid: str, sha: str, at: datetime, op: str) -> bytes:
    """A signed activation ("activate") or renewal ("renew"), decided at `at`: the signature binds the decision time,
    so a replay of this body never moves the confirmation lease past at + ACTIVATION_LEASE."""
    sent = at.astimezone(timezone.utc).isoformat()
    return canonical({"payload_sha256": sha, "sent_at": sent, "renew": op == "renew", "end": op == "end",
                      "signature": sign(op, id=hid, payload_sha256=sha, sent_at=sent)})


def _activate(db: Session, task_id: int, transport: Transport, now: datetime | None) -> dict:
    """Phase 2: under the task row lock, with the time read then, re-verify the founder release and that agents are
    not paused, sign the activation, release the lock and send it. Its reply is applied only to the same attempt."""
    task = _locked(db, task_id)
    remote = _remote(task) if task is not None else None
    at = _now(now)
    if remote is None or remote.get("delivery") != "IMPORTED" or not _due(remote, at):
        db.commit()
        return {"task_id": task_id, "kind": "activate", "outcome": "SKIPPED"}
    denial = delivery_denial(db, task, at)
    if denial == "PAUSED":
        db.commit()
        return {"task": task.key, "kind": "activate", "outcome": "PAUSED"}
    if denial:
        return _fail(db, task, remote, denial, hard=True, now=at, delivery=True)
    hid, sha = remote["id"], remote["payload_sha256"]
    body = _confirmation(hid, sha, at, "activate")
    token = _reserve(task, at)
    db.commit()   # release the row lock before the network call
    path = f"{API_PREFIX}{hid}/activate"
    status, reply, sig = transport("POST", path, body)
    task, remote = _reclaim(db, task_id, token, "IMPORTED")
    if task is None:
        return {"task_id": task_id, "kind": "activate", "outcome": "SKIPPED"}
    at = _now(now)
    data = _verified("POST", path, status, body, reply, sig) if status == 200 else None
    try:
        ack = ActivationAck.model_validate(data) if data is not None else None
    except ValidationError:
        ack = None
    if ack is None or ack.id != hid or ack.task_key != remote.get("remote_task_key"):
        refused = _refusal("POST", path, status, body, reply, sig)
        code = refused or (("BAD_RESPONSE" if data is not None else "BAD_MAC") if status == 200
                           else _transport_code(status))
        return _fail(db, task, remote, code, hard=refused is not None, now=at, delivery=True, retry="IMPORTED")
    _set_remote(task, delivery="DELIVERED", attempts=0, attempt=None, last_error_code=None,
                last_attempt_at=at.isoformat(), last_success_at=at.isoformat(), next_attempt_at=None)
    audit.record(db, actor="company-worker", action="handoff.activation", entity_type="task", entity_key=task.key,
                 task_id=task.id, after={"id": hid, "payload_sha256": sha, "remote_task_key": ack.task_key})
    db.commit()
    return {"task": task.key, "kind": "activate", "outcome": "ACTIVATED"}


def _end(db: Session, task_id: int, transport: Transport, now: datetime | None) -> dict:
    """The founder closed a released task (DONE or CANCELLED): send one signed lease end, so Stage C refuses every
    grant, claim and running step for the import now instead of when the last lease runs out. Retried with back-off
    until Stage C acknowledges it; the acknowledgement only stops the retries (Stage C's own record decides)."""
    task = _locked(db, task_id)
    remote = _remote(task) if task is not None else None
    at = _now(now)
    if (remote is None or task.status == enums.TaskStatus.WAITING_EXTERNAL or remote.get("ended")
            or remote.get("delivery") not in ("IMPORTED", "DELIVERED")
            or not _due({"next_attempt_at": remote.get("end_next_at")}, at)):
        db.commit()
        return {"task_id": task_id, "kind": "end", "outcome": "SKIPPED"}
    hid, sha = remote["id"], remote["payload_sha256"]
    body = _confirmation(hid, sha, at, "end")
    token = uuid.uuid4().hex
    _set_remote(task, attempt=token, end_next_at=(at + timedelta(seconds=DEADLINE_S + 30)).isoformat())
    db.commit()
    path = f"{API_PREFIX}{hid}/activate"
    status, reply, sig = transport("POST", path, body)
    task = _locked(db, task_id)
    remote = _remote(task) if task is not None else None
    if remote is None or remote.get("attempt") != token:
        db.commit()
        return {"task_id": task_id, "kind": "end", "outcome": "SKIPPED"}
    at = _now(now)
    data = _verified("POST", path, status, body, reply, sig) if status == 200 else None
    try:
        ack = ActivationAck.model_validate(data) if data is not None else None
    except ValidationError:
        ack = None
    if ack is None or ack.id != hid or ack.activation != "ENDED":
        failures = int(remote.get("end_failures") or 0) + 1
        code = _transport_code(status) if status != 200 else "BAD_MAC"
        _set_remote(task, attempt=None, end_failures=failures, last_error_code=code, last_attempt_at=at.isoformat(),
                    end_next_at=(at + _backoff(failures)).isoformat())
        db.commit()
        return {"task": task.key, "kind": "end", "outcome": code}
    _set_remote(task, ended=True, attempt=None, last_error_code=None, last_attempt_at=at.isoformat(),
                end_next_at=None)
    audit.record(db, actor="company-worker", action="handoff.end", entity_type="task", entity_key=task.key,
                 task_id=task.id, after={"id": hid, "status": task.status.value})
    db.commit()
    return {"task": task.key, "kind": "end", "outcome": "ENDED"}


def _poll(db: Session, task_id: int, transport: Transport, now: datetime | None) -> dict:
    """Renew the confirmation lease (signed, only while renewal_denial finds nothing, checked under the task lock
    with the time read then), then read the report. A failed renewal only lets the lease run out (fail closed)."""
    task = _locked(db, task_id)
    remote = _remote(task) if task is not None else None
    at = _now(now)
    if remote is None or remote.get("delivery") != "DELIVERED" or not _due(remote, at) \
            or task.status != enums.TaskStatus.WAITING_EXTERNAL:
        db.commit()
        return {"task_id": task_id, "kind": "poll", "outcome": "SKIPPED"}
    hid, sha = remote["id"], remote["payload_sha256"]
    renewal = _confirmation(hid, sha, at, "renew") if renewal_denial(db, task) is None else None
    token = _reserve(task, at)
    db.commit()
    if renewal is not None:
        transport("POST", f"{API_PREFIX}{hid}/activate", renewal)
    path = API_PREFIX + hid
    status, reply, sig = transport("GET", path, None)
    task, remote = _reclaim(db, task_id, token, "DELIVERED")
    if task is None:
        return {"task_id": task_id, "kind": "poll", "outcome": "SKIPPED"}
    at = _now(now)
    if status != 200:
        return _fail(db, task, remote, _transport_code(status), hard=False, now=at, delivery=False)
    data = _verified("GET", path, status, None, reply, sig)
    if data is None:
        return _fail(db, task, remote, "BAD_MAC", hard=False, now=at, delivery=False)
    try:
        snap = Snapshot.model_validate(data)
    except ValidationError:
        return _fail(db, task, remote, "BAD_RESPONSE", hard=False, now=at, delivery=False)
    if (snap.id != hid or snap.payload_sha256 != sha or snap.task_key != remote.get("remote_task_key")
            or (snap.task is not None and snap.task.pr is not None and snap.task.ci is not None
                and snap.task.ci.state == "SUCCESS" and snap.task.ci.sha != snap.task.pr.head_sha)):
        return _fail(db, task, remote, "BINDING_MISMATCH", hard=False, now=at, delivery=False)
    return _observe(db, task, snap, at)


def _observe(db, task, snap: Snapshot, now: datetime) -> dict:
    """Store the newest report for the Desk. A report is newer only by its own generation time (recent, and later
    than the one stored); it is shown, never acted on."""
    stored = (task.artifacts or {}).get("remote_stage_c") if isinstance(task.artifacts, dict) else None
    stored = stored if isinstance(stored, dict) else {}
    fresh = {"attempt": None, "last_attempt_at": now.isoformat(), "poll_failures": 0, "last_error_code": None,
             "next_attempt_at": (now + POLL_EVERY).isoformat()}
    generated, last = _utc(snap.generated_at), _utc(stored.get("generated_at"))
    if (generated is None or generated > now + CLOCK_SKEW or now - generated > STALE_AFTER
            or (last is not None and generated <= last)):
        _set_remote(task, **{**fresh, "last_error_code": "STALE_REPORT"})
        db.commit()
        return {"task": task.key, "kind": "poll", "outcome": "STALE"}
    _set_remote(task, **fresh, last_success_at=now.isoformat())
    dumped = snap.model_dump(mode="json")
    changed = {k: v for k, v in dumped.items() if k != "generated_at"} != {
        k: v for k, v in (stored.get("snapshot") or {}).items() if k != "generated_at"}
    task.artifacts = {**(task.artifacts or {}), "remote_stage_c": {
        "observed_at": now.isoformat(), "generated_at": generated.isoformat(), "snapshot": dumped}}
    if changed:
        audit.record(db, actor="company-worker", action="handoff.observed", entity_type="task", entity_key=task.key,
                     task_id=task.id, after={"id": snap.id, "remote_task_key": snap.task_key,
                                             "remote_status": snap.task.status.value if snap.task else None,
                                             "stage": snap.task.stage if snap.task else None})
    db.commit()
    return {"task": task.key, "kind": "poll", "outcome": "OBSERVED" if changed else "UNCHANGED"}


# ---------------------------------------------------------------------------- Desk read model (production)
def desk_view(task: models.Task, now: datetime | None = None) -> dict | None:
    """Allowlisted handoff state for the Desk. The snapshot is what Stage C reported (validated, authenticated), not a
    production fact; without a successful read in STALE_AFTER the state is UNKNOWN, never success."""
    remote = _remote(task)
    if remote is None:
        return None
    now = now or datetime.now(timezone.utc)
    stored = (task.artifacts or {}).get("remote_stage_c") if isinstance(task.artifacts, dict) else None
    stored = stored if isinstance(stored, dict) else {}
    generated = _utc(stored.get("generated_at"))
    fresh = (stored.get("snapshot") is not None and generated is not None
             and timedelta(seconds=-60) <= now - generated <= STALE_AFTER)
    return {"id": remote.get("id"), "payload_sha256": remote.get("payload_sha256"),
            "delivery": remote.get("delivery"), "remote_task_key": remote.get("remote_task_key"),
            "released_at": remote.get("released_at"), "expires_at": remote.get("expires_at"),
            "last_error_code": remote.get("last_error_code"), "last_success_at": remote.get("last_success_at"),
            "freshness": "FRESH" if fresh else "UNKNOWN", "source": "Stage C reported",
            "observed_at": stored.get("observed_at"), "snapshot": stored.get("snapshot")}


def desk_list(db: Session, now: datetime | None = None) -> list[dict]:
    tasks = db.scalars(select(models.Task).where(
        models.Task.context["remote_stage_c"]["id"].as_string().is_not(None))
        .order_by(models.Task.updated_at.desc(), models.Task.id.desc()).limit(50)).all()
    return [{"key": t.key, "title": redact(t.title or "")[:200], "status": t.status.value, "handoff": view}
            for t in tasks if (view := desk_view(t, now)) is not None]


# =========================================================================== Stage C (receiver)
def _row(db: Session, hid: str, lock: bool = False) -> models.ControlState | None:
    stmt = select(models.ControlState).where(models.ControlState.key == KEY_PREFIX + hid)
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt.execution_options(populate_existing=True))


def _receipt(db: Session, hid: str, value: dict) -> dict:
    task = db.scalar(select(models.Task).where(models.Task.key == value.get("task_key")))
    return {"version": VERSION, "id": hid, "payload_sha256": value.get("payload_sha256"),
            "task_key": value.get("task_key"), "status": task.status.value if task else None}


def import_packet(db: Session, hid: str, raw, now: datetime | None = None, _retried: bool = False) -> tuple[int, dict]:
    """Idempotent import of one signed, immutable packet: 201 created, 200 identical replay. One import per
    production task (its origin row, locked first, names the one handoff id it may have). The import, its task, its
    durable task mark and the audit commit together. The task is stored without `autonomous` (class D)."""
    from app import stage_c_worker
    try:
        packet = Packet.model_validate(raw)
    except ValidationError:
        raise HandoffError(422, "MALFORMED")
    issued, expires = _utc(packet.issued_at), _utc(packet.expires_at)
    if (packet.id != hid or digest(raw) != packet.payload_sha256 or issued is None or expires is None
            or not timedelta(0) < expires - issued <= MAX_TTL
            or packet.task.title != " ".join(packet.task.title.split())):   # stored as sent: the grant re-digests it
        raise HandoffError(422, "MALFORMED")
    # The bearer only admits the caller; the founder's release is proven by production's release-key signature over
    # this digest, the founder's identity and production's release audit row. Without it nothing is imported.
    rel = packet.release
    if not approval_identity.is_founder_id(rel.released_by) or not signed_by_production(
            rel.signature, "import", id=hid, payload_sha256=packet.payload_sha256, released_by=rel.released_by,
            audit_id=rel.audit_id):
        raise HandoffError(403, "RELEASE_UNVERIFIED")
    if packet.risk != "LOW" or packet.kind != "code_change":
        raise HandoffError(422, "NOT_ELIGIBLE")
    origin = _locked_state(db, ORIGIN_PREFIX + packet.origin_task_key)
    taken = (origin.value or {}).get("id") if isinstance(origin.value, dict) else None
    if taken not in (None, hid):
        raise HandoffError(409, "ORIGIN_ALREADY_IMPORTED")
    row = _row(db, hid, lock=True)
    if row is not None:
        value = row.value if isinstance(row.value, dict) else {}
        if value.get("payload_sha256") != packet.payload_sha256 or not value.get("task_key"):
            raise HandoffError(409, "PAYLOAD_CONFLICT")
        db.commit()
        return 200, _receipt(db, hid, value)   # a replay reports, never requeues or touches the task
    now = _now(now)
    if issued > now + CLOCK_SKEW:
        raise HandoffError(422, "MALFORMED")
    if now >= expires:
        raise HandoffError(410, "EXPIRED")
    scope = {"paths": list(packet.task.paths)}
    if stage_c_worker.scope_refused(scope, set(stage_c_worker.task_paths())):
        raise HandoffError(422, "SCOPE_REFUSED")
    project = db.scalar(select(models.Project).where(models.Project.key == "company-os"))
    agent = db.scalar(select(models.Agent).where(models.Agent.key == "developer"))
    if project is None or agent is None:
        raise HandoffError(409, "RECEIVER_NOT_CONFIGURED")
    # The envelope is every digested field but the task text, exactly as sent: with the imported task's own text it
    # re-derives payload_sha256 (_content_denial), so a grant never covers text the founder did not release.
    envelope = {k: v for k, v in raw.items() if k not in ("task", "payload_sha256", "release")}
    title = packet.task.title
    task = models.Task(
        title=title, description=title,   # the private title also lives in a privacy-scanned field
        objective=packet.task.objective, success_criteria=packet.task.success_criteria,
        status=enums.TaskStatus.BACKLOG, risk_level=enums.RiskLevel.LOW, approval_required=False,
        assigned_agent_id=agent.id, project_id=project.id, created_by=SERVICE,
        dedupe_key=f"handoff:production:{hid}",
        context={"write": True, "stage_c": scope,
                 "remote_stage_c": {"id": hid, "origin": "production", "origin_task_key": packet.origin_task_key,
                                    "payload_sha256": packet.payload_sha256}})
    try:
        keys.add_with_key(db, task, "TASK")
    except keys.DuplicateOpenWork:
        db.rollback()
        raise HandoffError(409, "PAYLOAD_CONFLICT")
    value = {"origin": "production", "origin_task_key": packet.origin_task_key,
             "payload_sha256": packet.payload_sha256, "task_key": task.key, "project_id": project.id,
             "expires_at": expires.isoformat(), "first_authorized_at": None, "released_by": rel.released_by,
             "release_audit_id": rel.audit_id, "envelope": envelope,
             "state": "IMPORTED"}   # never runnable until production's signed activation
    db.add(models.ControlState(key=KEY_PREFIX + hid, value=value, updated_by=SERVICE))
    db.add(models.ControlState(key=TASK_PREFIX + task.key, value={"id": hid}, updated_by=SERVICE))
    origin.value = {"id": hid}
    audit.record(db, actor=SERVICE, action="task.create", entity_type="task", entity_key=task.key,
                 reason="stage c handoff import", task_id=task.id,
                 after={"status": task.status.value, "handoff_id": hid})
    audit.record(db, actor=SERVICE, action="handoff.import", entity_type="control_state",
                 entity_key=KEY_PREFIX + hid, task_id=task.id,
                 after={"id": hid, "payload_sha256": packet.payload_sha256, "task_key": task.key,
                        "origin_task_key": packet.origin_task_key, "released_by": rel.released_by,
                        "release_audit_id": rel.audit_id})
    try:
        db.commit()
    except IntegrityError:   # a concurrent delivery of the same id won (same primary key): answer from it, once
        db.rollback()
        if _retried:
            raise HandoffError(409, "PAYLOAD_CONFLICT")
        return import_packet(db, hid, raw, None, _retried=True)
    return 201, _receipt(db, hid, value)


def _locked_state(db: Session, key: str) -> models.ControlState:
    """A ControlState row, locked, created empty first if absent (a concurrent creator wins; this one then waits)."""
    stmt = select(models.ControlState).where(models.ControlState.key == key).with_for_update() \
        .execution_options(populate_existing=True)
    row = db.scalar(stmt)
    if row is None:
        try:
            with db.begin_nested():
                db.add(models.ControlState(key=key, value={}, updated_by=SERVICE))
        except IntegrityError:
            pass
        row = db.scalar(stmt)
    if row is None:
        raise HandoffError(409, "PAYLOAD_CONFLICT")
    return row


def _lease(value: dict, at: datetime) -> str:
    """The confirmation lease after a signed (re)activation decided at production time `at`: ACTIVATION_LEASE from it,
    never shorter than a lease already granted. A function of the signed `at` alone, so replaying the same request
    never extends it (activate_import refuses an `at` beyond CLOCK_SKEW ahead of this clock)."""
    leases = [t for t in (at + ACTIVATION_LEASE, _utc(value.get("confirmed_until"))) if t]
    return max(leases).isoformat()


def confirmed(hv: dict, now: datetime) -> bool:
    """Production's activation confirmation of this import is live (ACTIVATION_LEASE)."""
    until = _utc(hv.get("confirmed_until"))
    return until is not None and now < until


def activate_import(db: Session, hid: str, sha: str, now: datetime | None = None, sent_at=None,
                    signature: str | None = None, renew: bool = False, end: bool = False) -> dict:
    """Phase 2 (activate), a renewal (`renew`) or the lease end (`end`: the founder closed the production task), each
    only with production's signature over that operation, the digest and its decision time. Locks task -> handoff
    row, then reads the time: a first activation needs an imported, unexpired, open import; a renewal needs one
    already activated; an end sets the lease to now for good (idempotent: nothing is confirmed after it). Every other
    confirmation extends the lease (_lease); nothing is read or written before the signature and clock-skew checks."""
    op = "end" if end else "renew" if renew else "activate"
    at = _utc(sent_at)
    if at is None or not signed_by_production(signature, op, id=hid, payload_sha256=sha, sent_at=at.isoformat()):
        raise HandoffError(403, "ACTIVATION_UNVERIFIED")
    if at > _now(now) + CLOCK_SKEW:
        raise HandoffError(400, "CLOCK_SKEW")   # retryable (not a HARD_STOP): production's next tick re-dates it
    peek = _row(db, hid)
    task_key = peek.value.get("task_key") if peek is not None and isinstance(peek.value, dict) else None
    task = db.scalar(select(models.Task).where(models.Task.key == task_key).with_for_update()
                     .execution_options(populate_existing=True)) if task_key else None
    row = _row(db, hid, lock=True)
    now = _now(now)
    value = dict(row.value) if row is not None and isinstance(row.value, dict) else None
    if value is None:
        raise HandoffError(404, "NOT_FOUND")
    if value.get("payload_sha256") != sha:
        raise HandoffError(409, "PAYLOAD_CONFLICT")
    if task is None or value.get("task_key") != task_key:
        raise HandoffError(409, "NOT_IMPORTED")
    if end:
        if not value.get("ended_at"):
            row.value = {**value, "ended_at": now.isoformat(), "confirmed_until": now.isoformat()}
            audit.record(db, actor=SERVICE, action="handoff.end", entity_type="control_state",
                         entity_key=KEY_PREFIX + hid, task_id=task.id, after={"id": hid, "task_key": task.key})
        db.commit()
        return {"id": hid, "activation": "ENDED", "task_key": task.key}
    if value.get("ended_at"):
        raise HandoffError(410, "ENDED")   # production closed it: no activation or renewal is ever accepted again
    if task.status in CLOSED:
        raise HandoffError(410, "CLOSED")
    if value.get("state") == "ACTIVATED":
        lease = _lease(value, at)
        if lease != value.get("confirmed_until"):
            row.value = {**value, "confirmed_until": lease}
        db.commit()
        return {"id": hid, "activation": "ACTIVATED", "task_key": task.key}
    if renew:
        raise HandoffError(409, "NOT_ACTIVATED")   # a renewal never performs the first activation
    expires = _utc(value.get("expires_at"))
    if expires is None or now >= expires:
        raise HandoffError(410, "EXPIRED")
    row.value = {**value, "state": "ACTIVATED", "activated_at": now.isoformat(), "confirmed_until": _lease(value, at)}
    audit.record(db, actor=SERVICE, action="handoff.activate", entity_type="control_state",
                 entity_key=KEY_PREFIX + hid, task_id=task.id, after={"id": hid, "payload_sha256": sha,
                                                                      "task_key": task.key})
    db.commit()
    return {"id": hid, "activation": "ACTIVATED", "task_key": task.key}


def _grant_view(db: Session, task: models.Task | None, hid: str, now: datetime) -> dict:
    row = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    if task is None or value.get("task_key") != task.key or value.get("handoff_id") != hid:
        return {"status": "NONE", "source_sha": None, "expires_at": None}
    denial = control._authorization_denial(db, row, task.key, value.get("source_sha") or "", now) \
        or grant_denial(db, task, value, now)
    status = {None: "ACTIVE", "stage_c_authorization_consumed": "CONSUMED",
              "stage_c_authorization_expired": "EXPIRED"}.get(denial, "INVALID")
    sha = value.get("source_sha")
    return {"status": status, "source_sha": sha if isinstance(sha, str) and re.fullmatch(_SHA40[1:-1], sha) else None,
            "expires_at": _utc(value.get("expires_at")).isoformat() if _utc(value.get("expires_at")) else None}


def snapshot(db: Session, hid: str, now: datetime | None = None) -> dict:
    """The bounded, task-specific read for production. Read-only: no row is written."""
    from app import stage_c_state, worker
    # One snapshot of committed state for the whole report: on PostgreSQL a REPEATABLE READ transaction.
    db.rollback()
    if db.get_bind().dialect.name == "postgresql":
        db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
    row = _row(db, hid)
    if row is None:
        raise HandoffError(404, "NOT_FOUND")
    value = row.value if isinstance(row.value, dict) else {}
    now = _now(now)   # after the first read of the snapshot: the report is never dated before what it shows
    task_key = value.get("task_key")
    task = db.scalar(select(models.Task).where(models.Task.key == task_key)) if task_key else None
    projection = None
    if task is not None:
        runs = list(db.scalars(select(models.AgentRun).where(models.AgentRun.task_id == task.id)
                               .order_by(models.AgentRun.id.desc()).limit(50)))
        p = stage_c_state._task(db, task, runs)
        projection = {k: p[k] for k in ("status", "stage", "test_verdict", "reviewer_verdict", "tested_fingerprint",
                                        "reviewed_fingerprint", "fingerprint_match", "pr", "ci", "failure_category",
                                        "needs_founder", "history")}
    try:
        state = worker.worker_state(db)
    except Exception:  # noqa: BLE001 - unknown runtime is null, never a guess
        state = {}
    runtime = state.get("runtime") or {}
    flag = (state.get("autonomy") or {}).get("code_write_flag")
    return {"version": VERSION, "id": hid, "payload_sha256": value.get("payload_sha256"),
            "task_key": task_key, "generated_at": now.isoformat(),
            "runtime": {"api_sha": stage_c_state._sha(os.environ.get("COMPANY_OS_GIT_SHA")),
                        "worker_sha": stage_c_state._sha(runtime.get("git_sha")),
                        "write_enabled": flag if isinstance(flag, bool) else None},
            "authorization": _grant_view(db, task, hid, now), "task": projection,
            "activation": value.get("state") if value.get("state") in ("IMPORTED", "ACTIVATED") else None}


# ---------------------------------------------------------------------------- Stage C grant binding
IMPORT_CONTEXT = {"write", "stage_c", "remote_stage_c", "improvement"}
_GRANT_FIELDS = ("task_key", "source_sha", "issued_at", "expires_at", "issued_by", "handoff_id", "payload_sha256")


def import_record(db: Session, task) -> tuple[str, dict] | None:
    """The durable import record of a Stage C task (its handoff-task mark, then the handoff row), or None for a
    native task. Never the mutable context: a task whose context names an import but has no mark, or whose mark
    disagrees with its context, is still an import, with an invalid record (every grant is then denied)."""
    mark = db.get(models.ControlState, TASK_PREFIX + task.key) if getattr(task, "key", None) else None
    hid = mark.value.get("id") if mark is not None and isinstance(mark.value, dict) else None
    ctx = task.context if isinstance(task.context, dict) else {}
    ref = ctx.get("remote_stage_c")
    claimed = isinstance(ref, dict) and ref.get("origin") == "production"
    if hid is None:
        return ("", {}) if claimed else None
    row = _row(db, str(hid))
    hv = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
    if (hv.get("task_key") != task.key or not claimed or ref.get("id") != hid
            or ref.get("payload_sha256") != hv.get("payload_sha256")):
        return str(hid), {}
    return str(hid), hv


def imported(db: Session, task) -> bool:
    return import_record(db, task) is not None


def import_view(db: Session, task) -> dict | None:
    """Stage C's own Desk: the binding the founder's coding approval must name for an imported task (id, digest) and
    whether production activated it. None for a native task."""
    rec = import_record(db, task)
    if rec is None:
        return None
    hid, hv = rec
    return {"id": hid or None, "payload_sha256": hv.get("payload_sha256"),
            "origin_task_key": hv.get("origin_task_key"),
            "activation": hv.get("state") if hv.get("state") in ("IMPORTED", "ACTIVATED") else None}


def _content_denial(db: Session, task, hv: dict) -> bool:
    """The imported task no longer is what the founder released: its title (and description), objective, success
    criteria and write scope re-digested with the import's envelope must give the packet digest, and it must still be
    ungated LOW-risk developer code work in the receiving project with no read-only context added (what the packet
    declared). Fail closed: an import without an envelope is drifted."""
    ctx = task.context if isinstance(task.context, dict) else {}
    scope, envelope = ctx.get("stage_c"), hv.get("envelope")
    # The context the review contract reads (stage_c_runner._review_contract: autonomous, write, repository, branch,
    # stage_c) is exactly what the import wrote; only the pipeline's own record (improvement) may be added.
    if (not isinstance(scope, dict) or not isinstance(envelope, dict) or set(scope) != {"paths"}
            or not set(ctx) <= IMPORT_CONTEXT or task.goal_id is not None or task.business_unit_id is not None):
        return True
    text = {"title": task.title, "objective": task.objective, "success_criteria": task.success_criteria,
            "paths": scope.get("paths")}
    agent = db.get(models.Agent, task.assigned_agent_id) if task.assigned_agent_id else None
    return (digest({**envelope, "task": text}) != hv.get("payload_sha256") or task.description != task.title
            or task.risk_level != enums.RiskLevel.LOW or task.approval_required or ctx.get("write") is not True
            or agent is None or agent.key != "developer" or task.project_id != hv.get("project_id"))


def _import_denial(db: Session, task, hv: dict, now: datetime) -> str | None:
    """Class C, shared by every grant, claim and admission of an import: the receiver on, the record intact, the
    content as released, the task open, production's activation and its confirmation lease live."""
    if not receiver_enabled():
        return "stage_c_handoff_receiver_off"
    if not hv:
        return "stage_c_handoff_authorization_mismatch"
    if _content_denial(db, task, hv):
        return "stage_c_handoff_content_changed"
    if task.status in CLOSED:
        return "stage_c_handoff_closed"
    if hv.get("state") != "ACTIVATED":
        return "stage_c_handoff_not_activated"
    if hv.get("ended_at"):
        return "stage_c_handoff_unconfirmed"
    if not confirmed(hv, now):
        return "stage_c_handoff_unconfirmed"
    return None


def run_denial(db: Session, task) -> str | None:
    """For a run already going (stage_c_worker owns()): an import stops when the receiver is off, its record is
    broken, its content drifted, or production's confirmation lease ended (the founder closed the production task,
    or production stopped confirming). None for a native task."""
    rec = import_record(db, task)
    if rec is None:
        return None
    if not receiver_enabled():
        return "stage_c_handoff_receiver_off"
    if not rec[1] or _content_denial(db, task, rec[1]):
        return "stage_c_handoff_content_changed"
    return None if confirmed(rec[1], _now(None)) else "stage_c_handoff_unconfirmed"


def runnable_import(db: Session, task, now: datetime | None = None) -> bool:
    """The worker's opt-in for an import (stored without `autonomous`): only while _import_denial finds nothing."""
    rec = import_record(db, task)
    return rec is not None and _import_denial(db, task, rec[1], _now(now)) is None


def grant_denial(db: Session, task, value: dict, now: datetime | None = None) -> str | None:
    """An imported task's pilot grant must be issued for exactly this handoff and digest (and its issue audit must
    say so), and _import_denial must find nothing. There is no standing-grant fallback."""
    rec = import_record(db, task)
    if rec is None:
        return None
    hid, hv = rec
    if (not isinstance(value, dict) or not hid or value.get("handoff_id") != hid
            or value.get("payload_sha256") != hv.get("payload_sha256")
            or not control._issue_audited(db, value, fields=_GRANT_FIELDS)):
        return "stage_c_handoff_authorization_mismatch"
    return _import_denial(db, task, hv, _now(now))


def authorization_binding(db: Session, task, handoff_id: str | None, payload_sha256: str | None,
                          now: datetime | None) -> tuple[dict | None, datetime]:
    """Checked by control.authorize_pilot under its task and grant locks: takes the handoff row lock (the last one),
    then reads the decision time, which it returns for the grant. The founder must name this import's id and digest,
    _import_denial must find nothing, and the first authorization must come before the packet expires."""
    rec = import_record(db, task)
    if rec is None:
        if handoff_id or payload_sha256:
            raise ValueError("this task was not handed off; a handoff binding does not apply")
        return None, _now(now)
    hid, record = rec
    if not hid or not record or handoff_id != hid:
        raise ValueError("an imported task's authorization must name its handoff id and payload digest")
    row = _row(db, hid, lock=True)
    now = _now(now)
    hv = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
    if hv.get("payload_sha256") != payload_sha256 or hv.get("task_key") != task.key:
        raise ValueError("the handoff record does not match this task")
    if denial := _import_denial(db, task, hv, now):
        raise ValueError(f"this import cannot be authorized now: {denial}")
    expires = _utc(hv.get("expires_at"))
    if not hv.get("first_authorized_at") and (expires is None or now >= expires):
        raise ValueError("the handoff expired before its first authorization; release a new task on production")
    if not hv.get("first_authorized_at"):
        row.value = {**hv, "first_authorized_at": now.isoformat()}
    return {"handoff_id": handoff_id, "payload_sha256": payload_sha256}, now
