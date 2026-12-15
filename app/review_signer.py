"""Release review signer (F1): the only holder of the reviewer private key. Runs no model and accepts no verdict.

Why a separate container: in company-reasoner the key would sit beside model CLIs that the worker can drive through
the unauthenticated /run; a read-only sandbox still reads files, so the key could be exfiltrated. Here:

- no model CLI, no npm, no Docker socket, read-only root, all capabilities dropped, its own uid (10002), its own
  internal network shared only with company-reasoner (the worker is not on it), no route to the internet;
- the gateway reaches it through a Unix socket in a host directory no agent container mounts;
- each request must be signed by the gateway key (namespace seerxo-review-request), be fresh, and carry a nonce
  never seen before; only then does the signer build the review itself (fixed RELEASE_REVIEW_PROMPT + the
  packet), ask company-reasoner, validate the structured answer strictly, and sign the attestation.

Nothing a caller sends can become the verdict: the request has no verdict field, and the reasoner's answer is
accepted only if it comes from the reviewer provider, matches the schema and copies this packet's fingerprint.

The reviewer is fixed in this reviewed code, never chosen on the host (a root-chosen reviewer was withdrawn on
2026-10-23): the provider asked is REVIEW_PROVIDER and the identity signed is REVIEWER_ID, which must be enrolled in
the founder-signed policy and differ from every coder identity (release_gateway.verify_review). Each verdict's
finding kinds, allowlisted reason codes (release_gateway.REASON_CODES), changed-path indices and hunk-validated line
numbers are appended to the private 0600 log in plaintext. Valid verdicts also retain best-effort redacted claims.
The exact original claims are retained encrypted (seal_claims: OpenSSL CMS, AES-256-GCM, to the founder's audit recipient certificate, which the founder signs
with the founder SSH key in NS_AUDIT_RECIPIENT). The signer holds no decryption key. This is encrypted retention, not
the absence of retention: whoever holds the founder's audit private key can read every claim, and a compromised signer
runtime sees claims in plaintext before they are sealed. An answer that fails validation is never signed; its string
claims, if any, are sealed only. Redaction is pattern-based and cannot guarantee removal of all secrets.
Raw response envelopes, prompts and the full diff are not logged.
If a valid verdict cannot be recorded, nothing is signed. Standard library only.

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
from app import redact as redaction

MAX_BODY = 4_000_000
REVIEW_TIMEOUT_S = 900
REVIEW_PROVIDER = "codex"             # the model CLI company-reasoner runs for the review
REVIEWER_ID = "codex"                 # the identity signed into the attestation; never a coder identity
MAX_FINDINGS = 50
FINDINGS_LOG = "/var/lib/review-signer/findings.jsonl"   # the signer's own volume (compose); fixed like the reviewer
REQUEST_FIELDS = {"packet", "issued_at", "request_signature"}
# The founder authorizes the audit recipient certificate by signing its exact bytes with the founder SSH key in this
# namespace; the signer encrypts claims to nothing else. The private key never reaches the server.
NS_AUDIT_RECIPIENT = "acthelm-review-audit-recipient-v1"
OPENSSL = "/usr/bin/openssl"          # the pinned Debian openssl in the signer image (Dockerfile review-signer)
OPENSSL_TIMEOUT_S = 30


class SealFailed(Exception):
    """Claims could not be encrypted: nothing is recorded and nothing is signed."""


def audit_recipient(cert_path, sig_path, founder_key: str | None) -> tuple[bytes, str] | None:
    """The founder-authorized recipient certificate and its sha256, or None. Only a certificate whose exact bytes the
    founder key signed in NS_AUDIT_RECIPIENT, which OpenSSL parses and whose validity period includes now,
    is used."""
    if not (cert_path and sig_path and founder_key):
        return None
    try:
        cert, sig = Path(cert_path).read_bytes(), Path(sig_path).read_text()
    except (OSError, UnicodeDecodeError):
        return None
    if not rg.verify(cert, sig, founder_key, NS_AUDIT_RECIPIENT):
        return None
    try:
        # -checkend 0 refuses an expired certificate; notBefore is compared here, since -checkend ignores it.
        r = subprocess.run([OPENSSL, "x509", "-noout", "-startdate", "-dateopt", "iso_8601", "-checkend", "0"],
                           input=cert, capture_output=True, timeout=OPENSSL_TIMEOUT_S)
        start = r.stdout.decode("ascii").splitlines()[0]
        not_before = datetime.strptime(start, "notBefore=%Y-%m-%d %H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError, IndexError, ValueError):
        return None
    ok = r.returncode == 0 and not_before <= datetime.now(timezone.utc)
    return (cert, hashlib.sha256(cert).hexdigest()) if ok else None


def seal_claims(claims: list[str], cert: bytes) -> str:
    """The claims as a PEM CMS AuthEnvelopedData (AES-256-GCM) for the recipient certificate only. OpenSSL's CMS,
    no local cryptography. The certificate goes in through a private temporary file; the plaintext only through the
    pipe. Any failure raises SealFailed."""
    plain = json.dumps(claims, ensure_ascii=False).encode()
    try:
        fd, path = tempfile.mkstemp(prefix="audit-recipient-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(cert)
            r = subprocess.run([OPENSSL, "cms", "-encrypt", "-binary", "-aes-256-gcm", "-outform", "PEM",
                                "-recip", path], input=plain, capture_output=True, timeout=OPENSSL_TIMEOUT_S)
        finally:
            os.unlink(path)
    except (OSError, subprocess.SubprocessError) as error:
        raise SealFailed(type(error).__name__) from None
    out = r.stdout.decode("ascii", "replace")
    if r.returncode != 0 or not out.startswith("-----BEGIN CMS-----") or plain.decode() in out:
        raise SealFailed("openssl cms -encrypt failed")
    return out


def operator_claims(claims: list[str]) -> list[str]:
    """Preserve readable claims unless collective scanning disagrees.

    Claim count and length are bounded by the review protocol.
    Unknown credential formats remain a documented residual risk.
    """
    withheld = ["[withheld: collective credential scan]"] * len(claims)
    if len(claims) > MAX_FINDINGS or any(
        len(claim) > rg.MAX_CLAIM_CHARS for claim in claims
    ):
        return withheld

    try:
        masked = [redaction.redact(claim) for claim in claims]

        # Check both separated and contiguous claim boundaries.
        # The complete aggregate is bounded by the protocol above.
        for separator in ("\n", ""):
            original = separator.join(claims)
            expected = separator.join(masked)
            if redaction._redact_secrets(original) != expected:
                return withheld

        return [claim[:rg.MAX_CLAIM_CHARS] for claim in masked]
    except Exception:
        return withheld


class Signer:
    def __init__(self, key_path: str, requester_key: str | None, ask, clock=None, findings_log: str | None = None,
                 require_findings_log: bool = False, audit_cert: str | None = None, audit_sig: str | None = None,
                 founder_key: str | None = None):
        self.key_path, self.requester_key, self.ask = Path(key_path), requester_key, ask
        self.audit = (audit_cert, audit_sig, founder_key)
        self.require_findings_log = require_findings_log
        self.provider, self.reviewer_id = REVIEW_PROVIDER, REVIEWER_ID
        self.findings_log = Path(findings_log) if findings_log else None
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.nonces: dict[str, float] = {}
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
        if self.findings_log is not None and audit_recipient(*self.audit) is None:
            return "no founder-signed, currently valid audit recipient certificate: claims could not be sealed"
        return None

    def _open_log(self) -> int | None:
        """The log opened for appending, or None. Never follows a link; only a regular file with one name, owned by
        this uid and private to it, is used. A newly created file's directory entry is made durable."""
        try:
            # O_NONBLOCK: a FIFO planted at the path fails at once (ENXIO) instead of blocking the signer forever.
            fd = os.open(self.findings_log, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
                         0o600)
        except OSError:
            return None
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or info.st_mode & 0o077):
            os.close(fd)
            return None
        if info.st_size == 0:
            try:
                dfd = os.open(self.findings_log.parent, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
            except OSError:
                pass
        return fd

    def handle(self, body) -> tuple[int, dict]:
        problem = self.key_ready()
        if problem:
            return 503, {"error": problem}
        if not isinstance(body, dict) or set(body) != REQUEST_FIELDS or not rg.valid_packet(body["packet"]):
            return 400, {"error": "a review request is exactly {packet, issued_at, request_signature}, well-formed"}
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
            for old in [n for n, at in self.nonces.items() if stamp - at > 2 * rg.CLOCK_SKEW_S]:
                del self.nonces[old]
            if packet["nonce"] in self.nonces:
                return 409, {"error": "nonce already used"}
            self.nonces[packet["nonce"]] = stamp
        try:
            result = self.ask({"provider": self.provider, "prompt": rg.RELEASE_REVIEW_PROMPT + json.dumps(packet),
                               "schema": rg.RELEASE_REVIEW_SCHEMA, "timeout_s": REVIEW_TIMEOUT_S, "max_turns": 1,
                               "model": rg.REVIEW_MODEL, "effort": rg.REVIEW_EFFORT})
        except Exception as error:   # the reviewer is unreachable: no verdict, nothing signed
            return 502, {"error": f"reviewer unreachable: {type(error).__name__}"}
        # company-reasoner /run returns asdict(ProviderResult) + health, which has no "ok" key (ok is a property);
        # derive it exactly as ProviderResult.ok does (app/providers.py, keep in step): AVAILABLE and output present.
        ok = (isinstance(result, dict) and result.get("health") == "AVAILABLE" and result.get("output") is not None
              and result.get("provider") == self.provider         # the answer comes from the reviewer's own CLI
              # run with the model and effort this file fixes (the reasoner echoes the flags it gave the CLI)
              and result.get("model") == rg.REVIEW_MODEL and result.get("effort") == rg.REVIEW_EFFORT)
        output = result.get("output") if ok else None
        if not rg.valid_review_output(output, packet):
            self.record(packet, {"issued_at": self.clock().isoformat(), "reviewer": self.reviewer_id,
                                 "verdict": "INVALID", "packet_sha256": None}, output, None)
            return 502, {"error": "reviewer gave no valid verdict for this packet; nothing signed"}
        att = rg.attestation(self.reviewer_id, packet, output, self.clock().isoformat())
        if not self.record(packet, att, output, result.get("model")):
            return 502, {"error": "the review record could not be written; nothing signed"}
        return 200, {"attestation": att, "signature": rg.sign(rg.canonical(att), self.key_path, rg.NS_REVIEW)}

    def record(self, packet: dict, att: dict, output: dict, model=None) -> bool:
        """Persist the audit record before signing: metadata and redacted valid claims in plaintext, exact claims sealed to the
        founder-authorized recipient (whose sha256 the record names). No recipient, or a failed seal: nothing is
        recorded and nothing is signed."""
        if self.findings_log is None:
            return True

        locations = []
        lines = []
        reasons = []
        claims = []
        count = 0
        recipient = audit_recipient(*self.audit)    # read again: the record binds the certificate actually used
        if recipient is None:
            return False

        if att["verdict"] == "INVALID":
            findings = ["invalid_review_output"]
            model = None
            # An answer that failed validation (often a line just outside a hunk) can still give the reviewer's
            # reasons: its string claims are kept, bounded and only sealed. Nothing else of it is
            # written, and it is never signed.
            listed = output.get("findings") if isinstance(output, dict) else None
            claims = [f["claim"][:rg.MAX_CLAIM_CHARS] for f in (listed if isinstance(listed, list) else [])[:MAX_FINDINGS]
                      if isinstance(f, dict) and isinstance(f.get("claim"), str) and f["claim"].strip()]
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
                claims.append(f["claim"])

            model = rg.REVIEW_MODEL

        entry = {
            "finding_locations": locations,
            "finding_lines": lines,
            "finding_reasons": reasons,
            # Valid verdicts retain a best-effort redacted operator view.
            # Invalid claims remain sealed only.
            "finding_claims_redacted": (
                operator_claims(claims)
                if att["verdict"] != "INVALID" else []
            ),
            # Exact claims remain sealed for the founder.
            "finding_claims_cms": None,
            "audit_recipient_sha256": recipient[1],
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

        if claims:
            try:
                entry["finding_claims_cms"] = seal_claims(claims, recipient[0])
            except SealFailed:
                return False
        with self.log_lock:
            return self._append(entry)

    def _append(self, entry: dict) -> bool:
        fd = self._open_log()
        if fd is None:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)                    # and across processes sharing the file
            start = os.fstat(fd).st_size
            try:
                data = (json.dumps(entry, sort_keys=True) + "\n").encode()
                while data:                                   # a short write is retried until all of it is written
                    data = data[os.write(fd, data):]
                os.fsync(fd)                                  # on disk before anything is signed
            except OSError:
                try:                                          # never leave a partial line for the next record
                    os.ftruncate(fd, start)
                    os.fsync(fd)
                except OSError:
                    pass
                raise
            finally:
                os.close(fd)
        except OSError:
            return False
        return True


def reasoner_ask(url: str):
    def ask(body: dict) -> dict:
        req = urllib.request.Request(url.rstrip("/") + "/run", data=json.dumps(body).encode(), method="POST",
                                     headers={"content-type": "application/json"})
        with urllib.request.urlopen(req, timeout=REVIEW_TIMEOUT_S + 60) as resp:
            return json.loads(resp.read())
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
                return self._send(400, {"error": "body is not JSON"})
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
                    audit_sig=os.environ.get("REVIEW_AUDIT_RECIPIENT_SIG"), founder_key=founder_key)
    if signer.key_ready():
        print(f"review-signer: {signer.key_ready()}; requests will be refused", file=sys.stderr)
    serve(os.environ["REVIEW_SIGNER_SOCKET"], signer).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
