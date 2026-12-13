import copy
import gzip
import hashlib
import io
import json
import runpy
import subprocess
import tarfile
from pathlib import Path

import pytest


VERIFIER = runpy.run_path(str(
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "verify-signer-provenance.py"
))


@pytest.fixture
def authorization(tmp_path):
    key = tmp_path / "key"
    wrong = tmp_path / "wrong"

    for path in (key, wrong):
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519",
             "-N", "", "-f", str(path)],
            check=True,
        )

    statement = {
        "version": 1,
        "release_sha": "a" * 40,
        "build_sha": "b" * 40,
        "image_id": "sha256:" + "c" * 64,
        "target": "review-signer",
        "platform": "linux/amd64",
        "inputs": {"Dockerfile": "d" * 64},
        "artifacts": {
            "vulnerability-report.json": "e" * 64,
        },
    }

    data = VERIFIER["canonical"](statement)

    message = tmp_path / "statement.json"
    message.write_bytes(data)

    subprocess.run(
        ["ssh-keygen", "-q", "-Y", "sign",
         "-f", str(key),
         "-n", VERIFIER["NAMESPACE"],
         str(message)],
        check=True,
    )

    return (
        statement,
        data,
        tmp_path / "statement.json.sig",
        key.with_suffix(".pub").read_text(),
        wrong.with_suffix(".pub").read_text(),
    )


def test_valid_signature(authorization):
    statement, data, sig, key, _ = authorization

    VERIFIER["verify_authorization"](
        statement, data, sig, key
    )


def test_wrong_signer_refused(authorization):
    statement, data, sig, _, wrong = authorization

    with pytest.raises(ValueError):
        VERIFIER["verify_authorization"](
            statement, data, sig, wrong
        )


def test_modified_signature_payload_refused(authorization):
    statement, data, sig, key, _ = authorization

    with pytest.raises(ValueError):
        VERIFIER["verify_authorization"](
            statement, data + b" ", sig, key
        )


@pytest.mark.parametrize("field,value", [
    ("release_sha", "0" * 40),
    ("build_sha", "0" * 40),
    ("image_id", "sha256:" + "0" * 64),
    ("target", "worker"),
    ("platform", "linux/arm64"),
    ("inputs", {"Dockerfile": "0" * 64}),
    ("artifacts", {"vulnerability-report.json": "0" * 64}),
])
def test_modified_statement_refused(
    authorization, field, value
):
    statement, data, sig, key, _ = authorization

    changed = copy.deepcopy(statement)
    changed[field] = value

    with pytest.raises(ValueError):
        VERIFIER["verify_authorization"](
            changed, data, sig, key
        )


def test_artifact_checksum(tmp_path):
    artifact = tmp_path / "artifact"
    artifact.write_bytes(b"original")

    digest = hashlib.sha256(b"original").hexdigest()

    (tmp_path / "checksums").write_text(
        f"{digest}  artifact\n"
    )

    verify = VERIFIER["verify_checksums"]

    verify(tmp_path, "checksums", ("artifact",))

    artifact.write_bytes(b"tampered")

    with pytest.raises(ValueError):
        verify(tmp_path, "checksums", ("artifact",))


def layer_digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize("compressed", [False, True])
def test_valid_layer(compressed):
    raw = b"synthetic-layer-content"

    payload = gzip.compress(raw) if compressed else raw

    with tempfile_archive([
        ("layer.tar", payload),
    ]) as archive:

        VERIFIER["verify_archive_layers"](
            archive,
            {"Layers": ["layer.tar"]},
            json.dumps({
                "rootfs": {
                    "type": "layers",
                    "diff_ids": [layer_digest(raw)],
                },
            }).encode(),
        )


@pytest.mark.parametrize("entries", [
    [],
    [("layer.tar", b"modified")],
    [("layer.tar", b"original"),
     ("layer.tar", b"original")],
])
def test_invalid_layer_refused(entries):
    with tempfile_archive(entries) as archive:
        with pytest.raises(ValueError):
            VERIFIER["verify_archive_layers"](
                archive,
                {"Layers": ["layer.tar"]},
                json.dumps({
                    "rootfs": {
                        "type": "layers",
                        "diff_ids": [
                            layer_digest(b"original")
                        ],
                    },
                }).encode(),
            )


def tempfile_archive(entries):
    data = io.BytesIO()

    with tarfile.open(fileobj=data, mode="w") as archive:
        for name, content in entries:
            member = tarfile.TarInfo(name)
            member.size = len(content)

            archive.addfile(
                member, io.BytesIO(content)
            )

    data.seek(0)

    return tarfile.open(fileobj=data, mode="r")
