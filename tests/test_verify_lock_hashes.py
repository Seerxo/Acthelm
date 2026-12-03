"""The PyPI provenance check (release_gateway_service.provenance_evidence) and its CLI, offline: PyPI's JSON answer
is a fixture."""
import importlib.util
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import release_gateway as rg, release_gateway_service as svc

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("verify_lock_hashes", ROOT / "scripts/verify-lock-hashes.py")
vlh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vlh)

A, B, C = "a" * 64, "b" * 64, "c" * 64
NOW = datetime(2026, 12, 2, tzinfo=timezone.utc)
LOCK = f"# header\nx==1.0 ; python_version >= '3' \\\n    --hash=sha256:{A} \\\n    --hash=sha256:{B}\n"


def pypi(version="1.0", digests=(A, B)):
    return lambda name, v: json.dumps({"info": {"name": name, "version": version}, "urls": [
        {"filename": f"f{i}", "digests": {"sha256": d}} for i, d in enumerate(digests)]}).encode()


def test_published_hashes_pass_with_counts_and_a_response_digest():
    out = svc.provenance_evidence(LOCK, NOW, pypi(digests=(A, B, C)))
    assert (out["source"], out["pins"], out["hashes"]) == ("pypi.org", 1, 2) and rg.digest_ok(out["response_sha256"])


def test_a_hash_pypi_does_not_publish_or_a_missing_hash_is_refused():
    with pytest.raises(rg.Refused, match=f"sha256:{C} for x==1.0 is not published"):
        svc.provenance_evidence(f"x==1.0 --hash=sha256:{A} --hash=sha256:{C}\n", NOW, pypi())
    with pytest.raises(rg.Refused, match="without --hash"):
        svc.provenance_evidence(f"x==1.0 --hash=sha256:{A}\ny==2\n", NOW, pypi())


@pytest.mark.parametrize("fetch", [
    pypi(version="2.0"), pypi(digests=()), pypi(digests=("x",)),
    lambda n, v: b"{}", lambda n, v: b"not json", lambda n, v: (_ for _ in ()).throw(OSError("down")),
], ids=["otherversion", "nofiles", "baddigest", "empty", "notjson", "network"])
def test_an_unusable_pypi_answer_is_an_error_never_a_pass(fetch):
    with pytest.raises(Exception) as caught:
        svc.provenance_evidence(LOCK, NOW, fetch)
    assert not isinstance(caught.value, rg.Refused)              # infrastructure (retried), not a verdict


def test_cli_exit_codes(tmp_path, capsys):
    lock = tmp_path / "r.txt"
    lock.write_text(LOCK)
    assert vlh.main(["x", str(lock)], pypi()) == 0 and "problems: 0" in capsys.readouterr().out
    assert vlh.main(["x", str(lock)], pypi(digests=(A,))) == 1 and "not published" in capsys.readouterr().out
    assert vlh.main(["x", str(lock)], pypi(digests=())) == 2 and "unverified" in capsys.readouterr().out


class _Live(bytes):
    """A response whose lifetime is counted: CPython frees it as soon as nothing refers to it."""
    alive = 0

    def __del__(self):
        type(self).alive -= 1


def _counted(fetch):
    peak = []

    def wrapped(*args):
        peak.append(_Live.alive)                     # answers still held when the next one is requested
        raw = _Live(fetch(*args))
        _Live.alive += 1
        return raw
    return wrapped, peak


