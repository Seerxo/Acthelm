"""Release review signer (F1): the only holder of the reviewer private key. Runs no model and accepts no verdict.

Why a separate container: in company-reasoner the key would sit beside model CLIs that the worker can drive through
the unauthenticated /run; a read-only sandbox still reads files, so the key could be exfiltrated. Here:

- no model CLI, no npm, no Docker socket, read-only root, all capabilities dropped, its own uid (10002), its own
  internal network shared only with company-reasoner (the worker is not on it), no route to the internet;
- the gateway reaches it through a Unix socket in a host directory no agent container mounts;
- each request must be signed by the gateway key (namespace seerxo-review-request), be fresh, and carry a nonce
  never seen before; only then does the signer build the review itself (fixed rg.review_prompt(packet) + the
  packet), ask company-reasoner, validate the structured answer strictly, and sign the attestation.

Nothing a caller sends can become the verdict: the request has no verdict field, and the reasoner's answer is
accepted only if it comes from the reviewer provider, matches the schema and copies this packet's fingerprint.

The reviewer is fixed in this reviewed code, never chosen on the host (a root-chosen reviewer was withdrawn on
2026-10-23): the provider asked is REVIEW_PROVIDER and the identity signed is REVIEWER_ID, which must be enrolled in
the founder-signed policy and differ from every coder identity (release_gateway.verify_review). Each verdict's
findings are appended, credential-redacted, to FINDINGS_LOG (0600, the signer's own volume), never the prompt, diff or any key;
if that record cannot be written, nothing is signed. Standard library only.

Usage (container): python -m app.review_signer
"""
import fcntl
import json
import os
import re
import socketserver
import stat
import sys
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from app import release_gateway as rg

# BEGIN recipe-neutral signer redaction transition
import base64
import functools
import json
import logging
import re

# Credential shapes: specific enough to refuse a publication on. JWTs are recognised by decoding (_jwts), not by shape.
# The coder's exact Claude token format (known kind and version, long body) after anything but the tail of a word
# (`task-`, `desk-`, `risk-` end in two lowercase letters) unless its body is random-looking (6+ uppercase letters,
# as a real token's base64 body has): `ab<token>`, `xsk-ant-...`, `_sk-ant-...` match, `task-ant-api01-build-...`
# does not.
_CREDENTIAL_SHAPES = (r"(?-i:(?:(?<![a-z]{2})|(?=sk-ant-[a-z]{3,5}\d{2}-(?:[a-z0-9_-]{0,40}+[A-Z]){6}))"   # case-sensitive
                      r"sk-ant-(?:oat|api|ort|sid|admin)\d{2}-[\w-]{40,}+)|"
                      r"(?<!\w)(?:sk-ant-[\w-]{8,}|github_pat_\w{8,}|gh[pousr]_\w{16,}|sk-[\w-]{16,}|xox[abprs]-[\w-]{8,}"
                      r"|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)")
_CREDENTIAL = re.compile(_CREDENTIAL_SHAPES)
# A dotted base64url run, matched only at its start and possessively: linear time on any input (an unanchored
# backtracking pattern rescanned every suffix of a long run, quadratic in its length). `=` admits padded segments.
_DOTTED = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9_-]++=*+(?:\.(?:[A-Za-z0-9_-]++=*+)?+){2,}")
_MAX_JWT_HEADER = 2048   # a JOSE header is a few hundred bytes; longer segments are never decoded
# Joining for split-credential detection: line breaks (with their indentation and continuation backslashes) and
# string-literal boundaries (`"a" "b"`, `'a' + 'b'`) vanish, so a token wrapped over lines or written as adjacent
# literals reads whole again. Spaces inside a line stay, so words do not glue onto a token and hide it.
_LINE_JOIN = re.compile(r"(?<![ \t])[ \t]*+\\?[ \t]*+(?:\r\n?|\n)[ \t]*+")
_LITERAL_JOIN = re.compile(r"[\"'][ \t]*+(?:\+[ \t]*+)?[rubfRUBF]{0,2}[\"']")
_COMMENTS = re.compile(r"#[^\r\n]*")


@functools.lru_cache(maxsize=1024)
def _json_object_segment(segment: str) -> bool:
    # JSON permits leading whitespace, so its base64 header need not start with `e`.
    if len(segment) < 3 or len(segment) > _MAX_JWT_HEADER:
        return False
    segment = segment.rstrip("=")
    try:
        return isinstance(json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))), dict)
    except (ValueError, UnicodeDecodeError):
        return False


