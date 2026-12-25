"""The privileged launcher cannot import app code; its fixed classifier must stay in sync."""
import json

import pytest

from app import providers
from tests.test_coder_launch import FakeProcess, _load


def test_patterns_pinned():
    assert _load().CAPACITY_PATTERNS == providers.CAPACITY_PATTERNS


@pytest.mark.parametrize("message", [
    "Usage limit reached", "You've hit your limit", "session limit", "quota exceeded", "not enough credit", "insufficient balance",
    "billing unavailable", "payment required", "rate_limit", "rate-limit", "429", "overloaded",
    "too many requests", "log in", "login", "not logged in", "unauthorized", "unauthorised", "401",
    "invalid api key", "authentication failed", "OAuth error",
    "Your organization has disabled Claude subscription access for Claude Code",
    "unexpected failure", "",
], ids=lambda v: None if isinstance(v, (int, bool)) or v in ("CODER_ERROR", "QUOTA_EXHAUSTED", "RATE_LIMITED", "AUTH_REQUIRED", "TIMEOUT", "stdout", "stderr") else "")
def test_capacity_parity(message):
    health = providers.classify(message).value
    assert _load().capacity_class(message) == ("CODER_ERROR" if health == "BROKEN" else health)


@pytest.mark.parametrize("message,expected", [
    ("insufficient_quota", "QUOTA_EXHAUSTED"),
    ("quota_exceeded", "QUOTA_EXHAUSTED"),
    ("rate_limit_error", "RATE_LIMITED"),
    ("overloaded_error", "RATE_LIMITED"),
    ("authentication_error", "AUTH_REQUIRED"),
    ("authentication_failed", "AUTH_REQUIRED"),
    ("Not authenticated", "AUTH_REQUIRED"),
    ("status 429.", "RATE_LIMITED"),
    ("HTTP 429.", "RATE_LIMITED"),
    ("usage_limit", "QUOTA_EXHAUSTED"),
    ("session_limit", "QUOTA_EXHAUSTED"),
    ("insufficient_funds", "QUOTA_EXHAUSTED"),
    ("authenticating", "AUTH_REQUIRED"),
    ("HTTP 401.", "AUTH_REQUIRED"),
], ids=lambda v: None if isinstance(v, (int, bool)) or v in ("CODER_ERROR", "QUOTA_EXHAUSTED", "RATE_LIMITED", "AUTH_REQUIRED", "TIMEOUT", "stdout", "stderr") else "")
def test_capacity_variants(message, expected):
    assert providers.classify(message).value == expected
    assert _load().capacity_class(message) == expected


@pytest.mark.parametrize("message", ["catalog in use", "insufficient context", "0.401", "0.429", "blogin"])
def test_not_capacity(message):
    assert _load().capacity_class(message) == "CODER_ERROR"
    assert providers.classify(message) == providers.Health.BROKEN


@pytest.mark.parametrize("stdout,stderr,expected", [
    (b'{"is_error":true,"subtype":"error_max_turns","result":"login","errors":["quota"]}', b"", "CODER_ERROR"),
    (b'{"is_error":true,"subtype":"error_during_execution","result":"login","errors":["quota"]}', b"", "CODER_ERROR"),
    (b'{"is_error":false,"result":"login","permission_denials":[{"path":"quota/429"}]}', b"", "CODER_ERROR"),
    (b'{"is_error":true,"errors":["too many requests"]}', b"", "RATE_LIMITED"),
    (b'{"is_error":true,"result":"unexpected failure","permission_denials":[{"path":"quota/429"}]}', b"", "CODER_ERROR"),
    (b'not json: quota login 429', b"", "CODER_ERROR"),
    (b'not json: quota', b"not logged in", "AUTH_REQUIRED"),
    (b'[' * 2000, b"not logged in", "AUTH_REQUIRED"),
    (b'\xffquota', b"", "CODER_ERROR"),
    (b'{"is_error":true,"subtype":"error_max_turns","result":"quota"}', b"HTTP 429", "RATE_LIMITED"),
    (b'[]', b"usage limit reached", "QUOTA_EXHAUSTED"),
    (b'{"is_error":"true","result":"quota"}', b"", "CODER_ERROR"),
    (b'{"is_error":true,"result":429,"errors":[401,{"path":"quota"}]}', b"", "CODER_ERROR"),
    (b'{"is_error":true,"result":"unexpected failure","duration_ms":429}', b"", "CODER_ERROR"),
    (b'{"is_error":true,"result":"unexpected failure","total_cost_usd":0.401}', b"", "CODER_ERROR"),
], ids=lambda v: None if isinstance(v, (int, bool)) or v in ("CODER_ERROR", "QUOTA_EXHAUSTED", "RATE_LIMITED", "AUTH_REQUIRED", "TIMEOUT", "stdout", "stderr") else "")
def test_envelope_class(monkeypatch, stdout, stderr, expected):
    import io
    launcher = _load()
    proc = FakeProcess(stdout)
    proc.returncode = 1
    proc.stderr = io.BytesIO(stderr)
    monkeypatch.setattr(launcher.subprocess, "Popen", lambda *a, **k: proc)
    assert launcher.run_container(["docker"], b"", 5, "test", kind="code") == {
        "exit": 1, "timed_out": False, "failure_class": expected}