def test_answers_are_hashed_as_they_arrive_never_kept():
    """rev19 finding: provenance_evidence (and osv_evidence) kept every raw answer until the end, up to ~4 GiB for
    512 pins of 8 MiB. Each answer is hashed on arrival and dropped; the evidence digest is unchanged."""
    import hashlib
    lock = "".join(f"p{i}==1.0 --hash=sha256:{A}\n" for i in range(5))
    raws = []

    def fetch(name, version):
        raws.append(pypi()(name, version))
        return raws[-1]
    wrapped, peak = _counted(fetch)
    out = svc.provenance_evidence(lock, NOW, wrapped)
    assert peak == [0] * 5 and _Live.alive == 0
    assert out["response_sha256"] == hashlib.sha256(rg.canonical([hashlib.sha256(r).hexdigest() for r in raws])
                                                    ).hexdigest()
    facts = {"installed": {"packages": [["a", "1.0"], ["pip", "25.0.1"]]}, "pins": [["a", "1.0", ""]],
             "pins_changed": [["a", "0.9", "1.0"]]}
    osv_raws = []

    def osv_fetch(path, body=None):
        osv_raws.append(json.dumps({"results": [{"vulns": [{"id": "GHSA-x", "modified": "2026-01-01T00:00:00Z"}]}, {}, {}]}).encode())
        return osv_raws[-1]
    wrapped, peak = _counted(osv_fetch)
    out = svc.osv_evidence(facts, NOW, wrapped)
    assert peak == [0] and _Live.alive == 0 and out["vulnerable"] == {"a==0.9": ["GHSA-x"]}
    assert out["response_sha256"] == hashlib.sha256(osv_raws[0]).hexdigest()


