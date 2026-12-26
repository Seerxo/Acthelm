import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"

sys.path.insert(0, str(SCRIPTS))

import audit_boundary as audit

# The Stage C checks image (the worker's) has no OpenSSH: skipped there like the other signature tests. GitHub's CI and the
# release gateway have it and run them.
needs_ssh_keygen = pytest.mark.skipif(not Path("/usr/bin/ssh-keygen").exists(), reason="ssh-keygen not installed")


@pytest.fixture
def signed_boundary(tmp_path):
    key = tmp_path / "founder"

    subprocess.run(
        [
            "/usr/bin/ssh-keygen",
            "-q", "-t", "ed25519",
            "-N", "",
            "-f", str(key),
        ],
        check=True,
        capture_output=True,
    )

    boundary = audit.describe_prefix(b"")
    statement = tmp_path / "boundary.json"
    statement.write_bytes(audit.canonical(boundary))

    subprocess.run(
        [
            "/usr/bin/ssh-keygen",
            "-Y", "sign",
            "-f", str(key),
            "-n", audit.NAMESPACE,
            str(statement),
        ],
        check=True,
        capture_output=True,
    )

    return (
        statement,
        Path(str(statement) + ".sig"),
        Path(str(key) + ".pub"),
        boundary,
    )


@needs_ssh_keygen
def test_real_founder_signature(signed_boundary):
    statement, signature, public, expected = signed_boundary

    assert audit.verify_authorization(
        statement, signature, public
    ) == expected


@needs_ssh_keygen
def test_modified_statement_refused(signed_boundary):
    statement, signature, public, boundary = signed_boundary

    boundary["prefix_sha256"] = "0" * 64
    statement.write_bytes(audit.canonical(boundary))

    with pytest.raises(
        ValueError, match="invalid founder audit boundary signature"
    ):
        audit.verify_authorization(
            statement, signature, public
        )


@needs_ssh_keygen
def test_wrong_founder_key_refused(
    signed_boundary, tmp_path
):
    statement, signature, _, _ = signed_boundary

    wrong = tmp_path / "wrong-founder"

    subprocess.run(
        [
            "/usr/bin/ssh-keygen",
            "-q", "-t", "ed25519",
            "-N", "",
            "-f", str(wrong),
        ],
        check=True,
        capture_output=True,
    )

    with pytest.raises(ValueError):
        audit.verify_authorization(
            statement,
            signature,
            Path(str(wrong) + ".pub"),
        )


@needs_ssh_keygen
def test_noncanonical_statement_refused(signed_boundary):
    statement, signature, public, _ = signed_boundary

    statement.write_bytes(statement.read_bytes() + b"\n")

    with pytest.raises(ValueError, match="noncanonical"):
        audit.verify_authorization(
            statement, signature, public
        )


def test_boundary_cannot_be_replaced(tmp_path):
    path = tmp_path / "boundary.json"
    boundary = audit.describe_prefix(b"")

    audit.persist_boundary(path, boundary)

    original = path.read_bytes()

    with pytest.raises(FileExistsError):
        audit.persist_boundary(path, boundary)

    assert path.read_bytes() == original
    assert path.stat().st_mode & 0o777 == 0o600


def test_capture_refuses_symlink(tmp_path):
    target = tmp_path / "real.jsonl"
    target.touch(mode=0o600)

    link = tmp_path / "findings.jsonl"
    link.symlink_to(target)

    destination = tmp_path / "boundary.json"

    with pytest.raises(OSError):
        audit.capture_boundary(
            link, destination, expected_uid=os.getuid()
        )

    assert not destination.exists()


def test_capture_refuses_incomplete_record(tmp_path):
    log = tmp_path / "findings.jsonl"
    log.write_bytes(b'{"verdict":')
    log.chmod(0o600)

    destination = tmp_path / "boundary.json"

    with pytest.raises(ValueError):
        audit.capture_boundary(
            log, destination, expected_uid=os.getuid()
        )

    assert not destination.exists()


def test_capture_refuses_public_log(tmp_path):
    log = tmp_path / "findings.jsonl"
    log.touch()
    log.chmod(0o644)

    destination = tmp_path / "boundary.json"

    with pytest.raises(ValueError):
        audit.capture_boundary(
            log, destination, expected_uid=os.getuid()
        )

    assert not destination.exists()


def test_file_fsync_failure_never_publishes(
    tmp_path, monkeypatch
):
    destination = tmp_path / "boundary.json"
    boundary = audit.describe_prefix(b"")

    def fail(fd):
        raise OSError("injected fsync failure")

    monkeypatch.setattr(audit.os, "fsync", fail)

    with pytest.raises(OSError):
        audit.persist_boundary(destination, boundary)

    assert not destination.exists()


def test_publication_failure_never_replaces(
    tmp_path, monkeypatch
):
    destination = tmp_path / "boundary.json"
    boundary = audit.describe_prefix(b"")

    def fail(*args, **kwargs):
        raise OSError("injected publication failure")

    monkeypatch.setattr(audit.os, "link", fail)

    with pytest.raises(OSError):
        audit.persist_boundary(destination, boundary)

    assert not destination.exists()


def test_directory_fsync_failure_preserves_boundary(
    tmp_path, monkeypatch
):
    import stat

    destination = tmp_path / "boundary.json"
    boundary = audit.describe_prefix(b"")

    original_fsync = audit.os.fsync

    def fail_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("injected directory fsync failure")
        return original_fsync(fd)

    with monkeypatch.context() as patch:
        patch.setattr(audit.os, "fsync", fail_directory)

        with pytest.raises(OSError):
            audit.persist_boundary(destination, boundary)

    assert destination.read_bytes() == audit.canonical(boundary)

    with pytest.raises(FileExistsError):
        audit.persist_boundary(destination, boundary)

    assert destination.read_bytes() == audit.canonical(boundary)


