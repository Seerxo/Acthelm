"""Release gateway service (G3): turns new commits on main into signed release manifests, with no human step for
low-risk changes. Design: docs/security/RELEASE_GATEWAY.md. Standard library only, like app/release_gateway.py.

Runs as its own Unix user outside Docker (host condition H2), from a timer:  python3 -m app.release_gateway_service
Each tick, at most one candidate (origin/main):

  fetch -> nothing new? stop -> diff, changed paths, payload digest from its own clone
        -> trusted checks (its own offline container) -> signed review via company-review-signer (fresh nonce)
        -> manifest -> LOW: gateway_approve + sign -> outbox      HIGH: founder queue (unsigned draft)

Never trusted: GitHub workflow results, merge identities, PostgreSQL rows. Every refusal is recorded with its
reason. Attempts per commit are bounded (MAX_ATTEMPTS); a commit that was checked, reviewed and failed is not
retried, so a model call is never repeated for the same content. The host verifier re-checks everything.
"""
import fcntl
import hashlib
import http.client
import json
import re
import socket
import os
import secrets
import signal
import stat
import subprocess
import sys
import threading
import time
import tempfile
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import release_gateway as rg

MAX_ATTEMPTS = 3                     # per candidate commit, for infrastructure failures only
IDENTITY_MAX_AGE = timedelta(minutes=15)
MANIFEST_LIFETIME = timedelta(hours=2)
REVIEW_TIMEOUT_S = rg.REVIEW_TIMEOUT_S
MAX_BUILD_RECORD = 1 << 20           # a build record is a few KiB; the gateway reads nothing bigger
OSV_URL, OSV_TIMEOUT_S, MAX_OSV_RESPONSE, MAX_OSV_VULNS = "https://api.osv.dev/v1", 30, 4 << 20, 64
PYPI_URL, PYPI_TIMEOUT_S, MAX_PYPI_RESPONSE = "https://pypi.org/pypi", 30, 8 << 20
MAX_PROVENANCE_PINS, PROVENANCE_BUDGET_S, OSV_BUDGET_S = 512, 600, 300


