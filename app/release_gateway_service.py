"""Release gateway service (G3): turns new commits on main into signed release manifests, with no human step for
low-risk changes. Design: docs/security/RELEASE_GATEWAY.md. Standard library only, like app/release_gateway.py.

Runs as its own Unix user outside Docker (host condition H2), from a timer:  python3 -m app.release_gateway_service
Each tick, at most one candidate (origin/main):

  fetch -> nothing new? stop -> diff, changed paths, payload digest from its own clone
        -> trusted checks (its own offline container) -> signed review via company-review-signer (fresh nonce)
        -> manifest -> LOW: gateway_approve + sign -> outbox      HIGH: founder queue (unsigned draft)

Never trusted: GitHub workflow results, merge identities, PostgreSQL rows. Every refusal is recorded with its
reason. Attempts per commit are bounded (MAX_ATTEMPTS); a commit that was checked, reviewed and failed is not
retried, so a model call is never repeated for the same content. A review signer that declines before asking the
model (unreachable, rebuilding, or an older signer refusing the packet shape) does not spend those attempts: the
commit waits for it on its own bound (SIGNER_RETRY_INTERVAL, SIGNER_WAIT_WINDOW). The host verifier re-checks
everything.
"""
import fcntl
import hashlib
import io
import http.client
import json
import re
import socket
import os
import secrets
import signal
import stat
import threading
import subprocess
import sys
import contextvars
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import release_gateway as rg

MAX_ATTEMPTS = 3                     # per candidate commit, for infrastructure failures only
# The review signer is unavailable (SignerUnavailable: unreachable, 503) or predates the packet (SignerLagging: an
# explicit, checkable signal, see the class). The model was not asked, so the attempt is refunded and the commit
# waits for the signer: asked again at most every SIGNER_RETRY_INTERVAL (each try re-runs the checks), for at most
# SIGNER_WAIT_WINDOW from the first decline, then GIVEN_UP for the founder. A signer rebuilt within the window lets
# the same commit proceed. Every other decline (a 400 from a signer stating its packet_formats, 403, 409) is a
# malformed or refused request: counted toward MAX_ATTEMPTS as before.
SIGNER_RETRY_INTERVAL = timedelta(hours=1)
SIGNER_WAIT_WINDOW = timedelta(hours=72)
IDENTITY_MAX_AGE = timedelta(minutes=15)
MANIFEST_LIFETIME = timedelta(hours=2)
REVIEW_TIMEOUT_S = 900
MAX_BUILD_RECORD = 1 << 20           # a build record is a few KiB; the gateway reads nothing bigger
OSV_URL = "https://api.osv.dev/v1"
OSV_TIMEOUT_S = 30
MAX_OSV_RESPONSE = 4 << 20
MAX_OSV_VULNS = 64                   # advisories looked up per release; more is an infrastructure failure
PYPI_URL = "https://pypi.org/pypi"
PYPI_TIMEOUT_S = 30
MAX_PYPI_RESPONSE = 8 << 20
MAX_PROVENANCE_PINS = 512            # PyPI requests per release; a bigger lock is refused
# Wall-clock budget for all of one release's PyPI (resp. OSV) requests together, checked before each request: the
# tick holds the gateway lock, so a slow but responsive service may not hold it for hours. Exceeded: an infrastructure
# failure (counted), never a pass. Each request still has its own timeout, so the overshoot is at most one timeout.
PROVENANCE_BUDGET_S, OSV_BUDGET_S = 600, 300
FOUNDER_ACTION = "founder action: "   # dependency_facts' marker for FOUNDER_ACTION_REQUIRED (never a silent wait)
# A hard wall-clock bound on the whole evidence phase (PyPI provenance + OSV): a SIGALRM timer in the gateway's main
# thread interrupts even a blocking socket read, so the tick lock is never held longer than this by outbound queries.
EVIDENCE_HARD_DEADLINE_S = PROVENANCE_BUDGET_S + OSV_BUDGET_S + 60
# A PEP 440 version (Appendix B of the PEP, case-insensitive), checked against the fixed length cap first. The
# gateway is stdlib-only (it runs on the host, which has no `packaging`), so this is a regex: every part is a fixed
# alternative or a digit run, there is no nested quantifier, and the input is at most 64 characters.
_PEP440 = re.compile(r"""v?(?:(?:[0-9]+!)?[0-9]+(?:\.[0-9]+)*
    (?:[-_.]?(?:a|b|c|rc|alpha|beta|pre|preview)[-_.]?[0-9]*)?
    (?:-[0-9]+|[-_.]?(?:post|rev|r)[-_.]?[0-9]*)?
    (?:[-_.]?dev[-_.]?[0-9]*)?)(?:\+[a-z0-9]+(?:[-_.][a-z0-9]+)*)?""", re.VERBOSE | re.IGNORECASE)


