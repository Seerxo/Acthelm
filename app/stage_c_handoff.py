"""B5: production Desk -> isolated Stage C task handoff, the minimal core (artifacts/handoff-design-2026-11-09).

Production releases one stored task to Stage C, Stage C imports it and runs it on its existing pipeline (coder,
independent reviewer, CI), and production reads a bounded status report back for the Desk. Nothing else crosses: no
merge closing. The execution gate is Stage C's own per-task founder authorization (control.authorize_pilot), bound
to the import's id and digest. Three statements are signed by production's release key and nothing else changes
Stage C state: "import" (the packet), "open" (on each status poll while the task is still WAITING_EXTERNAL and its
release stands: Stage C grants and claims only within OPEN_WINDOW of the newest one) and "withdraw" (the founder
closed the production task, DONE or CANCELLED: terminal, Stage C refuses grant, claim and a running step for that
import for good; production retries it until Stage C answers and the Desk says "not confirmed" until then). Off by
default on both sides:

- sender (production):  ENABLE_STAGE_C_HANDOFF=true, STAGE_C_HANDOFF_URL=https://<stage-c host>,
                        COMPANY_API_TOKEN_HANDOFF (>= 32 chars); the worker also holds STAGE_C_HANDOFF_RELEASE_KEY,
                        the Ed25519 private key that signs each release (nothing is sent without it).
                        Production ENABLE_AUTONOMOUS_CODE_WRITE stays false: the sender refuses to run with it on.
- receiver (Stage C):   ENABLE_STAGE_C_HANDOFF_RECEIVER=true, the same token, and STAGE_C_HANDOFF_RELEASE_PUBKEY (the
                        public key only: a receiver process that holds the private key is disabled).
A process with both flags on, a missing/short token or key, or a non-https origin is disabled (fail closed).

Trust, by class:
- A. The bearer only admits a caller to the machine routes (a present Access assertion must verify too) and the
  read-only report. The one Stage C state change, the import, needs production's release-key signature over the
  packet digest, the founder's identity and production's release audit row, so a bearer holder cannot create an
  import. Stage C's replies carry a MAC keyed from the
  shared bearer: it proves transport integrity to a bearer holder, not Stage C's authority, so production derives no
  authority from a reply (a receipt or acknowledgement only advances production's own sending schedule; Stage C's
  grant and claim checks decide, from its own signed records). A reply never hard-stops a delivery unless its error
  body carries that MAC.
- B. Every decision that depends on time or state is made after the row locks are held, with the time read then.
- C. Every grant and claim (and each step of a run) re-checks: receiver on, the import's durable record, its content
  against the released digest, the task still open; the first grant must come before the release expires.
- D. No migration. Imports are stored without `autonomous`, so a previous worker never claims one (not_opted_in);
  this one admits an import only while its durable record allows it (runnable_import).
- E. Only the task's title, objective, success criteria and write paths cross; text a secret scanner would redact is
  refused at release, and no read-only path list is sent.

MERGED, VERIFIED and DONE are three different facts, decided in three places:
- MERGED (Stage C reports it): the founder's merge recorded from GitHub's facts, with its merge commit M, plus main CI
  on M as Stage C read it from GitHub (`merge.main_ci`, bound to M). Stage C never claims VERIFIED: its own host's
  SHAs say nothing about what production runs.
- VERIFIED (production decides it, `production_verification`): a fresh report of MERGED with main CI SUCCESS on M, AND
  production's OWN runtime runs M: the watchdog's fresh API/worker SHAs on the production host and the worker's own
  COMPANY_OS_GIT_SHA (stage_c_worker.live_shas, the same proof Stage C uses for its own deploy), rechecked against the
  API process's COMPANY_OS_GIT_SHA at DONE. Production has no git history, so "runs M" is equality: a later commit
  deployed on top of M does not verify it (fail closed; docs/runbooks/PHASEC_E2E_PILOT.md).
- DONE (the founder alone, POST /tasks/{key}/status): refused unless production VERIFIED it.
Every release, delivery, refusal, observation, import and cancellation is an audit row with ids, digests and codes
only, never packet text.
"""
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import threading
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
REQUEST_NONCE_HEADER = "x-acthelm-handoff-request"   # a fresh nonce per request: a reply MAC answers only that one
_MAC_LABEL = b"acthelm-b5-response-mac-v2"
KEY_PREFIX = "handoff:"              # + handoff id: Stage C's record of one import
ORIGIN_PREFIX = "handoff-origin:"    # + production task key: the one import a production task may have
# First Desk delivery (founder decision, option B): Stage C never publishes an import on its own (no automatic push, PR
# creation or PR close). This module has no publication or cleanup code at all: an import's reviewed and tested change
# ends DELIVERY_READY as one local commit (stage_c_worker); only a separate founder publication grant for exactly that
# commit lets a run publish it through stage_c_runner.publish (privacy scan, PR_OPEN). Automatic publication and PR
# cleanup are R4a-2b (required before R5), with its acceptance criteria (R105_SCOPE_AUDIT.md section 8).
CAPACITY_KEY = "handoff-capacity"   # production: the row every release locks to count live releases atomically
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
CLOCK_SKEW = timedelta(seconds=60)   # a packet or report dated further ahead of the reading clock is refused
# Stage C grants or claims an import only while production said, within this window, that the task is still open
# there: a signed "open" statement rides on every status poll (POLL_EVERY). One timestamp, no state machine.
OPEN_WINDOW = timedelta(minutes=5)
# The merge gate needs more lease life than "current": the GitHub merge call (scripts/merge-pr MERGE_CALL_TIMEOUT, the
# same value) plus the clock skew between Stage C and production plus a margin must still fit inside the lease, so the
# call ends before production could apply a close (OPEN_WINDOW + CLOCK_SKEW after its last "open").
# The last re-check (scripts/merge-pr RECHECK_TIMEOUT) also has to return in time: its answer is at most that old when
# the merge call starts.
MERGE_CALL_TIMEOUT = timedelta(seconds=30)
MERGE_RECHECK_TIMEOUT = timedelta(seconds=20)
MERGE_KILL_GRACE = timedelta(seconds=2)   # timeout -k: a call that ignores TERM is killed this much later
MERGE_LEASE_MARGIN = (CLOCK_SKEW + MERGE_RECHECK_TIMEOUT + MERGE_CALL_TIMEOUT + 2 * MERGE_KILL_GRACE
                      + timedelta(seconds=6))   # 120 s
MERGE_STATE_READ_TIMEOUT = timedelta(seconds=20)   # scripts/merge-pr bounds every PR-state read (timeout -k 2 20)
# Publication of an import (push, then PR creation) starts only with this much lease left: the clock skew, the write's
# own hard bound (the push: stage_c_runner._git's 120 s subprocess timeout; the PR creation: gh_pr_opener's 60 s) and
# a pad. The authority check is the last step before each write, so no probe runs in between; subprocess timeouts kill
# the process (no separate kill grace). A write that starts with this margin ends before production's earliest close.
PUSH_BOUND, PR_CREATE_BOUND = timedelta(seconds=120), timedelta(seconds=60)
PUBLISH_LEASE_MARGIN = {"push": CLOCK_SKEW + PUSH_BOUND + timedelta(seconds=10),        # 190 s
                        "pr": CLOCK_SKEW + PR_CREATE_BOUND + timedelta(seconds=10)}     # 130 s
OPEN_AT_HEADER, OPEN_SIG_HEADER = "x-acthelm-handoff-open-at", "x-acthelm-handoff-open-signature"
# The newest Stage C grant's claim nonce, echoed in the signed "open": production confirms that very grant (claim).
OPEN_NONCE_HEADER = "x-acthelm-handoff-open-nonce"
# Production's answer is sequenced (OPEN_SEQ): an older or replayed answer is refused.
OPEN_SEQ_HEADER = "x-acthelm-handoff-open-seq"
# R4a-2b: production's answer may carry one publication permit (nonce + the commit it covers), committed by production
# before it is signed. Signed only when present, so a statement without a permit is byte-identical to #105's.
OPEN_PUBLISH_HEADER, OPEN_CHANGE_HEADER = "x-acthelm-handoff-open-publish", "x-acthelm-handoff-open-change"
AUTO_PUBLISH_FLAG = "ENABLE_STAGE_C_AUTO_PUBLISH"
# Founder limit: automatic publication stays hard OFF, whatever the .env says, unless this build has the capability to
# discover a publication that completed after its local timeout once the import is withdrawn (cleanup_withdrawn covers
# the delivery-evidence commits). A code constant, never configuration.
WITHDRAWN_PUBLICATION_DISCOVERY = True
AUTO_PUBLISH_REFUSED = ("automatic publication needs the withdrawn-publication discovery capability in this build "
                        "(stage_c_handoff.WITHDRAWN_PUBLICATION_DISCOVERY); it stays off")


def auto_publish_enabled() -> bool:
    """R4a-2b automatic publication and PR cleanup: off unless this host's .env turns it on (both sides: production
    issues permits, Stage C asks for them). Even on, an import is published automatically only when the founder's
    coding grant for it is armed for that (control.authorize_pilot auto_publish) and production commits a permit for
    every GitHub write. Without WITHDRAWN_PUBLICATION_DISCOVERY it is off whatever the environment says."""
    return WITHDRAWN_PUBLICATION_DISCOVERY and os.environ.get(AUTO_PUBLISH_FLAG, "").strip().lower() == "true"
_NONCE = r"^[0-9a-f]{32}$"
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
    """The one configured Stage C origin: https, a host name (never an IP literal), no credentials, path, query or
    fragment."""
    raw = os.environ.get(URL_ENV, "").strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        return None
    if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
            or parts.path not in ("", "/") or parts.query or parts.fragment):
        return None
    try:   # IPv4 or (bracketed) IPv6: refused, a host name only
        ipaddress.ip_address(parts.hostname)
        return None
    except ValueError:
        pass
    return f"https://{parts.hostname}" + (f":{port}" if port else "")


def sender_enabled() -> bool:
    return (_on(SENDER_FLAG) and not _on(RECEIVER_FLAG) and _token() is not None and stage_c_origin() is not None
            and os.environ.get("ENABLE_AUTONOMOUS_CODE_WRITE", "false").lower() != "true")


def access_credentials() -> bool:
    """The sender's Cloudflare Access service-token credentials (the receiver requires its verified assertion on every
    host). The worker reports this in its heartbeat; the release route refuses without it, and nothing is sent."""
    return bool(os.environ.get(ACCESS_ID_ENV) and os.environ.get(ACCESS_SECRET_ENV))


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
    """Production's release signature over one statement ("import", "open" or "withdraw"). Only the worker holds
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


def source_digest(db, task: models.Task) -> str:
    """The production task's own text and gates at release, and its project's configured repository: an edit
    afterwards (the repository included) voids the release."""
    ctx = task.context if isinstance(task.context, dict) else {}
    risk = task.risk_level.value if hasattr(task.risk_level, "value") else task.risk_level
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    return hashlib.sha256(canonical({"title": task.title, "description": task.description,
                                     "objective": task.objective, "success_criteria": task.success_criteria,
                                     "stage_c": ctx.get("stage_c"), "write": ctx.get("write"), "risk": risk,
                                     "repository": ctx.get("repository"), "branch": ctx.get("branch"),
                                     "approval_required": task.approval_required, "project": task.project_id,
                                     "project_repository": project.repository if project is not None else None,
                                     "agent": task.assigned_agent_id})).hexdigest()


def _gate_denial(db: Session, task: models.Task) -> str | None:
    """Production's own admission gate (dispatch.skip_reason: agent enabled, business unit active), for the task's
    current status: a task that gate would hold is never released, nor its release renewed."""
    from app import dispatch
    agent = db.get(models.Agent, task.assigned_agent_id) if task.assigned_agent_id else None
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    unit_id = task.business_unit_id or (project.business_unit_id if project is not None else None)
    unit = db.get(models.BusinessUnit, unit_id) if unit_id is not None else None
    return dispatch.skip_reason(task, agent, unit, [], allowed_statuses=(task.status,))


def _project_refused(project: models.Project | None) -> bool:
    """A source project must be active and configured for the one repository Stage C works on (no project: the
    default company project). Another repository's task with overlapping paths is never sent."""
    from app import repo_guardian
    return project is not None and (project.status != enums.ProjectStatus.ACTIVE
                                    or repo_guardian.repository_name(project.repository) != control.AUTH_REPOSITORY)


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


def request_binding(body: bytes | None, nonce) -> bytes:
    """What a reply MAC is bound to: the request body and the request's own nonce (header). An older reply, even a
    MAC-valid one for the same path and status (a GET has no body), never answers a newer request."""
    return (body or b"") + b"\n" + (nonce if isinstance(nonce, str) else "")[:64].encode()


def _send(transport: "Transport", method: str, path: str, body: bytes | None,
          extra: dict | None = None) -> tuple[int, bytes, str | None, bytes]:
    nonce = uuid.uuid4().hex
    status, reply, sig = transport(method, path, body, {**(extra or {}), REQUEST_NONCE_HEADER: nonce})
    return status, reply, sig, request_binding(body, nonce)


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


class _Grant(_Strict):
    status: Literal["NONE", "ACTIVE", "CONSUMED", "EXPIRED", "INVALID"]
    # When an ACTIVE grant ends, so a reader never shows it as approved past that time (a report can be minutes old).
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


class _PublishRequest(_Strict):
    nonce: str = Field(pattern=_NONCE)
    change: str = Field(pattern=_SHA40)

class _Closure(_Strict):
    """G3 (app/stage_c_close.py): where Stage C's close of this withdrawn import stands, with the facts it recorded."""
    state: Literal["CLOSE_WAITING_RECONCILE", "CLOSE_BLOCKED", "CLOSED"]
    reason: str | None = Field(default=None, pattern=r"^[a-z_]{1,40}$")
    outcome: Literal["DONE", "CANCELLED"] | None = None
    merged: bool | None = None
    merge_commit: str | None = Field(default=None, pattern=_SHA40)
    merge_after_authority: bool = False
    pr_open_at_close: bool | None = None
class _MainCI(_Strict):
    state: Literal["SUCCESS", "FAILURE", "PENDING"]
    sha: str = Field(pattern=_SHA40)


class _Merge(_Strict):
    # What Stage C can know: the founder's recorded merge and main CI on its commit. Never "VERIFIED": that is
    # production's own decision (production_verification). An older peer that still sends it fails validation.
    state: Literal["NOT_OBSERVED", "MERGED"]
    commit: str | None = Field(pattern=_SHA40)
    at: datetime | None
    main_ci: _MainCI | None