def _jwts(text: str) -> list[tuple[int, int]]:
    """Non-overlapping spans of JWT-shaped tokens: a header that base64url-decodes to a JSON object (any formatting,
    padded or not), a non-empty payload (not parsed: odd claims are still masked) and a signature segment (empty for
    alg=none). Every part of a dotted run is tried as a header, so a prefix (`x.eyJ...`) cannot hide one."""
    spans = []
    for run in _DOTTED.finditer(text):
        parts, position, i = run.group(0).split("."), run.start(), 0
        starts = [position]
        for part in parts[:-1]:
            starts.append(starts[-1] + len(part) + 1)
        while i < len(parts) - 2:
            if parts[i + 1] and _json_object_segment(parts[i]):
                spans.append((starts[i], starts[i + 2] + len(parts[i + 2])))
                i += 3
            else:
                i += 1
    return spans


def _mask_jwts(text: str) -> str:
    out, last = [], 0
    for start, end in _jwts(text):
        out += [text[last:start], "***"]
        last = end
    return "".join(out) + text[last:]


def _joined_forms(text: str) -> set[str]:
    # Keep both forms: a comment can separate literals or contain the credential itself.
    return {_LITERAL_JOIN.sub("", _LINE_JOIN.sub("", t)) for t in (text, _COMMENTS.sub("", text))}


def _has_credential(text: str) -> bool:
    """A credential shape or a JWT, including split literals, comments and wrapped lines."""
    return any(_CREDENTIAL.search(t) or _jwts(t) for t in {text, *_joined_forms(text)})



# Additions to the base scanner above (redaction only; publication keeps the base precision): text holding a JWT
# header followed by  or a private-key marker is withheld whole, and credential-word assignments are masked.
_ENV_ASSIGN = (
    r"\b[A-Za-z0-9_]{0,60}?(?i:secret|password|passwd|private_key|api_key|access_key|token)[A-Za-z0-9_]{0,40}+['\"]?+"
    r"\s*+[:=]\s*+(?!['\"]?+(?i:fixture|example|dummy|placeholder|changeme|fake|xxx|redacted)\b)"
    r"(?:\"[^\"\n]{4,}+\"|'[^'\n]{4,}+'|[^\s'\",;]{8,}+)"
    r"|(?i:\b[a-z][a-z0-9+.-]{0,30}+)://[^@/\s:{}$<>%?#]*+:[^@/\s{}$<>%?#]++@")
# Multi-line secrets whose marker is one line and whose body is many: masking the marker would keep the body.
_PRIVATE_KEY = re.compile(r"PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d|Private-Lines: \d")
# A whole base64url segment followed by , up to 16 KiB (x5c headers run to a few KiB). Anchored and possessive.
_HEADER_CANDIDATE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{8,16384}+=*+(?=\.)")
_WITHHELD = "[withheld: credential-shaped content]"


def _is_jose_header(segment: str) -> bool:
    # `{` encodes to `e`: characters glued before the header (`log_eyJ...`) are skipped by retrying at each of the
    # first 8 `e` within 64 characters. Bounded, so a hostile run costs at most 9 decodes.
    segment = segment.rstrip("=")
    starts = [0] + [i for i in range(1, min(64, len(segment))) if segment[i] == "e"][:8]
    return any(_decodes_to_jose(segment[i:]) for i in starts)


@functools.lru_cache(maxsize=4096)
def _decodes_to_jose(segment: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4))
    except ValueError:
        return False
    if not raw.lstrip(b" \t\r\n").startswith(b"{"):   # not a JSON object: rejected before parsing
        return False
    try:
        header = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(header, dict) and "alg" in header   # parsed, so an escaped key (\u0061lg) counts too


def _has_jose_header(text: str) -> bool:
    """A JWT/JWS header (RFC 7515: a JSON object with "alg") followed by `.`: enough to withhold text, since a token's
    payload and signature can sit on the next line or after a split."""
    return any(_is_jose_header(m.group(0)) for m in _HEADER_CANDIDATE.finditer(text))


