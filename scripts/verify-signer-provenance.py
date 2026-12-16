#!/usr/bin/env python3
"""Verify founder-authorized signer build provenance before activation."""

import argparse
import gzip
import hashlib
import tarfile
import json
import re
import runpy
import subprocess
import tempfile
from pathlib import Path

NAMESPACE = "acthelm-signer-provenance-v1"

INPUTS = (
    "Dockerfile",
    "app/__init__.py",
    "app/redact.py",
    "app/release_gateway.py",
    "app/review_signer.py",
)

ARTIFACTS = (
    "SOURCE_SHA",
    "SOURCE_TREE",
    "BUILD_INPUTS.sha256",
    "BUILD_STARTED_UTC",
    "BUILD_FINISHED_UTC",
    "IMAGE_ID",
    "docker-version.txt",
    "build.log",
    "image-inspect.json",
    "SHA256SUMS",
    "review-signer.tar",
    "scanner-version.txt",
    "native-smoke.log",
    "vulnerability-report.json",
    "PROVENANCE_ARTIFACTS.sha256",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return json.dumps(
        value, sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()


def git(clone, *args):
    return subprocess.check_output([
        "git", "--no-replace-objects",
        "-C", str(clone), *args,
    ])


def source_inputs(clone, sha):
    result = {}

    for name in INPUTS:
        entry = git(
            clone, "ls-tree", sha, "--", name
        ).decode().split()

        require(
            len(entry) == 4 and entry[0] == "100644",
            "unexpected source mode: " + name,
        )

        result[name] = digest(
            git(clone, "show", f"{sha}:{name}")
        )

    return result


def verify_checksums(evidence, listing, names):
    lines = (evidence / listing).read_text().splitlines()

    require(
        len(lines) == len(names),
        "checksum inventory mismatch: " + listing,
    )

    for line, name in zip(lines, names):
        match = re.fullmatch(r"([0-9a-f]{64}) [ *](.+)", line)

        require(
            match is not None and match.group(2) == name,
            "invalid checksum entry: " + name,
        )

        require(
            match.group(1) == file_digest(evidence / name),
            "artifact checksum mismatch: " + name,
        )


def verify_archive_layers(archive, manifest, config):
    rootfs = json.loads(config)["rootfs"]

    require(
        rootfs["type"] == "layers",
        "unexpected rootfs type",
    )

    layers = manifest["Layers"]
    expected = rootfs["diff_ids"]

    require(
        isinstance(layers, list)
        and isinstance(expected, list)
        and len(layers) == len(expected)
        and bool(layers),
        "layer inventory mismatch",
    )

    for name, diff_id in zip(layers, expected):
        require(
            isinstance(diff_id, str)
            and re.fullmatch(r"sha256:[0-9a-f]{64}", diff_id),
            "invalid layer digest",
        )

        members = [
            m for m in archive.getmembers()
            if m.name == name
        ]

        require(
            len(members) == 1
            and members[0].isfile(),
            "missing or ambiguous image layer",
        )

        with archive.extractfile(members[0]) as stream:
            magic = stream.read(2)
            stream.seek(0)

            if magic == bytes.fromhex("1f8b"):
                with gzip.GzipFile(fileobj=stream) as layer:
                    actual = hashlib.file_digest(
                        layer, "sha256"
                    ).hexdigest()
            else:
                actual = hashlib.file_digest(
                    stream, "sha256"
                ).hexdigest()

        require(
            "sha256:" + actual == diff_id,
            "image layer content mismatch: " + name,
        )


def verify_evidence(evidence, image):
    verify_checksums(
        evidence, "SHA256SUMS", (
            "SOURCE_SHA",
            "SOURCE_TREE",
            "BUILD_INPUTS.sha256",
            "BUILD_STARTED_UTC",
            "BUILD_FINISHED_UTC",
            "IMAGE_ID",
            "docker-version.txt",
            "build.log",
            "image-inspect.json",
        )
    )

    verify_checksums(
        evidence, "PROVENANCE_ARTIFACTS.sha256", (
            "SHA256SUMS",
            "review-signer.tar",
            "scanner-version.txt",
            "vulnerability-report.json",
        )
    )

    with tarfile.open(
        evidence / "review-signer.tar", "r:*"
    ) as archive:
        manifests = [
            m for m in archive.getmembers()
            if m.name == "manifest.json"
        ]

        require(
            len(manifests) == 1
            and manifests[0].isfile()
            and manifests[0].size <= 1024 * 1024,
            "invalid archive manifest",
        )

        manifest = json.load(
            archive.extractfile(manifests[0])
        )

        require(
            len(manifest) == 1,
            "unexpected archive inventory",
        )

        members = [
            m for m in archive.getmembers()
            if m.name == manifest[0]["Config"]
        ]

        require(
            len(members) == 1
            and members[0].isfile()
            and members[0].size <= 4 * 1024 * 1024,
            "invalid archive image configuration",
        )

        config = archive.extractfile(members[0]).read()

        require(
            "sha256:" + digest(config) == image,
            "archive image identity mismatch",
        )

        verify_archive_layers(
            archive, manifest[0], config
        )


def statement(clone, release_sha, image, evidence):
    require(
        re.fullmatch(r"[0-9a-f]{40}", release_sha),
        "invalid release SHA",
    )

    require(
        re.fullmatch(r"sha256:[0-9a-f]{64}", image),
        "immutable image ID required",
    )

    build_sha = (
        evidence / "SOURCE_SHA"
    ).read_text().strip()

    require(
        re.fullmatch(r"[0-9a-f]{40}", build_sha),
        "invalid build SHA",
    )

    git(
        clone, "merge-base", "--is-ancestor",
        build_sha, release_sha,
    )

    build_tree = git(
        clone, "rev-parse", build_sha + "^{tree}"
    ).decode().strip()

    require(
        build_tree ==
        (evidence / "SOURCE_TREE").read_text().strip(),
        "build tree mismatch",
    )

    require(
        image ==
        (evidence / "IMAGE_ID").read_text().strip(),
        "build image mismatch",
    )

    inputs = source_inputs(clone, build_sha)

    require(
        inputs == source_inputs(clone, release_sha),
        "release build inputs differ from trusted build",
    )

    expected_listing = "".join(
        f"{inputs[name]}  {name}\n"
        for name in INPUTS
    )

    require(
        expected_listing ==
        (evidence / "BUILD_INPUTS.sha256").read_text(),
        "recorded build inputs mismatch",
    )

    inspection = json.loads(
        (evidence / "image-inspect.json").read_text()
    )

    require(
        len(inspection) == 1
        and inspection[0]["Id"] == image
        and inspection[0]["Architecture"] == "amd64"
        and inspection[0]["Os"] == "linux",
        "recorded image identity mismatch",
    )

    verify_evidence(evidence, image)

    return {
        "version": 1,
        "purpose": "review-signer-activation",
        "release_sha": release_sha,
        "build_sha": build_sha,
        "build_tree": build_tree,
        "image_id": image,
        "target": "review-signer",
        "platform": "linux/amd64",
        "inputs": inputs,
        "artifacts": {
            name: file_digest(evidence / name)
            for name in ARTIFACTS
        },
    }


def verify_signature(data, signature, public_key):
    parts = public_key.split()

    require(
        len(parts) >= 2,
        "invalid trusted founder key",
    )

    with tempfile.TemporaryDirectory() as directory:
        allowed = Path(directory) / "allowed_signers"

        allowed.write_text(
            f'founder namespaces="{NAMESPACE}" '
            f'{parts[0]} {parts[1]}\n'
        )

        result = subprocess.run([
            "/usr/bin/ssh-keygen",
            "-Y", "verify",
            "-f", str(allowed),
            "-I", "founder",
            "-n", NAMESPACE,
            "-s", str(signature),
        ], input=data, capture_output=True, timeout=30)

        require(
            result.returncode == 0,
            "invalid founder provenance signature",
        )


def verify_authorization(
    expected, signed_data, signature, public_key
):
    verify_signature(
        signed_data, signature, public_key
    )

    require(
        signed_data == canonical(expected),
        "signed provenance does not match release evidence",
    )


def verify_runtime(clone, release_sha, image, evidence):
    recorded = json.loads(
        (evidence / "image-inspect.json").read_text()
    )[0]

    actual = json.loads(subprocess.check_output([
        "docker", "image", "inspect", image,
    ]))[0]

    for field in (
        "Id", "Architecture", "Os", "Config", "RootFS"
    ):
        require(
            actual[field] == recorded[field],
            "runtime image mismatch: " + field,
        )

    source_verifier = runpy.run_path(str(
        Path(__file__).resolve().with_name(
            "verify-review-signer.py"
        )
    ))

    source_verifier["verify_image"](
        clone, release_sha, image
    )


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "mode", choices=("describe", "verify")
    )
    parser.add_argument("--clone", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--statement", type=Path)
    parser.add_argument("--signature", type=Path)
    parser.add_argument("--founder-key", type=Path)

    args = parser.parse_args()

    expected = statement(
        args.clone, args.sha,
        args.image, args.evidence,
    )

    if args.mode == "describe":
        print(
            canonical(expected).decode(),
            end="",
        )
        return

    require(
        args.statement and args.signature and args.founder_key,
        "signed statement and trusted founder key required",
    )

    verify_authorization(
        expected,
        args.statement.read_bytes(),
        args.signature,
        args.founder_key.read_text(),
    )

    verify_runtime(
        args.clone, args.sha,
        args.image, args.evidence,
    )

    print("SIGNED PROVENANCE: PASS")
    print("EXACT RUNTIME IMAGE: PASS")
    print("SOURCE PARITY: PASS")


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError, OSError, KeyError, TypeError,
        subprocess.SubprocessError,
    ) as error:
        raise SystemExit(
            f"PROVENANCE REFUSED: {error}"
        )
