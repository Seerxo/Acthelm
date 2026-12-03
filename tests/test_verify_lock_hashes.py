"""The PyPI provenance check (release_gateway_service.provenance_evidence) and its CLI, offline: PyPI's JSON answer
is a fixture."""
import importlib.util
import json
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
    advisory = {"id": "GHSA-x", "affected": [{"package": {"name": "a", "ecosystem": "PyPI"}, "ranges": [
        {"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.0"}]}]}]}
    osv_raws = []

    def osv_fetch(path, body=None):
        osv_raws.append(json.dumps({"results": [{"vulns": [{"id": "GHSA-x"}]}, {}, {}]} if path == "querybatch"
                                   else advisory).encode())
        return osv_raws[-1]
    wrapped, peak = _counted(osv_fetch)
    out = svc.osv_evidence(facts, NOW, wrapped)
    assert peak == [0, 0] and _Live.alive == 0 and out["fixed"] == {"GHSA-x": {"a": ["1.0"]}}
    assert out["response_sha256"] == hashlib.sha256(rg.canonical([hashlib.sha256(r).hexdigest() for r in osv_raws])
                                                    ).hexdigest()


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
    batch = json.dumps({"results": [{"vulns": [{"id": "GHSA-x"}]}, {}, {}]}).encode()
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
        status = 200

        def __init__(self, url):
            self.url = url

        def read(self, n):
            return b"{}"

        def geturl(self):
            return self.url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    for final in ("https://evil.example/pypi/x/1.0/json", "http://pypi.org/pypi/x/1.0/json",
                  "https://pypi.org/simple/x"):
        monkeypatch.setattr(svc.urllib.request, "urlopen", lambda url, timeout, f=final: Resp(f))
        with pytest.raises(RuntimeError, match="redirected"):
            svc._pypi_fetch("x", "1.0")
    monkeypatch.setattr(svc.urllib.request, "urlopen", lambda url, timeout: Resp("https://pypi.org/pypi/X/1.0/json"))
    assert svc._pypi_fetch("x", "1.0") == b"{}"
