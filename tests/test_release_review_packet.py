"""The review packet format: the "release" packet is unchanged byte for byte, and it is the only format (dependency
admission, with its "release+dependencies" packet, is deferred). Needs no ssh-keygen, so it also runs inside the gateway's offline checks container."""
import hashlib
import json

from app import release_gateway as rg

BASE, SHA, OTHER, NONCE = "1" * 40, "2" * 40, "3" * 40, "ab" * 16
DIFF = "diff --git a/requirements.txt b/requirements.txt\n+httpx==0.28.1\n"
LEGACY_PROMPT_SHA256 = "aaf8a27ef865c8063f6c4c2dd5c376b51cac1033b6894a5a5791c64900f77676"   # review protocol v2


def packet(diff=DIFF):
    return rg.review_packet("seerxo/os", BASE, SHA, diff, NONCE, payload_digest="cd" * 32)


# --------------------------------------------------------------------------- legacy format: unchanged

def test_the_legacy_packet_and_its_instructions_are_unchanged():
    p = packet()
    assert p == {"kind": "release", "repository": "seerxo/os", "base": BASE, "sha": SHA, "nonce": NONCE,
                 "fingerprint": hashlib.sha256(DIFF.encode()).hexdigest(), "diff": DIFF,
                 "trusted_checks": {"runner": "gateway", "sha": SHA, "payload_digest": "cd" * 32, "passed": True}}
    assert rg.valid_packet(p)
    assert rg.REVIEW_PROMPT_SHA256 == LEGACY_PROMPT_SHA256 == rg.review_prompt_sha256(p)
    assert rg.review_prompt(p) is rg.RELEASE_REVIEW_PROMPT
    att = rg.attestation("codex", p, {"verdict": "APPROVE", "fingerprint": p["fingerprint"]}, "t")
    assert att["prompt_sha256"] == LEGACY_PROMPT_SHA256


def test_the_legacy_reasoner_request_is_byte_identical_to_the_baseline_signers():
    p = packet()
    baseline = {"provider": "codex", "prompt": rg.RELEASE_REVIEW_PROMPT + json.dumps(p),
                "schema": rg.RELEASE_REVIEW_SCHEMA, "timeout_s": 900, "max_turns": 1,
                "model": "gpt-6.1-terra", "effort": "high"}
    assert json.dumps(rg.reasoner_request(p, "codex", 900)) == json.dumps(baseline)


def test_a_dependencies_key_is_never_a_packet():
    for value in (None, {}, {"sha": SHA}):
        assert not rg.valid_packet(packet() | {"dependencies": value})


def test_the_advertised_format_is_exactly_the_accepted_one():
    assert rg.PACKET_FORMATS == ["release"]
    assert rg.valid_packet(packet()) and not rg.valid_packet(packet() | {"kind": "release+dependencies"})


def test_the_diff_cap_holds():
    assert rg.valid_packet(packet("x" * rg.MAX_REVIEW_DIFF))
    assert not rg.valid_packet(packet("x" * (rg.MAX_REVIEW_DIFF + 1)))