class _hard_deadline:
    """Bound the complete evidence collection even if a response drips data within its socket timeout."""
    def __init__(self, seconds: int):
        self.seconds, self.armed = seconds, False

    def _fire(self, signum, frame):
        raise TimeoutError(f"dependency evidence exceeded {self.seconds} seconds")

    def __enter__(self):
        if threading.current_thread() is threading.main_thread():
            self.previous = signal.signal(signal.SIGALRM, self._fire)
            signal.setitimer(signal.ITIMER_REAL, self.seconds)
            self.armed = True
        return self

    def __exit__(self, *exc):
        if self.armed:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, self.previous)
        return False


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _fetch(url: str, body: dict | None, timeout: int, cap: int, what: str) -> bytes:
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(),
                                     headers={"content-type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        if response.status != 200 or response.geturl() != url:
            raise RuntimeError(f"{what} answered HTTP {response.status} from another URL")
        raw = response.read(cap + 1)
        if len(raw) > cap:
            raise RuntimeError(f"{what} answered more than {cap} bytes")
        declared = response.getheader("Content-Length")
        if declared is not None and (not declared.isdigit() or int(declared) != len(raw)):
            raise RuntimeError(f"{what} answered a truncated or malformed body")
        return raw


def _pypi_fetch(name: str, version: str) -> bytes:
    return _fetch(f"{PYPI_URL}/{name}/{version}/json", None, PYPI_TIMEOUT_S, MAX_PYPI_RESPONSE, "PyPI")


def provenance_evidence(lock_text: str, now: datetime, fetch=_pypi_fetch, monotonic=time.monotonic) -> dict:
    """Check every lock hash against the exact PyPI project release; errors never count as evidence."""
    with _hard_deadline(PROVENANCE_BUDGET_S):
        return _provenance_evidence(lock_text, now, fetch, monotonic)


def _provenance_evidence(lock_text: str, now: datetime, fetch, monotonic) -> dict:
    locked = rg.parse_lock(lock_text, hashed=True)
    if len(locked) > MAX_PROVENANCE_PINS:
        raise rg.Refused(f"the lock has {len(locked)} pins, more than {MAX_PROVENANCE_PINS}")
    deadline, seen = monotonic() + PROVENANCE_BUDGET_S, []
    for (name, version, _), hashes in locked:
        if monotonic() > deadline:
            raise TimeoutError("the PyPI provenance check exceeded its time budget")
        raw = fetch(name, version)
        if monotonic() > deadline:
            raise TimeoutError("the PyPI provenance check exceeded its time budget")
        seen.append(hashlib.sha256(raw).hexdigest())
        answer = json.loads(raw, object_pairs_hook=_unique_keys)
        files = answer.get("urls") if isinstance(answer, dict) else None
        info = answer.get("info") if isinstance(answer, dict) else None
        if not isinstance(info, dict) or info.get("version") != version \
                or not isinstance(info.get("name"), str) or rg.pep503(info["name"]) != name \
                or not isinstance(files, list) or not files:
            raise ValueError(f"PyPI answered another project or version, or no files, for {name}=={version}")
        published = set()
        for item in files:
            digests = item.get("digests") if isinstance(item, dict) else None
            digest = digests.get("sha256") if isinstance(digests, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"PyPI answered a malformed digest for {name}=={version}")
            published.add(digest)
        unknown = sorted(set(hashes) - published)
        if unknown:
            raise rg.Refused(f"the lock's hash sha256:{unknown[0]} for {name}=={version} is not published by PyPI")
    return {"source": rg.PROVENANCE_SOURCE, "queried_at": now.isoformat(),
            "response_sha256": hashlib.sha256(rg.canonical(seen)).hexdigest(),
            "pins": len(locked), "hashes": sum(len(hashes) for _, hashes in locked)}


def _osv_fetch(path: str, body: dict) -> bytes:
    return _fetch(f"{OSV_URL}/{path}", body, OSV_TIMEOUT_S, MAX_OSV_RESPONSE, "OSV")


def _osv_result_ok(result) -> bool:
    """Validate one complete POST /v1/querybatch result.

    The documented batch API returns vulnerability IDs and modified
    timestamps only, unlike /v1/query and /v1/vulns/{id}.
    https://google.github.io/osv.dev/post-v1-querybatch/

    Paginated responses are deliberately refused: a partial result
    must never be treated as complete dependency evidence.
    """
    if not isinstance(result, dict) or set(result) - {"vulns"}:
        return False
    vulns = result.get("vulns", [])
    return isinstance(vulns, list) and all(isinstance(v, dict) and set(v) == {"id", "modified"}
                                           and isinstance(v["id"], str) and isinstance(v["modified"], str)
                                           for v in vulns)


def osv_evidence(facts: dict, now: datetime, fetch=_osv_fetch, monotonic=time.monotonic) -> dict:
    """Query exact installed, pinned and changed-from versions; reject partial or malformed OSV batches."""
    with _hard_deadline(OSV_BUDGET_S):
        return _osv_evidence(facts, now, fetch, monotonic)


def _osv_evidence(facts: dict, now: datetime, fetch, monotonic) -> dict:
    queries = rg.osv_queries(facts["installed"]["packages"], facts["pins"], facts["pins_changed"])
    deadline = monotonic() + OSV_BUDGET_S
    raw = fetch("querybatch", {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v}
                                           for n, v in queries]})
    if monotonic() > deadline:
        raise TimeoutError("the OSV queries exceeded their time budget")
    digest = hashlib.sha256(raw).hexdigest()
    answer = json.loads(raw, object_pairs_hook=_unique_keys)
    results = answer.get("results") if isinstance(answer, dict) and set(answer) == {"results"} else None
    if not isinstance(results, list) or len(results) != len(queries) or not all(map(_osv_result_ok, results)):
        raise ValueError("OSV answered a malformed, partial or paginated batch")
    vulnerable = {f"{name}=={version}": sorted({item["id"] for item in result["vulns"]})
                  for (name, version), result in zip(queries, results) if result.get("vulns")}
    ids = sorted({item for found in vulnerable.values() for item in found})
    if len(ids) > MAX_OSV_VULNS or not all(re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", item) for item in ids):
        raise ValueError("OSV named too many or malformed advisories")
    return {"source": rg.OSV_SOURCE, "queried_at": now.isoformat(), "response_sha256": digest,
            "vulnerable": vulnerable}


def advisory_evidence(advisory: str, package: str, gateway_key: Path, now: datetime, fetch=_fetch) -> bytes:
    """`advisory-evidence ID NAME==VERSION OUT`, run by the founder as the gateway user: the official OSV
    single-advisory answer, collected (no redirect, size-capped, length-checked) and signed with the gateway key. The
    signature says what the gateway fetched and when, not that OSV is right; the host re-reads the answer itself."""
    if not rg.ADVISORY_ID.fullmatch(advisory):    # before any request: the id becomes part of the URL
        raise rg.Refused("advisory evidence needs an OSV advisory id")
    statement = rg.advisory_evidence_statement(
        advisory, package, now, fetch(rg.OSV_VULN_URL + advisory, None, OSV_TIMEOUT_S, MAX_OSV_RESPONSE, "OSV"))
    return rg.observation_envelope_file(statement, rg.sign(statement, gateway_key, rg.NS_ADVISORY_EVIDENCE))


class Config:
    """Founder-owned config (root-owned file, readable by the gateway user). Paths only, never a secret value."""

    def __init__(self, raw: dict):
        need = {"repository", "branch", "clone", "fetch_url", "policy", "policy_sig", "founder_key", "gateway_key",
                "ledger", "state", "outbox", "founder_queue", "review_signer_socket", "checks_command",
                "identity_report"}
        # `builds` is optional: by default it is the root-written build-record directory next to the ledger's.
        if not isinstance(raw, dict) or not need <= set(raw) or set(raw) - need - {"builds"}:
            raise rg.Refused(f"gateway config must have exactly {sorted(need)} and optionally 'builds'")
        self.__dict__.update(raw)
        for key in ("clone", "policy", "policy_sig", "founder_key", "gateway_key", "ledger", "state", "outbox",
                    "founder_queue", "identity_report"):
            setattr(self, key, Path(raw[key]))
        self.builds = Path(raw["builds"]) if "builds" in raw else Path(raw["ledger"]).parent.parent / "builds"
        if not isinstance(self.checks_command, list) or not all(isinstance(a, str) and a for a in self.checks_command):
            raise rg.Refused("checks_command must be a non-empty argv list")


def _git(cfg: Config, *args: str) -> str:
    # The clone holds agent-written content: never run its hooks. It must be the gateway user's own (0700).
    return subprocess.run(["git", "-C", str(cfg.clone), "-c", "core.hooksPath=/dev/null", *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def _write_json(path: Path, obj) -> None:
    """Durable: the file and its directory are fsynced, so a counted attempt or a decision survives a crash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    with open(tmp, "w") as f:
        f.write(json.dumps(obj, sort_keys=True, indent=1))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    dfd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def _write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def publish_dependency_observations(cfg: Config, osv: dict, *, candidate_sha: str, host_id: str,
                                    now: datetime, scope: dict) -> Path:
    """Sign one candidate's OSV answer (osv_evidence): its advisories, the query's time and response digest, and the
    exact scope it queried (rg.observation_scope: api image, build inputs, query list digest)."""
    pending = sorted(cfg.outbox.glob("*.observation.json")) if cfg.outbox.is_dir() else []
    if pending:
        raise rg.Refused("an authenticated dependency observation is still awaiting host acknowledgement")
    imports = rg.observation_imports(cfg.ledger)
    sequence = (imports[-1]["observation_sequence"] if imports else 0) + 1
    statement = rg.observation_envelope(
        osv["vulnerable"], host_id=host_id, repository=cfg.repository, branch=cfg.branch,
        candidate_sha=candidate_sha, sequence=sequence, issued_at=now, queried_at=osv["queried_at"],
        response_sha256=osv["response_sha256"], scope=scope,
    )
    raw = rg.observation_envelope_file(statement, rg.sign(statement, cfg.gateway_key, rg.NS_OBSERVATION))
    digest = hashlib.sha256(raw).hexdigest()
    path = cfg.outbox / f"{sequence:06d}-{digest}.observation.json"
    _write_bytes(path, raw)
    return path


def _acknowledged_observation(cfg: Config, path: Path) -> dict | None:
    """The host's acknowledgement of this exact envelope, verified read-only: the gateway reads the root-owned history
    and record but never takes the ledger lock or finalizes a write (it owns neither). None while not acknowledged or
    while the host's write is unfinished; Refused when an acknowledgement disagrees with the committed record."""
    raw = path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    statement, _ = rg._observation_envelope_file(raw)
    envelope = json.loads(statement)
    event = next((e for e in rg.observation_imports(cfg.ledger) if e["envelope_sha256"] == digest), None)
    if event is None:
        return None
    committed, pending = rg._observation_history_state(cfg.ledger)
    if pending is not None:
        return None                                    # the host completes it on its next step
    current = rg.committed_dependency_observations(cfg.ledger)
    record_sha = hashlib.sha256(rg.dependency_observation_path(cfg.ledger).read_bytes()).hexdigest()
    if (current is None or event["candidate_sha"] != envelope.get("candidate_sha")
            or event["observation_sequence"] != envelope.get("sequence")
            or event["record_sha256"] != record_sha
            or event["observations_sha256"] != rg.observation_digest(current)):
        raise rg.Refused("host acknowledgement does not match its committed root observation record")
    return {"candidate_sha": event["candidate_sha"], "envelope_sha256": digest,
            "queried_at": event["queried_at"], "response_sha256": event["response_sha256"],
            "sequence": event["observation_sequence"], "record_sha256": event["record_sha256"],
            "observations": envelope["observations"], "observations_sha256": event["observations_sha256"],
            "scope": {k: event.get(k) for k in rg.OBSERVATION_SCOPE_FIELDS}}


def _host_id(cfg: Config) -> str:
    try:
        report = json.loads(cfg.identity_report.read_text())
        value = report.get("host_id") if isinstance(report, dict) else None
    except (OSError, ValueError):
        value = None
    if not isinstance(value, str) or not value:
        raise rg.Refused("host identity is unavailable for dependency observation publication")
    return value


def _pins_at(cfg: Config, sha: str, *, hashed: bool) -> list | None:
    lock = rg.git_blob_text(cfg.clone, sha, "requirements.txt", rg.MAX_LOCK_BYTES)
    return None if lock is None else rg.parse_pins(lock, hashed=hashed)


def collect_dependency_observations(cfg: Config, sha: str, running: str, installed: list | None,
                                    now: datetime) -> dict:
    """The OSV evidence (osv_evidence) observed for one candidate: its pins, the versions they replace, and what its
    api image installs (`installed`, the founder-measured inventory for a recipe change; otherwise the base packages).
    Only name==version is needed here, so an unhashed lock (the production baseline's) is observed too; hashes are
    required where they are evidence, at recipe-change admission."""
    pins = _pins_at(cfg, sha, hashed=False)
    if pins is None:
        raise rg.Refused("release has no dependency lock for observation")
    previous = _pins_at(cfg, running, hashed=False) or []
    if installed is None:
        installed = sorted([name, version] for name, version in rg._base_packages(pins).items())
    return osv_evidence({"installed": {"packages": installed}, "pins": pins,
                         "pins_changed": rg.pins_changed(previous, pins)}, now)


def dependency_evidence(cfg: Config, sha: str, running: str, inputs: str, build: dict, osv: dict,
                        now: datetime) -> dict:
    """The packet's "dependencies" for a recipe change (rg.valid_dependencies), exactly as the host rebuilds it
    (rg._dependency_packet): the founder build record's inventory, the hash-pinned lock, and fresh PyPI provenance."""
    lock = rg.git_blob_text(cfg.clone, sha, "requirements.txt", rg.MAX_LOCK_BYTES)
    if lock is None:
        raise rg.Refused("a recipe change has no requirements.txt")
    pins = rg.parse_pins(lock, hashed=True)
    return {"sha": sha, "inputs_digest": inputs, "install": {k: build.get(k) for k in rg.INSTALL_FIELDS},
            "installed": build["installed"], "pins": pins,
            "pins_changed": rg.pins_changed(_pins_at(cfg, running, hashed=False) or [], pins), "osv": osv,
            "provenance": provenance_evidence(lock, now)}


def _read_state(path: Path) -> dict:
    """The gateway's own memory. Missing is empty; anything unreadable or mistyped is refused (fail closed)."""
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise rg.Refused("gateway state is unreadable; the founder must restore it") from None
    if not isinstance(state, dict) or not all(isinstance(state.get(k, {}), dict)
                                              for k in ("attempts", "done", "rejected_on")) \
            or not isinstance(state.get("awaiting", []), list):
        raise rg.Refused("gateway state is malformed; the founder must restore it")
    return state


def read_build_record(builds: Path, digest: str) -> tuple[dict | None, str | None]:
    """The root-written record for exactly these image inputs (design §3/§4.1), or (None, None) when there is none.
    Read as the unprivileged gateway user: never through a symlink, never a hard link or a device, bounded, and only
    from a file that user cannot write (root, or this process's own test user). Anything else is a problem, never
    silently "no record": a copied or planted record must not become a signed image."""
    path = builds / f"{digest}.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, None
    except OSError as error:
        return None, f"the build record is unreadable ({type(error).__name__})"
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BUILD_RECORD or info.st_nlink != 1:
            return None, "the build record is not a regular file with one name"
        if info.st_uid not in {0, os.geteuid()} or info.st_mode & 0o022:
            return None, "the build record is not a root-written, unwritable file"
        raw = os.read(fd, MAX_BUILD_RECORD + 1)
    finally:
        os.close(fd)
    if len(raw) > MAX_BUILD_RECORD:
        return None, "the build record is too large"
    try:
        record = json.loads(raw)
    except ValueError:
        return None, "the build record is not valid JSON"
    if not isinstance(record, dict):
        return None, "the build record is not an object"
    if record.get("inputs_digest") != digest:
        return record, "the build record is for different image inputs"
    return record, None


def release_images(cfg: Config, ledger: dict, digest: str) -> tuple[dict | None, str | None]:
    """The four image IDs a manifest for this `inputs_digest` must name (§4.1), or a reason to WAIT.
    Unchanged inputs reuse the running bound set; changed inputs need a ready root-written build record. Neither
    the checks nor the reviewer run, and no attempt is counted, when this returns nothing."""
    bound, bound_inputs = ledger.get("bound_images"), ledger.get("bound_inputs")
    if rg.images_ok(bound) and digest == bound_inputs:
        return bound, None
    record, problem = read_build_record(cfg.builds, digest)
    if problem:
        return None, f"the build record cannot be trusted: {problem}"
    if not isinstance(record, dict):
        return None, "images not prepared by this host: the founder must run prepare"
    if record.get("status") != "ready":
        return None, f"the host is still preparing these images (build record status {record.get('status')!r})"
    if not rg.images_ok(record.get("images")):
        return None, "the build record names no usable image IDs: the founder must run prepare"
    return record["images"], None


def default_checks(cfg: Config, sha: str) -> dict:
    """The gateway's own checks: the commit's tree exported by git, run by the founder-approved checks command
    (an offline, read-only container, H5). Exit 0 is the only pass. Output is summarised, never stored raw."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="gateway-checks-") as d:
        archive = subprocess.run(["git", "-C", str(cfg.clone), "archive", "--format=tar", sha], check=True,
                                 capture_output=True).stdout
        subprocess.run(["tar", "-x", "-C", d], input=archive, check=True, capture_output=True)
        try:
            r = subprocess.run([*cfg.checks_command, d], capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            return {"passed": False, "summary": "checks timed out"}
        return {"passed": r.returncode == 0, "summary": f"exit {r.returncode}"}


class ReviewNotAsked(RuntimeError):
    """The signer certainly did not ask the reviewer model (no socket, refused connection, or it declined the request
    before review: 400/403/409/503). Only this is retried as infrastructure; any other failure is an unknown outcome."""


NOT_ASKED_STATUSES = {400, 403, 409, 503}


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("review-signer", timeout=timeout)
        self.socket_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


def default_review(cfg: Config, packet: dict) -> dict:
    """POST /review to company-review-signer over its Unix socket, signed with the gateway key so no one else can
    obtain a signed verdict. The signer asks the reviewer itself. Any transport or HTTP error is an infrastructure
    failure (raise); a 200 answer is still verified by the caller."""
    asked_at = datetime.now(timezone.utc).isoformat()
    body = json.dumps({"packet": packet, "issued_at": asked_at, "request_signature": rg.sign(
        rg.review_request(packet, asked_at), cfg.gateway_key, rg.NS_REVIEW_REQUEST)}).encode()
    conn = _UnixConnection(cfg.review_signer_socket, REVIEW_TIMEOUT_S + 120)
    try:
        try:
            conn.connect()
        except OSError as error:                       # nothing was sent: the model was not asked
            raise ReviewNotAsked(f"review signer unreachable: {type(error).__name__}") from None
        conn.request("POST", "/review", body=body, headers={"content-type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
    finally:
        conn.close()
    if resp.status in NOT_ASKED_STATUSES:
        raise ReviewNotAsked(f"review signer declined before review: HTTP {resp.status}")
    if resp.status != 200:
        raise RuntimeError(f"review signer answered HTTP {resp.status}")
    return json.loads(data)


def tick(cfg: Config, *, now: datetime | None = None, clock=None, checks=None, review=None, fetch=True,
         collect_observations=None) -> dict:
    """One gateway step under an exclusive lock (two overlapping ticks would lose each other's decisions).
    Returns {"outcome": ..., ...}; every outcome is also kept in the gateway state file."""
    cfg.state.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg.state.with_name(cfg.state.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _tick(cfg, now=now, clock=clock, checks=checks, review=review, fetch=fetch,
                         collect_observations=collect_observations)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _tick(cfg: Config, *, now, clock, checks, review, fetch, collect_observations=None) -> dict:
    clock = clock or (lambda: datetime.now(timezone.utc))
    now = now or clock()
    checks = checks or (lambda sha: default_checks(cfg, sha))
    review = review or (lambda packet: default_review(cfg, packet))
    founder_key = cfg.founder_key.read_text().strip()
    ledger = rg.read_ledger(cfg.ledger)
    policy = rg.load_policy(cfg.policy.read_bytes(), cfg.policy_sig.read_text(), founder_key,
                            min_version=ledger.get("min_policy_version", 1))
    if (cfg.repository, cfg.branch) != (policy["repository"], policy["branch"]):
        raise rg.Refused("gateway config and policy name different repositories or branches")
    state = _read_state(cfg.state)

    def record(outcome: str, **extra) -> dict:
        entry = {"outcome": outcome, "at": now.isoformat(), **extra}
        _write_json(cfg.state, {**state, "last": entry})
        return entry

    observation_files = sorted(cfg.outbox.glob("*.observation.json")) if cfg.outbox.is_dir() else []
    observed_candidate = None
    if len(observation_files) > 1:
        raise rg.Refused("multiple unpublished dependency observation envelopes")
    if observation_files:
        path = observation_files[0]
        try:
            observed_candidate = _acknowledged_observation(cfg, path)
        except rg.Refused as refused:
            return record("WAITING", reason=f"dependency observation acknowledgement: {refused}", observation=path.name)
        if observed_candidate is None:
            return record("WAITING", reason="host has not acknowledged the dependency observation envelope",
                          observation=path.name)
        # The receipt is saved before its only other copy goes: a crash in between leaves the envelope, which the
        # next tick verifies again (idempotent), never a lost receipt and a fresh observation.
        state = {**state, "observed_candidate": observed_candidate}
        _write_json(cfg.state, state)
        path.unlink()
        dfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)

    if ledger.get("pending"):
        return record("WAITING", reason="host has an unreconciled pending release")
    running, parent = ledger.get("last_sha"), rg.chain_parent(ledger)   # differ only right after a rebase
    if not running:
        return record("WAITING", reason="host is not bootstrapped: the founder must sign the production baseline")
    identity = production_identity(cfg, running, now)
    if identity:
        return record("WAITING", reason=identity)
    if fetch:
        _git(cfg, "fetch", "--no-tags", "--quiet", cfg.fetch_url, f"+refs/heads/{cfg.branch}:refs/remotes/origin/{cfg.branch}")
    sha = _git(cfg, "rev-parse", f"refs/remotes/origin/{cfg.branch}^{{commit}}")
    if sha == parent:
        return record("IDLE", sha=sha)
    if sha in state.get("done", {}):
        return record("ALREADY_DECIDED", sha=sha, decision=state["done"][sha])
    attempts = state.get("attempts", {}).get(sha, 0)
    if attempts >= MAX_ATTEMPTS:
        return record("GIVEN_UP", sha=sha, reason=f"{attempts} infrastructure failures; the founder decides")
    # An earlier release the host may still admit holds every later candidate before it is observed: a later envelope
    # would change the record its receipt names and reject it for good. Waiting counts no attempt.
    wait, awaiting = _outstanding(cfg, state, ledger, sha, now)
    state = {**state, "awaiting": awaiting}
    if wait:
        return record("WAITING", sha=sha, reason=wait)
    if rg.read_ledger(cfg.ledger) != ledger:     # the host moved on while the queue was read: decide on what it holds
        return record("WAITING", sha=sha, reason="the host ledger changed during this tick")
    try:
        subprocess.run(["git", "-C", str(cfg.clone), "merge-base", "--is-ancestor", parent, sha], check=True,
                       capture_output=True)
    except subprocess.CalledProcessError:
        return _decide(cfg, state, sha, "REFUSED", "main does not descend from the applied release", now)
    scope = rg.diff_scope(ledger)               # the host computes the same: from what runs, payload-only after a rebase
    try:
        paths = rg.git_changed_paths(cfg.clone, running, sha, scope)
        diff = rg.git_release_diff(cfg.clone, running, sha, scope)
        digest = rg.payload_digest(rg.payload_listing(cfg.clone, sha))
        nonregular = rg.git_nonregular_paths(cfg.clone, running, sha, scope)
    except subprocess.CalledProcessError:      # e.g. a submodule entry: counted, bounded, never silent
        return _infra(cfg, state, sha, attempts, "could not compute the release content", now)
    try:
        inputs = rg.verified_release(cfg.clone, sha)  # never sign bytes that would ship differently from those reviewed
    except rg.Refused as refused:
        return _decide(cfg, state, sha, "REFUSED", str(refused), now)
    except subprocess.CalledProcessError:
        return _infra(cfg, state, sha, attempts, "could not build the release archive", now)
    risk = rg.classify(paths, policy)
    if nonregular:                              # a symlink or submodule entry is never low risk
        risk = "high"
    migration = any(p.startswith("migrations/") for p in paths)
    # After the reviewer rejected a candidate on this release base, later candidates on the same base go to the
    # founder: a trivial new commit must not buy a fresh roll of the reviewer.
    reviewer_already_rejected = state.get("rejected_on", {}).get(parent, 0) > 0

    # §4.1: what may run is decided by the image inputs, BEFORE any check or model call. A gateway release may only
    # reuse the running bound set when nothing it builds from changed; anything else needs the host's pre-sign build
    # record. Without usable images the tick waits: the attempt is not counted and the reviewer is not asked.
    gateway_ok = (risk == "low" and not migration and policy["auto_release"] and not reviewer_already_rejected
                  and not ledger.get("chain_base") and rg.images_ok(ledger.get("bound_images"))
                  and inputs == ledger.get("bound_inputs"))
    if gateway_ok:
        images = ledger["bound_images"]
    else:
        images, wait = release_images(cfg, ledger, inputs)
        if images is None:
            return record("WAITING", sha=sha, reason=wait)

    # Every release's api image needs the founder's measured inventory (rg._check_dependencies), from the record for
    # exactly these image inputs, new or reused images alike. A recipe change is also reviewed with dependency evidence
    # the host rebuilds (rg._dependency_packet), which needs a build of this commit. Until then: wait, uncounted.
    recipe = rg.recipe_paths_changed(paths)
    if recipe and inputs == ledger.get("bound_inputs"):      # the host refuses the same (rg.verify_release)
        return _decide(cfg, state, sha, "REFUSED", rg.RECIPE_REUSE, now)
    build, problem = read_build_record(cfg.builds, inputs)
    if (problem or not isinstance(build, dict) or build.get("status") != "ready" or build.get("recipe") != "founder"
            or (recipe and build.get("built_from_sha") != sha)
            or build.get("images") != images or not rg.installed_ok(build.get("installed"))
            or build["installed"]["image"] != images["api"]):
        return record("WAITING", sha=sha, reason="this release's api image has no founder build record for it with a "
                      "measured inventory: the founder must run prepare --founder (or --retry)")
    try:
        lock = rg.git_blob_text(cfg.clone, sha, "requirements.txt", rg.MAX_LOCK_BYTES)
        scope = rg.observation_scope(build["installed"], inputs, lock,
                                     rg.git_blob_text(cfg.clone, running, "requirements.txt", rg.MAX_LOCK_BYTES))
    except Exception as error:
        return _infra(cfg, state, sha, attempts, f"dependency scope failed: {type(error).__name__}: {str(error)[:200]}",
                      now)

    # Every candidate is observed (OSV) and acknowledged by the host before any decision; the OSV answer is kept so a
    # recipe change's review packet carries exactly the observation the host acknowledged.
    # Another scope (a re-prepared image, another inventory, lock or running lock) is observed again: OSV must cover
    # exactly what the image installs. So is one whose acknowledged query is outside the freshness window the host
    # enforces at admission, or whose receipt is not of the kept OSV answer: a new signed envelope; the host's record
    # keeps every earlier advisory.
    installed = build["installed"]["packages"]
    observed_candidate, observed_osv = state.get("observed_candidate"), state.get("observed_osv")
    if (not isinstance(observed_candidate, dict) or observed_candidate.get("candidate_sha") != sha
            or not isinstance(observed_osv, dict) or observed_osv.get("candidate_sha") != sha
            or observed_osv.get("scope") != scope or observed_candidate.get("scope") != scope
            or not _observation_current(observed_candidate, observed_osv, now, cfg.ledger)):
        collector = collect_observations or collect_dependency_observations
        try:
            osv = collector(cfg, sha, running, installed, now)
            state = {**state, "observed_osv": {"candidate_sha": sha, "scope": scope, "osv": osv}}
            _write_json(cfg.state, state)
            path = publish_dependency_observations(cfg, osv, candidate_sha=sha, host_id=_host_id(cfg), now=now,
                                                   scope=scope)
        except Exception as error:
            return _infra(cfg, state, sha, attempts,
                          f"dependency observation failed: {type(error).__name__}: {str(error)[:200]}", now)
        return record("WAITING", sha=sha, reason="dependency observations published; awaiting host acknowledgement",
                      observation=path.name)

    # The host's own derivation (rg.effective_dependency_observations: the record without corrections in force, plus
    # this acknowledged observation, never cleared): a known vulnerable release waits, uncounted, for a replacement
    # commit or a founder correction, before any check or reviewer call. The host decides again at admission.
    try:
        rg.check_known_vulnerabilities({"evidence": {"dependencies": {"vulnerable": observed_candidate["observations"]}}},
                                       {"lock": lock, "build_record": build},
                                       rg.effective_dependency_observations(cfg.ledger))
    except rg.Refused as refused:
        return record("WAITING", sha=sha, reason=str(refused))

    dependencies = None
    if recipe:
        osv = observed_osv.get("osv")
        if not isinstance(osv, dict) or rg.merge_vulnerability_observations(osv.get("vulnerable") or {}) \
                != observed_candidate["observations"]:
            return _infra(cfg, state, sha, attempts, "the acknowledged observation's OSV evidence is not in the state", now)
        try:
            dependencies = dependency_evidence(cfg, sha, running, inputs, build, osv, now)
        except rg.Refused as refused:          # an unhashed lock, or a hash PyPI does not publish: a verdict
            return _decide(cfg, state, sha, "REFUSED", str(refused), now)
        except Exception as error:             # PyPI unreachable or unusable: no evidence, retried, bounded
            return _infra(cfg, state, sha, attempts, f"dependency evidence failed: {type(error).__name__}", now)
        if not rg.valid_dependencies(dependencies, sha):
            return _decide(cfg, state, sha, "REFUSED", "the dependency evidence is malformed or oversized", now)

    # Preflight, before any attempt, check or reviewer call: the exact packet the signer would send must be a valid
    # packet and fit company-reasoner's request limit for the signer's own provider and timeout. If it does not, no
    # retry can make it fit: decided once, never a reviewer rejection.
    nonce = secrets.token_hex(16)
    packet = rg.review_packet(cfg.repository, running, sha, diff, nonce, dependencies,   # base: what runs
                              payload_digest=digest)
    if not rg.valid_packet(packet) or not rg.reasoner_request_fits(packet, rg.REVIEW_PROVIDER, rg.REVIEW_TIMEOUT_S):
        return _decide(cfg, state, sha, "REFUSED", "the review request for this release exceeds the reviewer's "
                       "request limit or is not a valid review packet", now)

    # The attempt is recorded durably BEFORE the checks and the reviewer run: whatever fails afterwards (the
    # founder-queue or outbox write, signing, a crash) has already been counted, so the model is asked at most
    # MAX_ATTEMPTS times per commit. A final decision (_decide) supersedes the count; _infra writes the same count.
    state = {**state, "attempts": {**state.get("attempts", {}), sha: attempts + 1}}
    _write_json(cfg.state, state)
    try:
        result = checks(sha)
    except Exception as error:   # infrastructure, not a verdict on the code
        return _infra(cfg, state, sha, attempts, f"checks runner failed: {type(error).__name__}", now)
    passed = isinstance(result, dict) and result.get("passed") is True
    if not passed:
        return _decide(cfg, state, sha, "CHECKS_FAILED", str((result or {}).get("summary", ""))[:200], now)
    try:
        answer = review(packet)
    except ReviewNotAsked as error:
        return _infra(cfg, state, sha, attempts, f"reviewer not asked: {error}", now)
    except Exception as error:   # the model may have answered: never buy a fresh roll, count it as a rejection
        answer = None
        unknown = f"review outcome unknown: {type(error).__name__}"
    else:
        unknown = None if isinstance(answer, dict) and "attestation" in answer else "reviewer gave no signed verdict"
    if unknown:
        state = {**state, "rejected_on": {**state.get("rejected_on", {}), parent: state.get("rejected_on", {}).get(parent, 0) + 1}}
        return _decide(cfg, state, sha, "REVIEW_UNKNOWN", unknown, now)
    now = clock()   # the review may take many minutes: freshness and the manifest's lifetime start now
    if not _observation_current(observed_candidate, observed_osv, now, cfg.ledger):
        # Expired, or overtaken by an advisory correction, during the checks and review: never signed or queued; the
        # next tick refreshes it (bounded attempts).
        return _infra(cfg, state, sha, attempts, "the dependency observation expired before signing", now)
    evidence = {"trusted_checks": {"runner": "gateway", "sha": sha, "payload_digest": digest, "passed": True},
                "dependencies": {"envelope_sha256": observed_candidate["envelope_sha256"],
                                 "queried_at": observed_candidate["queried_at"],
                                 "response_sha256": observed_candidate["response_sha256"],
                                 "sequence": observed_candidate["sequence"],
                                 "record_sha256": observed_candidate["record_sha256"],
                                 "observations_sha256": observed_candidate["observations_sha256"],
                                 "vulnerable": observed_candidate["observations"]},
                **({rg.MEASUREMENTS: {"osv": dependencies["osv"], "provenance": dependencies["provenance"]}}
                   if dependencies else {}),
                "review": {"nonce": nonce, "attestation": answer["attestation"], "signature": answer.get("signature")}}
    try:
        rg.verify_review(evidence["review"], packet, policy, now)
    except rg.Refused as refused:
        state = {**state, "rejected_on": {**state.get("rejected_on", {}), parent: state.get("rejected_on", {}).get(parent, 0) + 1}}
        return _decide(cfg, state, sha, "REVIEW_REFUSED", str(refused), now)

    base = {"version": rg.MANIFEST_VERSION, "repository": cfg.repository, "branch": cfg.branch, "sha": sha,
            "parent_sha": parent, "payload_digest": digest, "changed_paths": paths, "images": images,
            "sequence": ledger.get("last_sequence", 0) + 1, "issued_at": now.isoformat(),
            "expires_at": (now + MANIFEST_LIFETIME).isoformat(), "policy_version": policy["version"],
            "migration_to": ""}
    if risk != "low" or migration or not policy["auto_release"] or reviewer_already_rejected or ledger.get("chain_base"):
        draft = {**base, "approver": "founder", "evidence": evidence}
        # Recorded before the draft exists: the founder may move or delete the file, never end the wait that way.
        state = {**state, "awaiting": [*state.get("awaiting", []), _awaiting_entry(draft)]}
        _write_json(cfg.state, state)
        _write_json(cfg.founder_queue / f"{base['sequence']:06d}-{sha}.json", draft)
        why = ("the first release after a rebase" if ledger.get("chain_base") else
               "automatic release is off" if not policy["auto_release"] else
               "the reviewer rejected an earlier candidate on this release base" if reviewer_already_rejected
               else "high-risk change")
        return _decide(cfg, state, sha, "FOUNDER_REQUIRED", why, now, queued=True)
    manifest = {**base, "approver": "gateway", "evidence": evidence}
    try:
        rg.gateway_approve(manifest, policy, now=now, diff=diff)
    except rg.Refused as refused:
        return _decide(cfg, state, sha, "REFUSED", str(refused), now)
    raw = rg.canonical(manifest)
    signature = rg.sign(raw, cfg.gateway_key, rg.NS_RELEASE)
    name = f"{base['sequence']:06d}-{sha}"
    cfg.outbox.mkdir(parents=True, exist_ok=True)
    (cfg.outbox / f".{name}.sig").write_text(signature)
    (cfg.outbox / f".{name}.json").write_bytes(raw)
    os.replace(cfg.outbox / f".{name}.sig", cfg.outbox / f"{name}.sig")
    os.replace(cfg.outbox / f".{name}.json", cfg.outbox / f"{name}.json")   # the host picks up .json last
    return _decide(cfg, state, sha, "SIGNED", name, now)


def _awaiting_entry(m) -> dict | None:
    """What decides whether a queued manifest or draft can still be admitted. None when it can never be: no manifest
    shape or no receipt the host could match (verify_observation_receipt needs both fields), as in old drafts."""
    evidence = m.get("evidence") if isinstance(m, dict) else None
    receipt = evidence.get("dependencies") if isinstance(evidence, dict) else None
    if not isinstance(receipt, dict) or not {"record_sha256", "queried_at"} <= set(receipt):
        return None
    return {"sha": m.get("sha"), "sequence": m.get("sequence"), "parent_sha": m.get("parent_sha"),
            "approver": m.get("approver"), "expires_at": m.get("expires_at"),
            "record_sha256": receipt["record_sha256"], "queried_at": receipt["queried_at"],
            "observation_sequence": receipt.get("sequence")}


def _outstanding(cfg: Config, state: dict, ledger: dict, sha: str, now: datetime) -> tuple[str | None, list]:
    """(WAIT reason or None, the state's founder drafts still outstanding). Outstanding: a release for another commit
    the host may still admit with the record its receipt names, from every gateway manifest in the outbox (only the
    gateway writes it, under this tick's lock; the host only moves entries out), every founder draft recorded in the
    state (before its file was written) and every draft in the founder queue. One is resolved once the ledger passes
    its sequence or parent (applied, reconciled, rebased), once the record differs from its receipt's (it can never
    verify again), or once it is too old to admit: a gateway manifest at its expiry, a founder's (who may re-date a
    draft) when its receipt goes stale. Clock skew is added to both. Unreadable entries keep the wait."""
    try:
        record = hashlib.sha256(rg.dependency_observation_path(cfg.ledger).read_bytes()).hexdigest()
    except FileNotFoundError:
        record = None
    entries = [(entry, "a founder draft") for entry in state.get("awaiting", [])]
    for box, what in ((cfg.outbox, "a signed release"), (cfg.founder_queue, "a founder draft")):
        for path in sorted(box.glob("*.json")) if box.is_dir() else []:
            if path.name.startswith(".") or path.name.endswith(".observation.json"):
                continue
            try:
                if not stat.S_ISREG(os.lstat(path).st_mode):        # as the host skips it (release_host._regular)
                    continue
                raw = path.read_text()
            except FileNotFoundError:                               # the host moved it away meanwhile
                continue
            try:
                entries.append((_awaiting_entry(json.loads(raw)), f"{what} ({path.name})"))
            except (OSError, ValueError, RecursionError):           # not even JSON: it cannot be judged
                return f"unreadable queued release {path.name} awaits the founder", state.get("awaiting", [])
    skew = timedelta(seconds=rg.CLOCK_SKEW_S)
    floor = rg.advisory_corrections(rg.read_history(cfg.ledger))[1]

    # An entry for `sha` itself is skipped: a signed or queued sha is in state["done"] and never reaches this point
    # (ALREADY_DECIDED); only a crash between writing it and _decide can, and it is re-observed only once its receipt
    # is no longer current, when that entry is inadmissible anyway.
    def until(entry):                      # when it stops being admissible; None once resolved or never admissible
        if not isinstance(entry, dict) or entry.get("sha") == sha \
                or entry.get("parent_sha") != rg.chain_parent(ledger) or type(entry.get("sequence")) is not int \
                or entry["sequence"] <= ledger.get("last_sequence", 0) or entry.get("record_sha256") != record \
                or floor and not (type(entry.get("observation_sequence")) is int and entry["observation_sequence"] > floor):
            return None                    # the last: acknowledged before an advisory correction, never admitted
        try:                               # a receipt time the host could match is valid; an expiry it admits too
            end = rg._ts(entry.get("queried_at")) + timedelta(seconds=rg.MAX_LIFETIME_S) + skew
            if entry.get("approver") == "gateway":
                end = min(end, rg._ts(entry.get("expires_at")) + skew)
        except rg.Refused:
            return None
        return end if now < end else None

    open_ = [(entry, what, end) for entry, what in entries if (end := until(entry))]
    kept = [entry for entry, what, _ in open_ if what == "a founder draft"]
    if not open_:
        return None, kept
    entry, what, end = open_[0]
    return (f"{what} for {entry['sha']} awaits the host (applied, rejected, reconciled or expired) until "
            f"{end.isoformat()} at the latest: no later candidate is observed meanwhile"), kept


def _observation_current(receipt: dict, observed: dict, now: datetime, ledger: Path) -> bool:
    """The acknowledged receipt is of exactly the kept OSV answer, its query is inside rg's freshness window, and it
    was acknowledged after the latest advisory correction (the host refuses an older one)."""
    osv = observed.get("osv")
    if not receipt.get("sequence", 0) > rg.advisory_corrections(rg.read_history(ledger))[1]:
        return False
    if not isinstance(osv, dict) or (receipt.get("queried_at"), receipt.get("response_sha256")) \
            != (osv.get("queried_at"), osv.get("response_sha256")):
        return False
    try:
        rg._fresh(receipt, now, "dependency observation")
    except rg.Refused:
        return False
    return True


def production_identity(cfg: Config, last_sha: str, now: datetime) -> str | None:
    """The host (root) verifies what runs; the gateway only READS that verdict and can never repair it. Missing,
    stale, failing, pending, or about another release: no candidate is prepared."""
    try:
        report = json.loads(cfg.identity_report.read_text())
        checked = datetime.fromisoformat(report["checked_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return "production identity is not verified by the host"
    if not isinstance(report, dict) or checked.tzinfo is None:
        return "production identity report is malformed"
    if not isinstance(report.get("host_id"), str) or not report["host_id"]:
        return "production identity report names no host"     # waits here: publication needs it, never an attempt
    if not (timedelta(minutes=-1) <= now - checked <= IDENTITY_MAX_AGE):
        return "production identity report is stale"
    if report.get("ok") is not True or report.get("pending") is not False or report.get("last_sha") != last_sha:
        return f"production is not exactly the recorded release: {report.get('problem') or 'mismatch'}"
    return None


def _decide(cfg, state, sha, outcome, detail, now, **extra) -> dict:
    """A final decision for this commit: recorded, never re-run (no repeated checks or model calls)."""
    entry = {"outcome": outcome, "sha": sha, "detail": detail, "at": now.isoformat(), **extra}
    _write_json(cfg.state, {**state, "last": entry, "done": {**state.get("done", {}), sha: outcome}})
    return entry


def _infra(cfg, state, sha, attempts, detail, now) -> dict:
    """An infrastructure failure: counted toward MAX_ATTEMPTS, retried on a later tick."""
    entry = {"outcome": "RETRY_LATER", "sha": sha, "detail": detail, "attempt": attempts + 1, "at": now.isoformat()}
    _write_json(cfg.state, {**state, "last": entry, "attempts": {**state.get("attempts", {}), sha: attempts + 1}})
    return entry


def main() -> int:
    path = Path(os.environ.get("RELEASE_GATEWAY_CONFIG", "/etc/release-gateway/config.json"))
    try:
        if len(sys.argv) == 5 and sys.argv[1] == "advisory-evidence":
            cfg = Config(json.loads(path.read_text()))
            try:
                evidence = advisory_evidence(sys.argv[2], sys.argv[3], cfg.gateway_key,
                                             datetime.now(timezone.utc))
            except RuntimeError as error:
                raise rg.Refused(str(error)) from error
            _write_bytes(Path(sys.argv[4]), evidence)
            return 0
        out = tick(Config(json.loads(path.read_text())))
    except (rg.Refused, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"release-gateway: refused: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