def _must_withhold(text: str) -> bool:
    """A secret spread over lines (JWT, PEM/OpenSSH/PGP/PuTTY key): only withholding the whole text keeps it out."""
    return bool(_PRIVATE_KEY.search(text)) or _has_jose_header(text)

# Masking also takes key=value heuristics; they over-match ordinary code (`token = acquire(...)`), so they mask only.
# `['"]?` after the key covers JSON ("refresh_token": "...") as well as `token=...`; a bare `rt_...` value is masked
# too. Not in _CREDENTIAL_SHAPES: publication blocking keeps its precision (`rt_` also starts ordinary identifiers).
_KV_BASE = (r"|(?:bearer|token|authorization)\s*+(?:[:=]\s*+)?[\w.~+/=-]{12,}"
            r"|(?:api[_-]?key|secret|password|passwd|token)['\"]?\s*+[:=]\s*+['\"]?[^\s'\"]{6,}"
            r"|(?<![\w-])(?-i:rt_)[\w.-]{32,}+")   # a bare Codex refresh token (its JSON key gone): masked only
_SECRETS = re.compile(r"(?i)(?:" + _CREDENTIAL_SHAPES + _KV_BASE + ")")
# Second pass after the base masking (which keeps its leftmost, whole-value matches): credential-word assignments
# the base misses, e.g. a quoted value with spaces.
_ENV = re.compile(_ENV_ASSIGN)


def _redact_secrets(text: str) -> str:
    """URL userinfo and well-known credential shapes, masked. Output that reaches task history or a prompt passes here."""
    if _must_withhold(text):
        return _WITHHELD
    # Check joined fragments before masking can erase their header and leave claims/signatures behind.
    if any(joined != text and (_CREDENTIAL.search(joined) or _jwts(joined)) for joined in _joined_forms(text)):
        return _WITHHELD
    masked = _ENV.sub("***", _SECRETS.sub("***", re.sub(r"://[^@/\s]+@", "://***@", _mask_jwts(text))))
    return masked


def _redact(text: str) -> str:
    return _redact_secrets(text)[:300]


UNAVAILABLE = "[unavailable]"
TOO_LARGE = "[withheld: too large to scan]"
PLACEHOLDERS = frozenset((UNAVAILABLE, TOO_LARGE, _WITHHELD, "***"))
MAX_SCAN_CHARS = 8000


def redact(text: str) -> str:
    """_redact_secrets for text bound for the database, the Desk or a notification, failing closed: a scanner error
    yields a fixed placeholder, never the raw text."""
    try:
        # A cut fragment can hide a URL delimiter or JWT header. Scan whole or withhold whole.
        if len(text) > MAX_SCAN_CHARS:
            return TOO_LARGE
        return _redact_secrets(text)
    except Exception:  # noqa: BLE001 - any failure, including a non-string, must not let the text through
        logging.getLogger("company.redact").error("redaction_failed")   # fixed name: no text, no exception detail
        return UNAVAILABLE


