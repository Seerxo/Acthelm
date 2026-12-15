#!/usr/bin/env python3
"""Founder-controlled signer activation after signed provenance verification."""

import argparse
import fcntl
import json
import os
import runpy
import stat
import subprocess
from pathlib import Path

LOCK = Path("/var/lib/release-host/install.lock")
NAME = "company-review-signer"
NETWORK = "company-review-net"


def require(condition, message):
    if not condition:
        raise ValueError(message)


def docker(*args):
    return subprocess.check_output(
        ["/usr/bin/docker", *args],
        text=True,
        timeout=120,
    ).strip()


def activation_command(image):
    return [
        "create",
        "--name", NAME,
        "--pull", "never",
        "--restart", "no",
        "--network", NETWORK,
        "--user", "10002:10002",
        "--read-only",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--tmpfs", "/tmp:size=64m,mode=1777",
        "--pids-limit", "64",
        "--cpus", "0.5",
        "--memory", "256m",
        "--memory-swap", "256m",
        "--log-driver", "json-file",
        "--log-opt", "max-size=10m",
        "--log-opt", "max-file=3",
        "--mount",
        "type=bind,src=/etc/review-signer,"
        "dst=/run/review-signer,readonly",
        "--mount",
        "type=bind,src=/run/review-signer-socket,"
        "dst=/run/review-signer-socket",
        "--mount",
        "type=bind,src=/var/lib/review-signer,"
        "dst=/var/lib/review-signer",
        "-e", "TZ=UTC",
        "-e", "REASONER_URL=http://company-reasoner:8100",
        "-e", "REVIEW_SIGNING_KEY=/run/review-signer/key",
        "-e", "REVIEW_REQUESTER_KEY=/run/review-signer/gateway.pub",
        "-e", "REVIEW_AUDIT_RECIPIENT=/run/review-signer/audit-recipient.pem",
        "-e", "REVIEW_AUDIT_RECIPIENT_SIG=/run/review-signer/audit-recipient.pem.sig",
        "-e", "REVIEW_FOUNDER_KEY=/run/review-signer/founder.pub",
        "-e", "REVIEW_SIGNER_SOCKET=/run/review-signer-socket/signer.sock",
        image,
    ]


def verify_created(info, image):
    h = info["HostConfig"]
    c = info["Config"]

    require(
        info["Image"] == image,
        "created signer image mismatch",
    )

    require(
        not info["State"]["Running"],
        "signer started unexpectedly",
    )

    require(
        c["User"] == "10002:10002"
        and c["Cmd"] == ["python", "-m", "app.review_signer"]
        and not c.get("Entrypoint"),
        "unexpected signer execution configuration",
    )

    require(
        h["ReadonlyRootfs"] is True
        and h["Privileged"] is False
        and "ALL" in h["CapDrop"]
        and not h["CapAdd"]
        and not h["PortBindings"],
        "signer isolation mismatch",
    )

    require(
        any(option in (
            "no-new-privileges",
            "no-new-privileges:true",
        ) for option in h["SecurityOpt"]),
        "no-new-privileges missing",
    )

    require(
        h["NetworkMode"] == NETWORK
        and h["RestartPolicy"]["Name"] == "no"
        and h["Memory"] == h["MemorySwap"] == 268435456
        and h["PidsLimit"] == 64,
        "signer runtime limits mismatch",
    )

    require(
        h["Tmpfs"] == {"/tmp": "size=64m,mode=1777"},
        "unexpected tmpfs configuration",
    )

    require(
        all(
            m["Type"] == "bind"
            or (
                m["Type"] == "tmpfs"
                and m["Destination"] == "/tmp"
            )
            for m in info["Mounts"]
        ),
        "unexpected mount type",
    )

    bindings = [
        (m["Source"], m["Destination"], m["RW"])
        for m in info["Mounts"]
        if m["Type"] == "bind"
    ]

    require(
        len(bindings) == 3
        and set(bindings) == {
            ("/etc/review-signer", "/run/review-signer", False),
            ("/run/review-signer-socket",
             "/run/review-signer-socket", True),
            ("/var/lib/review-signer",
             "/var/lib/review-signer", True),
        },
        "unexpected signer mounts",
    )


def replace_signer(
    sha, image, evidence, statement, signature,
    *, preflight, run=docker
):
    # No activation command is allowed before verification.
    preflight(sha, image, evidence, statement, signature)

    network = json.loads(
        run("network", "inspect", NETWORK)
    )[0]

    require(
        network["Internal"] is True,
        "review network is not internal",
    )

    old = json.loads(
        run("container", "inspect", NAME)
    )[0]

    require(
        old["Image"] != image,
        "candidate already installed; inspect recovery state",
    )

    backup = NAME + "-pre-v2-" + old["Id"][:12]

    # Retain the old container but prevent automatic restart.
    run("update", "--restart=no", NAME)
    run("stop", NAME)
    run("rename", NAME, backup)

    created = run(*activation_command(image))

    info = json.loads(
        run("container", "inspect", created)
    )[0]

    verify_created(info, image)

    run("start", created)

    print("SIGNER STARTED:", created)
    print("PREVIOUS SIGNER RETAINED:", backup)
    print("MAINTENANCE FENCE RETAINED")
    print("FINAL ACCEPTANCE REQUIRED")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--sha", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--statement", type=Path, required=True)
    parser.add_argument("--signature", type=Path, required=True)

    args = parser.parse_args()

    require(os.geteuid() == 0, "root required")

    fd = os.open(
        LOCK,
        os.O_RDWR | os.O_NOFOLLOW
    )

    try:
        info = os.fstat(fd)

        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == 0
            and info.st_nlink == 1
            and not info.st_mode & 0o022,
            "untrusted installation lock",
        )

        fcntl.flock(
            fd, fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        gate = runpy.run_path(str(
            Path(__file__).resolve().with_name(
                "check-signer-cutover.py"
            )
        ))

        replace_signer(
            args.sha, args.image,
            args.evidence, args.statement,
            args.signature,
            preflight=gate["verify"],
        )

    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError, OSError, KeyError, TypeError,
        subprocess.SubprocessError,
    ) as error:
        raise SystemExit(
            f"SIGNER ACTIVATION REFUSED: {error}"
        )
