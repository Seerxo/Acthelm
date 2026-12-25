"""The merge authority ledger: which founder merge grants were issued, withdrawn or used, kept where the worker cannot write.

Every service shares one database credential, so a database row can be edited or erased by a compromised worker. This is a
host directory (STAGE_C_MERGE_AUTHORITY_DIR) mounted into the API and the merge host only (docker-compose.yml).
These files are empty, are created once and are not changed or removed by this code; that one exists is the statement:
  <task>.<grant signature>.issued   the API issued this grant
  <task>.<grant signature>.void     withdrawn (API), or refused after the spend without a call (merge host)
  <task>.<grant signature>.spent    the merge host used the grant up; written before the database says so
  <task>.<grant signature>.called   written before the merge call: a merge of this task may have been requested (merge host;
                                    the API copies it when it starts or agents are paused)
  pr-<number>.<head>.called         written before it: the PR and head that call names
  pr-<number>.<head>.<outcome>-<found>.seen   the founder has seen that outcome of this call: closed, other_base, late (API)
  main.<commit>.<found>.acknowledged          the founder reviewed that commit on main (API). <found>: when it was found
  main.<checked>.<head>.<found>.baseline  the founder accepted <head> as main after the checked commit <checked>, a
                                    rewrite found at <found> (API)
These are JSON written by the merge host, and their content counts:
  <task>.<head>.<provider>.review   the verdict the merge host itself obtained for that head (app/merge_review.py); not replaced
  <task>.<head>.review-try          replaced each try: why that head has no verdict yet, how often and when each provider was asked, and whether that ask is still open (no verdict, and no known end without one), for which PR
                                    and which change (merge_review.digest)
  token.<id>                        a GitHub token that may still be valid (no token material); replaced, removed on revocation.
                                    Written before a merge token is minted, but for a read token only when its revocation
                                    fails or its request got no usable answer: a host killed while it holds one leaves no
                                    record of it (read-only, up to one hour)
  main.state                        replaced each check: main as the merge host saw it (app/main_watch.py)
  host.state, reviews.state         replaced each pass: the merge loop's heartbeat, and the rows each loop could not handle
Two directories, so that the kernel separates who may write what (tests/test_merge_ledger_ownership.py):
  .      root:10004 0750   the API's records; the merge host (uid 10004) can only read them, and cannot occupy a name there
  host/  10004:10004 0700  the merge host's records and JSON files; the API (root) only reads them
Issued, seen, acknowledged and baseline count only in the API's directory, the others in either. A withdrawal is therefore the
API's own record, whatever the merge host wrote. _open refuses the outer directory when it has another owner or others can
write it; host/ is not checked, because nothing in it can issue a grant, undo a withdrawal or answer for the founder.
No directory, or any error: no grant is issued and no merge call is made.

What a caller must do. To issue a grant (API): hold lock(), record_issued(), commit the database half, release. To withdraw one
(API): withdraw() without the lock, then again under it. To merge (merge host):
  1. denial(task, signature, number, head) is None
  2. record(task, signature, "spent"), and only then commit the spend in the database
then, from here on under one lock():
  3. denial(..., spent=True) is None, asked after the last other read: a withdrawal, or a merge call of another pass, since 1
     stops it here. So 1 and 2 need no lock: at most one pass gets past 3, whatever happened between.
  4. record_call(number, head) and record(task, signature, "called")
  5. the merge call. Once 4 began, a merge may have been requested: that task, and that PR and head, are never called again.
A caller that stops after 2 without a call records "void"."""
import contextlib
import fcntl
import json
import math
import os
import re
import secrets
import stat
import time

DIR_ENV = "STAGE_C_MERGE_AUTHORITY_DIR"
LOCK_WAIT = 120                                   # longer than the bounded merge call the merge host holds the lock for
_NAME = re.compile(r"^(TASK-[0-9]{1,6})\.([0-9a-f]{64})\.(issued|void|spent|called)$")
_REVIEW = re.compile(r"^TASK-[0-9]{1,6}\.[0-9a-f]{40}\.(claude|codex|claude-reviewer)\.review$")
_TRY = re.compile(r"^TASK-[0-9]{1,6}\.[0-9a-f]{40}\.review-try$")
MAX_REVIEW, MAX_STATE = 256 * 1024, 4 * 1024 * 1024     # bytes; main.state keeps one entry of about 300 for each merge call
_CALL = re.compile(r"^pr-([0-9]{1,9})\.([0-9a-f]{40})\.called$")
_SEEN = re.compile(r"^pr-([0-9]{1,9})\.([0-9a-f]{40})\.(closed|other_base|late)-([0-9]{1,20})\.seen$")
STATE, HOST_STATE, REVIEWS_STATE = "main.state", "host.state", "reviews.state"
_TOKEN = re.compile(r"^token\.([0-9a-f]{16})$")
_ACK = re.compile(r"^main\.([0-9a-f]{40})\.([0-9]{1,20})\.acknowledged$")
_BASELINE = re.compile(r"^main\.([0-9a-f]{40})\.([0-9a-f]{40})\.([0-9]{1,20})\.baseline$")


