#!/usr/bin/env python3
"""Disposable Linux/systemd bundle interruption rehearsal."""

import hashlib
import importlib.util
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

root = Path(sys.argv[1])
base, candidate = sys.argv[2:4]

assert os.geteuid() == 0
assert root.parent == Path("/var/lib")
assert root.name.startswith("acthelm-cutover-rehearsal-")

root.chmod(0o755)

def run(args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)

def git(*args):
    return subprocess.check_output([
        "git", "--no-replace-objects",
        "-C", str(clone), *args,
    ])

clone = root / "clone"
clone.mkdir()

run(["git", "init", "-q", str(clone)])

with (root / "fixture.pack").open("rb") as stream:
    run([
        "git", "-C", str(clone),
        "index-pack", "--stdin",
    ], stdin=stream)

for sha in (base, candidate):
    assert git(
        "rev-parse", "--verify", sha + "^{commit}"
    ).decode().strip() == sha

installer_path = root / "installer.py"
installer_path.write_bytes(
    git("show", candidate + ":scripts/install-release-bundle.py")
)

spec = importlib.util.spec_from_file_location(
    "installer", installer_path
)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)

installer.HOSTLIB = root / "host"
installer.GATEWAYLIB = root / "gateway"
installer.LEDGER = root / "state/ledger/ledger.json"

installer.LEDGER.parent.mkdir(parents=True)

nobody = pwd.getpwnam("nobody")

os.chown(
    installer.LEDGER.parent,
    0, nobody.pw_gid,
)

marker = root / "maintenance-fence"
prefix = "acthelm-rehearsal-" + root.name.rsplit("-", 1)[-1]

names = {
    unit: prefix + "-" + unit.removeprefix("release-")
    for unit in (
        "release-host.service",
        "release-host.timer",
        "release-gateway.service",
        "release-gateway.timer",
    )
}

created = []

def write_unique(path, content):
    with path.open("x") as stream:
        stream.write(content)
    created.append(path)

def ctl(*args):
    return run(["systemctl", *args])

def active(unit):
    return subprocess.run([
        "systemctl", "is-active", "--quiet",
        names[unit],
    ]).returncode == 0

def isolated_run(args, **kwargs):
    args = list(args)

    if args[0] == "systemctl":
        args = [names.get(arg, arg) for arg in args]

    if args[0] == "runuser":
        args = [
            "nobody" if arg == "release-gateway" else arg
            for arg in args
        ]

    # Map only the installed-host identity path to this
    # disposable fixture. Keep all bundle checks active.
    if (
        len(args) == 5
        and args[1:3] == ["-I", "-c"]
        and "release_host.bundle_problem()" in args[3]
    ):
        original = "p=release_host.bundle_problem()"
        assert args[3].count(original) == 1

        args[3] = args[3].replace(
            original,
            "from pathlib import Path;"
            f"release_host.BUNDLE_PRODUCTION=Path({str(installer.HOSTLIB / 'current')!r});"
            + original
        )

    return subprocess.run(args, **kwargs)

def verify_bundle(library, sha, files):
    current = library / "current"

    doc = json.loads(
        (current / "BUNDLE.json").read_text()
    )

    assert doc["source_sha"] == sha
    assert set(doc["files"]) == set(files)

    for name in files:
        data = (current / name).read_bytes()

        assert data == git("show", sha + ":" + name)
        assert hashlib.sha256(data).hexdigest() == doc["files"][name]

    assert (library / "app").resolve() == (
        current / "app"
    ).resolve()