class Snapshot(_Strict):
    """Stage C's report for the Desk: display and evidence only. Production never finalizes, grants or closes anything
    from its fields; it decides from its own committed state. The one value it carries back is the grant's claim nonce,
    a correlation id that production echoes only while ITS state says the release stands (_answer)."""
    version: Literal[1]
    id: str = Field(pattern=UUID_RE)
    payload_sha256: str = Field(pattern=_SHA64)
    task_key: str | None = Field(pattern=_KEY, max_length=32)
    generated_at: datetime
    authorization: _Grant
    task: _RemoteTask | None
    # What Stage C reports of the founder's merge and main CI on it (never VERIFIED: production decides that). An older
    # peer that does not send it is read as NOT_OBSERVED.
    merge: "_Merge" = Field(default_factory=lambda: _Merge(state="NOT_OBSERVED", commit=None, at=None, main_ci=None))
    # Whether Stage C holds a recent enough signed "open" statement from production to grant or claim (OPEN_WINDOW).
    production_open: Literal["CURRENT", "STALE"]
    # The newest founder grant's nonce, for production to confirm (echo) in its next signed "open" while still open.
    claim_nonce: str | None = Field(default=None, pattern=_NONCE)
    # R4a-2b: a Stage C run's request for a publication permit (one GitHub write of exactly this commit).
    publish_request: _PublishRequest | None = None
    # After a withdrawal: whether Stage C has withdrawn the PRs it opened (closed) or cannot verify that yet. Display
    # and one input of production's own check (verify_cleanup); never sufficient alone.
    cleanup: Literal["NONE", "DONE", "PENDING"] = "NONE"
    closure: _Closure | None = None


# =========================================================================== production (sender)
# Handoff state in task context is written only by release() (production) and import_packet() (Stage C). Callers
# never write it: POST /tasks refuses these keys (caller_context_refusal), so every reader below can trust the record.
RESERVED_CONTEXT = ("remote_stage_c",)


def caller_context_refusal(ctx) -> str | None:
    """The trust boundary for caller-written task context: handoff state is server-written only."""
    bad = [k for k in RESERVED_CONTEXT if isinstance(ctx, dict) and k in ctx]
    return f"context keys {bad} are written only by the Stage C handoff" if bad else None


def _record(task: models.Task) -> dict | None:
    """The handoff record's shape only (a dict this module wrote: no Stage C origin, a UUID id, which goes in request
    paths). Never trusted on its own: every reader uses _remote(db, task)."""
    ctx = task.context if isinstance(task.context, dict) else {}
    remote = ctx.get("remote_stage_c")
    return (remote if isinstance(remote, dict) and remote.get("origin") is None
            and isinstance(remote.get("id"), str) and re.fullmatch(UUID_RE, remote["id"]) else None)


def _remote(db: Session, task: models.Task) -> dict | None:
    """THE release-record predicate, used by every reader (scheduling, status route, release, sync, renewal, Desk):
    a record is a release only while the founder's newest handoff.release audit row for this task names exactly it
    (_release_entry). A legacy, caller-written or incomplete record is plain context: never a release, never indexed."""
    remote = _record(task)
    return remote if remote is not None and _release_entry(db, task, remote) is not None else None


def released(db: Session, task: models.Task) -> bool:
    """A production task released to Stage C: production never runs, claims or auto-releases it."""
    return _remote(db, task) is not None


_STATE = ("id", "delivery", "withdrawal", "remote_task_key")


def _transition(db: Session, task: models.Task, action: str | None = None, *, actor: str = "company-worker",
                before_extra: dict | None = None, after_extra: dict | None = None, **changes) -> dict:
    """The one writer of a task's handoff record. A change of its state (id, delivery, withdrawal, remote task), or any
    named action, is audited with the record's state before and after, in the caller's transaction: the record and its
    audit commit or roll back together, so a half-done operation leaves neither. Bookkeeping (attempt tokens, times,
    counters) is written unaudited."""
    old = _record(task) or {}
    remote = {**old, **changes}
    task.context = {**(task.context or {}), "remote_stage_c": remote}
    before, after = {k: old.get(k) for k in _STATE}, {k: remote.get(k) for k in _STATE}
    if action or before != after:
        audit.record(db, actor=actor, action=action or "handoff.transition", entity_type="task", entity_key=task.key,
                     task_id=task.id, before={**before, **(before_extra or {})},
                     after={**after, "code": remote.get("last_error_code"), **(after_extra or {})})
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
            or "repository" in ctx or "branch" in ctx   # Stage C works only on its own repository and branch
            or (task.project_id is not None and (project is None or _project_refused(project)))):
        raise HandoffError(409, "NOT_ELIGIBLE")
    if _gate_denial(db, task):
        raise HandoffError(409, "NOT_ELIGIBLE")
    if db.scalar(select(func.count()).select_from(models.AgentRun).where(
            models.AgentRun.task_id == task.id, models.AgentRun.status == enums.AgentRunStatus.STARTED)):
        raise HandoffError(409, "RUN_IN_PROGRESS")
    if stage_c_worker.scope_refused({"paths": scope.get("paths")}, set(stage_c_worker.task_paths())):
        raise HandoffError(422, "SCOPE_REFUSED")
    if _open_dependencies(db, task):
        raise HandoffError(409, "DEPENDENCIES_OPEN")
    title, objective, criteria = " ".join((task.title or "").split()), task.objective or "", task.success_criteria or ""
    from app import worker   # late: worker imports this module
    if worker.underspecified_text(objective, criteria):   # Stage C's own gate: never parked for work it would hold
        raise HandoffError(422, "TASK_INCOMPLETE")
    if any(redact(text) != text for text in (title, objective, criteria)):
        raise HandoffError(422, "PRIVATE_CONTENT")
    try:
        text = PacketTask(title=title, objective=objective, success_criteria=criteria, paths=list(scope["paths"]))
    except ValidationError:
        raise HandoffError(422, "TASK_INCOMPLETE")
    return text.model_dump()


def _open_dependencies(db: Session, task: models.Task) -> bool:
    """Stage C imports the task without its dependency records, so production holds it back until every task it
    depends on is DONE: at release, and again at delivery."""
    return db.scalar(select(func.count()).select_from(models.TaskDependency)
                     .join(models.Task, models.Task.id == models.TaskDependency.depends_on_id)
                     .where(models.TaskDependency.task_id == task.id,
                            models.Task.status != enums.TaskStatus.DONE)) > 0


def view_digest(db: Session, task: models.Task) -> str:
    """The digest of what the founder sees before releasing (the Desk computes the same from the task detail): the
    title, objective, success criteria, write scope, project, repository and branch, as stored."""
    ctx = task.context if isinstance(task.context, dict) else {}
    scope = ctx.get("stage_c") if isinstance(ctx.get("stage_c"), dict) else {}
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    return hashlib.sha256(canonical({"title": task.title, "objective": task.objective,
                                     "success_criteria": task.success_criteria, "paths": scope.get("paths"),
                                     "project": project.key if project is not None else None,
                                     "repository": ctx.get("repository"), "branch": ctx.get("branch")})).hexdigest()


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
    remote = _remote(db, task)
    if remote is not None:
        # One release per task. A SUSPENDED or REFUSED delivery of that exact packet restarts (delivery re-verifies
        # it), except an expired one: renewing an expired release is R4a-2b (before R5). Until then the founder
        # closes the task (its id is withdrawn on Stage C) and creates a new one; the old import and its grants stay
        # unusable (withdrawn, and bound to the old task and handoff id).
        if (remote.get("delivery") in ("SUSPENDED", "REFUSED") and remote.get("last_error_code") != "RELEASE_EXPIRED"
                and task.status == enums.TaskStatus.WAITING_EXTERNAL and remote.get("withdrawal", "NONE") == "NONE"):
            remote = _transition(db, task, "handoff.retry", actor=founder, delivery="PENDING", attempts=0,
                                 next_attempt_at=None, last_error_code=None)
        db.commit()
        return {"id": remote["id"], "payload_sha256": remote["payload_sha256"], "delivery": remote["delivery"]}
    if task.status not in RELEASABLE:
        raise HandoffError(409, "TASK_NOT_RELEASABLE")
    # Capacity, atomic in the database: every release locks one row (after its task's), then counts the live
    # releases with THE predicate (_remote: audited only; legacy rows never count). renew() keeps every live lease
    # current only up to MAX_POLLS (its invariant below); concurrent releases of different tasks serialize here.
    _locked_state(db, CAPACITY_KEY)
    waiting = db.scalars(select(models.Task).where(
        models.Task.status == enums.TaskStatus.WAITING_EXTERNAL,
        models.Task.context["remote_stage_c"]["id"].as_string().is_not(None))).all()
    if sum(1 for t in waiting if released(db, t)) >= MAX_POLLS:
        raise HandoffError(409, "HANDOFF_CAPACITY")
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
    # previous worker (which knows nothing of the handoff) can never claim or release the task locally. A legacy,
    # unaudited record (not a release: _remote) is dropped, never merged.
    ctx = dict(task.context or {})
    ctx.pop("remote_stage_c", None)
    local = {k: ctx.pop(k) for k in ("autonomous", "release_on_dependencies") if k in ctx}
    task.context = ctx
    fields = dict(local_opt_ins=local, id=packet["id"], payload_sha256=packet["payload_sha256"],
                  source_sha256=source_digest(db, task), packet=packet, released_by=founder,
                  released_at=now.isoformat(), expires_at=packet["expires_at"], delivery="PENDING",
                  attempts=0, attempt=None, next_attempt_at=None, last_attempt_at=None, last_success_at=None,
                  last_error_code=None, remote_task_key=None, poll_failures=0, withdrawal="NONE")
    task.status = enums.TaskStatus.WAITING_EXTERNAL
    if isinstance(task.artifacts, dict) and "remote_stage_c" in task.artifacts:   # no stale report survives a release
        task.artifacts = {k: v for k, v in task.artifacts.items() if k != "remote_stage_c"}
    remote = _transition(db, task, "handoff.release", actor=founder, before_extra={"status": previous.value},
                         after_extra={"status": task.status.value, **_release_fields(fields)}, **fields)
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
    if task.status != enums.TaskStatus.WAITING_EXTERNAL or remote.get("withdrawal", "NONE") != "NONE":
        return "RELEASE_WITHDRAWN"   # a closed task's withdrawal outranks any later status: never "open" again
    if source_digest(db, task) != remote.get("source_sha256"):
        return "TASK_CHANGED"
    if _open_dependencies(db, task):
        return "DEPENDENCIES_OPEN"
    project = db.get(models.Project, task.project_id) if task.project_id is not None else None
    if task.project_id is not None and (project is None or _project_refused(project)):
        return "PROJECT_NOT_ACTIVE"
    if _gate_denial(db, task):
        return "GATE_HELD"   # agent disabled or business unit not active: no delivery, no "open" renewal
    if control.agents_paused(db):
        return "PAUSED"
    return None


def delivery_denial(db: Session, task: models.Task, now: datetime) -> str | None:
    """Before delivery: the release stands and has not expired."""
    denial = _release_denial(db, task, _remote(db, task))
    if denial:
        return denial
    expires = _utc(_remote(db, task)["packet"].get("expires_at"))
    return "RELEASE_EXPIRED" if expires is None or now >= expires else None


def status_refusal(db: Session, task: models.Task, status: enums.TaskStatus) -> str | None:
    """What the founder's status route may not do to a handed-off task: production never runs it. The founder closes
    it by hand (DONE or CANCELLED): closed() then withdraws the import on Stage C."""
    remote = _remote(db, task) if released(db, task) else None
    if remote is not None and _closing(remote) and status.value != remote.get("close_to"):
        return "the task is closing: it closes once Stage C's authority over its import has ended (lease expiry)"
    if remote is not None and status == enums.TaskStatus.WAITING_EXTERNAL and remote.get("withdrawal", "NONE") != "NONE":
        # Reopening would end the withdrawal's retries (sync reads only closed tasks for it) and restart "open".
        return "a closed task handed to Stage C stays closed: its import is withdrawn there for good"
    if remote is not None and status == enums.TaskStatus.DONE:
        # DONE is the founder's call only once production itself verified the founder's merge (main CI green on it and
        # production running that commit). Stage C's own report is never enough.
        verification = desk_view(db, task)["verification"]
        if verification["state"] != "VERIFIED":
            return f"DONE needs production to verify the merge ({verification['reason'] or 'not verified'})"
    if remote is None or status in (enums.TaskStatus.CANCELLED, enums.TaskStatus.DONE,
                                    enums.TaskStatus.WAITING_EXTERNAL):
        return None
    return "a task handed to Stage C stays WAITING_EXTERNAL until the founder closes it (DONE or CANCELLED)"


def _closing(remote: dict) -> bool:
    """The founder closed the task (withdrawal PENDING or CONFIRMED) and production has not applied the close yet."""
    return remote.get("withdrawal") in ("PENDING", "CONFIRMED") and remote.get("close_state") != "CLOSED"


def closed(db: Session, task: models.Task, status: enums.TaskStatus, actor: str,
           evidence: dict | None = None) -> bool:
    """The founder closes a released task (DONE or CANCELLED; caller holds the lock and commits). It is CLOSING, not
    closed: "open" statements and grant confirmations stop at once (withdrawal PENDING) and the signed withdrawal is
    retried until Stage C records it. The worker applies the close only once Stage C's authority has ended by
    production's own clock: no signed "open" for OPEN_WINDOW + CLOCK_SKEW (_finalize). Stage C's acknowledgement of
    the withdrawal ends the retries, never the close. True when the caller must not apply the status itself (closing,
    or already closing)."""
    remote = _remote(db, task)
    if remote is None or status not in (enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED):
        return False
    if remote.get("withdrawal") == "CONFIRMED":   # closing until the lease runs out (_finalize), or closed already
        return remote.get("close_state") != "CLOSED"
    if remote.get("withdrawal") != "PENDING":
        # result/evidence/reason: caller-supplied text, through the same redaction as every audit snapshot before it is
        # stored in the task context or any audit row (it is applied to task.result later, also redacted).
        evidence = {k: redact(v) for k, v in (evidence or {}).items() if isinstance(v, str) and v}
        _transition(db, task, "handoff.close", actor=actor, after_extra={"close_to": status.value, **evidence},
                    withdrawal="PENDING", close_to=status.value, close_evidence=evidence, withdraw_next_at=None)
    return True


# ---------------------------------------------------------------------------- transport
Transport = Callable[..., tuple[int, bytes, str | None]]   # (method, path, body, extra headers | None)


HTTP_SLOTS = 2   # the renewal thread and the worker tick
_HTTP_POOL = ThreadPoolExecutor(max_workers=HTTP_SLOTS, thread_name_prefix="stage-c-handoff-http")
_HTTP_FREE = threading.BoundedSemaphore(HTTP_SLOTS)


