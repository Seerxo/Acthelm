"""Release review signer (F1): the only holder of the reviewer private key. Runs no model and accepts no verdict.

Why a separate container: in company-reasoner the key would sit beside model CLIs that the worker can drive through
the unauthenticated /run; a read-only sandbox still reads files, so the key could be exfiltrated. Here:

- no model CLI, no npm, no Docker socket, read-only root, all capabilities dropped, its own uid (10002), its own
  internal network shared only with company-reasoner (the worker is not on it), no route to the internet;
- the gateway reaches it through a Unix socket in a host directory no agent container mounts;
- each request must be signed by the gateway key (namespace seerxo-review-request), be fresh, and carry a nonce
  never seen before; only then does the signer build the review itself (rg.reasoner_request: the fixed instructions
  for the packet's format + the packet), ask company-reasoner, validate the structured answer strictly, and sign the
  attestation. It accepts the formats in rg.PACKET_FORMATS and says so in every 400.

Nothing a caller sends can become the verdict: the request has no verdict field, and the reasoner's answer is
accepted only if it comes from the reviewer provider, matches the schema and copies this packet's fingerprint.

The reviewer is fixed in this reviewed code, never chosen on the host (a root-chosen reviewer was withdrawn on
2026-10-23): the provider asked is REVIEW_PROVIDER and the identity signed is REVIEWER_ID, which must be enrolled in
the founder-signed policy and differ from every coder identity (release_gateway.verify_review). Each verdict's
finding kinds, allowlisted reason codes (release_gateway.REASON_CODES), changed-path indices and hunk-validated line
numbers are appended to the private 0600 log in plaintext. An approval is nothing more: its whole answer is its verdict,
the fingerprint and no finding. Any other structured answer, exactly as given, is appended only encrypted (seal_answer:
OpenSSL CMS, AES-256-GCM) to the founder and at least one operator, whose certificates the founder signs as one file
with the founder SSH key in NS_AUDIT_RECIPIENT. Each of them reads it offline with their own key
(scripts/read-review-findings.py); root on this host reads only the plaintext metadata, so every approval but no claim.
The signer holds no decryption key. This is encrypted retention, not the absence of retention: whoever holds one
recipient's private key can read every answer sealed to it, and a compromised signer runtime sees answers in plaintext
before they are sealed. An answer that fails validation is never signed; it is sealed the same way. Plaintext claims, the reasoner's
response envelope, prompts and the diff are never persisted.
If a valid verdict cannot be recorded, nothing is signed. Standard library only.

Nonces survive restarts: each authenticated nonce is appended and fsynced to NONCE_STORE (0600, the same volume)
before the reasoner is asked, so a request interrupted by a crash stays used. A store that cannot be read or holds a
corrupt record refuses every request (503) until an operator repairs it; it is never recreated over. A torn final
line (a crash mid-append: never fsynced, so its reasoner was never asked) is cut off. Old-to-new transition: an
in-memory signer's nonces died with it, so a store starts with {"created": <signer clock>} and refuses requests (503,
retried by the gateway) while now - created <= 2 * CLOCK_SKEW_S, the window the in-memory signer kept a nonce; any
request it accepted is stale by then. The first deploy, or a wiped volume, pauses reviews for about ten minutes. This
assumes the old signer stopped before the store was created (compose recreates the container). The index is read
once at start: the store serves one signer process at a time.

Usage (container): python -m app.review_signer
"""
import fcntl
import hashlib
import json
import os
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from app import release_gateway as rg

MAX_BODY = 4_000_000
REVIEW_TIMEOUT_S = rg.REVIEW_TIMEOUT_S     # shared with the gateway's preflight (rg.reasoner_request_fits)
REVIEW_PROVIDER = rg.REVIEW_PROVIDER       # the model CLI company-reasoner runs for the review
REVIEWER_ID = "codex"                  # the identity signed into the attestation; never a coder identity
MAX_FINDINGS = 50                     # plaintext metadata only; the sealed answer keeps every finding
MAX_ANSWER = 1_000_000                # bytes of the reasoner's response; a larger one is no answer
FINDINGS_LOG = "/var/lib/review-signer/findings.jsonl"   # the signer's own volume (compose); fixed like the reviewer
NONCE_STORE = "/var/lib/review-signer/nonces.jsonl"      # used nonces, on the same volume
REQUEST_FIELDS = {"packet", "issued_at", "request_signature"}
# The founder authorizes who can read the answers by signing the exact bytes of one file, the recipients' certificates
# concatenated, with the founder SSH key in this namespace; the signer encrypts to nothing else. Founder decision of
# 2026-12-15: the founder and at least one operator, each with a separate key. No private key reaches the server.
NS_AUDIT_RECIPIENT = "acthelm-review-audit-recipient-v1"
OPENSSL = "/usr/bin/openssl"          # the pinned Debian openssl in the signer image (Dockerfile review-signer)
OPENSSL_TIMEOUT_S = 30
MIN_RECIPIENTS = 2