def _is_pep440(value: str) -> bool:
    return len(value) <= 64 and _PEP440.fullmatch(value) is not None
_PACKAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
_EVENT_VALUE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!:-]{0,127}")   # any OSV event value (SEMVER/GIT included)


class EvidenceTimeout(Exception):
    """The evidence phase ran past EVIDENCE_HARD_DEADLINE_S (interrupted by the alarm): infrastructure, counted."""


class _hard_deadline:
    """`with _hard_deadline(s):` raises EvidenceTimeout in the main thread after `s` seconds, interrupting a blocking
    read (signal.setitimer, SIGALRM). Outside the main thread no signal can be used: the per-request and per-read
    budgets still apply (ponytail: the gateway runs single-threaded from its timer; a thread pool would need another
    mechanism)."""

    def __init__(self, seconds: float):
        self.seconds, self.armed = seconds, False

    def _fire(self, signum, frame):
        raise EvidenceTimeout(f"the dependency evidence took longer than {self.seconds} s")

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
        return False   # dependency_facts' marker for FOUNDER_ACTION_REQUIRED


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


def _read_state(path: Path) -> dict:
    """The gateway's own memory. Missing is empty; anything unreadable or mistyped is refused (fail closed)."""
    try:
        state = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise rg.Refused("gateway state is unreadable; the founder must restore it") from None
    if not isinstance(state, dict) or not all(isinstance(state.get(k, {}), dict)
                                              for k in ("attempts", "done", "rejected_on", "signer_wait")):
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
    if record.get("status") == "failed":    # the founder's, with the host's reason: never "still preparing"
        return None, (f"{FOUNDER_ACTION}the build record failed: "
                      f"{str(record.get('problem') or 'no reason recorded')[:300]}; the founder runs prepare --retry")
    if record.get("status") != "ready":
        return None, f"the host is still preparing these images (build record status {record.get('status')!r})"
    if not rg.images_ok(record.get("images")):
        return None, "the build record names no usable image IDs: the founder must run prepare"
    return record["images"], None


def _blob(cfg: Config, sha: str, path: str) -> str:
    """A recipe file at `sha`, size-checked by Git before any byte is read (rg.git_blob_text, rg.MAX_LOCK_BYTES):
    Refused when too large, CalledProcessError when missing (as before)."""
    text = rg.git_blob_text(cfg.clone, sha, path, rg.MAX_LOCK_BYTES)
    if text is None:
        raise subprocess.CalledProcessError(128, ["git", "cat-file", "blob", f"{sha}:{path}"])
    return text


