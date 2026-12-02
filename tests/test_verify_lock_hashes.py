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
    return lambda name, v: json.dumps({"info": {"version": version}, "urls": [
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
