"""The merge App's installation token: one repository, one of three permission sets, short-lived, never logged; every failure closed."""
import json
import logging
import os
import stat
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import stage_c_merge_app as app

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
PEM = KEY.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
SECRET = "ghs_installation_secret_value"


def installed(monkeypatch, path, uid=0):
    """As the runbook installs the key: root:<dedicated group> 0440 (a test cannot chown, so lstat reports the owner)."""
    path.chmod(0o440)
    real, gid = os.lstat, os.lstat(path).st_gid
    monkeypatch.setattr(os, "lstat", lambda p, **kw: os.stat_result((*(st := real(p, **kw))[:4], uid, *st[5:]))
                        if str(p) == str(path) else real(p, **kw))
    monkeypatch.setattr(os, "getegid", lambda: gid + 1)
    monkeypatch.setattr(os, "getgroups", lambda: [gid])


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "app.pem"
    path.write_text(PEM)
    installed(monkeypatch, path)
    for k, v in {app.APP_ID_ENV: "12345", app.INSTALLATION_ENV: "678", app.KEY_FILE_ENV: str(path)}.items():
        monkeypatch.setenv(k, v)
    return path


class Fake:
    """GitHub's two endpoints; records every request."""
    def __init__(self, **over):
        self.over, self.requests = over, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.method == "DELETE":
            return httpx.Response(self.over.get("delete_status", 204))
        if request.url.path == "/app":
            return httpx.Response(self.over.get("app_status", 200), json={"slug": self.over.get("slug", "acthelm-stagec-merge")})
        body = {"token": SECRET, "expires_at": (NOW + self.over.get("ttl", timedelta(hours=1))).isoformat(),
                "permissions": self.over.get("permissions", {**app.DIFF_PERMISSIONS, "metadata": "read"}),
                "repositories": self.over.get("repositories", [{"name": "Acthelm"}])}
        return httpx.Response(self.over.get("status", 201), json=body)

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self))


def mint(fake, **kw):
    return app.installation_token(client=fake.client(), now=NOW, **{"permissions": app.DIFF_PERMISSIONS, **kw})


def test_token_request_one_repo_two_perms(key_file):
    fake = Fake()
    token, expires, login = mint(fake)
    assert (token, login) == (SECRET, "acthelm-stagec-merge[bot]") and expires == NOW + timedelta(hours=1)
    post = next(r for r in fake.requests if r.method == "POST")
    assert post.url.path == "/app/installations/678/access_tokens"
    assert json.loads(post.content) == {"repositories": ["Acthelm"], "permissions": {"contents": "read", "pull_requests": "read"}}
    assert post.headers["authorization"].startswith("Bearer ey") and "installation" not in post.headers["authorization"]


UNEXPECTED = [
    {"permissions": {"contents": "write", "pull_requests": "read", "workflows": "write"}},
    {"permissions": {"contents": "write", "administration": "write"}},
    {"permissions": {"contents": "read"}},
    {"permissions": {"contents": "write", "pull_requests": "write"}},
    {"repositories": [{"name": "Acthelm"}, {"name": "other"}]}, {"repositories": []}, {"repositories": None},
    {"ttl": timedelta(hours=3)}, {"ttl": timedelta(seconds=30)}, {"ttl": timedelta(seconds=-5)},
    {"status": 401}, {"status": 403}, {"app_status": 401}, {"slug": "Bad Slug"}]


def test_unexpected_gh_resp_closed(key_file):    # one id, every case (the repository's test-id budget)
    for over in UNEXPECTED:
        with pytest.raises(app.AppAuthError):
            mint(Fake(**over))


def test_transport_error_fails_closed_no_detail(key_file):
    def boom(request):
        raise httpx.ConnectError("connect failed with " + SECRET)
    with pytest.raises(app.AppAuthError) as e:
        app.installation_token(client=httpx.Client(transport=httpx.MockTransport(boom)), now=NOW, permissions=app.DIFF_PERMISSIONS)
    assert SECRET not in str(e.value) and "ConnectError" in str(e.value)


def test_token_key_never_logged_or_errors(key_file, caplog):
    caplog.set_level(logging.DEBUG)
    mint(Fake())
    with pytest.raises(app.AppAuthError) as e:
        mint(Fake(status=401))
    assert SECRET not in caplog.text and "PRIVATE KEY" not in caplog.text and SECRET not in str(e.value)


def test_group_or_world_key_refused(key_file, monkeypatch):
    gid = os.lstat(key_file).st_gid
    monkeypatch.setattr(os, "getegid", lambda: gid)                                    # the file's group is our primary group
    monkeypatch.setattr(os, "getgroups", lambda: [gid])
    for mode in (0o440, 0o404, 0o644, 0o640, 0o660, 0o666, 0o470, 0o407):
        key_file.chmod(mode)
        with pytest.raises(app.AppAuthError, match="private regular file"):
            mint(Fake())


@pytest.mark.parametrize("mode", [0o400, 0o440])
def test_key_owned_by_own_uid_refused(key_file, mode, monkeypatch):
    installed(monkeypatch, key_file, uid=os.geteuid())                 # the coder and host helpers share that uid
    key_file.chmod(mode)
    with pytest.raises(app.AppAuthError, match="private regular file"):
        app.read_key(str(key_file))


