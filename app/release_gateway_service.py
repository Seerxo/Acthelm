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
import http.client
import json
import socket
import os
import secrets
import select
import shutil
import stat
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import release_gateway as rg

MAX_ATTEMPTS = 3                     # per candidate commit, for infrastructure failures only
IDENTITY_MAX_AGE = timedelta(minutes=15)
MANIFEST_LIFETIME = timedelta(hours=2)
REVIEW_TIMEOUT_S = 900
MAX_BUILD_RECORD = 1 << 20           # a build record is a few KiB; the gateway reads nothing bigger
# The candidate's checkout, verified by the signer and read into the review prompt as data (docker-compose.yml
# mounts it :ro into company-review-signer only; no model container sees it). Fixed like the signer's paths; absent, no checkout is exported and the review is
# diff-only, unless the signer is configured to require one, which then refuses (fail closed).
REVIEW_CHECKOUT_ROOT = Path("/var/lib/review-checkout")
# Export bounds, refused above (fail closed: the reviewer is not asked). This repository is ~500 files / ~7 MB, so
# these leave ~40x headroom; review_signer.MAX_CHECKOUT_* / MAX_COMMIT_BYTES hold the same numbers (a test pins
# them). EXPORT_TIMEOUT_S bounds each git/tar step.
MAX_CHECKOUT_FILES, MAX_CHECKOUT_BYTES, EXPORT_TIMEOUT_S = 20_000, 256 << 20, 120
MAX_COMMIT_BYTES = 1 << 20   # review_signer.MAX_COMMIT_BYTES; a real commit object is a few KiB


class CheckoutTooLarge(ValueError):
    """The export is refused: over a bound, or a tree it cannot reproduce exactly (the reviewer is not asked)."""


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
                                              for k in ("attempts", "done", "rejected_on")):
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