class SealFailed(Exception):
    """The answer could not be encrypted: nothing is signed. Only an already invalid answer leaves its metadata."""


def _certificates(recipients: bytes) -> list[bytes]:
    """The file's certificates one by one, or none if it holds anything else. Given a whole file, openssl silently
    uses only its first certificate, so each is checked and passed to it on its own."""
    begin, end = b"-----BEGIN CERTIFICATE-----\n", b"-----END CERTIFICATE-----\n"
    *certs, rest = recipients.split(end)
    if rest or not all(c.startswith(begin) and c.count(b"-----") == 2 for c in certs):
        return []
    return [c + end for c in certs]


def audit_recipient(cert_path, sig_path, founder_key: str | None) -> tuple[bytes, str] | None:
    """The founder-authorized recipients file and its sha256, or None. Only a file whose exact bytes the founder key
    signed in NS_AUDIT_RECIPIENT is used, and only if it is nothing but certificates for at least MIN_RECIPIENTS
    different keys, each of which OpenSSL parses and whose validity period includes now."""
    if not (cert_path and sig_path and founder_key):
        return None
    try:
        certs, sig = Path(cert_path).read_bytes(), Path(sig_path).read_text()
    except (OSError, UnicodeDecodeError):
        return None
    if not rg.verify(certs, sig, founder_key, NS_AUDIT_RECIPIENT):
        return None
    keys = [_current_key(cert) for cert in _certificates(certs)]
    if None in keys or len(set(keys)) != len(keys) or len(keys) < MIN_RECIPIENTS:
        return None
    return certs, hashlib.sha256(certs).hexdigest()


