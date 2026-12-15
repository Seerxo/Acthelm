"""The reviewer request size bound: the /run body the signer would POST to company-reasoner is measured in bytes as
sent, and a packet whose body is over company-reasoner's limit is refused, never truncated. A diff within
MAX_REVIEW_DIFF characters can still exceed it once JSON-escaped twice (packet inside prompt, prompt inside body).
Needs no ssh-keygen, so it also runs inside the gateway's offline checks container."""
import itertools
import json

import pytest

from app import reasoner, release_gateway as rg, review_signer as rs
from tests.test_release_review_packet import BASE, NONCE, SHA, dependencies

LIMIT = rg.MAX_REASONER_BODY
# Bytes each character costs in the body: escaped once by json.dumps(packet), then again by json.dumps(body).
UNITS = {'"': 4, "\\": 4, "\t": 3, "\x00": 7, "é": 7, "€": 7, "😀": 14, "\udcff": 7}
ALL = "".join(UNITS)
FORMATS = {"release": None, "release+dependencies": dependencies()}


def packet(diff: str, deps=None) -> dict:
    return rg.review_packet("seerxo/os", BASE, SHA, diff, NONCE, deps, payload_digest="cd" * 32)


def size(p: dict) -> int:
    return rg.reasoner_request_size(p, rs.REVIEW_PROVIDER, rs.REVIEW_TIMEOUT_S)


def sized(target: int, unit: str, deps=None) -> dict:
    """A valid packet whose /run body is exactly `target` bytes: `unit` repeated, topped up with ASCII."""
    base = size(packet("", deps))
    per = size(packet(unit, deps)) - base
    k, r = divmod(target - base, per)
    p = packet(unit * k + "x" * r, deps)
    assert size(p) == target and rg.valid_packet(p)
    return p


def test_the_limit_is_company_reasoners_own():
    assert rg.MAX_REASONER_BODY == reasoner.MAX_BODY == 2_000_000


def test_each_unit_costs_what_the_double_escape_says():
    base = size(packet(""))
    for unit, cost in UNITS.items():
        assert size(packet(unit)) - base == cost, repr(unit)


@pytest.mark.parametrize("fmt", FORMATS, ids=itertools.count())
@pytest.mark.parametrize("unit", [ALL] + list(UNITS), ids=itertools.count())
def test_the_limit_is_exact_and_inclusive(fmt, unit):
    deps = FORMATS[fmt]
    at = sized(LIMIT, unit, deps)
    over = packet(at["diff"] + "x", deps)
    assert rg.reasoner_request_fits(at, rs.REVIEW_PROVIDER, rs.REVIEW_TIMEOUT_S)
    assert size(over) == LIMIT + 1 and rg.valid_packet(over)        # well-formed: only the size refuses it
    assert not rg.reasoner_request_fits(over, rs.REVIEW_PROVIDER, rs.REVIEW_TIMEOUT_S)
    assert over["diff"].startswith(at["diff"])                          # nothing was cut to make either fit


@pytest.mark.parametrize("fmt", FORMATS)
def test_a_diff_within_the_character_cap_can_still_be_too_large(fmt):
    p = packet("😀" * 150_000, FORMATS[fmt])
    assert len(p["diff"]) <= rg.MAX_REVIEW_DIFF and rg.valid_packet(p)
    assert size(p) > LIMIT and not rg.reasoner_request_fits(p, rs.REVIEW_PROVIDER, rs.REVIEW_TIMEOUT_S)


def test_the_measured_bytes_are_the_bytes_sent(monkeypatch):
    p = sized(LIMIT, ALL, dependencies())
    sent = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, n=-1):
            return b"{}"

    def urlopen(req, timeout):
        sent["data"], sent["length"] = req.data, len(req.data)
        return Response()

    monkeypatch.setattr(rs.urllib.request, "urlopen", urlopen)
    rs.reasoner_ask("http://reasoner")(rg.reasoner_request(p, rs.REVIEW_PROVIDER, rs.REVIEW_TIMEOUT_S))
    assert sent["length"] == LIMIT == size(p)
    assert sent["data"] == json.dumps(rg.reasoner_request(p, rs.REVIEW_PROVIDER, rs.REVIEW_TIMEOUT_S)).encode()
    assert sent["data"].isascii()


def test_the_legacy_body_bytes_are_unchanged():
    p = packet("diff --git a/x b/x\n+é\n")
    baseline = {"provider": "codex", "prompt": rg.RELEASE_REVIEW_PROMPT + json.dumps(p),
                "schema": rg.RELEASE_REVIEW_SCHEMA, "timeout_s": 900, "max_turns": 1,
                "model": "gpt-6.1-terra", "effort": "high"}
    assert rg.encode_reasoner_request(rg.reasoner_request(p, "codex", 900)) == json.dumps(baseline).encode()