class _Child:
    """A git child whose stdout is read with select() against one hard deadline, so a stalled child can never block
    the gateway: past the deadline it is killed (TimeoutExpired). stdin, when given, is written in full per request
    (a few dozen bytes; git reads it before answering)."""

    def __init__(self, argv: list, deadline: float, stdin: bool = False):
        self.deadline, self.buf = deadline, b""
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        self.fd = self.proc.stdout.fileno()

    def _fill(self) -> bool:
        left = self.deadline - time.monotonic()
        if left <= 0 or not select.select([self.fd], [], [], left)[0]:
            raise subprocess.TimeoutExpired("git", EXPORT_TIMEOUT_S)
        chunk = os.read(self.fd, 1 << 16)
        self.buf += chunk
        return bool(chunk)

    def until(self, sep: bytes, limit: int) -> bytes | None:
        """The next record up to `sep` (excluded), None at a clean end of output; over `limit` bytes is refused."""
        while sep not in self.buf:
            if len(self.buf) > limit:
                raise CheckoutTooLarge("git record over its length bound")
            if not self._fill():
                if self.buf:
                    raise CheckoutTooLarge("git output ended mid-record")
                return None
        rec, self.buf = self.buf.split(sep, 1)
        return rec

    def exactly(self, n: int):
        """Yield exactly n bytes in chunks (never more than 64 KiB + buffered held at once)."""
        while n > 0:
            if not self.buf and not self._fill():
                raise CheckoutTooLarge("git output ended mid-object")
            part, self.buf = self.buf[:n], self.buf[n:]
            n -= len(part)
            yield part

    def ask(self, line: bytes) -> None:
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

    def close(self) -> int:
        for f in (self.proc.stdin, self.proc.stdout):
            if f:
                f.close()
        if self.proc.poll() is None:
            try:
                return self.proc.wait(timeout=max(0.1, self.deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
                raise
        return self.proc.returncode


def _listing(git: list, sha: str, deadline: float) -> list[tuple[bytes, bytes, int, bytes]]:
    """(mode, oid, size, path) of every entry of the commit's tree, from the streamed `git ls-tree -r -l -z`,
    refused once it passes MAX_CHECKOUT_FILES entries or MAX_CHECKOUT_BYTES of blob size (uncompressed, so a highly
    compressible blob is caught) or the deadline. A submodule, or a path component that is empty, `.` or `..`, is
    refused: the export could not reproduce it, or it could leave dest."""
    child, entries, total = _Child([*git, "ls-tree", "-r", "-l", "-z", "--full-tree", sha], deadline), [], 0
    try:
        while (rec := child.until(b"\0", 8192)) is not None:
            meta, _, path = rec.partition(b"\t")
            mode, kind, oid, size = meta.split()
            if kind != b"blob" or mode not in (b"100644", b"100755", b"120000"):
                raise CheckoutTooLarge("tree holds an entry the export cannot reproduce (submodule)")
            if any(part in (b"", b".", b"..") for part in path.split(b"/")):
                raise CheckoutTooLarge("tree holds an unsafe path")
            entries.append((mode, oid, int(size), path))
            total += int(size)
            if len(entries) > MAX_CHECKOUT_FILES or total > MAX_CHECKOUT_BYTES:
                raise CheckoutTooLarge(f"over {len(entries)} entries or {total} bytes")
    finally:
        code = child.close()
    if code != 0:
        raise subprocess.CalledProcessError(code, "git ls-tree")
    return entries


def _write_blobs(git: list, entries: list, tree: Path, deadline: float) -> None:
    """Each blob through one `git cat-file --batch`: raw objects, so no .gitattributes, export-subst or filter can
    change a byte (git archive applied them). Each object's size is checked against the listing BEFORE anything is
    written, so the disk budget the listing checked is the budget written. Files are created O_EXCL|O_NOFOLLOW under
    directories this export made itself; modes 0644/0755 and symlinks are kept, so the signer's tree id matches."""
    child = _Child([*git, "cat-file", "--batch"], deadline, stdin=True)
    try:
        for mode, oid, size, path in entries:
            child.ask(oid + b"\n")
            header = child.until(b"\n", 200)
            if header != b"%s blob %d" % (oid, size):
                raise CheckoutTooLarge("blob does not match the listing")
            parent = tree
            for part in path.split(b"/")[:-1]:
                parent = parent / os.fsdecode(part)
                try:
                    parent.mkdir()
                    os.chmod(parent, 0o755)
                except FileExistsError:
                    if not stat.S_ISDIR(os.lstat(parent).st_mode):
                        raise CheckoutTooLarge("tree holds a path under a non-directory") from None
            target = parent / os.fsdecode(path.split(b"/")[-1])
            if mode == b"120000":
                if size > 4096:
                    raise CheckoutTooLarge("symlink target over 4 KiB")
                os.symlink(b"".join(child.exactly(size)), target)
            else:
                fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                with os.fdopen(fd, "wb") as f:
                    for part in child.exactly(size):
                        f.write(part)
                os.chmod(target, 0o755 if mode == b"100755" else 0o644)
            if b"".join(child.exactly(1)) != b"\n":
                raise CheckoutTooLarge("git cat-file framing")
    finally:
        code = child.close()
    if code != 0:
        raise subprocess.CalledProcessError(code, "git cat-file")


def export_checkout(clone: Path, sha: str, dest: Path) -> None:
    """dest/commit = the raw commit object, dest/tree = the commit's tree written from verified git blobs, from the
    gateway's own clone, readable by the signer's uid (0644/0755) and owned by the gateway; the signer mounts it
    read-only and re-derives the tree id from these files (review_signer.checkout_problem). Every git step runs
    under one hard deadline (EXPORT_TIMEOUT_S); sizes are checked before anything is written."""
    git = ["git", "-C", str(clone), "-c", "core.hooksPath=/dev/null"]
    deadline = time.monotonic() + EXPORT_TIMEOUT_S
    size = int(subprocess.run([*git, "cat-file", "-s", sha], check=True, capture_output=True,
                              timeout=EXPORT_TIMEOUT_S).stdout)
    if size > MAX_COMMIT_BYTES:
        raise CheckoutTooLarge(f"commit object {size} bytes")
    entries = _listing(git, sha, deadline)
    dest.mkdir(mode=0o755)
    os.chmod(dest, 0o755)
    (dest / "commit").write_bytes(subprocess.run([*git, "cat-file", "commit", sha], check=True, capture_output=True,
                                                 timeout=max(0.1, deadline - time.monotonic())).stdout)
    os.chmod(dest / "commit", 0o644)
    (dest / "tree").mkdir()
    os.chmod(dest / "tree", 0o755)
    _write_blobs(git, entries, dest / "tree", deadline)


def default_review(cfg: Config, packet: dict) -> dict:
    """Export the candidate's checkout (when REVIEW_CHECKOUT_ROOT exists), ask the signer, and always remove the
    checkout afterwards. A failed export is infrastructure: the reviewer was not asked."""
    checkout = REVIEW_CHECKOUT_ROOT / packet["nonce"]
    try:
        if REVIEW_CHECKOUT_ROOT.is_dir():
            try:
                export_checkout(cfg.clone, packet["sha"], checkout)
            except (OSError, subprocess.SubprocessError, CheckoutTooLarge) as error:   # incl. TimeoutExpired
                raise ReviewNotAsked(f"candidate checkout could not be exported: {type(error).__name__}") from None
        return _ask_signer(cfg, packet)
    finally:
        shutil.rmtree(checkout, ignore_errors=True)


def _ask_signer(cfg: Config, packet: dict) -> dict:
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
        # The signer's own fixed refusal (e.g. "the checkout is not exactly the candidate commit's tree") is kept,
        # bounded, so the host canary can tell a tree mismatch from any other refusal.
        try:
            why = str(json.loads(data).get("error", ""))[:200]
        except (ValueError, AttributeError):
            why = ""
        raise ReviewNotAsked(f"review signer declined before review: HTTP {resp.status}: {why}")
    if resp.status != 200:
        raise RuntimeError(f"review signer answered HTTP {resp.status}")
    return json.loads(data)


def tick(cfg: Config, *, now: datetime | None = None, clock=None, checks=None, review=None, fetch=True) -> dict:
    """One gateway step under an exclusive lock (two overlapping ticks would lose each other's decisions).
    Returns {"outcome": ..., ...}; every outcome is also kept in the gateway state file."""
    cfg.state.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg.state.with_name(cfg.state.name + ".lock"), "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _tick(cfg, now=now, clock=clock, checks=checks, review=review, fetch=fetch)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _tick(cfg: Config, *, now, clock, checks, review, fetch) -> dict:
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
        tar = rg.release_archive(cfg.clone, sha)  # never sign bytes that would ship differently from those reviewed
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
    try:
        inputs = rg.inputs_digest(tar)
    except rg.Refused as refused:
        return _decide(cfg, state, sha, "REFUSED", str(refused), now)
    gateway_ok = (risk == "low" and not migration and policy["auto_release"] and not reviewer_already_rejected
                  and not ledger.get("chain_base") and rg.images_ok(ledger.get("bound_images"))
                  and inputs == ledger.get("bound_inputs"))
    if gateway_ok:
        images = ledger["bound_images"]
    else:
        images, wait = release_images(cfg, ledger, inputs)
        if images is None:
            return record("WAITING", sha=sha, reason=wait)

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
    nonce = secrets.token_hex(16)
    packet = rg.review_packet(cfg.repository, running, sha, diff, nonce)   # the diff's own base: what runs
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
    evidence = {"trusted_checks": {"runner": "gateway", "sha": sha, "payload_digest": digest, "passed": True},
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
