"""scripts/verify-lock-hashes.py, offline: PyPI's JSON answer is a fixture."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("verify_lock_hashes", ROOT / "scripts/verify-lock-hashes.py")
vlh = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vlh)

A, B, C = "a" * 64, "b" * 64, "c" * 64


def pypi(version="1.0", digests=(A, B)):
    return lambda name, v: {"info": {"version": version},
                            "urls": [{"filename": f"f{i}", "digests": {"sha256": d}} for i, d in enumerate(digests)]}


def test_published_hashes_pass_in_the_real_lock_format():
    lock = f"# header\nx==1.0 ; python_version >= '3' \\\n    --hash=sha256:{A} \\\n    --hash=sha256:{B}\n"
    assert vlh.verify(lock, pypi()) == ([], 1, 2)
    pins = vlh.lock_hashes((ROOT / "requirements.txt").read_text())
    assert len(pins) == 51 and all(h for _, _, h in pins)


def test_a_hash_pypi_does_not_publish_is_refused():
    problems, _, _ = vlh.verify(f"x==1.0 --hash=sha256:{A} --hash=sha256:{C}\n", pypi())
    assert problems == [f"x==1.0: sha256:{C} is not published by PyPI"]


def test_no_hash_another_release_or_an_unusable_answer_is_a_failure_never_a_pass(tmp_path, capsys):
    assert vlh.verify("x==1.0\n", pypi())[0] == ["x==1.0: no --hash"]
    assert "unusable" in vlh.verify(f"x==1.0 --hash=sha256:{A}\n", pypi(version="2.0"))[0][0]
    assert "unusable" in vlh.verify(f"x==1.0 --hash=sha256:{A}\n", pypi(digests=()))[0][0]

    def down(name, version):
        raise OSError("no network")
    assert "unusable" in vlh.verify(f"x==1.0 --hash=sha256:{A}\n", down)[0][0]
    bad = tmp_path / "r.txt"
    bad.write_text("x>=1\n")
    assert vlh.main(["x", str(bad)]) == 1 and "not a hashed == pin" in capsys.readouterr().out