def dependency_facts(cfg: Config, running: str, sha: str, inputs: str) -> tuple[dict | None, str | None]:
    """For a release that changes the image recipe, before the attempt is counted: everything of the dependency
    evidence except OSV (rg.valid_dependencies), or a reason to WAIT. Raises Refused when this commit can never be
    evidenced: the lock is not all `==` pins, or the host-measured image inventory is not exactly the lock plus the
    base image's own packages. The Dockerfile is not read: what is evidenced is measured in the built api image."""
    pins = rg.parse_pins(_blob(cfg, sha, "requirements.txt"), hashed=True)
    old = rg.parse_pins(_blob(cfg, running, "requirements.txt"))
    record, problem = read_build_record(cfg.builds, inputs)
    if not problem and isinstance(record, dict) and record.get("status") == "failed":
        # A failed build or a refused inventory is the founder's (prepare --retry after fixing it): never "preparing".
        return None, (f"{FOUNDER_ACTION}the build record failed: "
                      f"{str(record.get('problem') or 'no reason recorded')[:300]}; the founder runs prepare --retry")
    if problem or not isinstance(record, dict) or record.get("status") != "ready":
        return None, f"no ready build record for the dependency evidence: {problem or 'the founder must run prepare'}"
    installed = record.get("installed")
    if not rg.inventory_ok(installed) or not rg.images_ok(record.get("images")) \
            or installed["image"] != record["images"]["api"]:
        tries = record.get("inventory_attempts", 0)
        if not rg._int(tries) or tries >= rg.INVENTORY_ATTEMPTS:
            return None, (f"{FOUNDER_ACTION}the api image inventory failed {tries} times; the host no longer "
                          "re-measures it: the founder runs prepare --retry")
        return None, (f"the build record has no api image inventory yet: the host re-measures it "
                      f"({tries}/{rg.INVENTORY_ATTEMPTS} attempts used)")
    problem = rg.inventory_problem(installed["packages"], pins)
    if problem:
        raise rg.Refused(f"the built api image is not exactly the lock: {problem}")
    install = {k: record.get(k) for k in ("status", "recipe", "attempt", "built_at", "built_from_sha")}
    return {"sha": sha, "inputs_digest": inputs, "install": install,
            "installed": installed, "pins": pins, "pins_changed": rg.pins_changed(old, pins)}, None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Every outbound evidence request goes to exactly the URL asked for: a redirect is refused before it is followed
    (an error, never a pass), so no answer can come from another origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def _budget(per_call: float, what: str = "evidence") -> float:
    """The timeout for the next blocking call: at most `per_call`, at most what is left of the current deadline."""
    deadline = _DEADLINE.get()
    if deadline is None:
        return per_call
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError(f"the {what} queries ran out of time")
    return min(per_call, remaining)


class _DeadlineReader(io.RawIOBase):
    """Every receive of the response (status line, headers, chunk framing, body) sets the socket timeout from the
    remaining budget first, so a peer drip-feeding any part of the answer cannot outlast the deadline."""

    def __init__(self, sock, per_call: float):
        super().__init__()
        self.sock, self.per_call = sock, per_call
        self.raw = sock.makefile("rb", buffering=0)    # the socket's own file object keeps its close accounting

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(_budget(self.per_call))
        return self.raw.readinto(buffer)

    def close(self):
        self.raw.close()
        super().close()


class _DeadlineSocket:
    """The connection's socket as http.client sees it: reads go through _DeadlineReader, everything else passes."""

    def __init__(self, sock, per_call: float):
        self._sock, self._per_call = sock, per_call

    def makefile(self, mode="r", *args, **kwargs):
        return io.BufferedReader(_DeadlineReader(self._sock, self._per_call), 1 << 16)

    def sendall(self, data):
        self._sock.settimeout(_budget(self._per_call))
        return self._sock.sendall(data)

    def __getattr__(self, name):
        return getattr(self._sock, name)


class _DeadlineConnection:
    """Mixin for http.client connections: the connect uses the timeout urllib was given (`_fetch` computes it from the
    remaining budget), then the socket is wrapped so that no later blocking call can exceed the deadline."""

    def connect(self):
        super().connect()
        self.sock = _DeadlineSocket(self.sock, self.timeout)


class _HTTP(_DeadlineConnection, http.client.HTTPConnection):
    pass


class _HTTPS(_DeadlineConnection, http.client.HTTPSConnection):
    pass


class _HTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, req):
        return self.do_open(_HTTP, req)


class _HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_HTTPS, req, context=self._context)


_OPENER = urllib.request.build_opener(_NoRedirect, _HTTPHandler, _HTTPSHandler)
# The deadline of the evidence check in progress (provenance_evidence, osv_evidence): every read of every answer is
# bounded by it, and an answer that completes after it is rejected.
_DEADLINE: contextvars.ContextVar[float | None] = contextvars.ContextVar("evidence_deadline", default=None)