def http_transport(method: str, path: str, body: bytes | None,
                   extra: dict | None = None) -> tuple[int, bytes, str | None]:
    """One HTTPS request to the configured Stage C origin: certificate verification on, no redirects, no proxy
    environment, no content encoding, the response size bounded before any byte past it is kept. Every socket
    operation (connect, each read, each write) has a timeout of at most TIMEOUT_S, and the whole request DEADLINE_S: at
    the deadline this returns without waiting for the request thread (never joined: a reply dripping header bytes, or a
    slow name lookup, could hold a join open). The client (its socket) is closed, so the abandoned thread ends at its
    next socket operation. Transport errors are status 0, never raised."""
    import httpx
    origin, token = stage_c_origin(), _token()
    if origin is None or token is None:
        return 0, b"", None
    headers = {"authorization": f"Bearer {token}", "accept": "application/json", "accept-encoding": "identity",
               **(extra or {})}
    if body is not None:
        headers["content-type"] = "application/json"
    if not access_credentials():
        return 0, b"", None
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
    # Bounded: at most HTTP_SLOTS requests in flight (queued or running) on one shared pool of that many threads. A
    # request whose thread is stuck past its deadline (e.g. a name lookup, which no socket timeout covers) keeps its
    # slot until it ends; when every slot is taken the call is refused at once (status 0: retried later with
    # back-off), so stalled requests can never grow threads or a queue.
    if not _HTTP_FREE.acquire(blocking=False):
        log.warning("stage c handoff transport busy: %s %s", method, path)
        return 0, b"", None
    future = None
    try:
        wait = max(min(TIMEOUT_S, deadline - time.monotonic()), 0.01)
        client = httpx.Client(trust_env=False, follow_redirects=False, verify=True,
                              timeout=httpx.Timeout(connect=wait, read=wait, write=wait, pool=wait))
        future = _HTTP_POOL.submit(call)
        future.add_done_callback(lambda _: _HTTP_FREE.release())
        return future.result(timeout=max(deadline - time.monotonic(), 0))
    except Exception:  # noqa: BLE001 - any transport failure or the deadline is a retryable "unreachable"
        log.warning("stage c handoff transport failed: %s %s", method, path)
        return 0, b"", None
    finally:
        if future is None:
            _HTTP_FREE.release()    # never submitted: the slot is free again
        if client is not None:
            client.close()          # closes the socket: a request still running past the deadline ends here


def _verified(method: str, path: str, status: int, request: bytes | None, body: bytes, sig: str | None) -> dict | None:
    """The reply JSON when its MAC proves it answers exactly this request with exactly this status."""
    # A MAC is 64 hex characters; anything else (a non-ASCII header included) is a mismatch, never an exception.
    if (not isinstance(sig, str) or re.fullmatch(r"[0-9a-f]{64}", sig) is None or len(body) > MAX_RESPONSE_BYTES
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


def _work(db: Session, end: bool = True) -> list[tuple[models.Task, dict]]:
    """The tasks with a release (the _remote predicate), waiting on Stage C or closed with a withdrawal pending.
    `end`: commit to end the read transaction before any network call; finalize_closing (no network) reads without it,
    so a tick with nothing to close writes and commits nothing (the sender off is a no-op)."""
    remote_col = models.Task.context["remote_stage_c"]
    tasks = db.scalars(select(models.Task).where(
        remote_col["id"].as_string().is_not(None),
        (models.Task.status == enums.TaskStatus.WAITING_EXTERNAL)
        | (models.Task.status.in_((enums.TaskStatus.DONE, enums.TaskStatus.CANCELLED))
           & (remote_col["withdrawal"].as_string() == "PENDING"))).order_by(models.Task.id)).all()
    out = [(t, r) for t in tasks if (r := _remote(db, t)) is not None]   # an invalid row is never scheduled
    if end:
        db.commit()  # end the read transaction before any network call
    return out


def _run(db: Session, work: list, transport: Transport, now: datetime | None) -> list:
    done = []
    for kind, task_id in work:
        held: dict = {}   # the unique token of the reservation this item made, if any: its error cleans only that
        try:
            done.append({"withdraw": _withdraw, "poll": _poll, "deliver": _deliver}[kind](db, task_id, transport, now,
                                                                                          held))
        except Exception:  # noqa: BLE001 - one bad row must not stop the others
            db.rollback()
            log.exception("stage c handoff %s failed for task id %s", kind, task_id)
            done.append(_errored(db, task_id, kind, now, held.get("token")))
    return done


def sync(db: Session, transport: Transport | None = None, *, paused: bool = False,
         now: datetime | None = None) -> dict:
    """The worker tick's part, deterministic and bounded: at most REQUESTS_PER_TICK items, withdrawals of closed tasks
    first (the safe direction, sent even while paused, always leaving one slot for a due delivery), then deliveries.
    Lease renewals (status polls) are not here: renew() runs them on the worker's own renewal thread, on their own
    budget, so neither these items nor a model call in the tick can delay them. Each item re-checks its state under
    its own row lock; no lock or transaction is held across a request. A pending close is finalized first, locally,
    whatever the sender's state: it needs no network, key or credentials (finalize_closing)."""
    finalize_closing(db, now)
    if not sender_enabled():
        return {"handoff": "disabled"}
    if _signing_key() is None:   # only a process holding the release key sends anything (the release route refuses)
        return {"handoff": "no_signing_key"}
    if not access_credentials():   # the receiver requires the Access assertion: sending without it only fails
        return {"handoff": "no_access_credentials"}
    work, at = _work(db), _now(now)
    withdrawals = [t.id for t, r in work if r.get("withdrawal") == "PENDING"
                   and _due({"next_attempt_at": r.get("withdraw_next_at")}, at)]
    deliveries = [t.id for t, r in work if t.status == enums.TaskStatus.WAITING_EXTERNAL and not paused
                  and r.get("withdrawal", "NONE") == "NONE" and r.get("delivery") == "PENDING" and _due(r, at)]
    withdrawals = withdrawals[:REQUESTS_PER_TICK - (1 if deliveries else 0)]
    items = ([("withdraw", i) for i in withdrawals] + [("deliver", i) for i in deliveries])[:REQUESTS_PER_TICK]
    return {"handoff": "enabled", "requests": _run(db, items, transport or http_transport, now)}


def renew(db: Session, transport: Transport | None = None, *, now: datetime | None = None) -> dict:
    """Lease renewal on its own budget: every due status poll of a delivered release, oldest first. Each carries the
    signed "open" statement only while the release still stands under its task lock (_poll). release() keeps at most
    MAX_POLLS releases live, so one pass renews them all."""
    if not sender_enabled() or _signing_key() is None or not access_credentials():
        return {"handoff": "disabled"}
    at = _now(now)
    polls = sorted((r.get("last_attempt_at") or "", t.id) for t, r in _work(db)
                   if t.status == enums.TaskStatus.WAITING_EXTERNAL and r.get("delivery") == "DELIVERED"
                   and (r.get("withdrawal", "NONE") == "NONE" or r.get("close_state") == "CLEANUP_PENDING")
                   and _due(r, at))
    return {"handoff": "enabled",
            "requests": _run(db, [("poll", i) for _, i in polls[:MAX_POLLS]], transport or http_transport, now)}


# Every live lease is renewed within OPEN_WINDOW: a handoff is due POLL_EVERY after its last poll, the renewal thread
# wakes every RENEW_EVERY, and one pass (at most MAX_POLLS requests of at most DEADLINE_S) ends within its bound.
RENEW_EVERY, MAX_POLLS = POLL_EVERY, 6
assert POLL_EVERY + RENEW_EVERY + MAX_POLLS * timedelta(seconds=DEADLINE_S) < OPEN_WINDOW
# An import's grant becomes claimable only after two renewal polls on that schedule (the first reads its claim nonce,
# the next echoes it), so each gap is below OPEN_WINDOW (asserted above): the shortest grant outlives the confirmation
# (2 x OPEN_WINDOW) and leaves the Stage C worker at least another OPEN_WINDOW to claim it (control.authorize_pilot).
MIN_GRANT_TTL = 3 * OPEN_WINDOW


def start_renewal(bind, transport: Transport | None = None) -> threading.Event | None:
    """Started once by the worker process (worker.main), beside its tick loop: renew() every RENEW_EVERY on its own
    thread and session, so a model call or a long task in the tick never delays a lease renewal. It dies with the
    process: a crashed worker renews nothing, the lease runs out and Stage C stops (fail closed); after a restart, a
    gap beyond OPEN_WINDOW starts a new lease that no earlier grant or run can use (confirm_open: lease_since).
    Returns the stop event; None when this process is not the enabled sender."""
    if not sender_enabled() or _signing_key() is None:
        return None
    stop = threading.Event()

    def loop():
        while not stop.wait(RENEW_EVERY.total_seconds()):
            try:
                with Session(bind) as s:
                    renew(s, transport)
            except Exception:  # noqa: BLE001 - a failed pass only lets leases run out (Stage C stops, safely)
                log.exception("stage c handoff renewal failed")
    threading.Thread(target=loop, name="stage-c-handoff-renewal", daemon=True).start()
    return stop


_PHASE = {"deliver": ("delivery", "PENDING", "attempt", "next_attempt_at"),
          "poll": ("delivery", "DELIVERED", "attempt", "next_attempt_at"),
          "withdraw": ("withdrawal", "PENDING", "withdraw_attempt", "withdraw_next_at")}


def _errored(db: Session, task_id: int, kind: str, now: datetime | None, token: str | None) -> dict:
    """An item raised: its failure counter advances and it backs off like any other failure (a delivery is SUSPENDED
    at MAX_DELIVERY_FAILURES), so a reply that makes the code raise can never retry without bound. Bound to the item's
    own reservation token: after it reserved, only while the record still names that token in the item's phase; if it
    raised before reserving (under its own lock), only while no live reservation of anyone else is recorded. An old
    error can therefore never clear or overwrite a newer request's reservation or result."""
    try:
        task = _locked(db, task_id)
        remote = _remote(db, task) if task is not None else None
        field, phase, slot, until = _PHASE[kind]
        at = _now(now)
        if remote is None or remote.get(field) != phase:
            mine = False
        elif token is not None:
            mine = remote.get(slot) == token
        else:
            reserved = _utc(remote.get(until))
            mine = remote.get(slot) is None or reserved is None or reserved <= at
        if not mine:
            db.commit()
        elif kind == "withdraw":
            _withdraw_failed(db, task, remote, "ERROR", at)
        else:
            _fail(db, task, remote, "ERROR", hard=False, now=at, delivery=kind == "deliver")
    except Exception:  # noqa: BLE001 - the tick goes on; the reservation's own expiry bounds the next attempt
        db.rollback()
    return {"task_id": task_id, "kind": kind, "outcome": "ERROR"}



def _reserve(db: Session, task: models.Task, now: datetime, held: dict | None = None) -> str:
    """Reserve one request on the record (caller holds the lock, commits): its reply is applied only while the record
    still names this attempt in the same phase, so a late reply never moves the handoff backwards."""
    token = uuid.uuid4().hex
    _transition(db, task, attempt=token, next_attempt_at=(now + timedelta(seconds=DEADLINE_S + 30)).isoformat())
    if held is not None:
        held["token"] = token
    return token


def _same_attempt(db: Session, task_id: int, token: str) -> tuple[models.Task | None, dict | None]:
    """The delivery reply is applied to this attempt even if the founder closed meanwhile (never discarded)."""
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
    if remote is None or remote.get("attempt") != token or remote.get("delivery") != "PENDING":
        db.commit()
        return None, None
    return task, remote


def _reclaim(db: Session, task_id: int, token: str, phase: str) -> tuple[models.Task | None, dict | None]:
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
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
    _transition(db, task, "handoff.delivery_failed" if delivery else None, after_extra={"attempts": attempts},
                delivery=state, attempts=attempts, poll_failures=polls, last_error_code=code, attempt=None,
                last_attempt_at=now.isoformat(), next_attempt_at=(now + _backoff(attempts if delivery else polls)).isoformat())
    db.commit()
    return {"task": task.key, "kind": "deliver" if delivery else "poll", "outcome": code}


def _refusal(method: str, path: str, status: int, request: bytes | None, body: bytes, sig: str | None) -> str | None:
    """A hard refusal only when Stage C itself said so: a MAC-verified error reply with a HARD_STOP status. An
    unauthenticated status (a proxy, an attacker on the path) is always a retryable failure."""
    data = _verified(method, path, status, request, body, sig) if status in HARD_STOP else None
    code = data.get("error") if data else None
    return code if isinstance(code, str) and re.fullmatch(_CODE, code) else None


def _deliver(db: Session, task_id: int, transport: Transport, now: datetime | None,
             held: dict | None = None) -> dict:
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
    at = _now(now)
    if remote is None or remote.get("delivery") != "PENDING" or not _due(remote, at):
        db.commit()
        return {"task_id": task_id, "kind": "deliver", "outcome": "SKIPPED"}
    denial = delivery_denial(db, task, at)
    if denial == "PAUSED":
        db.commit()
        return {"task": task.key, "kind": "deliver", "outcome": "PAUSED"}
    if denial == "RELEASE_EXPIRED":
        return _probe_expired(db, task, remote, transport, now, held)
    if denial:
        return _fail(db, task, remote, denial, hard=True, now=at, delivery=True)
    entry, hid, sha, by = _release_entry(db, task, remote), remote["id"], remote["payload_sha256"], remote["released_by"]
    body = canonical({**remote["packet"], "release": {"released_by": by, "audit_id": entry.id, "signature": sign(
        "import", id=hid, payload_sha256=sha, released_by=by, audit_id=entry.id)}})
    token = _reserve(db, task, at, held)   # status, pause, dependencies and release were re-checked just above, under this lock
    db.commit()   # release the row lock before the network call
    # One more look right before sending (no lock is held across a request, so a window always remains). The window
    # is safe: Stage C never runs an import without its founder's own grant and a fresh signed "open" statement;
    # a close meanwhile queues the signed withdrawal (closed()); the receipt is recorded and marked below.
    # The send decision is taken under the task lock against the same release conditions (withdrawal NONE: a
    # committed close always wins) and this attempt's reservation; a close committing after it is linearized after
    # the send, and its signed withdrawal then covers the import.
    again = _locked(db, task_id)
    rec = _remote(db, again) if again is not None else None
    # delivery_denial: the release stands AND has not expired, at a time read after this lock (a lock wait can carry
    # the send past the deadline: then nothing private leaves production).
    stop = rec is None or rec.get("attempt") != token or delivery_denial(db, again, _now(now)) is not None
    db.commit()
    if stop:
        return {"task_id": task_id, "kind": "deliver", "outcome": "CHANGED"}
    path = API_PREFIX + hid
    status, reply, sig, bound = _send(transport, "PUT", path, body)
    # The reply is applied to this attempt even if the founder closed (or paused) meanwhile: an import Stage C made
    # is never discarded on production; it stays visible on the Desk, marked.
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
    if remote is None or remote.get("attempt") != token or remote.get("delivery") != "PENDING":
        db.commit()
        return {"task_id": task_id, "kind": "deliver", "outcome": "SKIPPED"}
    at = _now(now)
    data = _verified("PUT", path, status, bound, reply, sig) if status in (200, 201) else None
    try:
        receipt = Receipt.model_validate(data) if data is not None else None
    except ValidationError:
        receipt = None
    if receipt is None or receipt.id != hid or receipt.payload_sha256 != sha:
        refused = _refusal("PUT", path, status, bound, reply, sig)
        code = refused or (("BAD_RESPONSE" if data is not None else "BAD_MAC") if status in (200, 201)
                           else _transport_code(status))
        return _fail(db, task, remote, code, hard=refused is not None, now=at, delivery=True)
    # Imported: Stage C runs it only under its founder's own per-task authorization, bound to this id and digest.
    closed = task.status != enums.TaskStatus.WAITING_EXTERNAL or remote.get("withdrawal", "NONE") != "NONE"
    _transition(db, task, "handoff.delivery", after_extra={"payload_sha256": sha, "http": status},
                delivery="DELIVERED", remote_task_key=receipt.task_key, attempts=0, attempt=None,
                last_error_code="CLOSED_DURING_DELIVERY" if closed else None, last_attempt_at=at.isoformat(),
                last_success_at=at.isoformat(), next_attempt_at=None)
    db.commit()
    return {"task": task.key, "kind": "deliver", "outcome": "IMPORTED"}


def _probe_expired(db: Session, task: models.Task, remote: dict, transport: Transport, now: datetime | None,
                   held: dict | None = None) -> dict:
    """The release expired before production recorded a receipt. Stage C may still hold the import (a lost reply):
    ask it (read-only GET by id) before giving up, so production never loses track of an import that exists. Found:
    recorded as delivered. Stage C's own MAC'd NOT_FOUND: REFUSED with RELEASE_EXPIRED. The record keeps this id
    either way (no renewal before R4a-2b), so the founder's close withdraws it on Stage C, even an import that
    commits late. Anything else: a retryable failure."""
    hid, sha = remote["id"], remote["payload_sha256"]
    token = _reserve(db, task, _now(now), held)
    db.commit()
    path = API_PREFIX + hid
    status, reply, sig, bound = _send(transport, "GET", path, None)
    task, remote = _same_attempt(db, task.id, token)
    if task is None:
        return {"task_id": None, "kind": "deliver", "outcome": "SKIPPED"}
    at = _now(now)
    data = _verified("GET", path, status, bound, reply, sig) if status == 200 else None
    try:
        snap = Snapshot.model_validate(data) if data is not None else None
    except ValidationError:
        snap = None
    if snap is not None and snap.id == hid and snap.payload_sha256 == sha and snap.task_key:
        _transition(db, task, "handoff.delivery", after_extra={"payload_sha256": sha, "recovered": True},
                    delivery="DELIVERED", remote_task_key=snap.task_key, attempts=0, attempt=None,
                    last_error_code=None, last_attempt_at=at.isoformat(), last_success_at=at.isoformat(),
                    next_attempt_at=None)
        db.commit()
        return {"task": task.key, "kind": "deliver", "outcome": "IMPORTED"}
    if _refusal("GET", path, status, bound, reply, sig) == "NOT_FOUND":
        return _fail(db, task, remote, "RELEASE_EXPIRED", hard=True, now=at, delivery=True)
    return _fail(db, task, remote, _transport_code(status) if status != 200 else "BAD_MAC", hard=False, now=at,
                 delivery=True)


def _withdraw(db: Session, task_id: int, transport: Transport, now: datetime | None,
              held: dict | None = None) -> dict:
    """The founder closed a released task: send the signed, idempotent withdrawal of its import (id and digest) on
    the import route. Stage C stores it for good and refuses grant, claim and a running step for that import. Until
    Stage C's reply is recorded the withdrawal stays PENDING (retried with back-off, shown as not confirmed). The
    reply is authenticated like every reply (a MAC keyed from the shared bearer), which proves only that the responder
    holds the bearer: it ends the retries (CONFIRMED) and never applies the close (_finalize decides that by lease
    expiry alone)."""
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
    at = _now(now)
    if (remote is None or remote.get("withdrawal") != "PENDING"
            or not _due({"next_attempt_at": remote.get("withdraw_next_at")}, at)):
        db.commit()
        return {"task_id": task_id, "kind": "withdraw", "outcome": "SKIPPED"}
    if _release_entry(db, task, remote) is None or not _founder_closed(db, task, remote):
        # Task context is caller-writable (POST /tasks takes status and context): a withdrawal is signed only for the
        # founder's audited release of this very task and the founder's audited close of it. Anything else is
        # dropped for good (not PENDING), so a forged row cannot hold a withdrawal slot every tick either.
        _transition(db, task, withdrawal="REFUSED", withdraw_attempt=None, last_error_code="RELEASE_NOT_AUTHORIZED")
        db.commit()
        return {"task_id": task_id, "kind": "withdraw", "outcome": "RELEASE_NOT_AUTHORIZED"}
    hid, sha = remote["id"], remote["payload_sha256"]
    body = canonical({"version": VERSION, "id": hid, "withdrawn": True, "payload_sha256": sha,
                      "signature": sign("withdraw", id=hid, payload_sha256=sha)})
    token = uuid.uuid4().hex
    if held is not None:
        held["token"] = token
    _transition(db, task, withdraw_attempt=token, withdraw_next_at=(at + timedelta(seconds=DEADLINE_S + 30)).isoformat())
    db.commit()
    path = API_PREFIX + hid
    status, reply, sig, bound = _send(transport, "PUT", path, body)
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
    if remote is None or remote.get("withdraw_attempt") != token or remote.get("withdrawal") != "PENDING":
        db.commit()
        return {"task_id": task_id, "kind": "withdraw", "outcome": "SKIPPED"}
    at = _now(now)
    data = _verified("PUT", path, status, bound, reply, sig) if status == 200 else None
    if data != {"id": hid, "withdrawn": True}:
        return _withdraw_failed(db, task, remote, _transport_code(status) if status != 200 else "BAD_MAC", at)
    # Stage C acknowledged the withdrawal: the retries end. The close is applied by lease expiry only (_finalize).
    _transition(db, task, "handoff.withdrawn", after_extra={"payload_sha256": sha},
                withdrawal="CONFIRMED", withdraw_attempt=None, withdraw_next_at=None, last_error_code=None)
    db.commit()
    return {"task": task.key, "kind": "withdraw", "outcome": "WITHDRAWN"}


def _authority_ended(remote: dict, now: datetime) -> bool:
    """Stage C can take no further authorized step on this import (grant, claim, run step, delivery commit, merge):
    each needs a production-signed "open" no older than OPEN_WINDOW, production's last one (last_signed_at, recorded
    under the task lock before it is sent) is older than OPEN_WINDOW plus clock skew, and production signs none while
    closing (_release_denial). Production's own clock and signature decide; no Stage C reply does."""
    last = _utc(remote.get("last_signed_at"))
    return last is None or now - last > OPEN_WINDOW + CLOCK_SKEW


def _finalize(db: Session, task: models.Task, remote: dict, now: datetime) -> None:
    """The close lifecycle after CLOSING: once Stage C's authority has ended (_authority_ended), the founder's close is
    applied (CLOSED), locally, with no network, key or credentials, unless production permitted a GitHub write of this
    import (automatic or founder-granted: publication_permit): then only after its cleanup is verified. An import that
    was never permitted one closes at once. Residual (docs/security/THREAT_MODEL.md): a Stage C with the feature off
    publishes under a founder grant without asking, so production cannot know of it. Caller holds the task lock and
    commits."""
    if not _closing(remote) or not _authority_ended(remote, now):
        return
    # R4a-2b: a GitHub write a permit authorized before the close may have completed: the close waits, visible, until
    # production itself verified that no PR of the branch is open (verify_cleanup). Never by elapsed time.
    if remote.get("publication_permitted") and remote.get("cleanup") != "DONE":
        if remote.get("close_state") != "CLEANUP_PENDING":
            _transition(db, task, "handoff.cleanup_pending", close_state="CLEANUP_PENDING",
                        cleanup=remote.get("cleanup") or "PENDING")
        return
    previous = task.status
    evidence = remote.get("close_evidence") if isinstance(remote.get("close_evidence"), dict) else {}
    if remote.get("close_to") in (enums.TaskStatus.DONE.value, enums.TaskStatus.CANCELLED.value):
        task.status, task.completed_at = enums.TaskStatus(remote["close_to"]), now
        if evidence.get("result"):
            task.result = evidence["result"]   # the founder's completion evidence, applied with the state change
    task.context = {**task.context, **(remote.get("local_opt_ins") or {})}
    _transition(db, task, "handoff.closed", before_extra={"status": previous.value},
                after_extra={"status": task.status.value, **evidence},
                close_state="CLOSED", local_opt_ins={})


def finalize_closing(db: Session, now: datetime | None = None) -> list[str]:
    """Worker tick (first, whatever the sender's state): apply the close of CLOSING tasks whose Stage C authority ended
    by lease expiry, the only way a close is applied. Returns the task keys closed."""
    out = []
    for task, remote in _work(db, end=False):
        if not _closing(remote):
            continue
        task = _locked(db, task.id)
        remote = _remote(db, task) if task is not None else None
        if remote is not None:
            _finalize(db, task, remote, _now(now))
            if (_remote(db, task) or {}).get("close_state"):
                out.append(task.key)
        db.commit()
    return out


def _founder_closed(db: Session, task: models.Task, remote: dict) -> bool:
    """The newest close of the task is the founder's (the status route requires the founder for DONE and CANCELLED and
    records it as handoff.close) and names exactly this record's close."""
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "handoff.close", models.AuditLog.entity_key == task.key,
        models.AuditLog.task_id == task.id).order_by(models.AuditLog.id.desc()).limit(1)).first()
    after = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    return (entry is not None and approval_identity.is_founder_id(entry.actor)
            and after.get("close_to") == remote.get("close_to") and after.get("withdrawal") == "PENDING")


