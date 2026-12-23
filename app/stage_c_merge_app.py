"""GitHub App authentication for the C6 merge executor: short-lived INSTALLATION access tokens.

The App (`acthelm-stagec-merge`, owner Seerxo, installed on Seerxo/Acthelm only, webhook off) holds the minimal permission
set; this module never uses any other credential and never falls back to one (every failure is AppAuthError, the executor
then refuses before spending the founder's grant).

  repository permissions: Contents: write + Pull requests: write, Actions: read + Commit statuses: read (+ the implicit
  Metadata: read), nothing else.
  Why both: the executor's merge command calls a GraphQL mutation (Pull requests: write); GitHub's REST permissions table lists
  Contents: write for the same action. If the founder's verification (c) shows Contents alone suffices, drop
  pull_requests from MERGE_PERMISSIONS (one line): the token request and its response check follow it.
  Reads (the merge host has no other GitHub credential) use READ-ONLY tokens of two shapes, each revoked after its use:
  READ_PERMISSIONS (Pull requests, Actions, Commit statuses: read) for a PR, its exact-head workflow runs and its commit
  statuses; DIFF_PERMISSIONS (Contents, Pull requests: read) for an exact commit's diff and for main's history and its PRs.

Config (all unset = executor disabled): STAGE_C_MERGE_APP_ID, STAGE_C_MERGE_APP_INSTALLATION_ID, STAGE_C_MERGE_APP_KEY_FILE
(path of the PEM: a regular file root:<DEDICATED group> 0440; this process reads it only through that group, from group_add). The key
is read for each token request and never kept, logged, put in .env contents, task context or audit. No new dependency:
PyJWT[crypto] and httpx are already pinned (requirements.in).
"""
import os
import re
import stat
from datetime import datetime, timedelta, timezone

import httpx
import jwt

APP_ID_ENV, INSTALLATION_ENV, KEY_FILE_ENV = ("STAGE_C_MERGE_APP_ID", "STAGE_C_MERGE_APP_INSTALLATION_ID",
                                              "STAGE_C_MERGE_APP_KEY_FILE")
API = "https://api.github.com"
REPOSITORIES = ["Acthelm"]
MERGE_PERMISSIONS = {"contents": "write", "pull_requests": "write"}
READ_PERMISSIONS = {"pull_requests": "read", "actions": "read", "statuses": "read"}
DIFF_PERMISSIONS = {"contents": "read", "pull_requests": "read"}   # an exact commit's diff; main's history and its PRs
IMPLICIT = {"metadata": "read"}
JWT_LIFETIME = timedelta(minutes=9)          # GitHub allows at most 10
TOKEN_MAX_LIFETIME = timedelta(hours=1, seconds=60)
TOKEN_MIN_LEFT = timedelta(seconds=120)      # a token with less life left than a merge call needs is refused
TIMEOUT = 15.0
# How long a token we may not have revoked stays shown: GitHub's own expiry is counted from ITS mint time and clock, so the
# host's estimate (taken before the request) is widened by the request time and any clock difference.
VISIBILITY_MARGIN = timedelta(minutes=10)
# The token request's only answers that prove nothing was minted (GitHub's documented refusals for this endpoint).
DEFINITE_REFUSALS = frozenset({401, 403, 404, 422})


def latest_expiry(start: datetime) -> datetime:
    """The latest a token requested at or after `start` (host clock) can still be valid, conservatively."""
    return start + TOKEN_MAX_LIFETIME + VISIBILITY_MARGIN


def refused_expiry(stated, start: datetime) -> datetime:
    """How long a minted token the checks refused may be valid: what GitHub stated when that is later than a token's
    normal lifetime (it may be refused for exactly that), never less than the normal lifetime."""
    try:
        until = datetime.fromisoformat(str(stated).replace("Z", "+00:00"))
    except ValueError:
        return latest_expiry(start)                       # none stated readably: GitHub's documented lifetime
    until = until if until.tzinfo is not None else until.replace(tzinfo=timezone.utc)
    try:
        return max(until.astimezone(timezone.utc) + VISIBILITY_MARGIN, latest_expiry(start))
    except OverflowError:
        return datetime.max.replace(tzinfo=timezone.utc)
