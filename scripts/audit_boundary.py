"""Validation of an explicitly trusted historical V1 audit prefix."""

import fcntl
import hashlib
import os
import stat
import json
import re
import subprocess
import tempfile
from pathlib import Path

VERSION = 1
PURPOSE = "acthelm-v1-audit-boundary"

V1_FIELDS = frozenset({
    "at",
    "reviewer",
    "verdict",
    "base",
    "sha",
    "nonce",
    "fingerprint",
    "packet_sha256",
    "findings",
    "model",
})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON field")
        result[key] = value
    return result


def decode(data):
    return json.loads(
        data.decode("utf-8"),
        object_pairs_hook=unique_object,
    )


def canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("utf-8")


def validate_v1(entry):
    require(
        isinstance(entry, dict)
        and set(entry) == V1_FIELDS,
        "unexpected historical V1 schema",
    )

    require(
        entry["verdict"] in ("APPROVE", "REJECT"),
        "invalid historical verdict",
    )

    require(
        isinstance(entry["findings"], list)
        and all(
            isinstance(item, str)
            for item in entry["findings"]
        ),
        "invalid historical findings",
    )

    require(
        entry["model"] is None
        or isinstance(entry["model"], str),
        "invalid historical model",
    )

    for name in ("at", "reviewer"):
        require(
            isinstance(entry[name], str)
            and bool(entry[name]),
            "invalid historical metadata: " + name,
        )

    for name, length in (
        ("base", 40),
        ("sha", 40),
        ("nonce", "32,64"),
        ("fingerprint", 64),
        ("packet_sha256", 64),
    ):
        require(
            isinstance(entry[name], str)
            and re.fullmatch(
                r"[0-9a-f]{" + str(length) + "}",
                entry[name],
            ) is not None,
            "invalid historical metadata: " + name,
        )

    return entry


def describe_prefix(data):
    require(
        not data or data.endswith(b"\n"),
        "incomplete historical audit record",
    )

    count = 0

    for line in data.split(b"\n")[:-1]:
        validate_v1(decode(line))
        count += 1

    return {
        "version": VERSION,
        "purpose": PURPOSE,
        "prefix_bytes": len(data),
        "prefix_sha256": hashlib.sha256(data).hexdigest(),
        "record_count": count,
    }


def verify_prefix(data, boundary):
    require(
        isinstance(boundary, dict)
        and set(boundary) == {
            "version",
            "purpose",
            "prefix_bytes",
            "prefix_sha256",
            "record_count",
        },
        "invalid audit boundary schema",
    )

    require(
        type(boundary["version"]) is int
        and boundary["version"] == VERSION
        and boundary["purpose"] == PURPOSE,
        "invalid audit boundary identity",
    )

    size = boundary["prefix_bytes"]
    count = boundary["record_count"]

    require(
        type(size) is int
        and 0 <= size <= len(data),
        "invalid historical prefix length",
    )

    require(
        type(count) is int and count >= 0,
        "invalid historical record count",
    )

    require(
        describe_prefix(data[:size]) == boundary,
        "historical audit prefix mismatch",
    )

    return size


NAMESPACE = "acthelm-v1-audit-boundary"


def verify_founder_signature(data: bytes, signature: str, founder_key, namespace: str) -> bool:
    """True only if signature is the founder key's SSH signature over data in namespace."""
    try:
        return _verify_founder_signature(data, signature, founder_key, namespace)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _verify_founder_signature(data, signature, founder_key, namespace):
    parts = Path(founder_key).read_text().split()
    if len(parts) < 2 or not isinstance(signature, str):
        return False
    with tempfile.TemporaryDirectory() as directory:
        allowed = Path(directory) / "allowed_signers"
        allowed.write_text(f'founder namespaces="{namespace}" {parts[0]} {parts[1]}\n')
        sig = Path(directory) / "signature"
        sig.write_text(signature)
        result = subprocess.run(
            ["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", "founder", "-n", namespace,
             "-s", str(sig)],
            input=data, capture_output=True, timeout=30,
        )
    return result.returncode == 0