def _withdraw_failed(db: Session, task: models.Task, remote: dict, code: str, now: datetime) -> dict:
    failures = int(remote.get("withdraw_failures") or 0) + 1
    _transition(db, task, withdraw_attempt=None, withdraw_failures=failures, last_error_code=code,
                withdraw_next_at=(now + _backoff(failures)).isoformat())
    db.commit()
    return {"task": task.key, "kind": "withdraw", "outcome": code}


def _transport_code(status: int) -> str:
    return "UNREACHABLE" if status == 0 else f"HTTP_{status}"


def _poll(db: Session, task_id: int, transport: Transport, now: datetime | None,
          held: dict | None = None) -> dict:
    """Read Stage C's report for the Desk; its reply is applied only to the same attempt. While the task is still
    WAITING_EXTERNAL and every release check passes (checked here under the task lock, the time read then), the
    request carries production's signed "open" statement for this import: Stage C grants and claims only within
    OPEN_WINDOW of the newest one. Paused, changed, blocked or closed: no statement, and Stage C's window runs out."""
    task = _locked(db, task_id)
    remote = _remote(db, task) if task is not None else None
    at = _now(now)
    if remote is None or remote.get("delivery") != "DELIVERED" or not _due(remote, at) \
            or task.status != enums.TaskStatus.WAITING_EXTERNAL \
            or (remote.get("withdrawal", "NONE") != "NONE" and remote.get("close_state") != "CLEANUP_PENDING"):
        db.commit()
        return {"task_id": task_id, "kind": "poll", "outcome": "SKIPPED"}
    hid, sha = remote["id"], remote["payload_sha256"]
    sent = at.astimezone(timezone.utc).isoformat()
    still_open = _answer(db, task, remote, sent) if _release_denial(db, task, remote) is None else None
    token = _reserve(db, task, at, held)
    db.commit()
    # Last look right before sending: a close (withdrawal PENDING), change or pause since the signature sends the
    # poll without it. Production never confirms a grant (claim) once it has closed the task.
    if still_open is not None:
        again = _locked(db, task_id)
        rec = _remote(db, again) if again is not None else None
        if rec is None or rec.get("attempt") != token or _release_denial(db, again, rec) is not None:
            still_open = None
        db.commit()
    path = API_PREFIX + hid
    status, reply, sig, bound = _send(transport, "GET", path, None, still_open)
    task, remote = _reclaim(db, task_id, token, "DELIVERED")
    if task is None:
        return {"task_id": task_id, "kind": "poll", "outcome": "SKIPPED"}
    at = _now(now)
    if status != 200:
        return _fail(db, task, remote, _transport_code(status), hard=False, now=at, delivery=False)
    data = _verified("GET", path, status, bound, reply, sig)
    if data is None:
        return _fail(db, task, remote, "BAD_MAC", hard=False, now=at, delivery=False)
    try:
        snap = Snapshot.model_validate(data)
    except ValidationError:
        return _fail(db, task, remote, "BAD_RESPONSE", hard=False, now=at, delivery=False)
    if (snap.id != hid or snap.payload_sha256 != sha or snap.task_key != remote.get("remote_task_key")
            or (snap.task is not None and snap.task.ci is not None and snap.task.ci.state == "SUCCESS"
                and (snap.task.pr is None or snap.task.pr.number is None or snap.task.ci.sha is None
                     or snap.task.ci.sha != snap.task.pr.head_sha))
            or (snap.merge.main_ci is not None and snap.merge.main_ci.sha != snap.merge.commit)
            or (snap.merge.state == "MERGED") != (snap.merge.commit is not None)):
        return _fail(db, task, remote, "BINDING_MISMATCH", hard=False, now=at, delivery=False)
    return _observe(db, task, snap, at)


