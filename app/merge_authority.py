"""The merge authority ledger: which founder merge grants were issued, withdrawn or used, kept where the worker cannot write.

Every service shares one database credential, so a database row can be edited or erased by a compromised worker. This is a
host directory mounted into the API and the merge host only (docker-compose.yml). A record is a file that is created once
and never changed or removed by this code; its existence is the whole statement:
  <task>.<grant signature>.issued   the API issued this grant
  <task>.<grant signature>.void     withdrawn (API), or refused after the spend without a call (merge host)
  <task>.<grant signature>.called   written before the merge call: a merge of this task may have been requested
  <task>.<head>.<provider>.review   JSON: the verdict the merge host itself obtained for that head (app/merge_review.py)
The directory is 10004:10004 0700 (the merge host's own uid); the API writes it as root. Only the merge host writes
reviews and the API (root) reads them; of the API's root-owned records only the existence is read.
No directory, or any error: no grant is issued and no merge call is made."""
import contextlib
import fcntl
import json
import os
import re
import secrets
import time

DIR_ENV = "STAGE_C_MERGE_AUTHORITY_DIR"
LOCK_WAIT = 120                                   # longer than the bounded merge call the merge host holds the lock for
_NAME = re.compile(r"^(TASK-\d{1,6})\.([0-9a-f]{64})\.(issued|void|called)$")


_REVIEW = re.compile(r"^TASK-\d{1,6}\.[0-9a-f]{40}\.(claude|codex)\.review$")
MAX_REVIEW = 256 * 1024


class Unavailable(RuntimeError):
    """The ledger cannot be read or written: nothing is authorized."""


def _open() -> int:
    try:
        return os.open(os.environ.get(DIR_ENV) or "/nonexistent", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as exc:
        raise Unavailable(f"the merge authority directory is not available ({type(exc).__name__})") from None


def records(task_key: str) -> set[tuple[str, str]]:
    """(signature, kind) of every record of this task."""
    fd = _open()
    try:
        found = (_NAME.fullmatch(name) for name in os.listdir(fd))
        return {(m[2], m[3]) for m in found if m and m[1] == task_key}
    except OSError as exc:
        raise Unavailable(f"the merge authority directory cannot be read ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def record(task_key: str, signature: str, kind: str) -> None:
    """Durable when this returns. A record that is already there stays as it is."""
    name = f"{task_key}.{signature}.{kind}"
    if not _NAME.fullmatch(name):
        raise Unavailable("not a merge authority record")
    fd = _open()
    try:
        with contextlib.suppress(FileExistsError):
            os.close(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd))
        os.fsync(fd)
    except OSError as exc:
        raise Unavailable(f"the merge authority record was not written ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def denial(task_key: str, signature) -> str | None:
    """None only for a grant the API issued, that was not withdrawn, on a task no merge call was ever made for."""
    try:
        seen = records(task_key)
    except Unavailable:
        return "merge_authority_unavailable"
    if any(kind == "called" for _, kind in seen):
        return "merge_grant_consumed"
    if (signature, "issued") not in seen:
        return "merge_grant_not_issued"
    return "merge_grant_revoked" if (signature, "void") in seen else None


@contextlib.contextmanager
def lock(wait: float = LOCK_WAIT):
    """Serializes issuing, withdrawing and the merge call, independently of database locks (the kernel drops it with the
    process). Always taken BEFORE any task or grant row lock, and held until the database half is committed."""
    fd = _open()
    try:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= end:
                    raise Unavailable("the merge authority directory is locked") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(fd)


def withdraw(task_key: str) -> bool:
    """Void EVERY grant issued for the task, whatever the database says about them. True if one was still live. The
    caller holds lock(): otherwise a grant issued meanwhile would be missed."""
    seen = records(task_key)
    live = [s for s, kind in seen if kind == "issued" and (s, "void") not in seen]
    for signature in live:
        record(task_key, signature, "void")
    return bool(live) and not any(kind == "called" for _, kind in seen)


def write_review(task_key: str, head: str, provider: str, body: dict) -> None:
    """Complete and durable when this returns, or absent. The first verdict for a head stays: it is never replaced."""
    name, data = f"{task_key}.{head}.{provider}.review", json.dumps(body, sort_keys=True).encode()
    if not _REVIEW.fullmatch(name) or len(data) > MAX_REVIEW:
        raise Unavailable("not a review record")
    fd, tmp = _open(), f".tmp-{secrets.token_hex(8)}"
    try:
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            with contextlib.suppress(FileExistsError):
                os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        finally:
            os.unlink(tmp, dir_fd=fd)
        os.fsync(fd)
    except OSError as exc:
        raise Unavailable(f"the review record was not written ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def read_review(task_key: str, head: str, provider: str) -> dict | None:
    """The recorded verdict, None when there is none. An unreadable or malformed record is Unavailable, never "none"."""
    name = f"{task_key}.{head}.{provider}.review"
    if not _REVIEW.fullmatch(name):
        raise Unavailable("not a review record")
    fd = _open()
    try:
        with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb") as handle:
            body = json.loads(handle.read(MAX_REVIEW + 1))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise Unavailable(f"the review record cannot be read ({type(exc).__name__})") from None
    finally:
        os.close(fd)
    if not isinstance(body, dict):
        raise Unavailable("the review record is malformed")
    return body