def _fetch(request, timeout_s: float, cap: int, what: str) -> bytes:
    """One answer under the current deadline: the connect, the header wait, the chunk framing and every body receive
    each wait at most what is left of it (and at most `timeout_s`); the final URL must be the requested one; at most
    `cap` bytes."""
    url = request.full_url if isinstance(request, urllib.request.Request) else request
    with _OPENER.open(request, timeout=_budget(timeout_s, what)) as response:
        if response.status != 200 or response.geturl() != url:
            raise RuntimeError(f"{what} answered HTTP {response.status} from another URL or with an error")
        read = getattr(response, "read1", None) or response.read   # one receive at a time, never a 64 KiB drip
        chunks, size = [], 0
        while True:
            _budget(timeout_s, what)                 # the receive itself is bounded in _DeadlineReader
            chunk = read(1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > cap:
                raise RuntimeError(f"{what} answered more than {cap} bytes")
            chunks.append(chunk)
    _budget(timeout_s, what)                         # an answer that completed after the deadline is not used
    return b"".join(chunks)


def _pypi_fetch(name: str, version: str) -> bytes:
    return _fetch(f"{PYPI_URL}/{name}/{version}/json", PYPI_TIMEOUT_S, MAX_PYPI_RESPONSE, "PyPI")


def provenance_evidence(lock_text: str, now: datetime, fetch=_pypi_fetch, monotonic=time.monotonic) -> dict:
    """The gateway's check that every --hash in the lock is a sha256 PyPI publishes for that exact pinned release
    (one bounded JSON request per pin). Raises rg.Refused when a pin has no hash or a hash is not published: the lock
    names an artifact that is not PyPI's. Any other failure (network, HTTP, size, an answer for another version, no
    files, a malformed digest) raises another error, which the caller counts as infrastructure; it is never a pass.
    response_sha256 covers every raw answer in lock order."""
    locked = rg.parse_lock(lock_text, hashed=True)
    if len(locked) > MAX_PROVENANCE_PINS:
        raise rg.Refused(f"the lock has {len(locked)} pins, more than {MAX_PROVENANCE_PINS}")
    deadline = monotonic() + PROVENANCE_BUDGET_S
    token = _DEADLINE.set(time.monotonic() + PROVENANCE_BUDGET_S)       # bounds every read of the default fetcher
    try:
        return _provenance(locked, now, fetch, monotonic, deadline)
    finally:
        _DEADLINE.reset(token)


def _provenance(locked, now, fetch, monotonic, deadline) -> dict:
    seen = []                                  # each answer's sha256 only: raw bytes are never kept (memory bound)
    for (name, version, _), hashes in locked:
        if monotonic() > deadline:
            raise TimeoutError(f"the PyPI provenance check exceeded {PROVENANCE_BUDGET_S} s")
        raw = fetch(name, version)
        if monotonic() > deadline:             # an answer that completed late is not used
            raise TimeoutError(f"the PyPI provenance check exceeded {PROVENANCE_BUDGET_S} s")
        seen.append(hashlib.sha256(raw).hexdigest())
        answer = json.loads(raw)
        del raw
        files = answer.get("urls") if isinstance(answer, dict) else None
        if not isinstance(answer.get("info"), dict) or answer["info"].get("version") != version \
                or not isinstance(answer["info"].get("name"), str) or rg.pep503(answer["info"]["name"]) != name \
                or not isinstance(files, list) or not files:
            raise ValueError(f"PyPI answered another project or version, or no files, for {name}=={version}")
        published = set()
        for f in files:
            digest = (f.get("digests") or {}).get("sha256") if isinstance(f, dict) else None
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                raise ValueError(f"PyPI answered a malformed digest for {name}=={version}")
            published.add(digest)
        unknown = sorted(set(hashes) - published)
        if unknown:
            raise rg.Refused(f"the lock's hash sha256:{unknown[0]} for {name}=={version} is not published by PyPI")
    digest = hashlib.sha256(rg.canonical(seen)).hexdigest()
    return {"source": rg.PROVENANCE_SOURCE, "queried_at": now.isoformat(), "response_sha256": digest,
            "pins": len(locked), "hashes": sum(len(h) for _, h in locked)}


def _osv_fetch(path: str, body: dict | None = None) -> bytes:
    request = urllib.request.Request(f"{OSV_URL}/{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"content-type": "application/json"})
    return _fetch(request, OSV_TIMEOUT_S, MAX_OSV_RESPONSE, "OSV")


def _osv_result_ok(r) -> bool:
    """One querybatch result, exactly as api.osv.dev documents it: `{}` when nothing affects the version (the API
    omits an empty list), or `{"vulns": [...]}` of `{"id", "modified"}` entries. Anything else (an error, another
    field, a page token, a non-list or an entry without a string id) is not a clean answer."""
    if not isinstance(r, dict) or set(r) - {"vulns"}:
        return False
    vulns = r.get("vulns", [])
    return isinstance(vulns, list) and all(isinstance(v, dict) and set(v) <= {"id", "modified"}
                                           and isinstance(v.get("id"), str) for v in vulns)


OSV_EVENT_KINDS = {"introduced", "fixed", "last_affected", "limit"}


def _osv_fixed(a, vid: str) -> dict | None:
    """One vulns/{id} answer as {PyPI name: fixed versions}, or None when any part of it is not understood: not the
    advisory with that id, an error, no `affected`, a PyPI entry without a name or without an ECOSYSTEM range, a
    range of another type, an event that is not exactly one known kind with a string, or ECOSYSTEM events that are
    not valid intervals (see below: `introduced` "0"/PEP 440 opens, one PEP 440 closing event ends it). Fixed
    versions come only from ECOSYSTEM ranges (a GIT range's `fixed` is a commit). Entries without a package (a
    repository) or of another ecosystem are about other things and skipped."""
    if not (isinstance(a, dict) and a.get("id") == vid and not {"error", "code", "message"} & set(a)
            and isinstance(a.get("affected"), list) and a["affected"]):
        return None
    fixed = {}
    for entry in a["affected"]:
        pkg = entry.get("package") if isinstance(entry, dict) else None
        if not isinstance(entry, dict) or not isinstance(pkg, dict | None) \
                or pkg is not None and not isinstance(pkg.get("ecosystem"), str):
            return None
        if pkg is None or pkg["ecosystem"] != "PyPI":
            continue
        ranges, versions = entry.get("ranges"), None
        if not isinstance(pkg.get("name"), str) or not _PACKAGE_NAME.fullmatch(pkg["name"]) \
                or not isinstance(ranges, list):
            return None
        for r in ranges:
            events = r.get("events") if isinstance(r, dict) else None
            # Every event: exactly one known kind, a non-empty value without whitespace (a version, "0" or a commit).
            if not isinstance(events, list) or not events or not all(
                    isinstance(e, dict) and len(e) == 1 and set(e) <= OSV_EVENT_KINDS
                    and isinstance(next(iter(e.values())), str) and _EVENT_VALUE.fullmatch(next(iter(e.values())))
                    for e in events):
                return None
            if r.get("type") == "ECOSYSTEM":
                # Per range, in order: `introduced` ("0" or a PEP 440 version) opens an interval; fixed,
                # last_affected or limit (a PEP 440 version) closes the open one; nothing may follow a closing event
                # except a new `introduced`. An interval with no closing event is valid: that vulnerability is
                # unfixed (it adds no fixed version and is never read as safe). Anything else is not understood.
                is_open = False
                for e in events:
                    kind, value = next(iter(e.items()))
                    if not _is_pep440(value) or (kind == "introduced") == is_open:
                        return None            # bad version; introduced while open; a closing event with none open
                    is_open = kind == "introduced"
                versions = (versions or []) + [e["fixed"] for e in events if "fixed" in e]
            elif r.get("type") not in ("SEMVER", "GIT"):
                return None
        if versions is None:                      # no ECOSYSTEM range: what is fixed is not stated
            return None
        fixed.setdefault(rg.pep503(pkg["name"]), []).extend(versions)
    return {n: sorted(set(v)) for n, v in fixed.items()}


def osv_evidence(facts: dict, now: datetime, fetch=_osv_fetch, monotonic=time.monotonic) -> dict:
    """The gateway's own OSV answer for every installed and pinned version and each changed pin's old version:
    which advisories affect which name==version, and each advisory's fixed versions. Any error raises (the caller
    counts it as infrastructure and never asks the reviewer). response_sha256 covers every raw answer in order.
    All requests together run within OSV_BUDGET_S, every read included (_DEADLINE)."""
    token = _DEADLINE.set(time.monotonic() + OSV_BUDGET_S)
    try:
        return _osv(facts, now, fetch, monotonic)
    finally:
        _DEADLINE.reset(token)


def _osv(facts: dict, now: datetime, fetch, monotonic) -> dict:
    queries = sorted({(n, v) for n, v in facts["installed"]["packages"]} | {(n, v) for n, v, _ in facts["pins"]}
                     | {(n, o.split(" ; ")[0]) for n, o, _ in facts["pins_changed"] if o})
    deadline = monotonic() + OSV_BUDGET_S
    raw = fetch("querybatch", {"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v}
                                           for n, v in queries]})
    if monotonic() > deadline:                 # an answer that completed late is not used
        raise TimeoutError(f"the OSV queries exceeded {OSV_BUDGET_S} s")
    seen = [hashlib.sha256(raw).hexdigest()]   # each answer's sha256 only: raw bytes are never kept (memory bound)
    answer = json.loads(raw)
    del raw
    results = answer.get("results") if isinstance(answer, dict) and set(answer) == {"results"} else None
    if not isinstance(results, list) or len(results) != len(queries) or not all(map(_osv_result_ok, results)):
        # Fail closed: an error, a malformed or paginated result, an unexpected field or a missing entry is missing
        # evidence (counted infrastructure), never "no vulnerabilities".
        raise ValueError("OSV answered a malformed, partial or paginated batch")
    vulnerable = {f"{n}=={v}": sorted({x["id"] for x in r["vulns"]}) for (n, v), r in zip(queries, results)
                  if r.get("vulns")}
    ids = sorted({i for found in vulnerable.values() for i in found})
    if len(ids) > MAX_OSV_VULNS or not all(re.fullmatch(r"[A-Za-z0-9._:-]{1,64}", i) for i in ids):
        raise ValueError("OSV named too many or malformed advisories")
    fixed = {}
    for vid in ids:
        if monotonic() > deadline:
            raise TimeoutError(f"the OSV queries exceeded {OSV_BUDGET_S} s")
        raw = fetch(f"vulns/{vid}")
        if monotonic() > deadline:
            raise TimeoutError(f"the OSV queries exceeded {OSV_BUDGET_S} s")
        seen.append(hashlib.sha256(raw).hexdigest())
        by_name = _osv_fixed(json.loads(raw), vid)
        del raw
        reported = {n.split("==")[0] for n, found in vulnerable.items() if vid in found}
        if by_name is None or not reported <= set(by_name):
            # Fail closed like querybatch: an advisory not understood, or not about the package it was reported
            # for, is missing evidence (counted infrastructure), never "no fixed versions".
            raise ValueError(f"OSV answered an advisory for {vid} that is not understood")
        fixed[vid] = by_name
    digest = hashlib.sha256(rg.canonical(seen)).hexdigest()
    return {"source": rg.OSV_SOURCE, "queried_at": now.isoformat(), "response_sha256": digest,
            "vulnerable": vulnerable, "fixed": fixed}


def default_checks(cfg: Config, sha: str) -> dict:
    """The gateway's own checks: the commit's tree exported by git, run by the founder-approved checks command
    (an offline, read-only container, H5). Exit 0 is the only pass. Output is summarised, never stored raw."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="gateway-checks-") as d:
        git = subprocess.Popen(["git", "-C", str(cfg.clone), "archive", "--format=tar", sha],   # piped, not held
                               stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", d], stdin=git.stdout, check=True, capture_output=True)
        git.stdout.close()
        if git.wait() != 0:
            raise subprocess.CalledProcessError(git.returncode, "git archive")
        try:
            r = subprocess.run([*cfg.checks_command, d], capture_output=True, text=True, timeout=1800)
        except subprocess.TimeoutExpired:
            return {"passed": False, "summary": "checks timed out"}
        return {"passed": r.returncode == 0, "summary": f"exit {r.returncode}"}


class ReviewNotAsked(RuntimeError):
    """The signer certainly did not ask the reviewer model (no socket, refused connection, or it declined the request
    before review: 400/403/409/503). Only this is retried as infrastructure; any other failure is an unknown outcome.
    Counted toward MAX_ATTEMPTS, except its two subclasses below."""


class SignerUnavailable(ReviewNotAsked):
    """No signer to ask: the socket is missing or refuses the connection, or the signer answers 503 (its key is not
    ready). Typical while the signer is rebuilt; an uncounted wait (SIGNER_WAIT_WINDOW)."""


class SignerLagging(ReviewNotAsked):
    """The signer predates this packet's shape: it answered 400 with exactly the older signer's refusal
    (OLD_SIGNER_REFUSAL, no `packet_formats`), the packet carries dependency evidence, and this gateway's own
    rg.valid_packet accepts the packet. An uncounted wait until the signer is rebuilt (SIGNER_WAIT_WINDOW). A 400
    from a signer that states its `packet_formats`, or for a packet rg.valid_packet refuses, is a malformed request:
    counted."""


class PacketTooLarge(ReviewNotAsked):
    """The review request is larger than company-reasoner accepts (rg.REASONER_MAX_BODY): measured by the gateway
    before asking, or answered 413 by the signer or reasoner before any model was asked. A final PACKET_TOO_LARGE
    decision for the founder; never a REVIEW_UNKNOWN (which would count against later candidates on the same base)."""


# What the signer before packet_formats (b90b008) answers to any packet its rg.valid_packet refuses, byte for byte.
OLD_SIGNER_REFUSAL = {"error": "a review request is exactly {packet, issued_at, request_signature}, well-formed"}


NOT_ASKED_STATUSES = {400, 403, 409, 503}


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("review-signer", timeout=timeout)
        self.socket_path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.socket_path)


def _json_or_none(data: bytes):
    try:
        return json.loads(data)
    except (ValueError, UnicodeError):
        return None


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
            raise SignerUnavailable(f"review signer unreachable: {type(error).__name__}") from None
        conn.request("POST", "/review", body=body, headers={"content-type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
    finally:
        conn.close()
    if resp.status == 413:
        raise PacketTooLarge("the review signer or reasoner refused the request as too large (HTTP 413)")
    if resp.status == 503:
        raise SignerUnavailable("review signer declined before review: HTTP 503 (not ready)")
    if (resp.status == 400 and "dependencies" in packet and rg.valid_packet(packet)
            and _json_or_none(data) == OLD_SIGNER_REFUSAL):
        raise SignerLagging("review signer declined before review: HTTP 400 from a signer that predates dependency "
                            "evidence (rebuild the signer)")
    if resp.status in NOT_ASKED_STATUSES:
        raise ReviewNotAsked(f"review signer declined before review: HTTP {resp.status}")
    if resp.status != 200:
        raise RuntimeError(f"review signer answered HTTP {resp.status}")
    return json.loads(data)


def tick(cfg: Config, *, now: datetime | None = None, clock=None, checks=None, review=None, fetch=True,
         osv=None, provenance=None) -> dict:
    """One gateway step under an exclusive lock (two overlapping ticks would lose each other's decisions).
    Returns {"outcome": ..., ...}; every outcome is also kept in the gateway state file."""
    cfg.state.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg.state.with_name(cfg.state.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _tick(cfg, now=now, clock=clock, checks=checks, review=review, fetch=fetch, osv=osv,
                         provenance=provenance)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _tick(cfg: Config, *, now, clock, checks, review, fetch, osv, provenance) -> dict:
    clock = clock or (lambda: datetime.now(timezone.utc))
    now = now or clock()
    checks = checks or (lambda sha: default_checks(cfg, sha))
    review = review or (lambda packet: default_review(cfg, packet))
    osv = osv or osv_evidence
    provenance = provenance or provenance_evidence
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
    waiting = state.get("signer_wait", {}).get(sha)
    if waiting is not None:
        try:
            first, last = datetime.fromisoformat(waiting["first"]), datetime.fromisoformat(waiting["last"])
        except (KeyError, TypeError, ValueError):
            raise rg.Refused("gateway state is malformed; the founder must restore it") from None
        if now - first > SIGNER_WAIT_WINDOW:
            return record("GIVEN_UP", sha=sha, reason=f"the review signer declined for {SIGNER_WAIT_WINDOW} "
                          f"({waiting.get('declines')} times, last: {waiting.get('detail')}); the founder decides")
        if now - last < SIGNER_RETRY_INTERVAL:
            return record("WAITING_FOR_SIGNER", sha=sha, reason=waiting.get("detail"),
                          declines=waiting.get("declines"), since=waiting["first"])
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
        inputs = rg.verified_release(cfg.clone, sha)  # never sign bytes that would ship differently from reviewed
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
            return record("FOUNDER_ACTION_REQUIRED" if wait.startswith(FOUNDER_ACTION) else "WAITING",
                          sha=sha, reason=wait.removeprefix(FOUNDER_ACTION))
    facts = None                                # dependency evidence: only for a release that changes the recipe
    if rg.recipe_paths_changed(paths):
        try:
            facts, wait = dependency_facts(cfg, running, sha, inputs)
        except rg.Refused as refused:
            return _decide(cfg, state, sha, "REFUSED", str(refused), now)
        except subprocess.CalledProcessError:
            return _infra(cfg, state, sha, attempts, "could not read the recipe files", now)
        if facts is None:      # an exhausted inventory is the founder's (explicit status, never a silent wait)
            return record("FOUNDER_ACTION_REQUIRED" if wait.startswith(FOUNDER_ACTION) else "WAITING",
                          sha=sha, reason=wait.removeprefix(FOUNDER_ACTION))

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
    dependencies = None
    if facts is not None:
        try:
            with _hard_deadline(EVIDENCE_HARD_DEADLINE_S):   # a hard bound: interrupts even a blocking read
                dependencies = {**facts, "osv": osv(facts, clock()),
                                "provenance": provenance(_blob(cfg, sha, "requirements.txt"), clock())}
        except rg.Refused as refused:   # a lock hash PyPI does not publish: never reviewed
            return _decide(cfg, state, sha, "REFUSED", str(refused), now)
        except Exception as error:   # OSV or PyPI unreachable or malformed: infrastructure; the reviewer is never asked
            return _infra(cfg, state, sha, attempts, f"dependency query failed: {type(error).__name__}", now)
        if not rg.valid_dependencies(dependencies, sha):
            return _decide(cfg, state, sha, "REFUSED", "the dependency evidence is malformed or too large", now)
    nonce = secrets.token_hex(16)
    packet = rg.review_packet(cfg.repository, running, sha, diff, nonce, dependencies)   # base: what runs
    size = rg.reasoner_request_bytes(packet)
    if size > rg.REASONER_MAX_BODY - rg.REASONER_BODY_MARGIN:     # never sent: the reasoner would refuse it
        return _decide(cfg, state, sha, "PACKET_TOO_LARGE", f"the review request would be {size} bytes; the reasoner "
                       f"accepts {rg.REASONER_MAX_BODY}", now)
    try:
        answer = review(packet)
    except PacketTooLarge as error:   # before any model was asked: final, but never counted as a rejection
        return _decide(cfg, state, sha, "PACKET_TOO_LARGE", str(error), now)
    except (SignerUnavailable, SignerLagging) as error:
        # The model was not asked: refund the attempt and wait for the signer on its own bound (SIGNER_WAIT_WINDOW).
        prior = state.get("signer_wait", {}).get(sha) or {}
        detail = f"reviewer not asked: {error}"
        declined_at = clock().isoformat()       # the decline itself, after checks and queries: spacing and window
        wait = {"first": prior.get("first", declined_at), "last": declined_at,
                "declines": prior.get("declines", 0) + 1, "detail": detail[:300]}
        state = {**state, "attempts": {**state.get("attempts", {}), sha: attempts},
                 "signer_wait": {**state.get("signer_wait", {}), sha: wait}}
        entry = {"outcome": "WAITING_FOR_SIGNER", "sha": sha, "detail": wait["detail"], "declines": wait["declines"],
                 "since": wait["first"], "at": declined_at}
        _write_json(cfg.state, {**state, "last": entry})
        return entry
    except ReviewNotAsked as error:   # a malformed or refused request: counted, bounded by MAX_ATTEMPTS
        return _infra(cfg, state, sha, attempts, f"reviewer not asked: {error}", now)
    except Exception as error:   # the model may have answered: never buy a fresh roll, count it as a rejection
        answer = None
        unknown = f"review outcome unknown: {type(error).__name__}"
    else:
        unknown = None if isinstance(answer, dict) and "attestation" in answer else "reviewer gave no signed verdict"
    # The signer took the request: any wait for it is over (every outcome below is written with this state).
    state = {**state, "signer_wait": {k: v for k, v in state.get("signer_wait", {}).items() if k != sha}}
    if unknown:
        state = {**state, "rejected_on": {**state.get("rejected_on", {}), parent: state.get("rejected_on", {}).get(parent, 0) + 1}}
        return _decide(cfg, state, sha, "REVIEW_UNKNOWN", unknown, now)
    now = clock()   # the review may take many minutes: freshness and the manifest's lifetime start now
    evidence = {"trusted_checks": {"runner": "gateway", "sha": sha, "payload_digest": digest, "passed": True},
                "review": {"nonce": nonce, "attestation": answer["attestation"], "signature": answer.get("signature")},
                "dependencies": dependencies}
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
        out = tick(Config(json.loads(path.read_text())))
    except (rg.Refused, OSError, ValueError, subprocess.CalledProcessError) as error:
        print(f"release-gateway: refused: {type(error).__name__}: {error}", file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