def _answer(db: Session, task: models.Task, remote: dict, sent: str) -> dict:
    """Production's signed answer, built under the task lock while the release stands (the caller checked): the
    founder's close is a transition on this same row, so a permit and a close are linearized here, whichever commits
    first. The newest Stage C report's claim request becomes a permit COMMITTED here before anything is signed: the
    grant's claim (claim_permit). After a close commits, no new claim permit is issued. Production never issues a
    publication permit (none exists). Every answer has the next sequence number."""
    stored = (task.artifacts or {}).get("remote_stage_c") if isinstance(task.artifacts, dict) else None
    snap = (stored or {}).get("snapshot") if isinstance(stored, dict) else None
    snap = snap if isinstance(snap, dict) else {}
    claim = snap.get("claim_nonce") if isinstance(snap.get("claim_nonce"), str) else ""
    claim = claim if re.fullmatch(_NONCE, claim or "") else ""
    seq = int(remote.get("seq") or 0) + 1
    if claim and (remote.get("claim_permit") or {}).get("nonce") != claim:
        remote = _transition(db, task, "handoff.claim_permit", after_extra={"nonce": claim, "seq": seq},
                             claim_permit={"nonce": claim, "seq": seq})
    # R4a-2b: one publication permit for the newest request, committed (audited) here before it is signed. Never while
    # the feature is off on production, never after a close (the caller signs nothing then).
    req = _request_view(snap.get("publish_request"))
    if auto_publish_enabled() and req and (remote.get("publish_permit") or {}).get("nonce") != req["nonce"]:
        remote = _transition(db, task, "handoff.publish_permit", after_extra={**req, "seq": seq},
                             publish_permit={**req, "seq": seq}, publication_permitted=True)
    remote = _transition(db, task, seq=seq, last_signed_at=sent)
    claim = (remote.get("claim_permit") or {}).get("nonce") or ""
    permit = (remote.get("publish_permit") or {}) if auto_publish_enabled() else {}
    publish = {"publish": permit["nonce"], "change": permit["change"]} if permit.get("nonce") else {}
    return {OPEN_AT_HEADER: sent, OPEN_NONCE_HEADER: claim, OPEN_SEQ_HEADER: str(seq),
            **({OPEN_PUBLISH_HEADER: publish["publish"], OPEN_CHANGE_HEADER: publish["change"]} if publish else {}),
            OPEN_SIG_HEADER: sign("open", id=remote["id"], payload_sha256=remote["payload_sha256"], sent_at=sent,
                                  nonce=claim, seq=seq, **publish)}


def _observe(db, task, snap: Snapshot, now: datetime) -> dict:
    """Store the newest report for the Desk. A report is newer only by its own generation time (recent, and later
    than the one stored); it never replaces a founder-merged or closed state with one without it. It is shown, never
    acted on. Production's own VERIFIED evidence (_production_proof) is recorded beside it, never taken from Stage C."""
    stored = (task.artifacts or {}).get("remote_stage_c") if isinstance(task.artifacts, dict) else None
    stored = stored if isinstance(stored, dict) else {}
    previous = stored.get("snapshot") or {}
    # Latches: a merged report (or one from before Stage C stopped claiming VERIFIED) and a closed task stay so.
    merged = (previous.get("merge") or {}).get("state") in ("MERGED", "VERIFIED")
    closed = (previous.get("task") or {}).get("status") in ("DONE", "CANCELLED")
    fresh = {"attempt": None, "last_attempt_at": now.isoformat(), "poll_failures": 0, "last_error_code": None,
             "next_attempt_at": (now + POLL_EVERY).isoformat()}
    generated, last = _utc(snap.generated_at), _utc(stored.get("generated_at"))
    if (generated is None or generated > now + CLOCK_SKEW or now - generated > STALE_AFTER
            or (last is not None and generated <= last)
            or (merged and snap.merge.state != "MERGED")
            or (closed and (snap.task is None or snap.task.status.value != previous["task"]["status"]))):
        _transition(db, task, **{**fresh, "last_error_code": "STALE_REPORT"})
        db.commit()
        return {"task": task.key, "kind": "poll", "outcome": "STALE"}
    # A report is display and evidence only: it never finalizes a close (nor grants anything); production decides from
    # its own committed state (_finalize, _answer).
    _transition(db, task, **fresh, last_success_at=now.isoformat())
    # The R4a-2b fields are stored only when Stage C sent them (a #105 report stays exactly as it was).
    dumped = snap.model_dump(mode="json", exclude={k for k in ("publish_request", "cleanup")
                                                   if k not in snap.model_fields_set})
    changed = {k: v for k, v in dumped.items() if k != "generated_at"} != {
        k: v for k, v in previous.items() if k != "generated_at"}
    proof = _production_proof(db, snap, now)
    if _proof_identity(proof) != _proof_identity(stored.get("production_verified")):
        audit.record(db, actor="company-worker", action="handoff.production_verification", entity_type="task",
                     entity_key=task.key, task_id=task.id,   # reason: what GET /audit lists (the pilot checker)
                     reason=f"{'VERIFIED' if proof else 'NOT_VERIFIED'} {snap.merge.commit or '-'}",
                     after={"id": snap.id, "state": "VERIFIED" if proof else "NOT_VERIFIED",
                            **({k: proof[k] for k in ("commit", "api_sha", "worker_sha")} if proof else
                               {"commit": snap.merge.commit})})
    task.artifacts = {**(task.artifacts or {}), "remote_stage_c": {
        "observed_at": now.isoformat(), "generated_at": generated.isoformat(), "snapshot": dumped,
        "production_verified": proof}}
    if changed:
        audit.record(db, actor="company-worker", action="handoff.observed", entity_type="task", entity_key=task.key,
                     task_id=task.id, after={"id": snap.id, "remote_task_key": snap.task_key,
                                             "remote_status": snap.task.status.value if snap.task else None,
                                             "stage": snap.task.stage if snap.task else None})
    db.commit()
    return {"task": task.key, "kind": "poll", "outcome": "OBSERVED" if changed else "UNCHANGED"}


def _production_proof(db: Session, snap: Snapshot, now: datetime) -> dict | None:
    """Production's own evidence that it runs the reported merge, or None. Read in the production worker (the poll),
    from production's database and process only: the watchdog's fresh host report of the API and worker SHAs, which
    must match this worker's own COMPANY_OS_GIT_SHA (stage_c_worker.live_shas). Stage C's runtime SHAs are never used.
    Needs a reported MERGED with main CI SUCCESS bound to the same commit. No git history here, so equality only."""
    from app import stage_c_worker   # late: stage_c_worker imports control, which imports this lazily
    m = snap.merge
    if (m.state != "MERGED" or m.commit is None or m.main_ci is None or m.main_ci.state != "SUCCESS"
            or m.main_ci.sha != m.commit):
        return None
    try:
        shas = stage_c_worker.live_shas(db)
    except Exception:  # noqa: BLE001 - unreadable evidence is never proof
        shas = None
    if not shas or shas[0] != m.commit or shas[1] != m.commit:
        return None
    return {"commit": m.commit, "api_sha": shas[0], "worker_sha": shas[1], "at": now.isoformat()}


def _proof_identity(proof) -> tuple | None:
    return (proof.get("commit"), proof.get("api_sha"), proof.get("worker_sha")) if isinstance(proof, dict) else None


def verification(stored: dict, snapshot: dict | None, fresh: bool, now: datetime) -> dict:
    """VERIFIED (production's decision) for the Desk and DONE: a fresh MERGED report with main CI SUCCESS on M, a
    production proof for M from a recent poll, and this process (the API) running M too. A reason otherwise."""
    merge = (snapshot or {}).get("merge") or {}
    commit = merge.get("commit") if merge.get("state") == "MERGED" else None
    ci = merge.get("main_ci") if isinstance(merge.get("main_ci"), dict) else {}
    proof = stored.get("production_verified") if isinstance(stored.get("production_verified"), dict) else {}
    at = _utc(proof.get("at"))
    api = os.environ.get("COMPANY_OS_GIT_SHA") or None
    reason = None
    if not fresh:
        reason = "no fresh Stage C report"
    elif commit is None:
        reason = "no founder merge reported"
    elif ci.get("sha") != commit or ci.get("state") != "SUCCESS":
        reason = "main CI on the merge commit is " + ("failing" if ci.get("state") == "FAILURE" else "not green yet")
    elif (proof.get("commit") != commit or at is None or not timedelta(seconds=-60) <= now - at <= STALE_AFTER):
        reason = "production's own runtime (API and worker) is not proven to run the merge commit"
    elif api != commit:
        reason = "this production API does not run the merge commit"
    return {"state": "VERIFIED" if reason is None else "NOT_VERIFIED", "reason": reason, "commit": commit,
            "main_ci": ci.get("state") if ci.get("sha") == commit else None,
            "production_api_sha": api if api and re.fullmatch(_SHA40[1:-1], api) else None,
            "proof_at": at.isoformat() if at else None}


# ---------------------------------------------------------------------------- Desk read model (production)
def desk_view(db: Session, task: models.Task, now: datetime | None = None) -> dict | None:
    """Allowlisted handoff state for the Desk. The snapshot is what Stage C reported (validated, authenticated), not a
    production fact; without a successful read in STALE_AFTER the state is UNKNOWN, never success."""
    remote = _remote(db, task)
    if remote is None:
        return None
    now = now or datetime.now(timezone.utc)
    stored = (task.artifacts or {}).get("remote_stage_c") if isinstance(task.artifacts, dict) else None
    stored = stored if isinstance(stored, dict) else {}
    generated = _utc(stored.get("generated_at"))
    snap = stored.get("snapshot")
    try:   # fresh only for a valid report about exactly this record's handoff and digest
        ok = (isinstance(snap, dict) and Snapshot.model_validate(snap).id == remote.get("id")
              and snap.get("payload_sha256") == remote.get("payload_sha256"))
    except ValidationError:
        ok = False
    fresh = ok and generated is not None and timedelta(seconds=-60) <= now - generated <= STALE_AFTER
    if not ok:   # an invalid report, or one about another handoff, is never shown at all
        stored = {}
    return {"id": remote.get("id"), "payload_sha256": remote.get("payload_sha256"),
            "verification": verification(stored, stored.get("snapshot"), fresh, now),
            "delivery": remote.get("delivery"), "remote_task_key": remote.get("remote_task_key"),
            "released_at": remote.get("released_at"), "expires_at": remote.get("expires_at"),
            "last_error_code": remote.get("last_error_code"), "last_success_at": remote.get("last_success_at"),
            "freshness": "FRESH" if fresh else "UNKNOWN", "source": "Stage C reported",
            # NONE; PENDING: the founder closed the task and Stage C has not confirmed the withdrawal (never shown
            # as cancelled or safe); CONFIRMED: Stage C recorded it.
            # REFUSED: the withdrawal was not signed (no founder release/close audit): shown, never hidden as NONE.
            "withdrawal": remote.get("withdrawal") if remote.get("withdrawal") in ("PENDING", "CONFIRMED", "REFUSED")
            else "NONE",
            # OPEN (None) -> CLOSING (withdrawal PENDING or CONFIRMED, lease not yet expired) -> CLOSED.
            "close_state": remote.get("close_state") or ("CLOSING" if _closing(remote) else None),
            # G3: the one final read of Stage C's report after the close (READING, DONE, or STAGE_C_CLOSE_PENDING).
            "final_fetch": ({"state": f.get("state"), "attempts": f.get("attempts")}
                            if isinstance(f := remote.get("final_fetch"), dict) else None),
            "observed_at": stored.get("observed_at"), "snapshot": stored.get("snapshot")}


def desk_list(db: Session, now: datetime | None = None) -> list[dict]:
    tasks = db.scalars(select(models.Task).where(
        models.Task.context["remote_stage_c"]["id"].as_string().is_not(None))
        .order_by(models.Task.updated_at.desc(), models.Task.id.desc()).limit(50)).all()
    return [{"key": t.key, "title": redact(t.title or "")[:200], "status": t.status.value, "handoff": view}
            for t in tasks if (view := desk_view(db, t, now)) is not None]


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
        if value.get("withdrawn_at"):
            raise HandoffError(410, "WITHDRAWN")   # terminal: a withdrawn id is never imported, even if never seen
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
    from app import repo_guardian
    if (project is None or agent is None
            or repo_guardian.repository_name(project.repository) != packet.repository):   # target repository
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
             }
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


class Withdrawal(_Strict):
    """Production's signed statement that the founder closed the task of this import (sign("withdraw", ...))."""
    version: Literal[1]
    id: str = Field(pattern=UUID_RE)
    withdrawn: Literal[True]
    payload_sha256: str = Field(pattern=_SHA64)
    signature: str = Field(pattern=r"^[0-9a-f]{128}$")


def withdraw_import(db: Session, hid: str, raw, now: datetime | None = None, _retried: bool = False) -> tuple[int, dict]:
    """Stage C: record production's signed withdrawal of one import, for good. Idempotent; terminal (no later "open"
    statement or import undoes it); stored even for an id never imported, so a delayed packet cannot arrive after it.
    From then on grant, claim and each step of a run are refused for that import (_import_denial, run_denial)."""
    try:
        w = Withdrawal.model_validate(raw)
    except ValidationError:
        raise HandoffError(422, "MALFORMED")
    if w.id != hid or not signed_by_production(w.signature, "withdraw", id=hid, payload_sha256=w.payload_sha256):
        raise HandoffError(403, "WITHDRAWAL_UNVERIFIED")
    peek = _row(db, hid)   # lock order task -> handoff row, as a grant and a claim
    task_key = peek.value.get("task_key") if peek is not None and isinstance(peek.value, dict) else None
    task = db.scalar(select(models.Task).where(models.Task.key == task_key).with_for_update()) if task_key else None
    grant = db.scalar(select(models.ControlState).where(models.ControlState.key == control.PILOT_AUTHORIZATION)
                      .with_for_update().execution_options(populate_existing=True)) if task is not None else None
    row = _row(db, hid, lock=True)
    if row is not None and isinstance(row.value, dict) and row.value.get("task_key") != task_key:
        # An import committed between the peek and this lock: its task was not locked, so a claim could still act
        # on the unwithdrawn record. Start over (once) so the task lock is taken first, like a grant and a claim.
        db.rollback()
        if _retried:
            raise HandoffError(409, "PAYLOAD_CONFLICT")
        return withdraw_import(db, hid, raw, None, _retried=True)
    now = _now(now)
    if row is None:
        try:
            with db.begin_nested():
                db.add(models.ControlState(key=KEY_PREFIX + hid, updated_by=SERVICE, value={
                    "payload_sha256": w.payload_sha256, "task_key": None, "withdrawn_at": now.isoformat()}))
        except IntegrityError:   # an import of this id committed meanwhile: withdraw that row, once
            db.rollback()
            if _retried:
                raise HandoffError(409, "PAYLOAD_CONFLICT")
            return withdraw_import(db, hid, raw, None, _retried=True)
    else:
        value = dict(row.value) if isinstance(row.value, dict) else {}
        if value.get("payload_sha256") != w.payload_sha256:
            raise HandoffError(409, "PAYLOAD_CONFLICT")
        if not value.get("withdrawn_at"):
            row.value = {**value, "withdrawn_at": now.isoformat()}
    gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
    if task is not None and gv.get("task_key") == task_key and gv.get("handoff_id") == hid and not gv.get("revoked_at"):
        # Terminal for this import's grant too, in the same transaction: an unused grant is deleted (a replacement
        # task needs no manual revoke); a consumed one is kept revoked (its run, if going, stops at its next step).
        before = dict(gv)
        if gv.get("consumed_at") is None:
            db.delete(grant)
            after = None
        else:
            grant.value = after = {**gv, "revoked_at": now.isoformat(), "revoked_by": SERVICE}
        audit.record(db, actor=SERVICE, action="stage-c.authorization.revoke", entity_type="control_state",
                     entity_key=control.PILOT_AUTHORIZATION, reason="handoff withdrawn", before=before, after=after)
    audit.record(db, actor=SERVICE, action="handoff.withdraw", entity_type="control_state",
                 entity_key=KEY_PREFIX + hid, task_id=task.id if task is not None else None,
                 after={"id": hid, "payload_sha256": w.payload_sha256, "task_key": task_key})
    db.commit()
    return 200, {"id": hid, "withdrawn": True}


