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
fixed finding categories and validated path indices are appended to FINDINGS_LOG (0600, the signer's own volume).
Reviewer-controlled free text is not persisted. Invalid responses retain metadata and a fixed diagnostic only.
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
import base64
import fcntl
import functools
import json
import logging
import os
import re
import socketserver
import stat
import sys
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
MAX_FINDINGS, MAX_FINDING_CHARS = 50, 4000
FINDINGS_LOG = "/var/lib/review-signer/findings.jsonl"   # the signer's own volume (compose); fixed like the reviewer
NONCE_STORE = "/var/lib/review-signer/nonces.jsonl"      # used nonces, on the same volume
REQUEST_FIELDS = {"packet", "issued_at", "request_signature"}


# Kept in this image because its Dockerfile stage copies no other redaction module.
_CREDENTIAL_SHAPES = (r"(?-i:(?:(?<![a-z]{2})|(?=sk-ant-[a-z]{3,5}\d{2}-(?:[a-z0-9_-]{0,40}+[A-Z]){6}))"
                      r"sk-ant-(?:oat|api|ort|sid|admin)\d{2}-[\w-]{40,}+)|"
                      r"(?<!\w)(?:sk-ant-[\w-]{8,}|github_pat_\w{8,}|gh[pousr]_\w{16,}|sk-[\w-]{16,}|xox[abprs]-[\w-]{8,}"
                      r"|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
_CREDENTIAL = re.compile(_CREDENTIAL_SHAPES)
_DOTTED = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9_-]++=*+(?:\.(?:[A-Za-z0-9_-]++=*+)?+){2,}")
_MAX_JWT_HEADER = 2048
_LINE_JOIN = re.compile(r"(?<![ \t])[ \t]*+\\?[ \t]*+(?:\r\n?|\n)[ \t]*+")
_LITERAL_JOIN = re.compile(r"[\"'][ \t]*+(?:\+[ \t]*+)?[rubfRUBF]{0,2}[\"']")
_COMMENTS = re.compile(r"#[^\r\n]*")


@functools.lru_cache(maxsize=1024)
def _json_object_segment(segment: str) -> bool:
    if len(segment) < 3 or len(segment) > _MAX_JWT_HEADER:
        return False
    segment = segment.rstrip("=")
    try:
        return isinstance(json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))), dict)
    except (ValueError, UnicodeDecodeError):
        return False


def _jwts(text: str) -> list[tuple[int, int]]:
    spans = []
    for run in _DOTTED.finditer(text):
        parts, position, i = run.group(0).split("."), run.start(), 0
        while i < len(parts) - 2:
            size = len(parts[i])
            if 3 <= size <= _MAX_JWT_HEADER and parts[i + 1] and _json_object_segment(parts[i]):
                end = position + size + len(parts[i + 1]) + len(parts[i + 2]) + 2
                spans.append((position, end))
                position = end + 1
                i += 3
            else:
                position += size + 1
                i += 1
    return spans


def _mask_jwts(text: str) -> str:
    out, last = [], 0
    for start, end in _jwts(text):
        out += [text[last:start], "***"]
        last = end
    return "".join(out) + text[last:]


def _joined_forms(text: str) -> set[str]:
    return {_LITERAL_JOIN.sub("", _LINE_JOIN.sub("", t)) for t in (text, _COMMENTS.sub("", text))}


_ENV_ASSIGN = (
    r"\b[A-Za-z0-9_]{0,60}?(?i:secret|password|passwd|private_key|api_key|access_key|token)[A-Za-z0-9_]{0,40}+['\"]?+"
    r"\s*+[:=]\s*+(?!['\"]?+(?i:fixture|example|dummy|placeholder|changeme|fake|xxx|redacted)\b)"
    r"(?:\"[^\"\n]{4,}+\"|'[^'\n]{4,}+'|[^\s'\",;]{8,}+)"
    r"|(?i:\b[a-z][a-z0-9+.-]{0,30}+)://[^@/\s:{}$<>%?#]*+:[^@/\s{}$<>%?#]++@")
_PRIVATE_KEY = re.compile(r"PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d|Private-Lines: \d")
_HEADER_CANDIDATE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{8,16384}+=*+(?=\.)")
_WITHHELD = "[withheld: credential-shaped content]"


def _is_jose_header(segment: str) -> bool:
    segment = segment.rstrip("=")
    starts = [0] + [i for i in range(1, min(64, len(segment))) if segment[i] == "e"][:8]
    return any(_decodes_to_jose(segment[i:]) for i in starts)