# --- a used-up quota lets another reviewer take Codex's place: only the plain message proves one ------------------------
def _codex_refusal(tmp_path, schema, *messages, stderr=""):
    from app import providers
    from tests.test_worker import _codex_home
    events = "\n".join(json.dumps({"type": "turn.failed", "error": {"message": m}}) for m in messages)
    p = providers.CodexProvider(environ={"PATH": "/bin", "CODEX_HOME": _codex_home(tmp_path), "CODEX_VOLATILE_DIR": str(tmp_path / "fake-tmpfs")},
                                runner=lambda *a: (1, events, stderr))
    p.health_check = lambda: (providers.Health.AVAILABLE, None)
    return p, p.run("q", schema, cwd="/tmp", timeout_s=5, max_turns=1)


@pytest.mark.parametrize("messages, said", [
    (["You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit https://chatgpt.com/codex/settings/usage to purchase more credits or try again at 6:20 AM."], "QUOTA_EXHAUSTED"),
    (["You\u2019ve hit your usage limit for gpt-5.5-codex."], "QUOTA_EXHAUSTED"),
    (["usage_limit_reached"], "QUOTA_EXHAUSTED"),
    (["Rate limit reached: add a payment method to continue"], "RATE_LIMITED"),
    (["You've hit your usage limit", "429 Too Many Requests, check your billing"], "RATE_LIMITED"),
    (["429 rate limit", "You've hit your usage limit"], "RATE_LIMITED"),
    (["401 Unauthorized: check your billing"], "AUTH_REQUIRED"),
    (["usage limit reached. Please log in again"], "AUTH_REQUIRED"),
    (["Quota exceeded. Check your plan and billing details."], "RATE_LIMITED"),
    (["the usage limit service could not be read"], "RATE_LIMITED"),
    (["Usage limit reached: your plan expired"], "RATE_LIMITED"),
    (["Usage limit reached. The service is temporarily unavailable"], "RATE_LIMITED"),
    (["Could not verify whether you have reached your usage limit"], "RATE_LIMITED"),
    (["We couldn\u2019t verify your plan: usage limit exceeded"], "RATE_LIMITED"),
    (["unexpected status 503: usage limit reached"], "RATE_LIMITED"),
    (["usage limit reached (HTTP/1.1 500)"], "RATE_LIMITED"),
    (["usage_limit_reached, HTTP_502"], "RATE_LIMITED"),
    (["stream error: 504 Gateway Timeout", "You've hit your usage limit"], "RATE_LIMITED"),
    (["You've hit your usage limit. Try again in 3 days 5 hours 512 minutes."], "QUOTA_EXHAUSTED"),
    (["You've hit your usage limit. Try again in 599s."], "QUOTA_EXHAUSTED"),
    (["You've hit your usage limit. Try again at 2026-12-25T06:20:00.512Z."], "QUOTA_EXHAUSTED"),
    (["You've hit your usage limit of 1,500 messages, 500 credits or $550. Try again at Dec 31st, 2026 5:50 AM."], "QUOTA_EXHAUSTED"),
])
def test_only_a_plain_usage_limit_answers_the_short_question_with_a_used_up_quota(tmp_path, messages, said):
    from app import providers, reasoner
    p, r = _codex_refusal(tmp_path, providers.PROBE_SCHEMA, *messages)
    assert r.health.value == said and "billing" not in r.error and "payment" not in r.error
    assert providers.readiness(p)[0] == said
    # What the reasoner answers a release signer, which sends this question itself and trusts `health`.
    status, answer = reasoner.run({"codex": p}, {"provider": "codex", "prompt": "Reply with ok = true. This only checks that you can answer.", "timeout_s": 45, "max_turns": 1,
                                                 "schema": {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}})
    assert (status, answer["health"]) == (200, said)
    # Every other run is classified, and cools down, as before.
    if len(messages) == 1:
        assert _codex_refusal(tmp_path, {}, *messages)[1].health.value == "QUOTA_EXHAUSTED"