def confirm_open(db: Session, hid: str, sent_at, signature, now: datetime | None = None, nonce="", seq=None,
                 publish="", change="") -> bool:
    """Stage C: production's signed statement, sent with a status poll, that the task of this import is still open
    there at `sent_at`. Verified against the stored digest; a time beyond CLOCK_SKEW ahead of this clock is refused.
    Stores last_open_at = max(stored, sent_at): a replay never advances it. Nothing after a withdrawal. Anything
    that does not verify changes nothing (the poll is still answered; grants then run out, fail closed)."""
    at = _utc(sent_at) if isinstance(sent_at, str) and len(sent_at) <= 40 else None
    row = _row(db, hid, lock=True) if at is not None else None
    value = dict(row.value) if row is not None and isinstance(row.value, dict) else None
    now = _now(now)
    ok = (value is not None and not value.get("withdrawn_at") and at <= now + CLOCK_SKEW
          and isinstance(nonce, str) and (nonce == "" or re.fullmatch(_NONCE, nonce) is not None)
          and isinstance(seq, int) and seq > int(value.get("seq") or 0)   # an older or replayed answer: refused
          and isinstance(publish, str) and (publish == "" or re.fullmatch(_NONCE, publish) is not None)
          and isinstance(change, str) and (change == "" or re.fullmatch(_SHA40, change) is not None)
          and bool(publish) == bool(change)
          and signed_by_production(signature, "open", id=hid, payload_sha256=value.get("payload_sha256"),
                                   sent_at=at.isoformat(), nonce=nonce, seq=seq,
                                   **({"publish": publish, "change": change} if publish else {})))
    if ok:
        last = _utc(value.get("last_open_at"))
        if last is None or at > last:
            # A statement after the lease lapsed (or the first one) starts a NEW lease: grants and runs are bound to
            # the lease they began under (lease_since), so an expired lease is never revived for them.
            new_lease = not open_current(value, now)
            # The echoed nonce is production's confirmation of the grant it names; only the newest statement counts,
            # so an older or replayed one never confirms (nor un-confirms) anything.
            row.value = {**value, "last_open_at": at.isoformat(), "open_nonce": nonce or None, "seq": seq,
                         "open_publish": {"nonce": publish, "change": change} if publish else None,
                         **({"lease_since": at.isoformat()} if new_lease else {})}
    db.commit()
    return bool(ok)


def open_current(hv: dict, now: datetime) -> bool:
    last = _utc(hv.get("last_open_at"))
    return last is not None and bool(hv.get("lease_since")) and now - last <= OPEN_WINDOW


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


def _grant_view(db: Session, task: models.Task | None, hid: str, now: datetime) -> dict:
    row = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    value = row.value if row is not None and isinstance(row.value, dict) else {}
    if task is None or value.get("task_key") != task.key or value.get("handoff_id") != hid:
        return {"status": "NONE", "expires_at": None}
    denial = control._authorization_denial(db, row, task.key, value.get("source_sha") or "", now) \
        or grant_denial(db, task, value, now)
    status = {None: "ACTIVE", "stage_c_handoff_awaiting_production": "ACTIVE",   # claimable once production confirms
              "stage_c_authorization_consumed": "CONSUMED",
              "stage_c_authorization_expired": "EXPIRED"}.get(denial, "INVALID")
    expires = _utc(value.get("expires_at")) if status == "ACTIVE" else None
    return {"status": status, "expires_at": expires.isoformat() if expires else None}   # a code and its end time only


def snapshot(db: Session, hid: str, now: datetime | None = None) -> dict:
    """The bounded, task-specific read for production's Desk: the import, its grant status and the task's pipeline
    projection, no runtime internals. Read-only: no row is written."""
    from app import stage_c, stage_c_state, worker
    now = now or datetime.now(timezone.utc)
    # One snapshot of committed state for the whole report: on PostgreSQL a REPEATABLE READ transaction (READ
    # COMMITTED would let a commit land between the task read and the handoff, grant and run reads). SQLite reads in
    # one transaction are already consistent. The connection's isolation level is reset when it returns to the pool.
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
    merge = {"state": "NOT_OBSERVED", "commit": None, "at": None, "main_ci": None}
    if task is not None:
        _, hist, _ = stage_c_state._history(task)
        merged = next((h for h in reversed(hist) if h["stage"] == "MERGED"), None)
        commit = stage_c_state._sha(merged["evidence"].get("merge_commit")) if merged else None
        if merged and commit and stage_c.verified_merge(merged.get("actor"), merged["evidence"]) \
                and (task.context.get("improvement") or {}).get("stage") in ("MERGED", "VERIFYING", "MEASURED"):
            merge = {"state": "MERGED", "commit": commit, "at": stage_c_state._ts(merged.get("at")),
                     "main_ci": main_ci_report(task, commit)}
    from app import stage_c_close   # late: stage_c_close imports this module
    grant = _grant_view(db, task, hid, now)
    expires = _utc(value.get("expires_at"))
    if grant["status"] == "NONE" and not value.get("first_authorized_at") and (expires is None or now >= expires):
        # Never authorized before it expired: it can never be (authorization_binding). Said explicitly so the
        # production Desk shows why; the founder closes that task (withdrawal) and releases a new one.
        grant = {"status": "EXPIRED", "expires_at": None}
    return {"version": VERSION, "id": hid, "payload_sha256": value.get("payload_sha256"),
            "task_key": task_key, "generated_at": now.isoformat(),
            "authorization": grant, "task": projection, "merge": merge,
            "production_open": "CURRENT" if not value.get("withdrawn_at") and open_current(value, now) else "STALE",
            "claim_nonce": None if value.get("withdrawn_at") else value.get("claim_nonce"),
            "closure": stage_c_close.closure_view(db, hid),
            # R4a-2b fields only while the feature is on: off, the report is byte-for-byte #105's (mixed versions).
            **({"publish_request": None if value.get("withdrawn_at") else _request_view(value.get("publish_request")),
                "cleanup": value.get("cleanup") if value.get("cleanup") in ("DONE", "PENDING") else "NONE"}
               if auto_publish_enabled() else {})}


def _request_view(req) -> dict | None:
    return ({"nonce": req["nonce"], "change": req["change"]} if isinstance(req, dict)
            and isinstance(req.get("nonce"), str) and re.fullmatch(_NONCE, req["nonce"])
            and isinstance(req.get("change"), str) and re.fullmatch(_SHA40, req["change"]) else None)


MAIN_CI_KEY = "handoff_main_ci"


def record_main_ci(task, commit: str, result) -> None:
    """Stage C, for an imported task at MERGED (stage_c_worker.reconcile): keep main CI on the merge commit as GitHub
    reported it, for the snapshot. Written only when it changes, so the task revision (the report's seq) moves only
    then. Stage C's own deploy is not judged for an imported task: production verifies its own (VERIFIED above)."""
    state = {"success": "SUCCESS", "failure": "FAILURE"}.get(result, "PENDING")
    arts = task.artifacts if isinstance(task.artifacts, dict) else {}
    old = arts.get(MAIN_CI_KEY)
    if isinstance(old, dict) and old.get("sha") == commit and old.get("state") == state:
        return
    task.artifacts = {**arts, MAIN_CI_KEY: {"sha": commit, "state": state}}


def main_ci_report(task, commit: str) -> dict | None:
    """Main CI on `commit` for the snapshot: the recorded observation, else a recorded VERIFYING (whose evidence is
    main CI success on that merge commit). Anything else is not reported."""
    from app import stage_c_verify
    arts = task.artifacts if isinstance(task.artifacts, dict) else {}
    obs = arts.get(MAIN_CI_KEY)
    if isinstance(obs, dict) and obs.get("sha") == commit and obs.get("state") in ("SUCCESS", "FAILURE", "PENDING"):
        return {"state": obs["state"], "sha": commit}
    ev = stage_c_verify._evidence(task, "VERIFYING")
    if ev.get("main_ci") == "success" and ev.get("merge_commit") == commit:
        return {"state": "SUCCESS", "sha": commit}
    return None


# ---------------------------------------------------------------------------- Stage C grant binding
IMPORT_CONTEXT = {"write", "stage_c", "remote_stage_c", "improvement"}
_GRANT_FIELDS = ("task_key", "source_sha", "issued_at", "expires_at", "issued_by", "handoff_id", "payload_sha256",
                 "lease_since", "claim_nonce", "publish_commit", "auto_publish")


def import_record(db: Session, task, lock: bool = False) -> tuple[str, dict] | None:
    """The durable import record of a Stage C task (its handoff-task mark, then the handoff row), or None for a
    native task. Never the mutable context: a task whose context names an import but has no mark, or whose mark
    disagrees with its context, is still an import, with an invalid record (every grant is then denied)."""
    mark = db.get(models.ControlState, TASK_PREFIX + task.key) if getattr(task, "key", None) else None
    hid = mark.value.get("id") if mark is not None and isinstance(mark.value, dict) else None
    ctx = task.context if isinstance(task.context, dict) else {}
    ref = ctx.get("remote_stage_c")
    claimed = isinstance(ref, dict) and ref.get("origin") == "production"
    if mark is not None and not isinstance(hid, str):
        return "", {}   # a durable mark without a usable id is a damaged import (denied), never a native task
    if hid is None:
        return ("", {}) if claimed else None
    row = _row(db, str(hid), lock=lock)
    hv = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
    if (hv.get("task_key") != task.key or not claimed or ref.get("id") != hid
            or ref.get("payload_sha256") != hv.get("payload_sha256")):
        return str(hid), {}
    return str(hid), hv


def imported(db: Session, task) -> bool:
    return import_record(db, task) is not None


def import_view(db: Session, task) -> dict | None:
    """Stage C's own Desk: the binding the founder's coding approval must name for an imported task (id, digest).
    None for a native task."""
    rec = import_record(db, task)
    if rec is None:
        return None
    hid, hv = rec
    return {"id": hid or None, "payload_sha256": hv.get("payload_sha256"), "origin_task_key": hv.get("origin_task_key"),
            # What an authorization would be refused for now (None: nothing): withdrawn, production's "open" stale, ...
            "denial": _import_denial(db, task, hv, _now(None))}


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
    """Class C, shared by every grant, claim and admission of an import: the receiver on, the record intact, not
    withdrawn by production, the content as released, the task open here, and production's signed "open" statement
    no older than OPEN_WINDOW at `now` (which callers read after their last lock). The founder's own per-task
    authorization on Stage C is the execution gate."""
    if not receiver_enabled():
        return "stage_c_handoff_receiver_off"
    if not hv:
        return "stage_c_handoff_authorization_mismatch"
    if hv.get("withdrawn_at"):
        return "stage_c_handoff_withdrawn"   # production closed the task: terminal, wins over everything else
    if _content_denial(db, task, hv):
        return "stage_c_handoff_content_changed"
    if task.status in CLOSED:
        return "stage_c_handoff_closed"
    if not open_current(hv, now):
        return "stage_c_handoff_open_stale"   # no recent signed "open" from production: it may be closed there
    return None


DELIVERY_EVIDENCE = "handoff.delivery_ready"   # audit action: the immutable delivery evidence of an import


def merge_denial(db: Session, task, head: str | None = None, margin: timedelta = MERGE_LEASE_MARGIN,
                 recording: bool = False) -> str | None:
    """The merge gate for an import (stage_c_ci._eligibility), on records that are never rewritten, not on the live
    (mutable, singleton) grant: the handoff still stands (_import_denial: receiver on, record intact, not withdrawn,
    content as released, task not closed, production's signed lease current), the newest delivery evidence of this
    task (record_delivery, append-only audit) names this handoff and repository and has the PR head as its commit,
    and no revocation (append-only audit) after that evidence names this task's grant (the delivery's or the founder's
    publication grant) or the delivery's grant nonce. A later authorization of
    another task changes none of these. The founder's own merge approval stays required (stage_c_ci,
    merge_authorization): a matching commit alone never authorizes a merge. The lease must also have `margin` left
    (MERGE_LEASE_MARGIN for a merge; publication_denial passes none). A native task has no handoff: only the founder's
    per-task revocation after its newest publication (the PR_OPEN audit) refuses it here.
    `recording`: GitHub already merged the PR, so only the immutable binding is checked (the newest delivery evidence
    names this handoff and repository, and its commit is the merged head). Authority (lease, withdrawal, close,
    revocation) is needed to cause a merge, never to record one that happened."""
    rec = import_record(db, task)
    if rec is None:
        opened = next((r.id for r in db.scalars(select(models.AuditLog).where(
            models.AuditLog.action == "improvement.advance", models.AuditLog.entity_type == "task",
            models.AuditLog.entity_key == task.key, models.AuditLog.task_id == task.id)
            .order_by(models.AuditLog.id.desc())) if (r.after or {}).get("stage") == "PR_OPEN"), 0)
        return TASK_REVOKED if not recording and task_revoked(db, task, opened, head) else None
    hid, hv = rec
    now = _now(None)
    if not recording and (denial := _import_denial(db, task, hv, now)):
        return denial
    if not recording and not open_current(hv, now + margin):
        return "stage_c_handoff_lease_short"   # current, but too close to its end for the merge call to finish
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == DELIVERY_EVIDENCE, models.AuditLog.entity_key == task.key,
        models.AuditLog.task_id == task.id).order_by(models.AuditLog.id.desc()).limit(1)).first()
    ev = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    if (not hid or ev.get("handoff_id") != hid or ev.get("payload_sha256") != hv.get("payload_sha256")
            or ev.get("repository") != control.AUTH_REPOSITORY or not ev.get("grant_nonce")):
        return "stage_c_handoff_delivery_unrecorded"
    if not isinstance(head, str) or not re.fullmatch(_SHA40, head) or ev.get("commit") != head:
        return "stage_c_handoff_merge_commit_mismatch"
    if recording:
        return None
    if task_revoked(db, task, entry.id, head):   # the founder's per-task revocation after this delivery: forever
        return TASK_REVOKED
    revoked = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "stage-c.authorization.revoke", models.AuditLog.id > entry.id)).all()
    if any((r.before or {}).get("claim_nonce") == ev["grant_nonce"] or (r.before or {}).get("task_key") == task.key
           for r in revoked):
        return "stage_c_authorization_revoked"
    return None