MAX_KEY_BYTES = 16384
_DIGITS = re.compile(r"^[0-9]{1,20}$")


class AppAuthError(Exception):
    """Any App-auth failure. The message never carries a token, a key or a response body.
    `maybe_minted` is True when GitHub may hold a token we never received (the token request was sent and not
    answered with a definite refusal): it cannot be revoked, so the caller keeps it visible until it expires."""
    maybe_minted = False


def configured() -> bool:
    return all(os.environ.get(k) for k in (APP_ID_ENV, INSTALLATION_ENV, KEY_FILE_ENV))


def _private(st: os.stat_result) -> bool:
    """Owned by root, no world access, no group write, and the group is a DEDICATED supplementary group of this process (not
    its primary group). A key owned by this process's own uid is refused at any mode: every process with that uid (the coder's
    uid, host helpers) could read it wherever it can reach the file, so only the mounts would protect it."""
    return (st.st_uid == 0 and (st.st_mode & 0o027) == 0 and st.st_gid in os.getgroups()
            and st.st_gid != os.getegid())


def read_key(path: str) -> str:
    """The PEM, only from a private regular file: refused when world-accessible, group-writable, group-readable by a shared group, a
    link, owned by anyone but root (this process's own uid included), or large."""
    try:
        st = os.lstat(path)
        if (not stat.S_ISREG(st.st_mode) or not _private(st)
                or not 0 < st.st_size <= MAX_KEY_BYTES):
            raise AppAuthError("the App key file is not a private regular file")
        with open(path, "r", encoding="ascii") as handle:
            pem = handle.read()
    except OSError:
        raise AppAuthError("the App key file is unreadable") from None
    except UnicodeDecodeError:
        raise AppAuthError("the App key file is not a PEM") from None
    if "PRIVATE KEY" not in pem:
        raise AppAuthError("the App key file is not a PEM")
    return pem


def app_jwt(app_id: str, pem: str, now: datetime) -> str:
    at = int(now.timestamp())
    try:
        return jwt.encode({"iat": at - 60, "exp": at + int(JWT_LIFETIME.total_seconds()), "iss": app_id}, pem, algorithm="RS256")
    except Exception:  # noqa: BLE001 - a malformed key must not echo key material
        raise AppAuthError("the App key cannot sign") from None