def test_key_file_must_real_pem_file(key_file, tmp_path, monkeypatch):
    link = tmp_path / "link.pem"
    link.symlink_to(key_file)
    with pytest.raises(app.AppAuthError):
        app.read_key(str(link))                                        # a symlink is refused
    device = tmp_path / "device"
    device.write_text(PEM)
    installed(monkeypatch, device)
    kind = os.lstat(device).st_mode ^ stat.S_IFREG ^ stat.S_IFIFO       # right owner, mode, group and size: only its kind is wrong
    seen = os.lstat
    monkeypatch.setattr(os, "lstat", lambda p, **kw: os.stat_result((kind, *seen(p, **kw)[1:])) if str(p) == str(device) else seen(p, **kw))
    with pytest.raises(app.AppAuthError, match="private regular file"):
        app.read_key(str(device))
    key_file.chmod(0o600)
    key_file.write_text("not a key")
    key_file.chmod(0o440)
    with pytest.raises(app.AppAuthError, match="not a PEM"):
        app.read_key(str(key_file))
    with pytest.raises(app.AppAuthError):
        app.read_key(str(tmp_path / "missing.pem"))
    big = tmp_path / "big.pem"
    big.write_text("PRIVATE KEY" + "x" * app.MAX_KEY_BYTES)
    installed(monkeypatch, big)
    with pytest.raises(app.AppAuthError, match="private regular file"):
        app.read_key(str(big))


def test_unconfigured_malformed_ids_never_auth(key_file, monkeypatch):
    monkeypatch.setenv(app.APP_ID_ENV, "12x")
    with pytest.raises(app.AppAuthError, match="numbers"):
        mint(Fake())
    for k in (app.APP_ID_ENV, app.INSTALLATION_ENV, app.KEY_FILE_ENV):
        monkeypatch.delenv(k)
        assert app.configured() is False
        with pytest.raises(app.AppAuthError, match="not configured"):
            app.installation_token(client=Fake().client(), now=NOW, permissions=app.DIFF_PERMISSIONS)
        monkeypatch.setenv(k, "1")


def test_jwt_short_lived_rs256_app(key_file):
    import jwt
    claims = jwt.decode(app.app_jwt("12345", PEM, NOW), KEY.public_key(), algorithms=["RS256"], options={"verify_exp": False, "verify_iat": False})
    assert claims["iss"] == "12345" and claims["exp"] - int(NOW.timestamp()) <= 600
    with pytest.raises(app.AppAuthError):
        app.app_jwt("12345", "garbage", NOW)


def test_no_fallback_another_cred(key_file, monkeypatch):
    for k in ("GH_TOKEN", "GITHUB_TOKEN", "GH_PR_TOKEN"):
        monkeypatch.setenv(k, "other-token")
    fake = Fake(status=401)
    with pytest.raises(app.AppAuthError):
        mint(fake)
    assert fake.requests and all("other-token" not in r.headers.get("authorization", "") for r in fake.requests)


def test_revocation_deletes_token_reports_class():
    for status, expected in ((204, None), (500, "HTTP_500"), (401, "HTTP_401"), (200, "HTTP_200")):
        seen = []
        client = httpx.Client(transport=httpx.MockTransport(lambda r, s=status: seen.append(r) or httpx.Response(s)))
        assert app.revoke_installation_token(SECRET, client=client) == expected
        assert seen[0].method == "DELETE" and seen[0].url.path == "/installation/token"
        assert seen[0].headers["authorization"] == f"Bearer {SECRET}"


@pytest.mark.parametrize("exc,expected", [(httpx.ReadTimeout("t"), "Timeout"), (httpx.ConnectError("c " + SECRET), "ConnectError")])
def test_revocation_never_raises_or_echoes(exc, expected):
    def boom(request):
        raise exc
    assert app.revoke_installation_token(SECRET, client=httpx.Client(transport=httpx.MockTransport(boom))) == expected


def test_only_dedicated_group_reads_0440_key(key_file, monkeypatch):
    key_file.chmod(0o440)
    gid = os.lstat(key_file).st_gid
    monkeypatch.setattr(os, "getegid", lambda: gid)
    monkeypatch.setattr(os, "getgroups", lambda: [gid])
    with pytest.raises(app.AppAuthError, match="private regular file"):               # the file's group is our primary group
        app.read_key(str(key_file))
    monkeypatch.setattr(os, "getegid", lambda: gid + 1)                                # now it is a dedicated extra group
    monkeypatch.setattr(os, "getgroups", lambda: [gid])
    assert "PRIVATE KEY" in app.read_key(str(key_file))
    key_file.chmod(0o460)                                                              # group-writable: never
    with pytest.raises(app.AppAuthError):
        app.read_key(str(key_file))
    key_file.chmod(0o444)                                                              # world-readable: never
    with pytest.raises(app.AppAuthError):
        app.read_key(str(key_file))