def verify_authorization(statement, signature, founder_key):
    data = Path(statement).read_bytes()
    boundary = decode(data)

    require(
        data == canonical(boundary),
        "noncanonical audit boundary",
    )

    parts = Path(founder_key).read_text().split()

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

        result = subprocess.run(
            [
                "/usr/bin/ssh-keygen",
                "-Y", "verify",
                "-f", str(allowed),
                "-I", "founder",
                "-n", NAMESPACE,
                "-s", str(signature),
            ],
            input=data,
            capture_output=True,
            timeout=30,
        )

        require(
            result.returncode == 0,
            "invalid founder audit boundary signature",
        )

    return boundary


def persist_boundary(path, boundary):
    """Publish a durable boundary without replacing existing evidence."""
    path = Path(path)

    directory = os.open(
        path.parent,
        os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
    )

    temporary = None

    try:
        info = os.fstat(directory)

        require(
            info.st_uid == os.geteuid()
            and not info.st_mode & 0o022,
            "untrusted audit boundary directory",
        )

        fd, temporary = tempfile.mkstemp(
            prefix=".audit-boundary-",
            dir=path.parent,
        )

        with os.fdopen(fd, "wb") as stream:
            stream.write(canonical(boundary))
            stream.flush()
            os.fsync(stream.fileno())

        os.link(
            Path(temporary).name,
            path.name,
            src_dir_fd=directory,
            dst_dir_fd=directory,
            follow_symlinks=False,
        )

        os.fsync(directory)

    finally:
        try:
            if temporary is not None:
                os.unlink(
                    Path(temporary).name,
                    dir_fd=directory,
                )
                os.fsync(directory)
        finally:
            os.close(directory)


def capture_boundary(
    log, destination, *,
    expected_uid=10002,
    identity=None,
):
    """Capture the historical log while its writer is stopped."""
    log = Path(log)
    destination = Path(destination)

    fd = os.open(
        log,
        os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
    )

    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())

        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == expected_uid
            and info.st_nlink == 1
            and not info.st_mode & 0o077,
            "untrusted historical audit log",
        )

        fcntl.flock(
            stream.fileno(),
            fcntl.LOCK_EX | fcntl.LOCK_NB,
        )

        before = os.fstat(stream.fileno())
        data = stream.read()
        after = os.fstat(stream.fileno())

        require(
            before.st_size == after.st_size == len(data)
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ctime_ns == after.st_ctime_ns,
            "historical audit log changed during capture",
        )

        current = log.lstat()

        require(
            current.st_dev == after.st_dev
            and current.st_ino == after.st_ino,
            "historical audit log replaced during capture",
        )

        boundary = describe_prefix(data)

        os.fsync(stream.fileno())

        directory = os.open(
            log.parent,
            os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
        )

        try:
            os.fsync(directory)
        finally:
            os.close(directory)

        if identity is not None:
            boundary = describe_transition(boundary, *identity)

        persist_boundary(destination, boundary)

        return boundary


def describe_transition(
    boundary, release_sha, image_id, previous_container
):
    require(
        isinstance(release_sha, str)
        and re.fullmatch(r"[0-9a-f]{40}", release_sha),
        "invalid transition release SHA",
    )

    require(
        isinstance(image_id, str)
        and re.fullmatch(r"sha256:[0-9a-f]{64}", image_id),
        "invalid transition image ID",
    )

    require(
        isinstance(previous_container, str)
        and re.fullmatch(r"[0-9a-f]{64}", previous_container),
        "invalid previous container ID",
    )

    return {
        "version": 1,
        "purpose": "acthelm-v1-v2-audit-transition",
        "release_sha": release_sha,
        "image_id": image_id,
        "previous_container": previous_container,
        "boundary": boundary,
    }


def verify_transition(
    transition, release_sha, image_id, previous_container
):
    require(
        isinstance(transition, dict)
        and "boundary" in transition,
        "invalid audit transition",
    )

    expected = describe_transition(
        transition["boundary"],
        release_sha,
        image_id,
        previous_container,
    )

    require(
        transition == expected,
        "audit transition identity mismatch",
    )

    return transition["boundary"]
