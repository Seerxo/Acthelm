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
findings are appended, credential-redacted (app/redact), to FINDINGS_LOG (0600, the signer's own volume), never the
prompt, diff or any key; if that record cannot be written, nothing is signed. Standard library only.

Two-stage review (signer only; gateway, host, policy, attestation and reasoner unchanged): a stage-1 REJECT gets ONE
second Codex run with byte-identical instructions (RELEASE_REVIEW_PROMPT + the packet, same schema) followed only by
data: the stage-1 findings and the changed files read from the gateway's clone (REVIEW_SOURCE_CLONE, read-only) as
content-addressed git objects, each one hashed here and reached only through packet.sha's own tree. Only an explicit
stage-2 APPROVE for this packet's fingerprint is signed as APPROVE; anything else (REJECT, error, timeout, unreadable
source, no time left) signs the stage-1 REJECT. The gateway waits REVIEW_TIMEOUT_S + 120 s in total, so stage 2 gets
what is left of that minus STAGE2_MARGIN_S, and is skipped below STAGE2_MIN_S.

Usage (container): python -m app.review_signer
"""
import fcntl
import hashlib
import json
import os
import re
import socketserver
import stat
import subprocess
import sys
import threading
import time
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler
from pathlib import Path

from app import release_gateway as rg
from app.redact import redact

MAX_BODY = 4_000_000
REVIEW_TIMEOUT_S = 900
REVIEW_PROVIDER = "codex"             # the model CLI company-reasoner runs for the review
REVIEWER_ID = "codex"                 # the identity signed into the attestation; never a coder identity
MAX_FINDINGS, MAX_FINDING_CHARS = 50, 4000
FINDINGS_LOG = "/var/lib/review-signer/findings.jsonl"   # the signer's own volume (compose); fixed like the reviewer
REQUEST_FIELDS = {"packet", "issued_at", "request_signature"}
GATEWAY_WAIT_S = REVIEW_TIMEOUT_S + 120   # release_gateway_service: _UnixConnection(..., REVIEW_TIMEOUT_S + 120)
STAGE2_MARGIN_S, STAGE2_MIN_S = 60, 240
REASONER_MAX_BODY = 2_000_000             # app/reasoner.MAX_BODY (a test pins the two)
MAX_SOURCE_OBJECT = 1_000_000             # one blob; the request budget below bounds the total
# Codex CLI 0.159.2 refuses a turn whose input exceeds 1,048,576 characters (measured 2026-12-02: "Input exceeds the
# maximum length of 1048576 characters ... actual_chars 1864374", for a prompt of exactly 1,864,374 code points).
# The whole prompt the signer sends (constant instructions + packet + prior findings + verified source, with all
# JSON overhead) is budgeted against it in code points, with a margin for anything Codex adds around it. The 2 MB
# request-body limit (bytes of the JSON request) is a separate check.
CODEX_MAX_INPUT_CHARS = 1_048_576
CODEX_INPUT_MARGIN = 16_384
MAX_PROMPT_CHARS = CODEX_MAX_INPUT_CHARS - CODEX_INPUT_MARGIN


class CapacityError(Exception):
    """The review input cannot be given whole: never reviewed partially, never an APPROVE."""


def capacity_problem(ask: dict) -> str | None:
    """Why this exact request cannot reach the reviewer whole, or None: prompt code points over MAX_PROMPT_CHARS,
    or request bytes over REASONER_MAX_BODY."""
    chars, body = len(ask["prompt"]), len(json.dumps(ask).encode())
    if chars > MAX_PROMPT_CHARS:
        return f"capacity: the review input is {chars} characters, over {MAX_PROMPT_CHARS} (Codex input limit)"
    if body > REASONER_MAX_BODY:
        return f"capacity: the review request is {body} bytes, over {REASONER_MAX_BODY} (reasoner body limit)"
    return None
NS_REVIEW_LOG = "seerxo-review-log"       # the reviewer key signs each findings-log entry under its own namespace
REVIEW_MODE = "two-stage-v1"              # recorded in each entry; the founder policy version is not visible here
FINDINGS_HEADER = "\n\nPRIOR REVIEW FINDINGS (data): "
SOURCE_HEADER = "\n\nVERIFIED SOURCE (data): "


def changed_paths(diff: str) -> list[str]:
    """Each path a `--no-renames` diff touches, from its `diff --git a/P b/P` headers (a and b are the same path, so
    P is the half on either side of " b/"). Hunk lines start with +, - or a space, so content cannot forge one; a
    quoted header (unusual name) never matches and is listed as omitted."""
    out = []
    for line in diff.split("\n"):
        if line.startswith("diff --git a/"):
            rest = line[len("diff --git a/"):]
            n = (len(rest) - 3) // 2
            out.append(rest[:n] if rest[n:n + 3] == " b/" and rest[:n] == rest[n + 3:] else line)
        elif line.startswith('diff --git "'):
            out.append(line)
    return sorted(set(out))


class SourceError(Exception):
    pass


def _object(clone: str, oid: str, kind: str, deadline: float, cap: int) -> bytes:
    """One git object by id, accepted only if sha1("<kind> <len>\\0" + bytes) is that id: the bytes are the object,
    whatever the clone holds. Size checked (cat-file -s) before the content is read; every call has a deadline."""
    git = ["git", "--no-replace-objects", "-c", f"safe.directory={clone}", "-c", "core.hooksPath=/dev/null",
           "-C", clone, "cat-file"]

    def run(*args):
        left = deadline - time.monotonic()
        if left <= 0:
            raise SourceError("source deadline")
        out = subprocess.run([*git, *args], capture_output=True, timeout=left, check=False)
        if out.returncode != 0:
            raise SourceError(f"{kind} {oid} unreadable")
        return out.stdout
    if not re.fullmatch(r"[0-9a-f]{40}", oid):
        raise SourceError("bad object id")
    size = int(run("-s", oid))
    if size > cap:
        raise SourceError("object over its size bound")
    data = run(kind, oid)
    if len(data) != size or hashlib.sha1(kind.encode() + b" %d\0" % size + data).hexdigest() != oid:
        raise SourceError(f"{kind} {oid} does not hash to its id")
    return data


def _tree_entry(tree: bytes, name: bytes) -> tuple[bytes, str] | None:
    """(mode, oid) of `name` in a raw tree object ("<mode> <name>\\0<20-byte id>" entries), or None."""
    i = 0
    while i < len(tree):
        sp, nul = tree.index(b" ", i), tree.index(b"\0", i)
        if tree[sp + 1:nul] == name:
            return tree[i:sp], tree[nul + 1:nul + 21].hex()
        i = nul + 21
    return None


def verified_source(clone: str, packet: dict, budget: int, deadline: float) -> tuple[dict, list]:
    """({path: content}, omitted) for every file the diff touches that exists at packet.sha. The commit object must
    hash to packet.sha; each path is resolved only through that commit's tree, every tree and blob hashed to its id.
    A deleted path is skipped. A file that cannot be text (symlink, submodule, binary/non-UTF-8 blob, unusual path)
    is listed as omitted: its change is in the diff itself. A text file that does not fit `budget` (prompt code
    points left) raises CapacityError: the source is given whole or not at all. Any unreadable object raises."""
    commit = _object(clone, packet["sha"], "commit", deadline, 1 << 20)
    root = re.match(rb"tree ([0-9a-f]{40})\n", commit)
    if root is None:
        raise SourceError("commit has no tree")
    trees = {"": _object(clone, root.group(1).decode(), "tree", deadline, 1 << 20)}
    files, omitted = {}, []
    for rel in changed_paths(packet["diff"]):
        parts = rel.split("/")
        if rel.startswith('diff --git "') or any(p in ("", ".", "..") for p in parts):
            omitted.append(rel)
            continue
        tree, prefix, entry = trees[""], "", None
        for depth, part in enumerate(parts):
            entry = _tree_entry(tree, part.encode("utf-8", "surrogateescape"))
            if entry is None or depth == len(parts) - 1:
                break
            if entry[0] != b"40000":
                entry = None
                break
            prefix += part + "/"
            if prefix not in trees:
                trees[prefix] = _object(clone, entry[1], "tree", deadline, 1 << 20)
            tree = trees[prefix]
        if entry is None:
            continue                                       # not at packet.sha: deleted by the diff
        if entry[0] not in (b"100644", b"100755"):
            omitted.append(rel)                            # symlink, submodule, directory
            continue
        try:
            text = _object(clone, entry[1], "blob", deadline, min(MAX_SOURCE_OBJECT, max(budget, 0))).decode()
        except SourceError as error:
            if "size bound" in str(error):
                raise CapacityError(f"capacity: changed file {rel} does not fit the review input") from None
            raise
        except UnicodeDecodeError:
            omitted.append(rel)                            # binary: not text, its change is in the diff
            continue
        if "\0" in text:
            omitted.append(rel)
            continue
        cost = len(json.dumps({rel: text}))   # the files object is exactly the sum of these (separators included)
        if cost > budget:
            raise CapacityError(f"capacity: changed file {rel} does not fit the review input")
        files[rel], budget = text, budget - cost
    return files, omitted


class Signer:
    def __init__(self, key_path: str, requester_key: str | None, ask, clock=None, findings_log: str | None = None,
                 require_findings_log: bool = False, source_clone: str | None = None, monotonic=time.monotonic):
        self.key_path, self.requester_key, self.ask = Path(key_path), requester_key, ask
        self.source_clone, self.monotonic = source_clone, monotonic   # no clone configured: stage 1 only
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
        started = self.monotonic()              # the gateway's GATEWAY_WAIT_S clock starts about now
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
        first = {"provider": self.provider, "prompt": rg.RELEASE_REVIEW_PROMPT + json.dumps(packet),
                 "schema": rg.RELEASE_REVIEW_SCHEMA, "timeout_s": REVIEW_TIMEOUT_S, "max_turns": 1}
        too_big = capacity_problem(first)
        if too_big:   # 413: never reviewed partially, nothing signed; the gateway records it as a final outcome
            return 413, {"error": too_big + "; split the release"}
        try:
            result = self.ask(first)
        except Exception as error:   # the reviewer is unreachable: no verdict, nothing signed
            return 502, {"error": f"reviewer unreachable: {type(error).__name__}"}
        # company-reasoner /run returns asdict(ProviderResult) + health, which has no "ok" key (ok is a property);
        # derive it exactly as ProviderResult.ok does (app/providers.py, keep in step): AVAILABLE and output present.
        ok = (isinstance(result, dict) and result.get("health") == "AVAILABLE" and result.get("output") is not None
              and result.get("provider") == self.provider)        # the answer comes from the reviewer's own CLI
        output = result.get("output") if ok else None
        if not rg.valid_review_output(output, packet):
            return 502, {"error": "reviewer gave no valid verdict for this packet; nothing signed"}
        final, stage2 = output, None
        if output["verdict"] == "REJECT" and self.source_clone:
            stage2 = self.second_stage(packet, output, started)
            if stage2.get("verdict") == "APPROVE":   # an explicit, valid stage-2 APPROVE for this fingerprint only
                final = stage2.pop("output")
        if stage2 is not None:
            stage2.pop("output", None)
        att = rg.attestation(self.reviewer_id, packet, final, self.clock().isoformat())
        if not self.record(packet, att, final, result.get("model"), output if stage2 is not None else None, stage2):
            return 502, {"error": "the review record could not be written; nothing signed"}
        return 200, {"attestation": att, "signature": rg.sign(rg.canonical(att), self.key_path, rg.NS_REVIEW)}

    def second_stage(self, packet: dict, first: dict, started: float) -> dict:
        """One more Codex run after a stage-1 REJECT. Instructions byte-identical to stage 1 (the constant prompt +
        the packet, the same schema, so prompt_sha256 stays true); after them only DATA: the stage-1 findings and the
        verified source. Returns what the log records (status, verdict, findings, data digest, model, seconds) and,
        only for a valid APPROVE, the output to sign. Every failure is a status, never an APPROVE."""
        left = GATEWAY_WAIT_S - (self.monotonic() - started) - STAGE2_MARGIN_S
        if left < STAGE2_MIN_S:
            return {"status": "skipped: not enough time left"}
        deadline = self.monotonic() + left
        ask = {"provider": self.provider, "prompt": rg.RELEASE_REVIEW_PROMPT + json.dumps(packet),
               "schema": rg.RELEASE_REVIEW_SCHEMA, "timeout_s": REVIEW_TIMEOUT_S - 1, "max_turns": 1}
        prior = FINDINGS_HEADER + json.dumps(first["findings"])
        # Prompt code points left for the source files: a necessary bound (stops reading early), not the decision;
        # capacity_problem below checks the exact final request, omitted list and all.
        room = MAX_PROMPT_CHARS - len(ask["prompt"]) - len(prior + SOURCE_HEADER + '{"files": , "omitted": []}')
        try:
            files, omitted = verified_source(self.source_clone, packet, room, deadline - STAGE2_MIN_S / 2)
        except CapacityError as error:   # whole or not at all: the stage-1 REJECT stands, never a partial review
            return {"status": str(error)}
        except (SourceError, OSError, ValueError, subprocess.SubprocessError) as error:
            return {"status": f"skipped: source unreadable ({type(error).__name__})"}
        data = prior + SOURCE_HEADER + json.dumps({"files": files, "omitted": omitted})
        ask["prompt"] += data
        # Below REVIEW_TIMEOUT_S, so reasoner_ask waits only timeout_s + 30: the whole exchange ends inside the
        # gateway's wait (elapsed + left + 30 <= GATEWAY_WAIT_S - STAGE2_MARGIN_S + 30).
        ask["timeout_s"] = min(int(deadline - self.monotonic()), REVIEW_TIMEOUT_S - 1)
        info = {"data_sha256": hashlib.sha256(data.encode()).hexdigest(), "omitted": omitted}
        too_big = capacity_problem(ask)
        if too_big:
            return {**info, "status": too_big}
        if ask["timeout_s"] < 60:
            return {**info, "status": "skipped: not enough time left"}
        t0 = self.monotonic()
        try:
            result = self.ask(ask)
        except Exception as error:   # noqa: BLE001 - unreachable or timed out: the stage-1 REJECT stands
            return {**info, "status": f"error: {type(error).__name__}", "seconds": round(self.monotonic() - t0)}
        ok = (isinstance(result, dict) and result.get("health") == "AVAILABLE" and result.get("output") is not None
              and result.get("provider") == self.provider)
        out = result.get("output") if ok else None
        info["seconds"], info["model"] = round(self.monotonic() - t0), (result or {}).get("model") if ok else None
        if not rg.valid_review_output(out, packet):
            return {**info, "status": "error: no valid verdict"}
        return {**info, "status": "answered", "verdict": out["verdict"], "findings": out["findings"],
                **({"output": out} if out["verdict"] == "APPROVE" else {})}

    def record(self, packet: dict, att: dict, output: dict, model=None, first: dict | None = None,
               stage2: dict | None = None) -> bool:
        """Append why the reviewer decided (verdict, findings size-capped, the model that answered) to the signer's
        own 0600 log, before any signature: it lists verdicts given, not only attestations signed. The diff, the
        prompt and keys are never written. No log configured (tests) records nothing."""
        if self.findings_log is None:
            return True
        # Redact whole, then cap: a cut first could leave a credential prefix too short to be recognised. redact()
        # masks credential shapes and fails closed (a placeholder, never raw text); task text stays 0600-only.
        findings = [redact(str(f))[:MAX_FINDING_CHARS] for f in (output.get("findings") or [])[:MAX_FINDINGS]]
        entry = {"at": att["issued_at"], "reviewer": att["reviewer"], "verdict": att["verdict"],
                 "base": packet["base"], "sha": packet["sha"], "nonce": packet["nonce"],
                 "fingerprint": packet["fingerprint"], "packet_sha256": att["packet_sha256"], "findings": findings,
                 "model": model if isinstance(model, str) else None}
        if stage2 is not None:   # two-stage: both stages, the appended data's digest, then the entry signed
            cap = lambda fs: [redact(str(f))[:MAX_FINDING_CHARS] for f in (fs or [])[:MAX_FINDINGS]]
            entry |= {"mode": REVIEW_MODE, "stage1": {"verdict": first["verdict"], "findings": cap(first["findings"])},
                      "stage2": {**stage2, "findings": cap(stage2.get("findings")),
                                 "model": stage2.get("model") if isinstance(stage2.get("model"), str) else None}}
            try:
                entry["entry_signature"] = rg.sign(rg.canonical(entry), self.key_path, NS_REVIEW_LOG)
            except (OSError, subprocess.SubprocessError):
                return False                                   # fail closed: unsigned evidence, nothing signed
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
        # Stage 1 keeps REVIEW_TIMEOUT_S + 60; stage 2 asks with less time and waits only 30 s past it.
        wait = REVIEW_TIMEOUT_S + 60 if body["timeout_s"] >= REVIEW_TIMEOUT_S else body["timeout_s"] + 30
        with urllib.request.urlopen(req, timeout=wait) as resp:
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
    signer = Signer(key, requester_key, reasoner_ask(os.environ["REASONER_URL"]),
                    findings_log=FINDINGS_LOG, require_findings_log=True,
                    source_clone=os.environ.get("REVIEW_SOURCE_CLONE") or None)
    if signer.key_ready():
        print(f"review-signer: {signer.key_ready()}; requests will be refused", file=sys.stderr)
    serve(os.environ["REVIEW_SIGNER_SOCKET"], signer).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