@functools.lru_cache(maxsize=4096)
def _decodes_to_jose(segment: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    except ValueError:
        return False
    if not raw.lstrip(b" \t\r\n").startswith(b"{"):
        return False
    try:
        header = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(header, dict) and "alg" in header


def _must_withhold(text: str) -> bool:
    return bool(_PRIVATE_KEY.search(text)) or any(_is_jose_header(m.group(0)) for m in _HEADER_CANDIDATE.finditer(text))


_KV_BASE = (r"|(?:bearer|token|authorization)\s*+(?:[:=]\s*+)?[\w.~+/=-]{12,}"
            r"|(?:api[_-]?key|secret|password|passwd|token)['\"]?\s*+[:=]\s*+['\"]?[^\s'\"]{6,}"
            r"|(?<![\w-])(?-i:rt_)[\w.-]{32,}+")
_SECRETS = re.compile(r"(?i)(?:" + _CREDENTIAL_SHAPES + _KV_BASE + ")")
_ENV = re.compile(_ENV_ASSIGN)


def redact(text: str) -> str:
    """Redact findings as app.redact does; fail closed because this image has no app.redact module."""
    try:
        if len(text) > 8000:
            return "[withheld: too large to scan]"
        if _must_withhold(text):
            return _WITHHELD
        if any(joined != text and (_CREDENTIAL.search(joined) or _jwts(joined)) for joined in _joined_forms(text)):
            return _WITHHELD
        return _ENV.sub("***", _SECRETS.sub("***", re.sub(r"://[^@/\s]+@", "://***@", _mask_jwts(text))))
    except Exception:
        logging.getLogger("company.redact").error("redaction_failed")
        return "[unavailable]"


class Signer:
    def __init__(self, key_path: str, requester_key: str | None, ask, clock=None, findings_log: str | None = None,
                 require_findings_log: bool = False, nonce_store: str | None = None):
        self.key_path, self.requester_key, self.ask = Path(key_path), requester_key, ask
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
            except OSError:
                pass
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
            if self.nonces_created is not None and stamp - self.nonces_created <= 2 * rg.CLOCK_SKEW_S:
                return 503, {"error": "the nonce store is new: requests a previous signer may have accepted are "
                                      "still fresh; retry later", "retry_after_s": int(
                                          2 * rg.CLOCK_SKEW_S - (stamp - self.nonces_created)) + 1}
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
        output = result.get("output") if ok else None
        if not rg.valid_review_output(output, packet):
            self.record(packet, {"issued_at": self.clock().isoformat(), "reviewer": self.reviewer_id,
                                 "verdict": "INVALID", "packet_sha256": None}, {}, None)
            return 502, {"error": "reviewer gave no valid verdict for this packet; nothing signed"}
        att = rg.attestation(self.reviewer_id, packet, output, self.clock().isoformat())
        if not self.record(packet, att, output, result.get("model")):
            return 502, {"error": "the review record could not be written; nothing signed"}
        return 200, {"attestation": att, "signature": rg.sign(rg.canonical(att), self.key_path, rg.NS_REVIEW)}

    def record(self, packet: dict, att: dict, output: dict, model=None) -> bool:
        """Append why the reviewer decided (verdict, findings size-capped, the model that answered) to the signer's
        own 0600 log, before any signature. Invalid answers retain metadata and a fixed diagnostic only.
        Only fixed finding categories are recorded; claims, paths and raw responses are not logged.
        No log configured (tests) records nothing."""
        if self.findings_log is None:
            return True
        # Never persist reviewer-controlled free text.
        # Only fixed finding categories may enter the audit log.
        if att["verdict"] == "INVALID":
            findings = ["invalid_review_output"]
            model = None
        else:
            findings = [
                "DEFECT" if f["kind"] == "DEFECT"
                else "INSUFFICIENT_CONTEXT"
                for f in output["findings"][:MAX_FINDINGS]
            ]
            model = rg.REVIEW_MODEL
        locations = []
        if att["verdict"] != "INVALID":
            paths = {
                path: index
                for index, path in enumerate(
                    sorted(rg.diff_paths(packet["diff"]))
                )
            }
            locations = [
                paths.get(f["path"])
                for f in output["findings"][:MAX_FINDINGS]
            ]

        entry = {"finding_locations": locations,
                 "at": att["issued_at"], "reviewer": att["reviewer"], "verdict": att["verdict"],
                 "base": packet["base"], "sha": packet["sha"], "nonce": packet["nonce"],
                 "fingerprint": packet["fingerprint"], "packet_sha256": att["packet_sha256"], "findings": findings,
                 "model": model if isinstance(model, str) else None}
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
    signer = Signer(key, requester_key, reasoner_ask(os.environ["REASONER_URL"]),
                    findings_log=FINDINGS_LOG, require_findings_log=True, nonce_store=NONCE_STORE)
    if signer.key_ready():
        print(f"review-signer: {signer.key_ready()}; requests will be refused", file=sys.stderr)
    serve(os.environ["REVIEW_SIGNER_SOCKET"], signer).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