try:
    for role in ("host", "gateway"):
        service = names[f"release-{role}.service"]
        timer = names[f"release-{role}.timer"]

        for unit, content in (
            (service,
             "[Unit]\n"
             "Description=Disposable rehearsal\n"
             "[Service]\n"
             "Type=oneshot\n"
             f"ExecStart=/usr/bin/touch {root}/{role}-ran\n"),
            (timer,
             "[Unit]\n"
             "Description=Disposable rehearsal timer\n"
             "[Timer]\n"
             "OnActiveSec=1h\n"
             f"Unit={service}\n"),
        ):
            directory = Path("/etc/systemd/system")
            write_unique(directory / unit, content)

            dropin = directory / (unit + ".d")
            dropin.mkdir()
            created.append(dropin)

            write_unique(
                dropin / "rehearsal-fence.conf",
                "[Unit]\n"
                f"ConditionPathExists=!{marker}\n",
            )

    ctl("daemon-reload")

    ctl("start", names["release-host.timer"])

    assert active("release-host.timer")
    assert not active("release-gateway.timer")

    for library, gateway in (
        (installer.HOSTLIB, False),
        (installer.GATEWAYLIB, True),
    ):
        old = installer.stage_bundle(
            clone, base, library, gateway=gateway
        )
        installer.point(library, old)

    print("V1 BASELINE BUNDLES: PASS", flush=True)

    marker.touch(exist_ok=False)

    ctl("stop", *names.values())
    ctl("daemon-reload")

    for unit in names:
        ctl("start", names[unit])
        assert not active(unit)

    assert not (root / "host-ran").exists()
    assert not (root / "gateway-ran").exists()

    print("REAL SYSTEMD FENCE: PASS", flush=True)

    # Fixture representing the ledger AFTER a successful apply.
    # This rehearsal does not perform the release apply itself.
    installer.LEDGER.write_text(json.dumps({
        "last_sequence": 16,
        "last_sha": candidate,
        "pending": None,
    }))

    raw = installer.LEDGER.read_bytes()
    original_point = installer.point

    def interrupted_point(library, bundle):
        if library == installer.GATEWAYLIB:
            raise OSError("controlled interruption")
        original_point(library, bundle)

    installer.point = interrupted_point

    try:
        installer.install(
            candidate, clone, run=isolated_run
        )
    except OSError as error:
        assert str(error) == "controlled interruption"
    else:
        raise AssertionError("interruption not observed")
    finally:
        installer.point = original_point

    verify_bundle(
        installer.HOSTLIB,
        candidate,
        installer.HOST_FILES,
    )

    verify_bundle(
        installer.GATEWAYLIB,
        base,
        installer.GATEWAY_FILES,
    )

    assert marker.is_file()
    assert not any(active(unit) for unit in names)
    assert installer.LEDGER.read_bytes() == raw

    print("INTERRUPTED MIXED STATE: PASS", flush=True)

    installer.install(
        candidate, clone, run=isolated_run
    )

    verify_bundle(
        installer.HOSTLIB,
        candidate,
        installer.HOST_FILES,
    )

    verify_bundle(
        installer.GATEWAYLIB,
        candidate,
        installer.GATEWAY_FILES,
    )

    assert installer.LEDGER.read_bytes() == raw
    assert marker.is_file()
    assert not any(active(unit) for unit in names)

    print("FORWARD RECOVERY: PASS", flush=True)
    print("EXACT BUNDLE SOURCE PARITY: PASS", flush=True)
    print("LEDGER PRESERVATION: PASS", flush=True)

    # The signer must pass acceptance while scheduling
    # remains fenced.
    image = sys.argv[4]

    for name in (
        "verify-review-signer.py",
        "rehearse-review-signer.py",
    ):
        (root / name).write_bytes(
            git("show", candidate + ":scripts/" + name)
        )

    def signer_check(sha, **kwargs):
        return subprocess.run([
            sys.executable,
            str(root / "verify-review-signer.py"),
            "--clone", str(clone),
            "--sha", sha,
            "--image", image,
        ], **kwargs)

    negative = signer_check(
        base, capture_output=True, text=True
    )

    assert negative.returncode != 0
    assert "source mismatch" in negative.stderr

    assert marker.is_file()
    assert not any(active(unit) for unit in names)

    print("WRONG SIGNER BLOCKED: PASS", flush=True)

    signer_check(candidate, check=True)

    with (root / "rehearse-review-signer.py").open("rb") as stream:
        run([
            "docker", "run", "--rm", "-i",
            "--pull", "never",
            "--platform", "linux/amd64",
            "--network", "none",
            "--read-only",
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges",
            "--user", "10002:10002",
            "--tmpfs", "/tmp:rw,nosuid,nodev,mode=1777",
            "--tmpfs", "/var/lib/review-signer:rw,nosuid,nodev,uid=10002,gid=10002,mode=0700",
            "--entrypoint", "python",
            image, "-B", "-",
        ], stdin=stream)

    assert marker.is_file()
    assert not any(active(unit) for unit in names)
    assert installer.LEDGER.read_bytes() == raw

    print("COORDINATED ACCEPTANCE: PASS", flush=True)

    marker.unlink()

    ctl("start", names["release-host.timer"])

    assert active("release-host.timer")
    assert not active("release-gateway.timer")

    print("SCHEDULING RESTORATION: PASS", flush=True)
    print("BUNDLE REHEARSAL: PASS", flush=True)

finally:
    subprocess.run([
        "systemctl", "stop", *names.values()
    ], check=False)

    for path in reversed(created):
        if path.is_dir():
            path.rmdir()
        else:
            path.unlink(missing_ok=True)

    ctl("daemon-reload")