def test_untrusted_boundary_directory_refused(tmp_path):
    directory = tmp_path / "untrusted"
    directory.mkdir()
    directory.chmod(0o777)

    destination = directory / "boundary.json"

    with pytest.raises(ValueError, match="untrusted"):
        audit.persist_boundary(
            destination,
            audit.describe_prefix(b""),
        )

    assert not destination.exists()


def test_existing_boundary_symlink_not_followed(tmp_path):
    target = tmp_path / "original"
    target.write_bytes(b"original evidence")

    destination = tmp_path / "boundary.json"
    destination.symlink_to(target)

    with pytest.raises(FileExistsError):
        audit.persist_boundary(
            destination,
            audit.describe_prefix(b""),
        )

    assert destination.is_symlink()
    assert target.read_bytes() == b"original evidence"


@pytest.mark.parametrize("failure_at", [1, 2])
def test_capture_fsync_failure_blocks_publication(
    tmp_path, monkeypatch, failure_at
):
    log = tmp_path / "findings.jsonl"
    log.touch(mode=0o600)

    destination = tmp_path / "boundary.json"

    original = audit.os.fsync
    calls = []

    def fail(fd):
        calls.append(fd)

        if len(calls) == failure_at:
            raise OSError("injected source durability failure")

        return original(fd)

    monkeypatch.setattr(audit.os, "fsync", fail)

    with pytest.raises(
        OSError, match="source durability failure"
    ):
        audit.capture_boundary(
            log,
            destination,
            expected_uid=os.getuid(),
        )

    assert not destination.exists()
    assert log.read_bytes() == b""


def test_transition_identity():
    boundary = audit.describe_prefix(b"")

    identity = (
        "a" * 40,
        "sha256:" + "b" * 64,
        "c" * 64,
    )

    transition = audit.describe_transition(
        boundary, *identity
    )

    assert audit.verify_transition(
        transition, *identity
    ) == boundary


@pytest.mark.parametrize("index", [0, 1, 2])
def test_wrong_transition_identity_refused(index):
    boundary = audit.describe_prefix(b"")

    identity = [
        "a" * 40,
        "sha256:" + "b" * 64,
        "c" * 64,
    ]

    transition = audit.describe_transition(
        boundary, *identity
    )

    identity[index] = identity[index].replace(
        ["a", "b", "c"][index], "d"
    )

    with pytest.raises(ValueError):
        audit.verify_transition(
            transition, *identity
        )


@needs_ssh_keygen
@pytest.mark.parametrize("fault", [
    None,
    "wrong_release",
    "wrong_image",
    "wrong_container",
    "modified_prefix",
    "legacy_suffix",
    "missing_signature",
])
def test_signed_transition_cli(tmp_path, fault):
    import json

    identity = [
        "a" * 40,
        "sha256:" + "b" * 64,
        "c" * 64,
    ]

    entry = {
        "at": "2026-12-17T10:00:00+00:00",
        "reviewer": "codex",
        "verdict": "REJECT",
        "base": "d" * 40,
        "sha": "e" * 40,
        "nonce": "f" * 48,
        "fingerprint": "1" * 64,
        "packet_sha256": "2" * 64,
        "findings": ["historical finding"],
        "model": "codex",
    }

    prefix = (json.dumps(entry) + "\n").encode()

    log = tmp_path / "findings.jsonl"
    log.write_bytes(prefix)
    log.chmod(0o600)

    statement = tmp_path / "transition.json"

    transition = audit.capture_boundary(
        log,
        statement,
        expected_uid=os.getuid(),
        identity=identity,
    )

    assert transition["boundary"]["prefix_bytes"] == len(prefix)
    assert transition["release_sha"] == identity[0]
    assert transition["image_id"] == identity[1]
    assert transition["previous_container"] == identity[2]

    key = tmp_path / "founder"

    subprocess.run(
        [
            "/usr/bin/ssh-keygen",
            "-q", "-t", "ed25519",
            "-N", "",
            "-f", str(key),
        ],
        check=True,
        capture_output=True,
    )

    subprocess.run(
        [
            "/usr/bin/ssh-keygen",
            "-Y", "sign",
            "-f", str(key),
            "-n", audit.NAMESPACE,
            str(statement),
        ],
        check=True,
        capture_output=True,
    )

    signature = Path(str(statement) + ".sig")

    if fault == "wrong_release":
        identity[0] = "9" * 40
    elif fault == "wrong_image":
        identity[1] = "sha256:" + "9" * 64
    elif fault == "wrong_container":
        identity[2] = "9" * 64
    elif fault == "modified_prefix":
        log.write_bytes(
            prefix.replace(b"historical", b"untrusted!")
        )
    elif fault == "legacy_suffix":
        log.write_bytes(prefix + prefix)
    elif fault == "missing_signature":
        signature.unlink()

    command = [
        sys.executable,
        str(SCRIPTS / "read-review-findings.py"),
        str(log),
        "unused",
        "--boundary", str(statement),
        "--boundary-signature", str(signature),
        "--founder-key", str(key) + ".pub",
        "--release-sha", identity[0],
        "--image-id", identity[1],
        "--previous-container", identity[2],
    ]

    before = log.read_bytes()

    result = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert log.read_bytes() == before

    if fault is None:
        assert result.returncode == 0, result.stderr
        assert "V1_LEGACY_UNSEALED" in result.stdout
        assert result.stderr == ""
    else:
        assert result.returncode == 1
        assert result.stderr

        if fault != "legacy_suffix":
            assert result.stdout == ""