def installation_token(client: httpx.Client | None = None, now: datetime | None = None,
                       permissions: dict | None = None) -> tuple[str, datetime, str]:
    """(token, expires_at, merger login). One token request limited to the repository and permissions above, and one /app
    read for the App's bot login (the identity GitHub records as the merger). The caller uses the
    token for one merge (read_base's reads, twice, and the call) or, with a read permission set, for one task's reads, then
    revokes it. It is not stored here."""
    permissions = MERGE_PERMISSIONS if permissions is None else permissions
    if permissions not in (MERGE_PERMISSIONS, READ_PERMISSIONS, DIFF_PERMISSIONS):
        raise AppAuthError("only the merge or a read permission set may be requested")
    if not configured():
        raise AppAuthError("the merge App is not configured")
    app_id, installation = os.environ[APP_ID_ENV], os.environ[INSTALLATION_ENV]
    if not _DIGITS.fullmatch(app_id) or not _DIGITS.fullmatch(installation):
        raise AppAuthError("the App id and installation id must be numbers")
    now = now or datetime.now(timezone.utc)
    token_jwt = app_jwt(app_id, read_key(os.environ[KEY_FILE_ENV]), now)
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    headers = {"Authorization": f"Bearer {token_jwt}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28"}
    try:
        try:
            slug = client.get(f"{API}/app", headers=headers)
        except httpx.HTTPError as exc:                    # nothing was asked to be minted yet
            raise AppAuthError(f"the GitHub App request failed ({type(exc).__name__})") from None
        try:
            resp = client.post(f"{API}/app/installations/{installation}/access_tokens", headers=headers,
                               json={"repositories": REPOSITORIES, "permissions": permissions})
        except httpx.HTTPError as exc:                    # sent, unanswered: GitHub may have minted one we never saw
            err = AppAuthError(f"the GitHub App token request failed ({type(exc).__name__})")
            err.maybe_minted = True
            raise err from None
    finally:
        if own:
            client.close()
    # A token GitHub minted (201) is write-capable until it expires: if any check below refuses it, it is revoked first.
    minted = stated = None
    if resp.status_code == 201:
        try:
            minted, stated = resp.json().get("token"), resp.json().get("expires_at")
        except (ValueError, AttributeError):
            minted = None
    try:
        return _checked(slug, resp, now, permissions)
    except AppAuthError as exc:
        if not (isinstance(minted, str) and minted) and resp.status_code not in DEFINITE_REFUSALS:
            exc.maybe_minted = True                       # 201 without a readable token, 3xx, 408, 429, 5xx, ...: not a refusal
        if isinstance(minted, str) and minted:
            failure = revoke_installation_token(minted, None if own else client)
            err = AppAuthError(f"{exc}; the minted token was "
                               + ("revoked" if failure is None else f"NOT revoked ({failure})"))
            if failure is not None:                       # the caller records a founder-visible warning for it
                err.unrevoked = {"failure": failure, "expires_by": refused_expiry(stated, now).isoformat()}
            raise err from None
        raise


def _checked(slug, resp, now: datetime, permissions: dict = MERGE_PERMISSIONS) -> tuple[str, datetime, str]:
    """The App answer, accepted only as requested: one repository, exactly the requested permissions, a bounded expiry."""
    if slug.status_code != 200 or resp.status_code != 201:
        raise AppAuthError(f"GitHub refused the App request ({slug.status_code}/{resp.status_code})")
    try:
        login = f"{slug.json()['slug']}[bot]"
        body = resp.json()
        token, expires = body["token"], datetime.fromisoformat(str(body["expires_at"]).replace("Z", "+00:00"))
        granted, repos = body.get("permissions"), body.get("repositories")
    except (ValueError, KeyError, TypeError):
        raise AppAuthError("GitHub's App answer is malformed") from None
    if not isinstance(token, str) or len(token) < 8 or expires.tzinfo is None:
        raise AppAuthError("GitHub's App answer is malformed")
    if granted != {**permissions, **IMPLICIT} and granted != permissions:
        raise AppAuthError("the installation token carries other permissions than requested")
    if not isinstance(repos, list) or [r.get("name") for r in repos if isinstance(r, dict)] != REPOSITORIES:
        raise AppAuthError("the installation token is not limited to the one repository")
    if not now + TOKEN_MIN_LEFT < expires <= now + TOKEN_MAX_LIFETIME:
        raise AppAuthError("the installation token expiry is outside the allowed window")
    if not re.fullmatch(r"[a-z0-9-]+\[bot\]", login):
        raise AppAuthError("GitHub's App identity is malformed")
    return token, expires, login


def revoke_installation_token(token: str, client: httpx.Client | None = None) -> str | None:
    """DELETE /installation/token with the token itself: GitHub invalidates it at once (otherwise it lives up to 1 hour). Deleting
    the App's private key only stops NEW tokens; this ends the one just used. None = revoked (GitHub answered 204); otherwise
    the failure CLASS ("HTTP_500", "Timeout", "ConnectError", ...), never the token or a response body. Never raises."""
    own = client is None
    client = client or httpx.Client(timeout=TIMEOUT, follow_redirects=False)
    try:
        resp = client.delete(f"{API}/installation/token", headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
        return None if resp.status_code == 204 else f"HTTP_{resp.status_code}"
    except httpx.TimeoutException:
        return "Timeout"
    except httpx.HTTPError as exc:
        return type(exc).__name__
    finally:
        if own:
            client.close()