def redact_data(value):
    """Redact every string in JSON-shaped model output and audit snapshots, including object keys."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [redact_data(item) for item in value]
    if isinstance(value, dict):
        return {redact(key): redact_data(item) for key, item in value.items()}
    return value
# END recipe-neutral signer redaction transition


MAX_BODY = 4_000_000
REVIEW_TIMEOUT_S = 900
# The reviewer is the one the release policy enrolls: agents/release_policy.json (the template the founder signs)
# lists "codex" under reviewer_keys and "claude" as the only coder, and the gateway accepts an attestation only from
# an enrolled reviewer that is not a coder (release_gateway.verify_review). tests/test_review_signer.py pins this
# constant to that file, so the signer and the policy cannot drift apart unnoticed. A host whose signed policy
# enrolled another reviewer would refuse these attestations (fail closed) until its policy is re-signed.
REVIEW_PROVIDER = "codex"             # the model CLI company-reasoner runs for the review
REVIEWER_ID = "codex"                 # the identity signed into the attestation; never a coder identity
MAX_FINDINGS, MAX_FINDING_CHARS = 50, 4000
FINDINGS_LOG = "/var/lib/review-signer/findings.jsonl"   # the signer's own volume (compose); fixed like the reviewer
REQUEST_FIELDS = {"packet", "issued_at", "request_signature"}
# The packet shapes this signer accepts, stated in every 400 it answers: the gateway reads a 400 WITHOUT this field,
# carrying the older signer's exact refusal, for a packet this module calls well-formed, as "the signer predates the
# packet" (release_gateway_service.SignerLagging), and any other 400 as a malformed request.
PACKET_FORMATS = ["release", "release+dependencies"]


class Signer:
    def __init__(self, key_path: str, requester_key: str | None, ask, clock=None, findings_log: str | None = None,
                 require_findings_log: bool = False):
        self.key_path, self.requester_key, self.ask = Path(key_path), requester_key, ask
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
            return 400, {"error": "a review request is exactly {packet, issued_at, request_signature}, well-formed",
                         "packet_formats": PACKET_FORMATS}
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
            result = self.ask(rg.reasoner_request(packet, self.provider, REVIEW_TIMEOUT_S))
        except urllib.error.HTTPError as error:
            if error.code == 413:   # the reasoner refused the body before asking any model: said so, never unknown
                return 413, {"error": "review request too large for the reasoner", "reason": "packet_too_large"}
            return 502, {"error": f"reviewer unreachable: {type(error).__name__}"}
        except Exception as error:   # the reviewer is unreachable: no verdict, nothing signed
            # diagnostics only: the exception class and a short message, never the packet or the diff
            detail = {"exception": type(error).__name__}          # the class only: a message could carry text
            print(f"review refused: reviewer unreachable {detail}", file=sys.stderr, flush=True)
            return 502, {"error": f"reviewer unreachable: {type(error).__name__}", "reason": detail}
        # company-reasoner /run returns asdict(ProviderResult) + health, which has no "ok" key (ok is a property);
        # derive it exactly as ProviderResult.ok does (app/providers.py, keep in step): AVAILABLE and output present.
        ok = (isinstance(result, dict) and result.get("health") == "AVAILABLE" and result.get("output") is not None
              and result.get("provider") == self.provider)        # the answer comes from the reviewer's own CLI
        output = result.get("output") if ok else None
        if not rg.valid_review_output(output, packet):
            # diagnostics only: which field of the reviewer's answer was not as expected, never its contents
            health = result.get("health") if isinstance(result, dict) else None
            detail = {"health": health if isinstance(health, str) and re.fullmatch(r"[A-Z_]{1,32}", health) else "other",
                      "provider_matches": isinstance(result, dict) and result.get("provider") == self.provider,
                      "has_output": output is not None, "output_type": type(output).__name__,
                      "schema_fields_ok": isinstance(output, dict) and set(output) == {"verdict", "fingerprint", "findings"}}
            print(f"review refused: reviewer gave no valid verdict {detail}", file=sys.stderr, flush=True)
            return 502, {"error": "reviewer gave no valid verdict for this packet; nothing signed", "reason": detail}
        att = rg.attestation(self.reviewer_id, packet, output, self.clock().isoformat())
        if not self.record(packet, att, output, result.get("model")):
            return 502, {"error": "the review record could not be written; nothing signed"}
        return 200, {"attestation": att, "signature": rg.sign(rg.canonical(att), self.key_path, rg.NS_REVIEW)}

    def record(self, packet: dict, att: dict, output: dict, model=None) -> bool:
        """Append why the reviewer decided (verdict, findings size-capped, the model that answered) to the signer's
        own 0600 log, before any signature: it lists verdicts given, not only attestations signed. The diff, the
        prompt and keys are never written. No log configured (tests) records nothing."""
        if self.findings_log is None:
            return True
        findings = [redact(str(f))[:MAX_FINDING_CHARS] for f in (output.get("findings") or [])[:MAX_FINDINGS]]
        entry = {"at": att["issued_at"], "reviewer": att["reviewer"], "verdict": att["verdict"],
                 "base": packet["base"], "sha": packet["sha"], "nonce": packet["nonce"],
                 "fingerprint": packet["fingerprint"], "packet_sha256": att["packet_sha256"], "findings": findings,
                 "model": model if isinstance(model, str) else None}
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
                return self._send(400, {"error": "body is not JSON", "packet_formats": PACKET_FORMATS})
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
                    findings_log=FINDINGS_LOG, require_findings_log=True)
    if signer.key_ready():
        print(f"review-signer: {signer.key_ready()}; requests will be refused", file=sys.stderr)
    serve(os.environ["REVIEW_SIGNER_SOCKET"], signer).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