class Unavailable(RuntimeError):
    """The ledger cannot be read or written: nothing is authorized."""


def _open(host: bool = False) -> int:
    """The API's directory, or the merge host's (`host`) inside it."""
    flags, top = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, None
    try:
        fd = top = os.open(os.environ.get(DIR_ENV) or "/nonexistent", flags)
        st = os.fstat(top)
        if st.st_uid not in (0, os.geteuid()) or st.st_mode & 0o022:
            raise PermissionError("not the API's own directory")
        if host:
            fd = os.open("host", flags, dir_fd=top)
        else:
            top = None
        return fd
    except OSError as exc:
        raise Unavailable(f"the merge authority directory is not available ({type(exc).__name__})") from None
    finally:
        if top is not None:
            os.close(top)


def provisioned() -> bool:
    """False when no directory is configured (unset, or a device such as /dev/null), as in development. Anything else that is
    not a readable directory is a broken ledger, which the other functions report."""
    path = os.environ.get(DIR_ENV)
    try:
        return bool(path) and not stat.S_ISCHR(os.stat(path).st_mode)
    except OSError:
        return True                                   # configured but broken: every use of it raises Unavailable


def _names(host: bool) -> list[str]:
    fd = _open(host)
    try:
        return os.listdir(fd)
    except OSError as exc:
        raise Unavailable(f"the merge authority directory cannot be read ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def _found(form, api_only: bool = False) -> list[re.Match]:
    """The records of this form: the API's, and unless `api_only` the merge host's."""
    return [m for m in map(form.fullmatch, _names(False) + ([] if api_only else _names(True))) if m]


def _grants() -> set[tuple[str, str, str]]:
    """(task, signature, kind) of every record of a grant. Only the API issues one."""
    return ({(m[1], m[2], m[3]) for m in _found(_NAME, api_only=True)}
            | {(m[1], m[2], m[3]) for m in map(_NAME.fullmatch, _names(True)) if m and m[3] != "issued"})


def records(task_key: str) -> set[tuple[str, str]]:
    """(signature, kind) of every record of this task."""
    return {(signature, kind) for task, signature, kind in _grants() if task == task_key}


def record(task_key: str, signature: str, kind: str) -> None:
    """By the merge host. Durable when this returns. A record that is already there stays as it is."""
    _create(f"{task_key}.{signature}.{kind}", _NAME, host=True)


def record_issued(task_key: str, signature: str) -> None:
    """By the API."""
    _create(f"{task_key}.{signature}.issued", _NAME)


def record_call(number: int, head: str) -> None:
    _create(f"pr-{number}.{head}.called", _CALL, host=True)


def calls() -> set[tuple[int, str]]:
    """(PR number, head) of every merge call the merge host may have made."""
    return {(int(m[1]), m[2]) for m in _found(_CALL)}


def accept_outcome(number: int, head: str, outcome: str, found: int) -> None:
    _create(f"pr-{number}.{head}.{outcome}-{found}.seen", _SEEN)


def seen_outcomes() -> set[tuple[int, str, str, int]]:
    """The (PR, head, outcome, found) of merge calls the founder has seen. It proves nothing about a merge."""
    return {(int(m[1]), m[2], m[3], int(m[4])) for m in _found(_SEEN, api_only=True)}


def acknowledge(commit: str, found: int) -> None:
    _create(f"main.{commit}.{found}.acknowledged", _ACK)


def acknowledged() -> set[tuple[str, int]]:
    return {(m[1], int(m[2])) for m in _found(_ACK, api_only=True)}


def accept_baseline(checked: str, head: str, found: int) -> None:
    _create(f"main.{checked}.{head}.{found}.baseline", _BASELINE)


def baselines() -> set[tuple[str, str, int]]:
    """The rewrites of main the founder accepted: (last checked head, accepted head, when it was found)."""
    return {(m[1], m[2], int(m[3])) for m in _found(_BASELINE, api_only=True)}


def _create(name: str, form, host: bool = False) -> None:
    if not form.fullmatch(name):
        raise Unavailable("not a merge authority record")
    fd = _open(host)
    try:
        with contextlib.suppress(FileExistsError):
            os.close(os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd))
        os.fsync(fd)
    except OSError as exc:
        raise Unavailable(f"the merge authority record was not written ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def denial(task_key: str, signature, number: int | None, head: str | None, *, spent: bool = False) -> str | None:
    """None only for a grant the API issued, that was neither withdrawn nor spent, when no merge call is on record for the
    task, nor for this PR and head under any other task. `spent`: asked by the pass that spent this grant, whose record of
    the spend must then be there."""
    try:
        seen, made = records(task_key), calls()
    except Unavailable:
        return "merge_authority_unavailable"
    if (number, head) in made or any(kind == "called" for _, kind in seen):
        return "merge_grant_consumed"
    if (signature, "issued") not in seen:
        return "merge_grant_not_issued"
    if (signature, "void") in seen:
        return "merge_grant_revoked"
    return "merge_grant_consumed" if ((signature, "spent") in seen) != spent else None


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
    """Void EVERY grant issued for the task, whatever the database says about them. True if one was still live. Only
    under lock() is it complete: without it a grant issued meanwhile is missed."""
    seen = records(task_key)
    issued = [s for s, kind in seen if kind == "issued"]
    for signature in issued:                          # also one the merge host voided: it could remove its own record again
        _create(f"{task_key}.{signature}.void", _NAME)
    return any((s, "void") not in seen for s in issued) and not any(kind == "called" for _, kind in seen)


def withdraw_unused() -> int:
    """Void every grant of every task that has no record of its merge call. The API asks for it when it starts and when agents are paused, so
    that no authorization given before is usable once this returns. Until then, and while no API runs, a merge host can still
    use one that has not expired.
    As in a revocation, first without waiting, so that a host still waiting for the lock sees it at its last check, then
    under the lock: when this returns, no merge call is under way and no unused grant is left."""
    early = void_unused()
    with lock():
        return early + void_unused()


def void_unused() -> int:
    """The first half of withdraw_unused, which waits for nothing: neither the ledger's lock nor the database. A merge call
    already under way, and a grant issued meanwhile, are left to withdraw_unused."""
    seen = _grants()
    issued = [(t, s) for t, s, kind in sorted(seen) if kind == "issued"]
    for task_key, signature in issued:                # the record that ends this grant is the API's own from here on
        _create(f"{task_key}.{signature}.{'called' if (task_key, signature, 'called') in seen else 'void'}", _NAME)
    return sum(not {(t, s, "void"), (t, s, "called")} & seen for t, s in issued)


def _limit(name: str) -> int:
    return MAX_STATE if name == STATE else MAX_REVIEW


def _no_constant(name: str):
    raise ValueError(f"{name} is not JSON")


def _finite(text: str) -> float:
    """1e999 is JSON, but Python reads it as Infinity, which JSON cannot carry back."""
    if not math.isfinite(value := float(text)):
        raise ValueError("a number is too large")
    return value


def _write(name: str, body: dict, *, replace: bool) -> None:
    """Complete and durable when this returns, or not there at all. replace=False: an existing file stays as it is."""
    data = json.dumps(body, sort_keys=True).encode()
    if len(data) > _limit(name):
        raise Unavailable("the record is too large")
    fd, tmp = _open(host=True), f".tmp-{secrets.token_hex(8)}"
    try:
        out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
        try:
            with os.fdopen(out, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if replace:
                os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)
            else:
                with contextlib.suppress(FileExistsError):
                    os.link(tmp, name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp, dir_fd=fd)
        os.fsync(fd)
    except OSError as exc:
        raise Unavailable(f"the record was not written ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def _read(name: str) -> dict | None:
    """None when it does not exist. An unreadable or malformed record is Unavailable, never "none". The merge host can put
    anything under the name: what is no regular file is refused, and its descriptor closed, before it is read."""
    fd = _open(host=True)
    try:
        record = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        try:
            if not stat.S_ISREG(os.fstat(record).st_mode):
                raise Unavailable("the record is not a regular file")
            with os.fdopen(record, "rb", closefd=False) as handle:
                body = json.loads(handle.read(_limit(name) + 1), parse_constant=_no_constant, parse_float=_finite)
        finally:
            os.close(record)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise Unavailable(f"the record {name} cannot be read ({type(exc).__name__})") from None
    finally:
        os.close(fd)
    if not isinstance(body, dict):
        raise Unavailable(f"the record {name} is malformed")
    return body


def _review(task_key: str, head: str, provider: str) -> str:
    name = f"{task_key}.{head}.{provider}.review"
    if not _REVIEW.fullmatch(name):
        raise Unavailable("not a review record")
    return name


def write_review(task_key: str, head: str, provider: str, body: dict) -> None:
    """The first verdict for a head stays: it is never replaced."""
    _write(_review(task_key, head, provider), body, replace=False)


def read_review(task_key: str, head: str, provider: str) -> dict | None:
    return _read(_review(task_key, head, provider))


def _review_names() -> list[list[str]]:
    """[task, head, provider, "review"] of every verdict."""
    return sorted(n.split(".") for n in _names(True) if _REVIEW.fullmatch(n))


def head_reviews(head: str) -> list[tuple[str, str, dict]]:
    """(task, provider, record) of every verdict on this head, under whichever task it was asked for."""
    return [(n[0], n[2], _read(".".join(n)) or {}) for n in _review_names() if n[1] == head]


def all_reviews() -> list[tuple[str, str, str, dict]]:
    """(task, provider, head, record) of every verdict. Raises when one cannot be read."""
    return [(n[0], n[2], n[1], _read(".".join(n)) or {}) for n in _review_names()]


def other_reviews(head: str | None) -> list[tuple[str, str, str, dict]]:
    """(task, provider, head, record) of every readable verdict on any other head. For display: no denial rests on it."""
    out = []
    for n in _review_names():
        if n[1] != head:
            with contextlib.suppress(Unavailable):
                out.append((n[0], n[2], n[1], _read(".".join(n)) or {}))
    return out


def write_token(token_id: str, body: dict) -> None:
    if not _TOKEN.fullmatch(name := f"token.{token_id}"):
        raise Unavailable("not a token record")
    _write(name, body, replace=True)


def drop_token(token_id: str) -> None:
    if not _TOKEN.fullmatch(name := f"token.{token_id}"):
        raise Unavailable("not a token record")
    fd = _open(host=True)
    try:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(name, dir_fd=fd)
        os.fsync(fd)
    except OSError as exc:
        raise Unavailable(f"the token record was not removed ({type(exc).__name__})") from None
    finally:
        os.close(fd)


def tokens() -> dict[str, dict | None]:
    """Every token record by id; None for one that cannot be read, so that it hides no other."""
    ids = sorted(m[1] for m in map(_TOKEN.fullmatch, _names(True)) if m)
    out: dict[str, dict | None] = {}
    for token_id in ids:
        try:
            if (body := _read(f"token.{token_id}")) is not None:            # None: revoked while this was read
                out[token_id] = body
        except Unavailable:
            out[token_id] = None
    return out


def write_try(task_key: str, head: str, body: dict) -> None:
    if not _TRY.fullmatch(name := f"{task_key}.{head}.review-try"):
        raise Unavailable("not a review record")
    _write(name, body, replace=True)


def read_try(task_key: str, head: str) -> dict | None:
    if not _TRY.fullmatch(name := f"{task_key}.{head}.review-try"):
        raise Unavailable("not a review record")
    return _read(name)


def head_tries(head: str) -> list[tuple[str, dict]]:
    """(task, record) of every review try on this head, under whichever task."""
    return [(n.split(".")[0], _read(n) or {}) for n in sorted(_names(True)) if _TRY.fullmatch(n) and n.split(".")[1] == head]


def all_tries() -> list[tuple[str, str, dict]]:
    """(task, head, record) of every review try. Raises when one cannot be read."""
    return [(*n.split(".")[:2], _read(n) or {}) for n in sorted(_names(True)) if _TRY.fullmatch(n)]


def other_tries(head: str | None) -> list[tuple[str, str, dict]]:
    """(task, head, record) of every readable review try on any other head. For display: no denial rests on it."""
    out = []
    for n in sorted(_names(True)):
        if _TRY.fullmatch(n) and n.split(".")[1] != head:
            with contextlib.suppress(Unavailable):
                out.append((*n.split(".")[:2], _read(n) or {}))
    return out


def write_state(body: dict, name: str = STATE) -> None:
    _write(name, body, replace=True)


def read_state(name: str = STATE) -> dict | None:
    return _read(name)
