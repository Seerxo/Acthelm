#!/usr/bin/env python3
"""Verify immutable signer image identity and source parity."""

import argparse
import hashlib
import io
import json
import re
import subprocess
import tarfile
from pathlib import Path

FILES = (
    "app/__init__.py",
    "app/redact.py",
    "app/release_gateway.py",
    "app/review_signer.py",
)


def read_tar_file(raw, name):
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:*") as tar:
        members = tar.getmembers()

        if len(members) != 1:
            raise ValueError("unexpected archive inventory")

        member = members[0]

        if not member.isfile() or member.size > 4 * 1024 * 1024:
            raise ValueError("invalid source file")

        if Path(member.name).name != Path(name).name:
            raise ValueError("unexpected source filename")

        return tar.extractfile(member).read()


def verify_image(clone, sha, image):
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise ValueError("full commit SHA required")

    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("immutable image ID required")

    def git(*args):
        return subprocess.check_output([
            "git", "--no-replace-objects",
            "-C", str(clone), *args,
        ])

    if git("rev-parse", "--verify", sha + "^{commit}").decode().strip() != sha:
        raise ValueError("source commit mismatch")

    info = json.loads(subprocess.check_output([
        "docker", "image", "inspect", image,
    ]))[0]

    if (
        info["Id"] != image
        or info["Architecture"] != "amd64"
        or info["Os"] != "linux"
    ):
        raise ValueError("image identity mismatch")

    cfg = info["Config"]

    if (
        cfg["User"] != "signer"
        or cfg["WorkingDir"] != "/app"
        or cfg["Cmd"] != ["python", "-m", "app.review_signer"]
        or cfg.get("Entrypoint")
    ):
        raise ValueError("unexpected signer configuration")

    container = subprocess.check_output([
        "docker", "create",
        "--network", "none",
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--user", "10002:10002",
        "--entrypoint", "/bin/false",
        image,
    ], text=True).strip()

    hashes = {}

    try:
        for name in FILES:
            expected = git("show", f"{sha}:{name}")

            raw = subprocess.check_output([
                "docker", "cp",
                f"{container}:/app/{name}", "-",
            ])

            actual = read_tar_file(raw, name)

            if actual != expected:
                raise ValueError("source mismatch: " + name)

            hashes[name] = hashlib.sha256(actual).hexdigest()

    finally:
        subprocess.run(
            ["docker", "rm", container],
            check=True,
            stdout=subprocess.DEVNULL,
        )

    return {
        "source_sha": sha,
        "image_id": image,
        "architecture": "amd64",
        "files": hashes,
        "source_parity": True,
        "container_executed": False,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--clone", type=Path, required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--image", required=True)
    args = parser.parse_args()

    try:
        result = verify_image(
            args.clone, args.sha, args.image
        )
    except (ValueError, OSError, subprocess.SubprocessError,
            tarfile.TarError) as error:
        parser.exit(1, f"SIGNER VERIFICATION FAILED: {error}\n")

    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
