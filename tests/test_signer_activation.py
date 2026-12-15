import copy
import json
import runpy
from pathlib import Path

import pytest

ACTIVATE = runpy.run_path(str(
    Path(__file__).resolve().parents[1]
    / "scripts"
    / "activate-review-signer.py"
))

SHA = "a" * 40
IMAGE = "sha256:" + "b" * 64

ARGS = (
    SHA, IMAGE,
    Path("/evidence"),
    Path("/statement"),
    Path("/signature"),
)


def test_failed_preflight_performs_no_docker_operation():
    calls = []

    def refuse(*args):
        raise ValueError("invalid provenance")

    with pytest.raises(ValueError):
        ACTIVATE["replace_signer"](
            *ARGS,
            preflight=refuse,
            run=lambda *args: calls.append(args),
        )

    assert calls == []


def test_exact_image_and_isolation():
    command = ACTIVATE["activation_command"](IMAGE)

    assert command[-1] == IMAGE
    assert command[0] == "create"
    assert "--read-only" in command

    for flag, expected in (
        ("--pull", "never"),
        ("--restart", "no"),
        ("--user", "10002:10002"),
        ("--cap-drop", "ALL"),
        ("--security-opt", "no-new-privileges"),
        ("--network", "company-review-net"),
    ):
        assert command[command.index(flag) + 1] == expected

    assert not any("docker.sock" in x for x in command)


def valid_container():
    return {
        "Image": IMAGE,
        "State": {"Running": False},
        "Config": {
            "User": "10002:10002",
            "Cmd": ["python", "-m", "app.review_signer"],
            "Entrypoint": None,
        },
        "HostConfig": {
            "ReadonlyRootfs": True,
            "Privileged": False,
            "CapDrop": ["ALL"],
            "CapAdd": None,
            "PortBindings": None,
            "SecurityOpt": ["no-new-privileges"],
            "NetworkMode": "company-review-net",
            "RestartPolicy": {"Name": "no"},
            "Memory": 268435456,
            "MemorySwap": 268435456,
            "PidsLimit": 64,
            "Tmpfs": {"/tmp": "size=64m,mode=1777"},
        },
        "Mounts": [
            {
                "Type": "bind",
                "Source": "/etc/review-signer",
                "Destination": "/run/review-signer",
                "RW": False,
            },
            {
                "Type": "bind",
                "Source": "/run/review-signer-socket",
                "Destination": "/run/review-signer-socket",
                "RW": True,
            },
            {
                "Type": "bind",
                "Source": "/var/lib/review-signer",
                "Destination": "/var/lib/review-signer",
                "RW": True,
            },
        ],
    }


def test_valid_created_container():
    ACTIVATE["verify_created"](valid_container(), IMAGE)


@pytest.mark.parametrize("field,value", [
    ("Privileged", True),
    ("ReadonlyRootfs", False),
    ("CapAdd", ["SYS_ADMIN"]),
    ("SecurityOpt", []),
    ("NetworkMode", "bridge"),
    ("MemorySwap", -1),
    ("PortBindings", {"80/tcp": []}),
])
def test_unsafe_container_refused(field, value):
    info = valid_container()
    info["HostConfig"][field] = value

    with pytest.raises(ValueError):
        ACTIVATE["verify_created"](info, IMAGE)


def test_writable_key_mount_refused():
    info = valid_container()
    info["Mounts"][0]["RW"] = True

    with pytest.raises(ValueError):
        ACTIVATE["verify_created"](info, IMAGE)


def test_activation_order():
    calls = []

    def preflight(*args):
        calls.append(("verified",))

    def docker(*args):
        calls.append(args)

        if args[:2] == ("network", "inspect"):
            return json.dumps([{"Internal": True}])

        if args[:2] == ("container", "inspect"):
            if args[2] == "company-review-signer":
                return json.dumps([{
                    "Id": "c" * 64,
                    "Image": "sha256:" + "d" * 64,
                }])

            return json.dumps([valid_container()])

        if args[0] == "create":
            return "new-container"

        return ""

    ACTIVATE["replace_signer"](
        *ARGS, preflight=preflight, run=docker
    )

    assert calls[0] == ("verified",)

    assert [x[0] for x in calls] == [
        "verified", "network", "container",
        "update", "stop", "rename",
        "create", "container", "start",
    ]


def test_external_network_refused():
    calls = []

    def docker(*args):
        calls.append(args)
        return json.dumps([{"Internal": False}])

    with pytest.raises(ValueError):
        ACTIVATE["replace_signer"](
            *ARGS,
            preflight=lambda *args: None,
            run=docker,
        )

    assert len(calls) == 1
    assert calls[0][0] == "network"


def test_the_activated_signer_gets_exactly_the_compose_environment():
    """The wrapper replaces compose for activation: a variable it drops (the audit recipient) would leave the V2
    signer answering 503 to every review."""
    import yaml
    compose = yaml.safe_load((Path(__file__).resolve().parents[1] / "docker-compose.yml").read_text())
    expected = {f"{k}={v}" for k, v in compose["services"]["company-review-signer"]["environment"].items()}
    command = ACTIVATE["activation_command"](IMAGE)
    given = {command[i + 1] for i, flag in enumerate(command) if flag == "-e"}
    assert given == expected
    assert {"REVIEW_AUDIT_RECIPIENT=/run/review-signer/audit-recipient.pem",
            "REVIEW_AUDIT_RECIPIENT_SIG=/run/review-signer/audit-recipient.pem.sig",
            "REVIEW_FOUNDER_KEY=/run/review-signer/founder.pub"} <= given