def test_the_dependency_queries_have_a_total_time_budget():
    """r112fix rehearsal: up to 512 PyPI and 65 OSV requests of 30 s each could hold the gateway's tick lock for hours.
    Each check stops before the next request once its wall-clock budget is spent: an error (infrastructure), not a
    pass and not a refusal."""
    lock = "".join(f"p{i}==1.0 --hash=sha256:{A}\n" for i in range(5))
    t = iter(range(0, 10_000, svc.PROVENANCE_BUDGET_S // 2))
    with pytest.raises(TimeoutError):
        svc.provenance_evidence(lock, NOW, pypi(), monotonic=lambda: next(t))
    facts = {"installed": {"packages": [["a", "1.0"], ["pip", "25.0.1"]]}, "pins": [["a", "1.0", ""]],
             "pins_changed": [["a", "0.9", "1.0"]]}
    clock = iter([0, svc.OSV_BUDGET_S + 1])
    batch = json.dumps({"results": [{"vulns": [{"id": "GHSA-x", "modified": "2026-01-01T00:00:00Z"}]}, {}, {}]}).encode()
    with pytest.raises(TimeoutError):
        svc.osv_evidence(facts, NOW, lambda path, body=None: batch, monotonic=lambda: next(clock))


def test_provenance_is_about_the_requested_project_from_pypi_only(monkeypatch):
    """r112fix rehearsal: an answer for another project at the same version, or a fetch redirected away from
    https://pypi.org/pypi/, is never provenance."""
    other = lambda name, v: json.dumps({"info": {"name": "evil", "version": v},
                                        "urls": [{"digests": {"sha256": A}}]}).encode()
    with pytest.raises(ValueError, match="another project"):
        svc.provenance_evidence(f"x==1.0 --hash=sha256:{A}\n", NOW, other)

    class Resp:
        status, chunked = 200, False

        def getheader(self, name):
            return None

        def __init__(self, url, body=b"{}", clock=None):
            self.url, self.body, self.clock = url, body, clock

        def read(self, n):
            if self.clock:
                self.clock[0] += 1
            out, self.body = self.body[:n], self.body[n:]
            return out

        def geturl(self):
            return self.url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class Opener:
        def __init__(self, resp):
            self.resp = resp

        def open(self, request, timeout):
            assert 0 < timeout <= svc.PYPI_TIMEOUT_S
            return self.resp
    url = "https://pypi.org/pypi/x/1.0/json"
    monkeypatch.setattr(svc, "_OPENER", Opener(Resp(url)))
    assert svc._pypi_fetch("x", "1.0") == b"{}"
    monkeypatch.setattr(svc, "_OPENER", Opener(Resp("https://evil.example/pypi/x/1.0/json")))
    with pytest.raises(RuntimeError, match="another URL"):
        svc._pypi_fetch("x", "1.0")


def test_outbound_fetches_refuse_redirects_and_stay_within_the_deadline(monkeypatch):
    """r112fix2 rehearsal: redirects were followed before the origin was checked (OSV not checked at all), and the
    budget was only checked between requests. Every evidence fetch (PyPI and OSV) goes through one opener that refuses
    any redirect before following it, every read waits at most what is left of the check's deadline, and an answer
    completing after it is rejected."""
    import urllib.error
    import urllib.request
    handler = svc._NoRedirect()
    with pytest.raises(urllib.error.HTTPError, match="redirect refused"):
        handler.redirect_request(urllib.request.Request("https://api.osv.dev/v1/vulns/x"), None, 302, "Found", {},
                                 "https://evil.example/")
    assert any(isinstance(h, svc._NoRedirect) for h in svc._OPENER.handlers)
    import inspect
    assert "_fetch(" in inspect.getsource(svc._osv_fetch) and "_fetch(" in inspect.getsource(svc._pypi_fetch)
    clock = [0.0]
    monkeypatch.setattr(svc.time, "monotonic", lambda: clock[0])
    token = svc._DEADLINE.set(-1.0)                       # already past
    try:
        with pytest.raises(TimeoutError):
            svc._fetch("https://api.osv.dev/v1/vulns/x", svc.OSV_TIMEOUT_S, 1 << 20, "OSV")
    finally:
        svc._DEADLINE.reset(token)

    class Slow:                                           # every read takes one second of the fake clock
        status = 200

        def __init__(self):
            self.left = 10

        def read(self, n):
            clock[0] += 1
            self.left -= 1
            return b"x" if self.left > 0 else b""

        def geturl(self):
            return "https://api.osv.dev/v1/vulns/x"

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    slow = Slow()

    class Opener:
        def open(self, request, timeout):
            return slow
    monkeypatch.setattr(svc, "_OPENER", Opener())
    token = svc._DEADLINE.set(clock[0] + 5)               # the answer would take 10 s: stopped inside the read
    try:
        with pytest.raises(TimeoutError):
            svc._fetch("https://api.osv.dev/v1/vulns/x", svc.OSV_TIMEOUT_S, 1 << 20, "OSV")
    finally:
        svc._DEADLINE.reset(token)
    assert slow.left > 0                                  # it stopped reading at the deadline, not after the answer


def test_an_answer_that_completes_after_the_budget_is_not_used():
    """r112fix2 rehearsal: an answer finishing after the budget was still accepted."""
    clock = iter([0, 10, svc.PROVENANCE_BUDGET_S + 1])      # start, before the request, after it (late)
    with pytest.raises(TimeoutError):
        svc.provenance_evidence(f"x==1.0 --hash=sha256:{A}\n", NOW, pypi(), monotonic=lambda: next(clock))
    facts = {"installed": {"packages": [["a", "1.0"]]}, "pins": [["a", "1.0", ""]], "pins_changed": []}
    clock = iter([0, svc.OSV_BUDGET_S + 1])                # start, after the batch (late)
    with pytest.raises(TimeoutError):
        svc.osv_evidence(facts, NOW, lambda path, body=None: b'{"results": [{}]}', monotonic=lambda: next(clock))


def test_the_hard_deadline_interrupts_a_read_stalled_mid_body(monkeypatch):
    """r112fix3 rehearsal: the budget was not applied to a blocking socket read. A real local HTTP server sends the
    headers and part of the body, then stalls; the hard deadline (SIGALRM) interrupts the blocked read within its
    budget plus a small slack, long before the 5 s socket timeout."""
    import socket
    import threading
    import time
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    stop = threading.Event()

    def serve():
        conn, _ = server.accept()
        conn.recv(65536)
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + b"x" * 10)
        stop.wait(10)                                   # stall mid-body
        conn.close()
    threading.Thread(target=serve, daemon=True).start()
    url = f"http://127.0.0.1:{server.getsockname()[1]}/stall"
    started = time.monotonic()
    try:
        with pytest.raises(svc.EvidenceTimeout):
            with svc._hard_deadline(1.0):
                svc._fetch(url, 5, 1 << 20, "test")
    finally:
        stop.set()
        server.close()
    assert time.monotonic() - started < 2.5               # 1 s budget + slack; the socket timeout alone is 5 s


def test_an_evidence_phase_past_the_hard_deadline_is_counted_infrastructure(monkeypatch, tmp_path):
    """The tick converts the alarm into the existing counted retry; the lock is released (the next tick runs)."""
    from tests.test_release_gateway_service import World, bump, running_lock
    import time
    w = World(tmp_path)
    running_lock(w)
    bump(w)
    monkeypatch.setattr(svc, "EVIDENCE_HARD_DEADLINE_S", 0.3)
    w.osv = lambda facts, now: (time.sleep(5), None)[1]
    started = time.monotonic()
    out = w.tick()
    assert out["outcome"] == "RETRY_LATER" and "EvidenceTimeout" in out["detail"]
    assert time.monotonic() - started < 3 and w.review_calls == []
    w.osv_error = OSError("still down")
    assert w.tick()["outcome"] == "RETRY_LATER"           # a later tick took the lock again


def test_the_cli_is_bounded_by_its_budget_against_a_slow_drip_server(monkeypatch, capsys, tmp_path):
    """r112fix5 rehearsal: a peer sending small chunks forever kept a read alive past the budget, and the CLI has no
    outer alarm. Every receive now waits at most what is left of the deadline: the CLI returns (unverified, exit 2)
    within its budget plus a small slack."""
    import socket
    import threading
    import time
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.recv(65536)
            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
            while not stop.is_set():
                try:
                    conn.sendall(b"x")
                except OSError:
                    break
                time.sleep(2.0)                         # one byte, then nothing for 2 s
            conn.close()
    threading.Thread(target=serve, daemon=True).start()
    monkeypatch.setattr(svc, "PYPI_URL", f"http://127.0.0.1:{server.getsockname()[1]}/pypi")
    monkeypatch.setattr(svc, "PROVENANCE_BUDGET_S", 2.5)
    lock = tmp_path / "r.txt"
    lock.write_text(f"x==1.0 --hash=sha256:{A}\n")
    started = time.monotonic()
    try:
        assert vlh.main(["x", str(lock)]) == 2 and "unverified" in capsys.readouterr().out
    finally:
        stop.set()
        server.close()
    # Without a per-receive timeout the receive started at ~2 s would wait for the next byte at ~4 s.
    assert time.monotonic() - started < 3.4


def test_the_reviewer_prompt_loses_nothing_in_compact_json():
    """The model reads review_model_prompt: the constant instructions, unchanged, then the packet as compact JSON. The
    JSON parses back to exactly the packet the attestation digest covers; the V1 instructions and their pinned digest
    are unchanged."""
    import hashlib
    from tests.test_release_gateway import PROD_PROMPT_SHA256
    deps = {"sha": "a" * 40, "x": [1, {"y": "z"}]}
    for packet in (rg.review_packet("seerxo/os", "1" * 40, "2" * 40, "diff --git a b\n+x \"q\"\n", "ab" * 16),
                   rg.review_packet("seerxo/os", "1" * 40, "2" * 40, "d", "ab" * 16, deps)):
        prompt = rg.review_model_prompt(packet)
        instructions = rg.review_prompt(packet)
        assert prompt.startswith(instructions) and json.loads(prompt[len(instructions):]) == packet
        assert hashlib.sha256(rg.canonical(json.loads(prompt[len(instructions):]))).hexdigest() == \
            hashlib.sha256(rg.canonical(packet)).hexdigest()
    assert hashlib.sha256(rg.RELEASE_REVIEW_PROMPT_V1.encode()).hexdigest() == PROD_PROMPT_SHA256
    assert PROD_PROMPT_SHA256.startswith("ce99da18")


def _drip_server(payload_for):
    """A local server that answers each connection with `payload_for()`: an iterable of byte strings, each sent after
    a 0.5 s pause (so every single receive completes well inside any per-socket timeout)."""
    import socket
    import threading
    import time
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                conn, _ = server.accept()
            except OSError:
                return
            conn.recv(65536)
            for piece in payload_for():
                if stop.is_set():
                    break
                try:
                    conn.sendall(piece)
                except OSError:
                    break
                time.sleep(0.5)
            conn.close()
    threading.Thread(target=serve, daemon=True).start()
    return server, stop, f"http://127.0.0.1:{server.getsockname()[1]}/x"


@pytest.mark.parametrize("phase", ["headers", "chunk-framing", "body"])
def test_every_phase_of_a_fetch_is_bounded_by_the_deadline_not_only_the_body(phase):
    """r112p7 finding: only body reads recomputed the remaining time. A peer dripping the header block or the chunked
    framing, one byte per 0.5 s (each receive inside the 30 s socket timeout), outlasted the budget. Without any
    SIGALRM: the fetch ends at the 1.5 s deadline plus slack."""
    import time
    pieces = {"headers": lambda: (b"HTTP/1.1 200 OK\r\n", *(b"X-Slow: 1\r\n" for _ in range(60))),
              "chunk-framing": lambda: (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
                                        *(b"1\r\nx\r\n" for _ in range(60))),
              "body": lambda: (b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n", *(b"x" for _ in range(60)))}[phase]
    server, stop, url = _drip_server(pieces)
    token = svc._DEADLINE.set(time.monotonic() + 1.5)
    started = time.monotonic()
    try:
        with pytest.raises((TimeoutError, OSError)):
            svc._fetch(url, 30, 1 << 20, "test")
    finally:
        svc._DEADLINE.reset(token)
        stop.set()
        server.close()
    assert time.monotonic() - started < 3.0


def test_a_normal_chunked_answer_is_still_read_whole():
    import time
    server, stop, url = _drip_server(lambda: (b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
                                              b"3\r\nabc\r\n", b"3\r\ndef\r\n", b"0\r\n\r\n"))
    token = svc._DEADLINE.set(time.monotonic() + 10)
    try:
        assert svc._fetch(url, 30, 1 << 20, "test") == b"abcdef"
    finally:
        svc._DEADLINE.reset(token)
        stop.set()
        server.close()


def test_the_cli_main_runs_under_the_hard_deadline(monkeypatch, tmp_path):
    seen = []

    class Recorder(svc._hard_deadline):
        def __init__(self, seconds):
            super().__init__(seconds)
            seen.append(seconds)
    monkeypatch.setattr(svc, "_hard_deadline", Recorder)
    lock = tmp_path / "r.txt"
    lock.write_text(f"x==1.0 --hash=sha256:{A}\n")
    vlh.main(["x", str(lock)], fetch=pypi())
    assert seen == [svc.PROVENANCE_BUDGET_S + 60]


def _serve_once(raw: bytes):
    """A one-shot local HTTP peer that sends `raw` and closes; returns its URL."""
    import socket
    import threading
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def serve():
        conn, _ = server.accept()
        conn.recv(65536)
        conn.sendall(raw)
        conn.close()
        server.close()
    threading.Thread(target=serve, daemon=True).start()
    return f"http://127.0.0.1:{server.getsockname()[1]}/x"


@pytest.mark.parametrize("raw", [
    b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n" + b"x" * 10,                      # closed short of Content-Length
    b"HTTP/1.1 200 OK\r\nContent-Length: 1000\r\n\r\n",                                  # nothing at all
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n",           # no terminating chunk
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n5\r\nhel",                   # cut inside a chunk
], ids=["short", "empty", "unterminated", "cut"])
def test_a_truncated_answer_is_an_error_never_evidence(raw):
    """A truncated body ends like a complete one for read1: Content-Length must match and a chunked body must reach
    its terminating chunk, or the answer is refused (the caller counts it as infrastructure)."""
    with pytest.raises(Exception):
        svc._fetch(_serve_once(raw), 5, 1 << 20, "test")


@pytest.mark.parametrize("raw", [
    b"HTTP/1.1 200 OK\r\nContent-Length: 6\r\nConnection: close\r\n\r\nabcdef",
    b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n3\r\ndef\r\n0\r\n\r\n",
    b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\nabcdef",                       # no length at all: until close
], ids=["length", "chunked", "close"])
def test_a_complete_answer_is_returned_whole(raw):
    assert svc._fetch(_serve_once(raw), 5, 1 << 20, "test") == b"abcdef"


def _repo_with_files(tmp_path, n=3):
    root = tmp_path / "r"
    root.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"],
                 ["config", "commit.gpgsign", "false"]):
        subprocess.run(["git", "-C", str(root), *args], check=True)
    for i in range(n):
        (root / f"f{i}.txt").write_text("x" * 100)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-q", "-m", "c"], check=True)
    return root, subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], check=True, capture_output=True,
                                text=True).stdout.strip()