def test_refused_token_revoked(key_file):
    for over in ({"permissions": {"contents": "write", "pull_requests": "read", "workflows": "write"}},
                 {"repositories": [{"name": "Acthelm"}, {"name": "other"}]}, {"ttl": timedelta(hours=3)},
                 {"app_status": 401}, {"slug": "Bad Slug"}):
        fake = Fake(**over)
        with pytest.raises(app.AppAuthError, match="the minted token was revoked") as e:
            mint(fake)
        deletes = [r for r in fake.requests if r.method == "DELETE"]
        assert len(deletes) == 1 and deletes[0].url.path == "/installation/token", over
        assert deletes[0].headers["authorization"] == f"Bearer {SECRET}" and SECRET not in str(e.value)


def test_failed_revoke_reported(key_file):
    with pytest.raises(app.AppAuthError, match=r"NOT revoked \(HTTP_500\)"):
        mint(Fake(repositories=[], delete_status=500))


def test_no_mint_no_revoke(key_file):
    fake = Fake(status=403)
    with pytest.raises(app.AppAuthError):
        mint(fake)
    assert not [r for r in fake.requests if r.method == "DELETE"]


def test_unanswered_mint_maybe_minted(key_file):
    """Only a definite answer clears a token request: one sent and unanswered (timeout), a 5xx, or a 201 without a
    readable token may have left a write-capable token we never received, which cannot be revoked."""
    def fails_on(method):
        def handler(request):
            if request.method == method:
                raise httpx.ReadTimeout("timed out")
            return Fake()(request)
        return httpx.Client(transport=httpx.MockTransport(handler))
    cases = [(fails_on("POST"), True), (fails_on("GET"), False), (Fake(status=500).client(), True),
             (Fake(status=401).client(), False), (Fake(status=403).client(), False), (Fake(status=404).client(), False),
             (Fake(status=422).client(), False), (Fake(status=408).client(), True), (Fake(status=429).client(), True),
             (Fake(status=302).client(), True), (Fake(status=400).client(), True)]
    for client, maybe in cases:
        with pytest.raises(app.AppAuthError) as e:
            app.installation_token(client=client, now=NOW, permissions=app.DIFF_PERMISSIONS)
        assert e.value.maybe_minted is maybe, (maybe, str(e.value))
    no_token = httpx.Client(transport=httpx.MockTransport(
        lambda r: Fake()(r) if r.url.path == "/app" else httpx.Response(201, json={"expires_at": NOW.isoformat()})))
    with pytest.raises(app.AppAuthError) as e:
        app.installation_token(client=no_token, now=NOW, permissions=app.DIFF_PERMISSIONS)
    assert e.value.maybe_minted is True
    with pytest.raises(app.AppAuthError) as e:                    # minted, refused, revoked: nothing left
        mint(Fake(ttl=timedelta(hours=3)))
    assert e.value.maybe_minted is False


def test_unrevoked_expiry_conservative(key_file):
    with pytest.raises(app.AppAuthError) as e:                    # minted, refused, revocation failed
        mint(Fake(repositories=[], delete_status=500))
    shown = datetime.fromisoformat(e.value.unrevoked["expires_by"])
    assert shown == app.latest_expiry(NOW) and shown - NOW >= app.TOKEN_MAX_LIFETIME + app.VISIBILITY_MARGIN
    with pytest.raises(app.AppAuthError) as e:                    # refused BECAUSE GitHub gave it longer: shown that long
        mint(Fake(ttl=timedelta(hours=3), delete_status=500))
    assert datetime.fromisoformat(e.value.unrevoked["expires_by"]) == NOW + timedelta(hours=3) + app.VISIBILITY_MARGIN
    latest = app.latest_expiry(NOW)
    assert app.refused_expiry("9999-12-31T23:59:59Z", NOW).year == 9999 and app.refused_expiry("2000-01-01T00:00:00", NOW) == latest
    assert app.refused_expiry(None, NOW) == latest


@pytest.mark.parametrize("other", [{}, {"contents": "write"}, {"contents": "write", "pull_requests": "write"},
                                   {**app.READ_PERMISSIONS, "contents": "read"}])
def test_no_other_permission_set_is_requested(key_file, other):
    fake = Fake(permissions=other)
    with pytest.raises(app.AppAuthError, match="only the merge or a read permission set"):
        mint(fake, permissions=other)
    assert fake.requests == []                                          # GitHub is not asked at all


def test_the_merge_token_is_exactly_the_merge_set(key_file):
    fake = Fake(permissions={**app.MERGE_PERMISSIONS, "metadata": "read"})
    assert mint(fake, permissions=app.MERGE_PERMISSIONS)[0] == SECRET
    post = next(r for r in fake.requests if r.method == "POST")
    assert json.loads(post.content)["permissions"] == {"contents": "write", "pull_requests": "read"}
    for asked in (app.READ_PERMISSIONS, app.DIFF_PERMISSIONS):                        # a write answer to a read request
        with pytest.raises(app.AppAuthError, match="other permissions"):
            mint(Fake(permissions=app.MERGE_PERMISSIONS), permissions=asked)
