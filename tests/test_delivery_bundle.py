"""B5 durable delivery bundle: the delivered commit survives discard(), and publication refuses any bundle that does
not match the recorded evidence. Each test targets one guard in verify_delivery_bundle; removing it fails that test."""
import subprocess
import types

import pytest

from app import stage_c_runner as sr

KEY = "TASK-7"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def mirror(tmp_path):
    m = tmp_path / "mirror"
    m.mkdir()
    git(m, "init", "-q", "-b", "main")
    git(m, "config", "user.email", "t@example.invalid")
    git(m, "config", "user.name", "t")
    (m / "f").write_text("a\n")
    git(m, "add", "f")
    git(m, "commit", "-qm", "base")
    base = git(m, "rev-parse", "HEAD")
    (m / "f").write_text("a\nb\n")
    git(m, "commit", "-qam", "change")
    return {"path": m, "base": base, "commit": git(m, "rev-parse", "HEAD")}


def evidence_for(mirror, root):
    bundle = sr.write_delivery_bundle(mirror["path"], mirror["base"], mirror["commit"], root, KEY)
    return {"base": mirror["base"], "commit": mirror["commit"], "bundle": bundle}


def refused_code(mirror, ev):
    with pytest.raises(sr.DeliveryBundleRefused) as exc:
        sr.verify_delivery_bundle(mirror["path"], ev, KEY)
    return exc.value.code


def test_bundle_survives_discard_and_verifies(mirror, tmp_path):
    root = tmp_path / "delivery"
    ev = evidence_for(mirror, root)
    jobs = tmp_path / "jobs"
    (jobs / KEY / "workspace").mkdir(parents=True)
    sr.discard(types.SimpleNamespace(task_key=KEY, mirror=mirror["path"]), jobs)
    assert not (jobs / KEY).exists()
    assert git(mirror["path"], "for-each-ref", "refs/stage-c") == ""   # the temporary ref is gone
    sr.verify_delivery_bundle(mirror["path"], ev, KEY)                # no raise


def test_tampered_bundle_refused(mirror, tmp_path):
    ev = evidence_for(mirror, tmp_path / "delivery")
    with open(ev["bundle"]["path"], "ab") as f:
        f.write(b"tamper")
    assert refused_code(mirror, ev) == "bundle_hash_mismatch"


def test_missing_bundle_refused(mirror, tmp_path):
    ev = evidence_for(mirror, tmp_path / "delivery")
    (tmp_path / "delivery" / f"{KEY}-{mirror['commit']}.bundle").unlink()
    assert refused_code(mirror, ev) == "bundle_missing"


def test_evidence_commit_mismatch_refused(mirror, tmp_path):
    ev = evidence_for(mirror, tmp_path / "delivery")
    ev["commit"] = mirror["base"]   # evidence now names another commit than the bundle
    assert refused_code(mirror, ev) == "bundle_commit_mismatch"


def test_wrong_recorded_base_refused(mirror, tmp_path):
    ev = evidence_for(mirror, tmp_path / "delivery")
    ev["base"] = ev["bundle"]["base"] = mirror["commit"]   # consistent record, but the commit's parent is the real base
    assert refused_code(mirror, ev) == "bundle_base_mismatch"


def test_invalid_key_refused(mirror, tmp_path):
    with pytest.raises(ValueError):
        sr.write_delivery_bundle(mirror["path"], mirror["base"], mirror["commit"], tmp_path, "bad key")


def test_commit_restored_from_bundle_when_mirror_lost_it(mirror, tmp_path):
    """After discard the mirror may no longer hold the delivered commit; the verified bundle brings it back."""
    ev = evidence_for(mirror, tmp_path / "delivery")
    empty = tmp_path / "empty-mirror"
    empty.mkdir()
    git(empty, "init", "-q", "--bare")
    git(empty, "fetch", "-q", str(mirror["path"]), mirror["base"])   # the bundle is incremental: its base is present
    sr.verify_delivery_bundle(empty, ev, KEY)   # the bundle is verified against the recorded evidence first
    sr.ensure_delivery_commit(empty, ev, KEY)
    assert git(empty, "cat-file", "-t", mirror["commit"]) == "commit"
    sr.ensure_delivery_commit(empty, ev, KEY)   # present now: a no-op