def test_default_checks_exports_the_tree_and_is_bounded_three_ways(tmp_path, monkeypatch):
    """The export is capped in bytes, entries and wall clock; each cap refuses (never a pass) and git is reaped."""
    import types
    root, sha = _repo_with_files(tmp_path)
    marker = tmp_path / "seen"
    cfg = types.SimpleNamespace(clone=root, checks_command=["sh", "-c", f'ls "$0" > {marker}'])
    assert svc.default_checks(cfg, sha) == {"passed": True, "summary": "exit 0"}
    assert marker.read_text().split() == ["f0.txt", "f1.txt", "f2.txt"]
    with monkeypatch.context() as m:
        m.setattr(svc, "MAX_EXPORT_ENTRIES", 2)
        with pytest.raises(rg.Refused, match="more than 2 entries"):
            svc.default_checks(cfg, sha)
    with monkeypatch.context() as m:
        m.setattr(svc, "MAX_EXPORT_BYTES", 1000)
        with pytest.raises(rg.Refused, match="more than 1000 bytes"):
            svc.default_checks(cfg, sha)
    # wall clock: a git that never answers is killed and reaped, never waited for
    shim = tmp_path / "bin"
    shim.mkdir()
    real_git = subprocess.run(["which", "git"], capture_output=True, text=True).stdout.strip()
    (shim / "git").write_text(f'#!/bin/sh\ncase " $* " in *" archive "*) exec sleep 60;; esac\nexec {real_git} "$@"\n')
    (shim / "git").chmod(0o755)
    monkeypatch.setenv("PATH", f"{shim}:{os.environ['PATH']}")
    monkeypatch.setattr(svc, "EXPORT_TIMEOUT_S", 1)
    started, real = [], subprocess.Popen
    monkeypatch.setattr(rg.subprocess, "Popen", lambda *a, **k: (started.append(real(*a, **k)), started[-1])[1])
    begun = time.monotonic()
    with pytest.raises(rg.Refused, match="budget"):
        svc.default_checks(cfg, sha)
    assert time.monotonic() - begun < 10
    assert started[0].poll() is not None and started[0].stdout.closed
    # a failing git is the error, never a passing check on an empty tree
    (shim / "git").write_text("#!/bin/sh\nexit 3\n")
    with pytest.raises(subprocess.CalledProcessError):
        svc.default_checks(cfg, sha)