MERGE_OBSERVED = "improvement.merge_observed"   # audit action: Stage C's first observation of an import's merge


def merge_observation(db: Session, task, head: str | None) -> dict | None:
    """Stage C's record of observing this import's merge of `head` (the reconcile and merge-pr's merge-complete use this
    same function), written once at the first observation and returned unchanged afterwards. None for a native task.
    Facts only: the head, the authorization issued for it if any (scripts/merge-pr authorize), and whether the
    handoff's authority stood by Stage C's own state at that moment (merge_denial with no margin: not withdrawn, no
    revocation after the delivery evidence, lease current, head == the evidence commit). No GitHub timestamp is
    compared with any clock. Acthelm does NOT attribute a merge to an invocation: GitHub cannot tell a script merge
    from a UI merge by the same founder account. The preventive gates (authorize, the re-check right before the
    bounded merge call, lease margin, founder-only merge) are the control; this is a fact log and a detective flag
    (observed after the authority ended: founder look; false positives possible, fail-safe)."""
    if import_record(db, task) is None:
        return None
    for r in db.scalars(select(models.AuditLog).where(
            models.AuditLog.action == MERGE_OBSERVED, models.AuditLog.entity_type == "task",
            models.AuditLog.entity_key == task.key, models.AuditLog.task_id == task.id)):
        if (r.after or {}).get("head_sha") == head:
            return dict(r.after)
    issued = next((r.id for r in db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "improvement.merge_authorized", models.AuditLog.entity_type == "task",
        models.AuditLog.entity_key == task.key, models.AuditLog.task_id == task.id,
        models.AuditLog.actor == "scripts/merge-pr").order_by(models.AuditLog.id.desc()))
        if (r.after or {}).get("head_sha") == head), None)
    denial = merge_denial(db, task, head=head, margin=timedelta(0))
    after = {"head_sha": head, "authorization_issued": issued, "observed_with_authority_standing": denial is None,
             "authority_denial": denial}
    audit.record(db, actor="company-worker", action=MERGE_OBSERVED, entity_type="task", entity_key=task.key,
                 task_id=task.id, after=after)
    db.flush()
    return after


def merge_after_authority(db: Session, task, head: str | None) -> str | None:
    """The detective flag of an import's merge, from its observation (merge_observation): the reason the authority did
    not stand when Stage C first observed the merge, else None (and None for a native task)."""
    obs = merge_observation(db, task, head)
    if obs is None:
        return None   # a native task
    # Standing only when the record says exactly True: missing, None or anything else is never treated as standing.
    return None if obs.get("observed_with_authority_standing") is True else (
        obs.get("authority_denial") or "observed_after_authority_ended")


def publish_grant(db: Session, task, run_id: int) -> str | None:
    """The delivery commit the founder's publication grant names (control.authorize_pilot publish_commit), when run
    `run_id` consumed it for this import; else None (a coding grant, or a native task). Read once after the claim."""
    grant = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
    if (import_record(db, task) is None or gv.get("task_key") != task.key or type(run_id) is not int
            or gv.get("consumed_by_run_id") != run_id or not gv.get("publish_commit")):
        return None
    # The founder's AUDITED issue record names the commit, never the mutable live row (publication_denial also
    # refuses while the live row disagrees with it).
    commit = _audited_issue(db, gv).get("publish_commit")
    return commit if isinstance(commit, str) and re.fullmatch(_SHA40, commit) else "0" * 40   # unaudited: no match


def publication_denial(db: Session, task, run_id: int, commit: str, kind: str | None = None) -> str | None:
    """The founder-authorized publication of an import (stage_c_worker before_publish, under the task lock, before the
    push and again right before it): run `run_id` still holds the grant it consumed (run_denial: handoff standing,
    lease current, not revoked), and `commit`, the one that grant names (publish_grant), is the newest immutable
    delivery evidence's commit under no later revocation (merge_denial: the same check the merge gate makes). Nothing
    else is ever pushed for an import. Right before a write (`kind` push or pr) the lease must also have
    PUBLISH_LEASE_MARGIN[kind] left, so the write ends before production's earliest close; a lease too short refuses
    (the task goes back to READY and is retried under a fresh lease). None: it may be published."""
    if import_record(db, task) is None:
        return "stage_c_handoff_not_imported"
    grant = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
    # An armed coding grant (auto path) names no commit: its binding is the newest delivery evidence (merge_denial
    # head=commit below) plus the committed per-write permit for exactly that commit (publication_permit).
    if not auto_publish_armed(db, task, run_id) and (
            gv.get("publish_commit") != commit or _audited_issue(db, gv).get("publish_commit") != commit):
        return "stage_c_handoff_publish_commit_mismatch"   # the live grant no longer says what the founder issued
    return run_denial(db, task, run_id) or merge_denial(
        db, task, head=commit, margin=PUBLISH_LEASE_MARGIN.get(kind, timedelta(0)))


TASK_REVOKE = "stage-c.task.revoke"           # audit action: the founder's per-task revocation (append-only)
TASK_REVOKE_INVESTIGATED = "stage-c.task.revoke_investigated"
TASK_REVOKED = "stage_c_task_authority_revoked"


def _audited_issue(db: Session, gv: dict) -> dict:
    """The founder's audited issue record of grant `gv` (the newest stage-c.authorization.issue row by its issuer for
    the same task and issue time), or {}."""
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "stage-c.authorization.issue",
        models.AuditLog.entity_key == control.PILOT_AUTHORIZATION,
        models.AuditLog.actor == gv.get("issued_by")).order_by(models.AuditLog.id.desc())).first()
    after = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    return after if (after.get("task_key") == gv.get("task_key") and after.get("issued_at") == gv.get("issued_at")
                     and gv.get("task_key")) else {}


def _grant_issue_id(db: Session, gv: dict) -> int:
    """The audit id of grant `gv`'s issue (0 when unknown: then every revocation of its task is newer)."""
    entry = db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == "stage-c.authorization.issue",
        models.AuditLog.entity_key == control.PILOT_AUTHORIZATION,
        models.AuditLog.actor == gv.get("issued_by")).order_by(models.AuditLog.id.desc())).first()
    after = entry.after if entry is not None and isinstance(entry.after, dict) else {}
    return entry.id if (entry is not None and after.get("task_key") == gv.get("task_key")
                        and after.get("issued_at") == gv.get("issued_at")) else 0


def task_revoked(db: Session, task, after_id: int, head: str | None = None, run_id: int | None = None) -> bool:
    """The founder revoked this task's Stage C authority after audit row `after_id` (the delivery evidence, or the
    grant's issue): a persistent, founder-only, task-scoped record (revoke_task_authority). A head-scoped revocation
    blocks only that delivery head. Another task's authorization never clears or shadows it: it is keyed by this
    task, never by the singleton grant row. Only a newer issuance or delivery after it is unaffected.
    `run_id`: only a revocation that found that run still going."""
    for r in db.scalars(select(models.AuditLog).where(
            models.AuditLog.action == TASK_REVOKE, models.AuditLog.entity_type == "task",
            models.AuditLog.entity_key == task.key, models.AuditLog.task_id == task.id,
            models.AuditLog.id > (after_id or 0))):
        scoped = (r.after or {}).get("delivery_head")
        if (approval_identity.is_founder_id(r.actor) and (scoped is None or (head is not None and scoped == head))
                and (run_id is None or run_id in ((r.after or {}).get("pending_unknown_runs") or []))):
            return True
    return False


def revoke_task_authority(db: Session, task, *, founder: str, reason: str, delivery_head: str | None = None) -> dict:
    """The founder's per-task revocation (POST /stage-c/tasks/{key}/revoke-authority): an append-only audit row that
    merge_denial, run_denial, grant_denial and publication_denial honour for this task from now on (a NEW audited
    issuance or delivery after it is unaffected). A native task too: its claims (control._authorization_denial, and
    never again by a standing authorization), its run going now (run_denial) and its merge (merge_denial).
    External operations still in flight (a STARTED run's push, PR creation or merge) are never restarted: they are
    recorded as pending-unknown, and the reconcile investigates their outcome (investigate_revoked) and records the
    facts. Caller commits."""
    if not approval_identity.is_founder_id(founder):
        raise PermissionError("only a verified founder identity may revoke a task's Stage C authority")
    if delivery_head is not None and not re.fullmatch(_SHA40, delivery_head):
        raise ValueError("delivery head must be a 40-hex commit")
    pending = [r.id for r in db.scalars(select(models.AgentRun).where(
        models.AgentRun.task_id == task.id, models.AgentRun.status == enums.AgentRunStatus.STARTED))]
    after = {"task_key": task.key, "delivery_head": delivery_head, "reason": reason, "pending_unknown_runs": pending}
    entry = audit.record(db, actor=founder, action=TASK_REVOKE, entity_type="task", entity_key=task.key,
                         task_id=task.id, reason=reason, after=after)
    db.flush()
    return {"revocation_id": entry.id, **after}


def investigate_revoked(db: Session, list_prs: Callable[[str], list | None]) -> list[dict]:
    """Reconcile: for each per-task revocation that left external operations pending-unknown, read GitHub (every PR of
    the task branch, any state) and record the facts once: the PRs whose head is one of the task's delivery-evidence
    commits, with their state. Nothing is restarted or closed here. An unreadable answer is retried next pass."""
    done = {(r.after or {}).get("revocation_id") for r in db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == TASK_REVOKE_INVESTIGATED))}
    out = []
    for r in db.scalars(select(models.AuditLog).where(models.AuditLog.action == TASK_REVOKE)).all():
        after = r.after if isinstance(r.after, dict) else {}
        if r.id in done or not after.get("pending_unknown_runs"):
            continue
        commits = {(e.after or {}).get("commit") for e in db.scalars(select(models.AuditLog).where(
            models.AuditLog.action == DELIVERY_EVIDENCE, models.AuditLog.entity_key == r.entity_key))}
        try:
            pulls = list_prs(f"task/{r.entity_key}")
        except Exception:  # noqa: BLE001 - unreadable: retried next pass
            pulls = None
        if not isinstance(pulls, list):
            continue
        found = [{"number": p.get("number"), "state": p.get("state"), "head_sha": p.get("head_sha")}
                 for p in pulls if isinstance(p, dict) and p.get("head_sha") in commits]
        audit.record(db, actor="company-worker", action=TASK_REVOKE_INVESTIGATED, entity_type="task",
                     entity_key=r.entity_key, task_id=r.task_id,
                     after={"revocation_id": r.id, "prs": found, "pending_unknown_runs": after["pending_unknown_runs"]})
        db.commit()
        out.append({"task": r.entity_key, "prs": found})
    return out


# ---------------------------------------------------------------------------- R4a-2b automatic publication
PUBLICATION_OFF = "stage_c_auto_publication_off"
PERMIT_WAIT = 3 * POLL_EVERY + timedelta(seconds=DEADLINE_S)   # two polls of production's renewal loop, and slack
PERMIT_STEP_S = 5.0


def auto_publish_armed(db: Session, task, run_id: int) -> bool:
    """The import's coding grant that run `run_id` consumed is armed by the founder for automatic publication
    (control.authorize_pilot auto_publish, part of its audited issue record). Off on this host: never."""
    if not auto_publish_enabled() or import_record(db, task) is None or type(run_id) is not int:
        return False
    grant = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
    return (gv.get("auto_publish") is True and gv.get("task_key") == task.key
            and gv.get("consumed_by_run_id") == run_id and not gv.get("publish_commit"))


def publication_permit(db: Session, task, run_id: int, change: str, wait: Callable[[float], None],
                       kind: str = "pr") -> str | None:
    """Stage C, immediately before ONE GitHub write (a push or a PR creation) of commit `change` for an import, in run
    `run_id`: a publication permit production COMMITTED (publish_permit) for exactly this task, change and request
    nonce, in a signed answer newer than every earlier one, under the current lease and this run's grant. Single use.
    Asks by putting the request in its report, then waits (committing, so no lock is held) at most PERMIT_WAIT:
    production unreachable, paused, closing or the task changed means no permit, and nothing is published (fail
    closed). The caller re-checks its authority afterwards (its row lock was released while waiting).
    Two grants may ask: an armed coding grant, and the founder's publication grant for exactly `change`. The founder's
    grant authorizes Stage C's write, but production holds the founder's close: only its committed permit
    (publication_permitted) makes that close wait for the cleanup of what was published (_finalize).
    Every write is recorded (publish_used) and committed before it starts, so a PR creation that completes after its
    local timeout is never taken for "nothing published" (_cleanup_state). With the feature off, a founder-granted write
    is only recorded: production issues no permit then."""
    rec = import_record(db, task)
    if rec is None or not rec[0]:
        return "stage_c_handoff_not_imported"
    if not (auto_publish_armed(db, task, run_id) or publish_grant(db, task, run_id) == change):
        return PUBLICATION_OFF
    hid = rec[0]
    if not isinstance(change, str) or not re.fullmatch(_SHA40, change) or kind not in ("push", "pr"):
        return "stage_c_publication_change_invalid"
    deadline = time.monotonic() + PERMIT_WAIT.total_seconds()
    while True:
        if denial := run_denial(db, task, run_id):
            db.commit()
            return denial
        grant = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
        gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
        row = _row(db, hid, lock=True)
        hv = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
        # The request (and so the permit answering it) is bound to this import, its grant, the run that consumed it,
        # the current lease, the commit and the kind of write: a permit never carries over to another of any of them.
        binding = {"change": change, "grant": gv.get("claim_nonce"), "run": run_id, "lease": hv.get("lease_since"),
                   "kind": kind}
        req, got = hv.get("publish_request"), hv.get("open_publish") or {}
        used = [u for u in hv.get("publish_used") or [] if isinstance(u, dict)]
        bound = isinstance(req, dict) and all(req.get(k) == v for k, v in binding.items())
        # Single use: a used request is cleared, so a replayed permit never matches the next request's fresh nonce.
        permitted = bound and got.get("nonce") == req.get("nonce") and got.get("change") == change
        if permitted or not auto_publish_enabled():
            # A push creates no PR (outcome NONE); a PR creation's outcome is UNKNOWN until the run records it
            # (record_publication) or a later cleanup finds the PR.
            use = {"nonce": req["nonce"] if permitted else None, "change": change, "run": run_id,
                   "at": _now(None).isoformat(), "kind": kind,
                   "outcome": "NONE" if kind == "push" else "UNKNOWN"}
            row.value = {**hv, "publish_request": None, "publish_used": (used + [use])[-50:]}
            audit.record(db, actor="company-worker", entity_type="task", entity_key=task.key, task_id=task.id,
                         action="handoff.publish_permit_used" if permitted else "handoff.publish_attempt",
                         after={"id": hid, **use, "seq": hv.get("seq")})
            db.commit()
            return None
        if not bound:
            row.value = {**hv, "publish_request": {"nonce": uuid.uuid4().hex, **binding}}
        db.commit()
        if time.monotonic() >= deadline:
            return "stage_c_publication_permit_missing"
        wait(PERMIT_STEP_S)


