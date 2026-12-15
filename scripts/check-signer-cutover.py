#!/usr/bin/env python3
"""Fail-closed signer activation preflight under the release fence."""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

CONFIG = Path("/etc/release-host/config.json")
FENCE = Path("/var/lib/release-host/review-v2-cutover")
# The signer's founder-signed audit recipients, the founder and at least one operator (app/review_signer.seal_answer),
# mounted read-only into the signer.
AUDIT_DIR = Path("/etc/review-signer")
AUDIT_FILES = ("audit-recipient.pem", "audit-recipient.pem.sig", "founder.pub")
LOG_DIR = Path("/var/lib/review-signer")                 # = the parent of app/review_signer.FINDINGS_LOG
AUDIT_NAMESPACE = "acthelm-review-audit-recipient-v1"   # = app/review_signer.NS_AUDIT_RECIPIENT

UNITS = (
    "release-host.service",
    "release-host.timer",
    "release-gateway.service",
    "release-gateway.timer",
)

BUNDLES = (
    Path("/usr/local/lib/release-host/current/BUNDLE.json"),
    Path("/usr/local/lib/release-gateway/current/BUNDLE.json"),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def trusted_dir(path):
    for parent in (*reversed(path.parents), path):
        info = parent.lstat()

        require(
            stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0
            and not info.st_mode & 0o022,
            "untrusted directory: " + str(parent),
        )


def trusted_file(path):
    trusted_dir(path.parent)
    info = path.lstat()

    require(
        stat.S_ISREG(info.st_mode)
        and info.st_uid == 0
        and info.st_nlink == 1
        and not info.st_mode & 0o022,
        "untrusted file: " + str(path),
    )


def check_audit_recipient(directory, host_founder_key):
    """The audit recipient is anchored to the release host's own founder key, not to a key beside it: the signer's
    founder.pub must be that key, and the certificate's signature must verify against it in AUDIT_NAMESPACE."""
    host = host_founder_key.split()[:2]
    beside = (directory / "founder.pub").read_text().split()[:2]

    require(
        len(host) == 2 and beside == host,
        "signer founder key differs from the release host founder key",
    )

    with tempfile.TemporaryDirectory() as d:
        signers = Path(d) / "allowed_signers"
        signers.write_text(f'founder namespaces="{AUDIT_NAMESPACE}" {host[0]} {host[1]}\n')
        result = subprocess.run([
            "ssh-keygen", "-Y", "verify", "-f", str(signers),
            "-I", "founder", "-n", AUDIT_NAMESPACE,
            "-s", str(directory / "audit-recipient.pem.sig"),
        ], input=(directory / "audit-recipient.pem").read_bytes(), capture_output=True, timeout=30)

    require(
        result.returncode == 0,
        "audit recipient certificate is not signed by the release host founder key",
    )


# Run inside the candidate signer image, on the installed files: the signer's own readiness check (key, gateway key,
# log, founder-signed recipients and a sealed test answer), and proof that its key is the one the founder-signed policy
# enrolls for the identity it signs as. The policy comes on stdin; only fixed reasons are printed, never a key.
READY_PROBE = """
import json, sys
from pathlib import Path
sys.path.insert(0, '/app')
from app import release_gateway as rg, review_signer as rs
d, log = Path(sys.argv[1]), sys.argv[2]
host = json.load(sys.stdin)
import os, stat, tempfile

nonce = Path(log).with_name(Path(rs.NONCE_STORE).name)

if not nonce.parent.is_dir():
    sys.exit('the review findings log directory is missing')

# Validate a disposable copy of persistent nonce state. Never
# initialize or repair the live store before signer replacement.
with tempfile.TemporaryDirectory(dir=nonce.parent) as scratch:
    store = Path(scratch) / nonce.name

    try:
        fd = os.open(
            nonce, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
        )
    except FileNotFoundError:
        pass
    except OSError:
        sys.exit('the nonce store is inaccessible')
    else:
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())

            if (not stat.S_ISREG(info.st_mode)
                    or info.st_uid != os.getuid()
                    or info.st_nlink != 1
                    or info.st_mode & 0o077
                    or not 0 < info.st_size <= rs.MAX_NONCE_STORE_BYTES):
                sys.exit('the nonce store has invalid metadata or size')

            data = stream.read(rs.MAX_NONCE_STORE_BYTES + 1)

        if (len(data) > rs.MAX_NONCE_STORE_BYTES
                or bytes((10,)) not in data):
            sys.exit('the nonce store has invalid content')

        fd = os.open(
            store, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())

    signer = rs.Signer(
        str(d / 'key'),
        (d / 'gateway.pub').read_text().strip(),
        None,
        findings_log=log,
        require_findings_log=True,
        audit_cert=str(d / 'audit-recipient.pem'),
        audit_sig=str(d / 'audit-recipient.pem.sig'),
        founder_key=(d / 'founder.pub').read_text().strip(),
        nonce_store=str(store),
    )

    why = signer.key_ready()
    if why:
        sys.exit(why)

    used = len(json.dumps({
        "created": signer.nonces_created
    }).encode()) + 1

    used += sum(
        len(json.dumps({
            "nonce": n, "at": at
        }, sort_keys=True).encode()) + 1
        for n, at in signer.nonces.items()
    )

    if used + 256 > rs.MAX_NONCE_STORE_BYTES:
        sys.exit('the nonce store has insufficient capacity')

policy = rg.load_policy(host['policy'].encode(), host['policy_sig'], host['founder_key'],
                        min_version=host['min_policy_version'])
ns = 'acthelm-signer-preflight-v1'
if not rg.verify(b'preflight', rg.sign(b'preflight', signer.key_path, ns),
                 policy['reviewer_keys'].get(rs.REVIEWER_ID), ns):
    sys.exit('the signed policy does not enroll this key as reviewer ' + rs.REVIEWER_ID)
if signer.requester_key.split()[:2] != policy['gateway_key'].split()[:2]:
    sys.exit('gateway.pub is not the gateway key of the signed policy')
"""


def check_signer_ready(image, directory, log_dir, policy, run=subprocess.run):
    """The candidate signer must be able to review with the installed files, as an enrolled reviewer, before the
    working signer is replaced; otherwise the replacement would refuse every review or have every verdict refused."""
    result = run([
        "docker", "run", "--rm", "-i", "--pull", "never", "--network", "none",
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", "10002:10002", "--tmpfs", "/tmp:size=16m",
        "--mount", f"type=bind,src={directory},dst=/run/review-signer,readonly",
        "--mount", f"type=bind,src={log_dir},dst=/var/lib/review-signer",
        "--entrypoint", "python", image, "-c", READY_PROBE, "/run/review-signer",
        "/var/lib/review-signer/findings.jsonl",
    ], input=json.dumps(policy).encode(), capture_output=True, timeout=120)

    reason = (result.stderr.decode("utf-8", "replace").strip().splitlines() or ["no reason given"])[-1][:300]

    require(
        result.returncode == 0,
        "the candidate signer is not ready: " + reason,
    )


def git_bytes(clone, sha, name):
    return subprocess.check_output([
        "/usr/bin/git", "--no-replace-objects",
        "-C", str(clone), "show", sha + ":" + name,
    ], timeout=60)


def verify_bundle(clone, sha, path, expected):
    link = path.parent

    trusted_dir(link.parent)

    require(
        link.is_symlink()
        and link.lstat().st_uid == 0,
        "untrusted bundle pointer",
    )

    root = link.resolve(strict=True)

    require(
        root.parent == link.parent / "bundles",
        "bundle outside expected library",
    )

    trusted_dir(root)
    trusted_file(root / "BUNDLE.json")

    bundle = json.loads(
        (root / "BUNDLE.json").read_text()
    )

    require(
        bundle["source_sha"] == sha
        and set(bundle["files"]) == set(expected),
        "bundle inventory mismatch",
    )

    for name in expected:
        file = root / name
        trusted_file(file)

        actual = hashlib.sha256(
            file.read_bytes()
        ).hexdigest()

        source = hashlib.sha256(
            git_bytes(clone, sha, name)
        ).hexdigest()

        require(
            actual == source == bundle["files"][name],
            "bundle content mismatch: " + name,
        )

    return bundle


def has_blocking_condition(rows):
    return any(
        isinstance(row, list)
        and len(row) == 5
        and row[0] == "ConditionPathExists"
        and row[1] is False
        and row[2] is True
        and row[3] == str(FENCE)
        for row in rows
    )


def loaded_fence(unit):
    object_name = unit.replace("-", "_2d").replace(".", "_2e")

    result = json.loads(run(
        "/usr/bin/busctl", "--json=short",
        "get-property",
        "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1/unit/" + object_name,
        "org.freedesktop.systemd1.Unit",
        "Conditions",
    ))

    require(
        result["type"] == "a(sbbsi)",
        "unexpected systemd condition format",
    )

    rows = result["data"]

    if (
        len(rows) == 1
        and isinstance(rows[0], list)
        and (not rows[0] or isinstance(rows[0][0], list))
    ):
        rows = rows[0]

    return has_blocking_condition(rows)


def check_state(ledger, sha, fenced, unit_states, bundles):
    require(
        ledger.get("last_sha") == sha,
        "candidate is not the applied release",
    )

    require(
        not ledger.get("pending"),
        "release pending",
    )

    require(fenced, "maintenance fence missing")

    require(
        set(unit_states) == set(UNITS)
        and all(
            state == "inactive"
            for state in unit_states.values()
        ),
        "release scheduling is not drained",
    )

    require(
        len(bundles) == 2
        and all(
            bundle.get("source_sha") == sha
            for bundle in bundles
        ),
        "installed bundle identity mismatch",
    )


def run(*args):
    return subprocess.check_output(
        args, text=True, timeout=60
    ).strip()


def verify(sha, image, evidence, statement, signature):
    require(os.geteuid() == 0, "root required")

    require(
        re.fullmatch(r"[0-9a-f]{40}", sha),
        "full release SHA required",
    )

    require(
        re.fullmatch(r"sha256:[0-9a-f]{64}", image),
        "immutable image ID required",
    )

    trusted_file(CONFIG)

    cfg = json.loads(CONFIG.read_text())

    ledger_path = Path(cfg["ledger"])
    founder_key = Path(cfg["founder_key"])
    policy, policy_sig = Path(cfg["policy"]), Path(cfg["policy_sig"])

    trusted_file(ledger_path)
    trusted_file(founder_key)
    trusted_file(policy)
    trusted_file(policy_sig)
    trusted_file(FENCE)

    ledger = json.loads(ledger_path.read_text())

    units = {}

    for unit in UNITS:
        units[unit] = run(
            "systemctl", "show", unit,
            "-p", "ActiveState", "--value",
        )

        require(
            run(
                "systemctl", "show", unit,
                "-p", "NeedDaemonReload", "--value",
            ) == "no",
            "systemd configuration needs reload: " + unit,
        )

        require(
            loaded_fence(unit),
            "blocking maintenance condition absent: " + unit,
        )

    clone = Path(cfg["clone"])
    trusted_dir(clone)

    inventories = (
        (
            "app/__init__.py",
            "app/release_gateway.py",
            "app/release_host.py",
            "app/release_identity.py",
            "scripts/deploy-company-os.sh",
        ),
        (
            "app/__init__.py",
            "app/release_gateway.py",
            "app/release_gateway_service.py",
        ),
    )

    bundles = [
        verify_bundle(clone, sha, path, expected)
        for path, expected in zip(BUNDLES, inventories)
    ]

    for name in (
        "check-signer-cutover.py",
        "activate-review-signer.py",
        "verify-signer-provenance.py",
        "verify-review-signer.py",
    ):
        script = Path(__file__).resolve().with_name(name)
        trusted_file(script)

        require(
            script.read_bytes() ==
            git_bytes(clone, sha, "scripts/" + name),
            "cutover script source mismatch: " + name,
        )

    for name in AUDIT_FILES:
        trusted_file(AUDIT_DIR / name)

    check_audit_recipient(AUDIT_DIR, founder_key.read_text())

    trusted_dir(evidence)
    trusted_file(statement)
    trusted_file(signature)

    for artifact in evidence.iterdir():
        trusted_file(artifact)

    check_state(
        ledger, sha, True, units, bundles
    )

    verifier = Path(__file__).resolve().with_name(
        "verify-signer-provenance.py"
    )

    trusted_file(verifier)

    subprocess.run([
        "/usr/bin/python3", "-I", "-B",
        str(verifier), "verify",
        "--clone", cfg["clone"],
        "--sha", sha,
        "--image", image,
        "--evidence", str(evidence),
        "--statement", str(statement),
        "--signature", str(signature),
        "--founder-key", str(founder_key),
    ], check=True, timeout=600)

    # Only after the image is verified: the exact candidate signer checks every file it will use.
    check_signer_ready(image, AUDIT_DIR, LOG_DIR, {
        "policy": policy.read_text(), "policy_sig": policy_sig.read_text(),
        "founder_key": founder_key.read_text().strip(),
        "min_policy_version": ledger.get("min_policy_version", 1),
    })

    print("SIGNER CUTOVER PREFLIGHT: PASS")


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument("--sha", required=True)
    parser.add_argument("--image", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--statement", type=Path, required=True)
    parser.add_argument("--signature", type=Path, required=True)

    args = parser.parse_args()

    verify(
        args.sha,
        args.image,
        args.evidence,
        args.statement,
        args.signature,
    )


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError, OSError, KeyError, TypeError,
        subprocess.SubprocessError,
    ) as error:
        sys.exit(f"CUTOVER REFUSED: {error}")
