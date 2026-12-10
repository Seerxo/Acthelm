"""E04 PyPI and E05 OSV evidence collection."""
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app import release_gateway as rg, release_gateway_service as svc

HASH_A, HASH_B = "a" * 64, "b" * 64
NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)


def _pypi(name="demo", version="1.0", hashes=(HASH_A,)):
    return json.dumps({"info": {"name": name, "version": version}, "urls": [
        {"digests": {"sha256": value}} for value in hashes]}).encode()


def test_pypi_provenance_matches_exact_version_and_each_hash():
    lock = f"Demo==1.0 --hash=sha256:{HASH_A} \\\n  --hash=sha256:{HASH_B}\n"
    result = svc.provenance_evidence(lock, NOW, lambda n, v: _pypi(n, v, (HASH_A, HASH_B)))
    assert result["source"] == "pypi.org" and result["pins"] == 1 and result["hashes"] == 2
    with pytest.raises(rg.Refused, match="not published by PyPI"):
        svc.provenance_evidence(f"demo==1.0 --hash=sha256:{HASH_B}\n", NOW, lambda *_: _pypi())
    with pytest.raises(ValueError, match="another project or version"):
        svc.provenance_evidence(f"demo==1.0 --hash=sha256:{HASH_A}\n", NOW, lambda *_: _pypi(version="2.0"))


def test_lock_hash_cli_uses_the_shared_provenance_check(capsys, tmp_path):
    script = Path(__file__).parents[1] / "scripts/verify-lock-hashes.py"
    spec = importlib.util.spec_from_file_location("verify_lock_hashes", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    lock = tmp_path / "requirements.txt"
    lock.write_text(f"demo==1.0 --hash=sha256:{HASH_A}\n")
    assert module.main(["verify-lock-hashes.py", str(lock)], lambda *_: _pypi()) == 0
    assert "problems: 0" in capsys.readouterr().out


def test_osv_queries_exact_versions_and_fails_closed_on_partial_response():
    facts = {"installed": {"packages": [["demo", "1.0"]]}, "pins": [["demo", "1.1", ""]],
             "pins_changed": [["demo", "1.0", "1.1"]]}
    request = {}
    def fetch(path, body):
        request.update(body)
        return json.dumps({"results": [{}, {"vulns": [{"id": "OSV-1", "modified": "2026-01-01T00:00:00Z"}]}]}).encode()
    result = svc.osv_evidence(facts, NOW, fetch)
    assert request["queries"] == [
        {"package": {"name": "demo", "ecosystem": "PyPI"}, "version": "1.0"},
        {"package": {"name": "demo", "ecosystem": "PyPI"}, "version": "1.1"}]
    assert result["vulnerable"] == {"demo==1.1": ["OSV-1"]}
    with pytest.raises(ValueError, match="malformed, partial or paginated"):
        svc.osv_evidence(facts, NOW, lambda *_: b'{"results": []}')