def publication_not_sent(db: Session, task, run_id: int) -> None:
    """Stage C worker: the authority re-check after publication_permit refused the PR creation, so run `run_id` never
    sent it. Its recorded outcome becomes NONE; left UNKNOWN, it would hold a later cleanup PENDING for a PR that cannot
    exist. Only that refusal says so, never an error or timeout of the creation itself. Caller commits."""
    rec = import_record(db, task)
    row = _row(db, rec[0], lock=True) if rec is not None and rec[0] else None
    hv = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
    used = [dict(u) if isinstance(u, dict) else u for u in hv.get("publish_used") or []]
    last = used[-1] if used and isinstance(used[-1], dict) else {}
    if last.get("kind") == "pr" and last.get("run") == run_id and last.get("outcome") == "UNKNOWN":
        last["outcome"] = "NONE"
        row.value = {**hv, "publish_used": used}


def record_publication(db: Session, task, change: str, pr_url: str) -> None:
    """Stage C worker: the recorded outcome of a PR creation this service was permitted (publish returned PR_OPEN):
    that permit's outcome becomes CREATED with the PR number, so a later withdrawal's cleanup closes exactly the PRs
    this service opened. Caller commits. A PR creation whose outcome the run could not establish stays UNKNOWN."""
    rec = import_record(db, task)
    m = re.fullmatch(r"https://github\.com/[^/]+/[^/]+/pull/([1-9][0-9]{0,9})", pr_url or "")
    if rec is None or not rec[0] or m is None:
        return
    row = _row(db, rec[0], lock=True)
    hv = dict(row.value) if row is not None and isinstance(row.value, dict) else {}
    used = [dict(u) for u in hv.get("publish_used") or [] if isinstance(u, dict)]
    for use in reversed(used):
        if use.get("kind") == "pr" and use.get("change") == change and use.get("outcome") == "UNKNOWN":
            use.update(outcome="CREATED", pr=int(m.group(1)))
            row.value = {**hv, "publish_used": used}
            audit.record(db, actor="company-worker", action="handoff.publication_recorded", entity_type="task",
                         entity_key=task.key, task_id=task.id, after={"change": change, "pr": int(m.group(1))})
            return


def _cleanup_state(hv: dict, found: dict[int, str] | None) -> str:
    """DONE only when every permitted PR creation's outcome is explicitly known and its PR is confirmed not open.
    `found`: the PRs of the branch whose head is a commit this service was permitted to publish (number -> state,
    all now closed). A CREATED PR must be listed; an UNKNOWN outcome needs at least one listed PR of its commit. "No PR
    found" is never proof; a failed or unreadable GitHub answer stays PENDING. Elapsed time never decides it.
    An import with a delivery commit but no recorded PR creation never started one, automatic or founder-granted
    (publication_permit records each before it starts), so an empty answer ends it. NONE: refused before it was sent
    (publication_not_sent)."""
    if found is None:
        return "PENDING"
    for use in hv.get("publish_used") or []:
        if not isinstance(use, dict) or use.get("kind") not in ("push", "pr"):
            return "PENDING"   # an unreadable permit record: unknown
        if use["kind"] == "pr" and use.get("outcome") != "NONE" and not (
                (use.get("outcome") == "CREATED" and use.get("pr") in found)
                or (use.get("outcome") == "UNKNOWN" and found)):
            return "PENDING"
    return "DONE"


def _delivery_commits(db: Session, task_key: str) -> set:
    """Every commit an import recorded as its delivery (append-only DELIVERY_EVIDENCE), for its withdrawal cleanup."""
    return {(r.after or {}).get("commit") for r in db.scalars(select(models.AuditLog).where(
        models.AuditLog.action == DELIVERY_EVIDENCE, models.AuditLog.entity_key == task_key))
        if isinstance((r.after or {}).get("commit"), str) and re.fullmatch(_SHA40, (r.after or {}).get("commit"))}


def cleanup_withdrawn(db: Session, close_prs: Callable[[str, set], dict | None]) -> list[dict]:
    """Stage C worker: for every withdrawn import that published, close the open PRs of its task branch that this
    service opened (head commit one it was permitted to publish) and record the cleanup DONE or PENDING
    (_cleanup_state), audited and reported to production. close_prs(branch, changes) closes those still open and
    returns them all, every one now confirmed not open; None when GitHub could not be read or a close failed. A
    PENDING cleanup is persisted on the import, survives restarts and outages, is retried, and never becomes DONE by
    itself. The delivery-evidence commits count as this service's too: a push or PR creation that completed on GitHub
    after its local timeout, or a founder-granted publication, is discovered and closed after a withdrawal even when no
    permit outcome recorded it. Off on this host: nothing is closed."""
    if not auto_publish_enabled():
        return []
    out = []
    rows = db.scalars(select(models.ControlState).where(models.ControlState.key.like(KEY_PREFIX + "%"))).all()
    pending = [(r.key, dict(r.value)) for r in rows if isinstance(r.value, dict) and r.value.get("withdrawn_at")
               and r.value.get("task_key") and r.value.get("cleanup") != "DONE"]
    delivered = {key: _delivery_commits(db, hv["task_key"]) for key, hv in pending}
    pending = [(key, hv) for key, hv in pending if hv.get("publish_used") or delivered[key]]
    db.commit()
    for key, hv in pending:
        branch = f"task/{hv['task_key']}"
        changes = {u["change"] for u in hv.get("publish_used") or []
                   if isinstance(u, dict) and isinstance(u.get("change"), str)} | delivered[key]
        try:
            found = close_prs(branch, changes)
        except Exception:  # noqa: BLE001 - an unknown outcome stays pending
            found = None
        found = found if isinstance(found, dict) and all(type(n) is int for n in found) else None
        state = _cleanup_state(hv, found)
        row = db.scalar(select(models.ControlState).where(models.ControlState.key == key).with_for_update())
        if row is not None and isinstance(row.value, dict) and row.value.get("cleanup") != state:
            row.value = {**row.value, "cleanup": state}
            audit.record(db, actor="company-worker", action="handoff.cleanup", entity_type="control_state",
                         entity_key=key, after={"branch": branch, "cleanup": state,
                                                "found": sorted(found) if found is not None else None})
        db.commit()
        out.append({"import": key, "cleanup": state})
    return out


def verify_cleanup(db: Session, list_prs: Callable[[str], list | None]) -> list[str]:
    """Production worker: for every CLEANUP_PENDING task, production's own check that what Stage C published is
    withdrawn: Stage C's newest report says DONE (necessary, never sufficient) AND GitHub, read by production itself,
    lists no open PR for the task branch (list_prs(branch): every PR of the branch, any state; None when unreadable).
    Then cleanup DONE is recorded (audited) and the next finalize applies the close. Returns the task keys verified."""
    out = []
    for task, remote in _work(db, end=False):
        if remote.get("close_state") != "CLEANUP_PENDING" or not remote.get("remote_task_key"):
            continue
        stored = (task.artifacts or {}).get("remote_stage_c") if isinstance(task.artifacts, dict) else None
        reported = ((stored or {}).get("snapshot") or {}).get("cleanup") if isinstance(stored, dict) else None
        if reported != "DONE":
            continue
        branch = f"task/{remote['remote_task_key']}"
        db.commit()   # no lock or transaction across the GitHub read
        try:
            pulls = list_prs(branch)
        except Exception:  # noqa: BLE001 - unreadable: stays pending
            pulls = None
        if not isinstance(pulls, list) or any(not isinstance(p, dict) or p.get("state") not in ("closed", "merged")
                                              for p in pulls):
            continue
        task = _locked(db, task.id)
        remote = _remote(db, task) if task is not None else None
        if remote is not None and remote.get("close_state") == "CLEANUP_PENDING":
            _transition(db, task, "handoff.cleanup_verified", after_extra={"branch": branch, "prs": len(pulls)},
                        cleanup="DONE")
            out.append(task.key)
        db.commit()
    return out


def record_consumption(db: Session, task, run_id: int) -> None:
    """Under the claim's locks (task -> grant -> handoff row): the run that consumed this import's grant, and the
    grant's claim nonce production confirmed (grant_denial required it). Every later step of that run accepts only
    this grant for this run (run_denial). Caller commits with the claim."""
    rec = import_record(db, task, lock=True)
    grant = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
    if rec is None or not rec[0]:
        return
    row = _row(db, rec[0], lock=True)
    if row is not None and isinstance(row.value, dict):
        row.value = {**row.value, "consumed": {"run": run_id, "nonce": gv.get("claim_nonce")}}


def record_delivery(db: Session, task, run_id: int, commit: str, evidence: dict) -> str | None:
    """Stage C worker, DELIVERY_READY, under the task lock and committed with the outcome: the delivery evidence,
    written once as an append-only audit row and never rewritten, only while run `run_id` still holds the grant it
    consumed (run_denial). It binds task, run, handoff, grant (claim nonce, issue time), repository and commit; the
    merge gate reads only this record (merge_denial). Returns the denial (nothing written) or None."""
    if import_record(db, task, lock=True) is None:
        return None
    if denial := run_denial(db, task, run_id):
        return denial
    hid, hv = import_record(db, task)
    gv = db.get(models.ControlState, control.PILOT_AUTHORIZATION).value
    audit.record(db, actor="company-worker", action=DELIVERY_EVIDENCE, entity_type="task", entity_key=task.key,
                 task_id=task.id, after={"run_id": run_id, "handoff_id": hid, "payload_sha256": hv.get("payload_sha256"),
                                         "grant_nonce": gv.get("claim_nonce"), "grant_issued_at": gv.get("issued_at"),
                                         "repository": control.AUTH_REPOSITORY, "commit": commit,
                                         "base": evidence.get("base"), "fingerprint": evidence.get("fingerprint"),
                                         "bundle": evidence.get("bundle")})
    return None


def run_denial(db: Session, task, run_id: int | None) -> str | None:
    """For run `run_id` already going (stage_c_worker step checks and its delivery evidence, under the task lock): the
    grant and claim checks (_import_denial), plus the grant that run actually consumed: the pilot
    grant was consumed by that run, its claim nonce is the one recorded at that claim (record_consumption), and it is
    still this import's, not revoked, and issued under the lease that is current now. A later-created, unused or
    other run's grant is refused; a run whose lease lapsed, even briefly, never continues. A native run (one-task or
    standing grant) is refused only by a per-task revocation that found it going; its claim checked the earlier ones."""
    rec = import_record(db, task)
    if rec is None:
        return TASK_REVOKED if type(run_id) is int and task_revoked(db, task, 0, run_id=run_id) else None
    if denial := _import_denial(db, task, rec[1], _now(None)):
        return denial
    grant = db.get(models.ControlState, control.PILOT_AUTHORIZATION)
    gv = grant.value if grant is not None and isinstance(grant.value, dict) else {}
    if gv.get("task_key") != task.key or gv.get("handoff_id") != rec[0]:
        return "stage_c_handoff_authorization_mismatch"
    if gv.get("revoked_at"):
        return "stage_c_authorization_revoked"   # control.revoke_pilot_authorization kept the in-flight binding
    consumed = rec[1].get("consumed") if isinstance(rec[1].get("consumed"), dict) else {}
    if (type(run_id) is not int or not gv.get("consumed_at") or gv.get("consumed_by_run_id") != run_id
            or consumed.get("run") != run_id or not consumed.get("nonce") or gv.get("claim_nonce") != consumed["nonce"]):
        return "stage_c_handoff_run_grant_mismatch"
    if gv.get("lease_since") != rec[1].get("lease_since"):
        return "stage_c_handoff_lease_lapsed"
    if task_revoked(db, task, _grant_issue_id(db, gv)):
        return TASK_REVOKED
    return None


def runnable_import(db: Session, task, now: datetime | None = None) -> bool:
    """The worker's opt-in for an import (stored without `autonomous`): only while _import_denial finds nothing."""
    rec = import_record(db, task)
    return rec is not None and _import_denial(db, task, rec[1], _now(now)) is None


def grant_denial(db: Session, task, value: dict, now: datetime | None = None, lock: bool = False) -> str | None:
    """An imported task's pilot grant must be issued for exactly this handoff and digest (and its issue audit must
    say so), and _import_denial must find nothing. There is no standing-grant fallback. A claim passes lock=True: the
    handoff row is then read under its lock (task -> grant -> handoff row), so a concurrent "open" (new lease or
    nonce) or withdrawal is serialized with the spend. None for a native task: control checks its grants."""
    rec = import_record(db, task, lock=lock)
    if rec is None:
        return None
    hid, hv = rec
    if (not isinstance(value, dict) or not hid or value.get("handoff_id") != hid
            or value.get("payload_sha256") != hv.get("payload_sha256")
            or not control._issue_audited(db, value, fields=_GRANT_FIELDS)):
        return "stage_c_handoff_authorization_mismatch"
    if value.get("lease_since") != hv.get("lease_since"):
        return "stage_c_handoff_lease_lapsed"   # issued under a lease that has since run out: never revived
    if denial := _import_denial(db, task, hv, _now(now)):
        return denial
    if (not value.get("claim_nonce") or value.get("claim_nonce") != hv.get("claim_nonce")
            or hv.get("open_nonce") != value.get("claim_nonce")):
        return "stage_c_handoff_awaiting_production"   # production has not confirmed this grant while open
    if task_revoked(db, task, _grant_issue_id(db, value)):
        return TASK_REVOKED
    return None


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
    nonce = uuid.uuid4().hex   # this grant's claim nonce: claimable only once production echoes it while open
    row.value = {**hv, "first_authorized_at": hv.get("first_authorized_at") or now.isoformat(), "claim_nonce": nonce}
    return {"handoff_id": handoff_id, "payload_sha256": payload_sha256, "lease_since": hv.get("lease_since"),
            "claim_nonce": nonce}, now