def _current_key(cert: bytes) -> str | None:
    """The certificate's public key (PEM), or None unless OpenSSL parses it and it is valid now."""
    try:
        # -checkend 0 refuses an expired certificate; notBefore is compared here, since -checkend ignores it.
        r = subprocess.run([OPENSSL, "x509", "-noout", "-startdate", "-dateopt", "iso_8601", "-pubkey", "-checkend", "0"],
                           input=cert, capture_output=True, timeout=OPENSSL_TIMEOUT_S)
        out = r.stdout.decode("ascii")
        key = out[out.index("-----BEGIN PUBLIC KEY-----"):out.index("-----END PUBLIC KEY-----")]
        not_before = datetime.strptime(out.splitlines()[0], "notBefore=%Y-%m-%d %H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError, IndexError, ValueError):
        return None
    return key if r.returncode == 0 and not_before <= datetime.now(timezone.utc) else None


def seal_answer(answer, certs: bytes) -> str:
    """The answer as one PEM CMS AuthEnvelopedData (AES-256-GCM) that each recipient certificate's key opens alone.
    OpenSSL's CMS, no local cryptography. The certificates go in through private temporary files; the plaintext only
    through the pipe. Any failure, including one unusable certificate, raises SealFailed."""
    plain = json.dumps(answer).encode()
    try:
        with tempfile.TemporaryDirectory(prefix="audit-recipients-") as d:
            recipients = []
            for i, cert in enumerate(_certificates(certs)):
                path = Path(d) / f"{i}.pem"
                path.write_bytes(cert)
                recipients += ["-recip", str(path)]
            r = subprocess.run([OPENSSL, "cms", "-encrypt", "-binary", "-aes-256-gcm", "-outform", "PEM", *recipients],
                               input=plain, capture_output=True, timeout=OPENSSL_TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as error:
        raise SealFailed(type(error).__name__) from None
    out = r.stdout.decode("ascii", "replace")
    if (r.returncode != 0 or not recipients or not out.startswith("-----BEGIN CMS-----")
            or plain.decode() in out):
        raise SealFailed("openssl cms -encrypt failed")
    return out


class Signer:
    def __init__(self, key_path: str, requester_key: str | None, ask, clock=None, findings_log: str | None = None,
                 require_findings_log: bool = False, audit_cert: str | None = None, audit_sig: str | None = None,
                 founder_key: str | None = None, nonce_store: str | None = None):
        self.key_path, self.requester_key, self.ask = Path(key_path), requester_key, ask
        self.audit = (audit_cert, audit_sig, founder_key)
        self.require_findings_log = require_findings_log
        self.provider, self.reviewer_id = REVIEW_PROVIDER, REVIEWER_ID
        self.findings_log = Path(findings_log) if findings_log else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.nonce_store = Path(nonce_store) if nonce_store else None   # None (tests): nonces live in memory only
        self.nonces: dict[str, float] = {}
        self.nonces_created: float | None = None     # the store's creation stamp: the transition fence
        self.nonces_loaded = self.nonce_store is None
        self.lock = threading.Lock()
        self.log_lock = threading.Lock()   # one record at a time: a failed write's truncate must not cut another

    def key_ready(self) -> str | None:
        """Why the key must not be used, or None. Only a private regular file owned by this uid counts."""
        try:
            st = os.lstat(self.key_path)
        except OSError:
            return "review signing key is not installed"
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
            return "review signing key must be a regular file owned by the signer with mode 0600 or 0400"
        if not self.requester_key:
            return "gateway requester key is not installed"
        if self.require_findings_log:
            if self.findings_log is None:
                return "the review findings log is not configured: verdicts would go unrecorded"
            fd = self._open_log()                    # before the model is asked: a 503 is retried, never final
            if fd is None:
                return "the review findings log cannot be written safely (missing directory, owner, mode or link)"
            os.close(fd)
        if self.findings_log is not None:
            recipient = audit_recipient(*self.audit)
            if recipient is None:
                return "no founder-signed, currently valid audit recipients (founder and operator): answers could not be sealed"
            try:                                     # a valid certificate may still be unusable (an Ed25519 key)
                seal_answer(["ready"], recipient[0])
            except SealFailed:
                return "an audit recipient certificate cannot be used for encryption"
        with self.lock:                              # never beside a reservation: a late load would drop it
            if not self.nonces_loaded and not self._load_nonces():
                return "the nonce store cannot be read safely (missing directory, owner, mode, link or corrupt record)"
        return None

    def _load_nonces(self) -> bool:
        """Load bounded nonce state, retaining only unexpired records."""
        fd = self._open_log(self.nonce_store, os.O_RDWR)
        if fd is None:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            if os.fstat(fd).st_size > MAX_NONCE_STORE_BYTES:
                return False

            now = self.clock().timestamp()
            created = None
            nonces = {}
            complete = 0
            torn = b""

            with os.fdopen(os.dup(fd), "rb") as stream:
                while True:
                    raw = stream.readline(MAX_NONCE_STORE_BYTES + 1)
                    if not raw:
                        break
                    if complete + len(raw) > MAX_NONCE_STORE_BYTES:
                        return False
                    if not raw.endswith(b"\n"):
                        torn = raw
                        break

                    record = json.loads(raw)
                    if created is None:
                        if not (isinstance(record, dict)
                                and set(record) == {"created"}
                                and _stamp(record["created"])):
                            return False
                        created = record["created"]
                    else:
                        if not (isinstance(record, dict)
                                and set(record) == {"nonce", "at"}
                                and isinstance(record["nonce"], str)
                                and _stamp(record["at"])):
                            return False

                        at = record["at"]
                        if now - at <= 2 * rg.CLOCK_SKEW_S:
                            nonce = record["nonce"]
                            nonces[nonce] = max(at, nonces.get(nonce, at))

                    complete += len(raw)

            prefix = b'{"created": ' if created is None else b'{"at": '
            if torn[:len(prefix)] != prefix[:len(torn)]:
                return False
            if torn:
                os.ftruncate(fd, complete)
                os.fsync(fd)

            if created is None:
                created = now
                _write_all(fd, (json.dumps({"created": created}) + "\n").encode())

            self.nonces = nonces
            self.nonces_created = created
            self.nonces_loaded = True
            return True
        except (OSError, ValueError, UnicodeDecodeError, OverflowError):
            return False
        finally:
            os.close(fd)

    def _open_log(self, path: Path | None = None, mode: int = os.O_WRONLY) -> int | None:
        """The log (or path) opened for appending, or None. Never follows a link; only a regular file with one name,
        owned by this uid and private to it, is used. A newly created file's directory entry is made durable."""
        path = path or self.findings_log
        try:
            # O_NONBLOCK: a FIFO planted at the path fails at once (ENXIO) instead of blocking the signer forever.
            fd = os.open(path, mode | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        except OSError:
            return None
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            os.close(fd)
            return None
        if info.st_size == 0:
            try:
                dfd = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:              # the new file might not survive a crash: nothing may be signed on it
                os.close(fd)
                return None
        return fd

    def handle(self, body) -> tuple[int, dict]:
        problem = self.key_ready()
        if problem:
            return 503, {"error": problem}
        if not isinstance(body, dict) or set(body) != REQUEST_FIELDS or not rg.valid_packet(body["packet"]):
            return 400, {"error": "a review request is exactly {packet, issued_at, request_signature}, well-formed",
                         "packet_formats": rg.PACKET_FORMATS}
        size = rg.reasoner_request_size(body["packet"], self.provider, REVIEW_TIMEOUT_S)
        if size > rg.MAX_REASONER_BODY:        # before the nonce is used and before the reasoner is asked
            return 400, {"error": "the review request for this packet exceeds the reviewer's request limit",
                         "reasoner_request_bytes": size, "max_reasoner_request_bytes": rg.MAX_REASONER_BODY,
                         "packet_formats": rg.PACKET_FORMATS}
        packet, asked_at, now = body["packet"], body["issued_at"], self.clock()
        try:
            age = (now - datetime.fromisoformat(asked_at)).total_seconds()
        except (TypeError, ValueError):
            age = None
        if (age is None or not -rg.CLOCK_SKEW_S <= age <= rg.CLOCK_SKEW_S
                or not rg.verify(rg.review_request(packet, asked_at), body["request_signature"], self.requester_key,
                                 rg.NS_REVIEW_REQUEST)):
            return 403, {"error": "review requests must be signed by the gateway and recent"}
        with self.lock:                                    # check-and-set atomically under ThreadingMixIn
            stamp = now.timestamp()
            if self.nonces_created is not None and stamp - self.nonces_created <= rg.SIGNER_NOT_READY_MAX_S:
                return 503, {"error": "the nonce store is new: requests a previous signer may have accepted are "
                                      "still fresh; retry later", "reason": rg.SIGNER_NOT_READY, "retry_after_s": int(
                                          rg.SIGNER_NOT_READY_MAX_S - (stamp - self.nonces_created)) + 1}
            for old in [n for n, at in self.nonces.items() if stamp - at > 2 * rg.CLOCK_SKEW_S]:
                del self.nonces[old]
            if packet["nonce"] in self.nonces:
                return 409, {"error": "nonce already used"}
            # Durable before the reviewer is asked. ponytail: append-only, expired lines are skipped on load;
            # compact the store if reviews ever become frequent enough for its size to matter.
            if self.nonce_store is not None and not self._append({"nonce": packet["nonce"], "at": stamp},
                                                                 self.nonce_store):
                return 503, {"error": "the nonce could not be recorded durably; the reviewer was not asked"}
            self.nonces[packet["nonce"]] = stamp
        try:
            result = self.ask(rg.reasoner_request(packet, self.provider, REVIEW_TIMEOUT_S))
        except Exception as error:   # the reviewer is unreachable: no verdict, nothing signed
            return 502, {"error": f"reviewer unreachable: {type(error).__name__}"}
        # company-reasoner /run returns asdict(ProviderResult) + health, which has no "ok" key (ok is a property);
        # derive it exactly as ProviderResult.ok does (app/providers.py, keep in step): AVAILABLE and output present.
        ok = (isinstance(result, dict) and result.get("health") == "AVAILABLE" and result.get("output") is not None
              and result.get("provider") == self.provider         # the answer comes from the reviewer's own CLI
              # run with the model and effort this file fixes (the reasoner echoes the flags it gave the CLI)
              and result.get("model") == rg.REVIEW_MODEL and result.get("effort") == rg.REVIEW_EFFORT)
        answer = result.get("output") if isinstance(result, dict) else None   # kept, sealed, even when not accepted
        output = answer if ok else None
        if not rg.valid_review_output(output, packet):
            kept = self.record(packet, {"issued_at": self.clock().isoformat(), "reviewer": self.reviewer_id,
                                        "verdict": "INVALID", "packet_sha256": None}, answer, None)
            return 502, {"error": "reviewer gave no valid verdict for this packet; nothing signed"
                                  + ("" if kept else "; the invalid answer could not be recorded")}
        att = rg.attestation(self.reviewer_id, packet, output, self.clock().isoformat())
        if not self.record(packet, att, output, result.get("model")):
            return 502, {"error": "the review record could not be written; nothing signed"}
        return 200, {"attestation": att, "signature": rg.sign(rg.canonical(att), self.key_path, rg.NS_REVIEW)}

    def record(self, packet: dict, att: dict, output: dict, model=None) -> bool:
        """Persist the audit record before signing: metadata in plaintext (for an approval, its whole answer), any
        other exact answer only sealed to the founder-authorized recipients (the record names their file's sha256). No
        recipients, or a failed seal: a verdict is not recorded and so not signed; an invalid answer, never signed anyway, keeps its metadata and is
        marked answer_not_sealed."""
        if self.findings_log is None:
            return True

        locations = []
        lines = []
        reasons = []
        count = 0
        recipient = audit_recipient(*self.audit)    # read again: the record binds the file actually used
        invalid = att["verdict"] == "INVALID"
        if recipient is None and not invalid:
            return False

        if invalid:
            findings = ["invalid_review_output"]
            model = None
        else:
            count = len(output["findings"])
            selected = output["findings"][:MAX_FINDINGS]

            # Index into the sorted changed paths: resolvable from base and sha, without logging a path string.
            paths = {
                path: index
                for index, path in enumerate(
                    sorted(rg.diff_paths(packet["diff"]))
                )
            }

            findings = [f["kind"] for f in selected]
            for f in selected:
                # valid_review_output already resolved every location and reason; checked again, because only an
                # allowlisted code and a resolved location may reach the log, and unrecorded means unsigned.
                index = paths.get(f["path"])
                if f["reason_code"] not in rg.REASON_CODES.get(f["kind"], ()) or (index is None) != (f["path"] == ""):
                    return False
                locations.append(index)
                lines.append(f["line"] if index is not None else None)
                reasons.append(f["reason_code"])

            model = rg.REVIEW_MODEL

        entry = {
            "finding_locations": locations,
            "finding_lines": lines,
            "finding_reasons": reasons,
            # The exact answer, sealed, never in plaintext; None for no answer, or for an approval, whose
            # whole answer (verdict, fingerprint, no finding) is already in this entry. Invalid answers too (often a
            # line just outside a hunk): the operator can still read why, but nothing is signed.
            "finding_claims_cms": None,
            "audit_recipient_sha256": recipient[1] if recipient else None,
            "finding_count": count,
            "findings_truncated": count > MAX_FINDINGS,
            "at": att["issued_at"],
            "reviewer": att["reviewer"],
            "verdict": att["verdict"],
            "base": packet["base"],
            "sha": packet["sha"],
            "nonce": packet["nonce"],
            "fingerprint": packet["fingerprint"],
            "packet_sha256": att["packet_sha256"],
            "findings": findings,
            "model": model,
        }

        if count or (invalid and output is not None):
            try:
                if recipient is None:
                    raise SealFailed("no recipients")
                entry["finding_claims_cms"] = seal_answer(output, recipient[0])
            except SealFailed:
                if not invalid:
                    return False
                findings.append("answer_not_sealed")
        with self.log_lock:
            return self._append(entry)

    def _append(self, entry: dict, path: Path | None = None) -> bool:
        fd = self._open_log(path)
        if fd is None:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            start = os.fstat(fd).st_size
            data = (json.dumps(entry, sort_keys=True) + "\n").encode()

            if path is not None and path == self.nonce_store:
                if start == 0:
                    return False
                if start + len(data) > MAX_NONCE_STORE_BYTES:
                    return self._compact_nonces(entry)

            try:
                _write_all(fd, data)
            except OSError:
                try:
                    os.ftruncate(fd, start)
                    os.fsync(fd)
                except OSError:
                    pass
                raise
            return True
        except OSError:
            return False
        finally:
            os.close(fd)

    def _compact_nonces(self, entry: dict) -> bool:
        """Atomically replace nonce state under the signer lock."""
        import tempfile

        if self.nonces_created is None:
            return False

        payload = bytearray(
            (json.dumps({"created": self.nonces_created}) + "\n").encode()
        )

        for nonce, at in self.nonces.items():
            payload.extend(
                (json.dumps({"nonce": nonce, "at": at}, sort_keys=True)
                 + "\n").encode()
            )
            if len(payload) > MAX_NONCE_STORE_BYTES:
                return False

        payload.extend((json.dumps(entry, sort_keys=True) + "\n").encode())
        if len(payload) > MAX_NONCE_STORE_BYTES:
            return False

        parent = self.nonce_store.parent
        fd, temp = tempfile.mkstemp(prefix=".nonces-", dir=parent)
        try:
            try:
                os.fchmod(fd, 0o600)
                _write_all(fd, bytes(payload))
            finally:
                os.close(fd)

            os.replace(temp, self.nonce_store)
            dfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
            return True
        finally:
            try:
                os.unlink(temp)
            except FileNotFoundError:
                pass


MAX_NONCE_STORE_BYTES = 1 << 20


def _write_all(fd: int, data: bytes) -> None:
    while data:                                               # a short write is retried until all of it is written
        data = data[os.write(fd, data):]
    os.fsync(fd)


def _stamp(value) -> bool:
    import math

    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except (OverflowError, ValueError):
        return False


def reasoner_ask(url: str):
    def ask(body: dict) -> dict:
        req = urllib.request.Request(url.rstrip("/") + "/run", data=rg.encode_reasoner_request(body), method="POST",
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=REVIEW_TIMEOUT_S + 60) as resp:
            data = resp.read(MAX_ANSWER + 1)
            if len(data) > MAX_ANSWER:
                raise ValueError("the reasoner's response is too large")
            return json.loads(data)
    return ask


def handler(signer: Signer):
    class Handler(BaseHTTPRequestHandler):
        def address_string(self):           # Unix socket peers have no host/port
            return "unix"

        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if self.path != "/review":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("content-length") or 0)
            if not 0 < length <= MAX_BODY:
                return self._send(413, {"error": "body missing or too large"})
            try:
                body = json.loads(self.rfile.read(length))
            except (ValueError, UnicodeError):
                return self._send(400, {"error": "body is not JSON", "packet_formats": rg.PACKET_FORMATS})
            self._send(*signer.handle(body))

        def log_message(self, fmt, *args):   # never the packet, never a key path
            print(f"review-signer {self.command} {self.path} {args[1] if len(args) > 1 else ''}", flush=True)

    return Handler


class UnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def serve(socket_path: str, signer: Signer) -> UnixHTTPServer:
    path = Path(socket_path)
    if path.exists() or path.is_symlink():
        path.unlink()
    server = UnixHTTPServer(str(path), handler(signer))
    os.chmod(path, 0o660)            # the gateway user reaches it through the shared group; others cannot
    return server


def main() -> int:
    key, requester = os.environ.get("REVIEW_SIGNING_KEY", ""), os.environ.get("REVIEW_REQUESTER_KEY", "")
    requester_key = Path(requester).read_text().strip() if requester and Path(requester).is_file() else None
    founder = os.environ.get("REVIEW_FOUNDER_KEY", "")
    founder_key = Path(founder).read_text().strip() if founder and Path(founder).is_file() else None
    signer = Signer(key, requester_key, reasoner_ask(os.environ["REASONER_URL"]),
                    findings_log=FINDINGS_LOG, require_findings_log=True,
                    audit_cert=os.environ.get("REVIEW_AUDIT_RECIPIENT"),
                    audit_sig=os.environ.get("REVIEW_AUDIT_RECIPIENT_SIG"), founder_key=founder_key,
                    nonce_store=NONCE_STORE)
    if signer.key_ready():
        print(f"review-signer: {signer.key_ready()}; requests will be refused", file=sys.stderr)
    serve(os.environ["REVIEW_SIGNER_SOCKET"], signer).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
