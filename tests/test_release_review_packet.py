"""Review packet formats (E09b): the legacy "release" packet is unchanged byte for byte, and a "release+dependencies"
packet is accepted only with strictly shaped dependency evidence bound to its own commit, never another release's.
Needs no ssh-keygen, so it also runs inside the gateway's offline checks container."""
import itertools
import copy
import hashlib
import json

import pytest

from app import release_gateway as rg

BASE, SHA, OTHER, NONCE = "1" * 40, "2" * 40, "3" * 40, "ab" * 16
DIFF = "diff --git a/requirements.txt b/requirements.txt\n+httpx==0.28.1\n"
LEGACY_PROMPT_SHA256 = "25f6348acc0ef9097d8f9be25868f9c81e11ba3d530e909429d4bd67f3b1b9fe"   # review protocol v2
DEPENDENCY_PROMPT_SHA256 = "81862b5d899cc3b88666c1f41cc3120473c204b24462a9fab6ebbad68c3d46dd"   # reference contract


def dependencies(sha=SHA, **over):
    """Evidence shaped as the gateway assembles it; osv/provenance exactly as Evidence Core's osv_evidence and
    provenance_evidence return them."""
    return {"sha": sha, "inputs_digest": "a" * 64,
            "install": {"status": "ready", "recipe": "auto", "attempt": 1, "built_at": "2026-12-09T10:00:00+00:00",
                        "built_from_sha": sha},
            "installed": {"image": "sha256:" + "b" * 64, "packages": [["httpx", "0.28.1"], ["pip", "25.0.1"]]},
            "pins": [["httpx", "0.28.1", ""]], "pins_changed": [["httpx", None, "0.28.1"]],
            "osv": {"source": "api.osv.dev", "queried_at": "2026-12-09T10:05:00+00:00", "response_sha256": "c" * 64,
                    "vulnerable": {}},
            "provenance": {"source": "pypi.org", "queried_at": "2026-12-09T10:05:00+00:00",
                           "response_sha256": "d" * 64, "pins": 1, "hashes": 2}} | over


def packet(deps=None, diff=DIFF):
    return rg.review_packet("seerxo/os", BASE, SHA, diff, NONCE, deps, payload_digest="cd" * 32)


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


def test_a_null_dependencies_key_is_neither_format():
    assert not rg.valid_packet(packet() | {"dependencies": None})


# --------------------------------------------------------------------------- dependency format

def test_a_dependency_packet_is_reviewed_with_the_dependency_instructions():
    p = packet(dependencies())
    assert rg.valid_packet(p) and set(p) == rg.PACKET_FIELDS | {"dependencies"}
    assert rg.review_prompt(p) == rg.RELEASE_REVIEW_PROMPT + rg.DEPENDENCY_REVIEW_PARAGRAPH
    assert rg.review_prompt_sha256(p) == DEPENDENCY_PROMPT_SHA256 != LEGACY_PROMPT_SHA256
    body = rg.reasoner_request(p, "codex", 900)
    assert body["prompt"] == rg.DEPENDENCY_REVIEW_PROMPT + json.dumps(p) and body["max_turns"] == 1


def test_a_locked_pip_upgrade_is_stated_to_the_reviewer():
    deps = dependencies(pins=[["httpx", "0.28.1", ""], ["pip", rg.APPROVED_PIP_UPGRADE, ""]])
    prompt = rg.review_prompt(packet(deps))
    assert "including the explicitly hash-locked pip 26.3;" in prompt and "plus pip 25.0.1" not in prompt
    assert rg.review_prompt_sha256(packet(deps)) not in (DEPENDENCY_PROMPT_SHA256, LEGACY_PROMPT_SHA256)


def test_the_advertised_formats_are_exactly_the_accepted_ones():
    assert rg.PACKET_FORMATS == ["release", "release+dependencies"]
    assert rg.valid_packet(packet()) and rg.valid_packet(packet(dependencies()))


def _without(key):
    d = dependencies()
    del d[key]
    return d


def _nested(path, value):
    d = copy.deepcopy(dependencies())
    *parents, last = path
    target = d
    for p in parents:
        target = target[p]
    target[last] = value
    return d


INVALID = {
    "historical_source": dependencies(historical_source={"sha": OTHER, "digest": "e" * 64, "osv_reused": False}),
    "another_commit": dependencies(sha=OTHER),
    "built_from_another_release": _nested(("install", "built_from_sha"), OTHER),
    "not_ready": _nested(("install", "status"), "building"),
    "unknown_recipe": _nested(("install", "recipe"), "agent"),
    "attempt_bool": _nested(("install", "attempt"), True),
    "attempt_zero": _nested(("install", "attempt"), 0),
    "naive_built_at": _nested(("install", "built_at"), "2026-12-09T10:00:00"),
    "extra_install_key": _nested(("install", "note"), "x"),
    "missing_osv": _without("osv"),
    "unknown_key": dependencies(extra=1),
    "bad_inputs_digest": dependencies(inputs_digest="A" * 64),
    "bad_image": _nested(("installed", "image"), "sha256:xyz"),
    "duplicate_package": _nested(("installed", "packages"), [["httpx", "0.28.1"], ["httpx", "0.28.2"]]),
    "empty_version": _nested(("installed", "packages"), [["httpx", ""]]),
    "no_pins": dependencies(pins=[]),
    "pin_row_width": dependencies(pins=[["httpx", "0.28.1"]]),
    "pins_changed_shape": dependencies(pins_changed=[["httpx", 1, "0.28.1"]]),
    "osv_source": _nested(("osv", "source"), "example.com"),
    "osv_no_ids": _nested(("osv", "vulnerable"), {"httpx==0.28.1": []}),
    "osv_unparsed_time": _nested(("osv", "queried_at"), "yesterday"),
    "provenance_source": _nested(("provenance", "source"), "mirror"),
    "provenance_zero_pins": _nested(("provenance", "pins"), 0),
    "fewer_hashes_than_pins": _nested(("provenance", "hashes"), 0),
    "provenance_digest": _nested(("provenance", "response_sha256"), "short"),
    "too_large": dependencies(pins=[[f"p{i}", "1.0", "x" * 64] for i in range(4000)]),
    "not_an_object": ["sha", SHA],
}


@pytest.mark.parametrize("name", sorted(INVALID), ids=itertools.count())
def test_malformed_dep_evidence_not_a_packet(name):
    assert not rg.valid_dependencies(INVALID[name], SHA)
    assert not rg.valid_packet(packet() | {"dependencies": INVALID[name]})


def test_the_diff_cap_holds_for_dependency_packets_too():
    assert rg.valid_packet(packet(dependencies(), "x" * rg.MAX_REVIEW_DIFF))
    assert not rg.valid_packet(packet(dependencies(), "x" * (rg.MAX_REVIEW_DIFF + 1)))


def test_a_dependency_packet_must_be_exactly_as_review_packet_builds_it():
    p = packet(dependencies())
    assert not rg.valid_packet(p | {"fingerprint": "0" * 64})
    assert not rg.valid_packet(p | {"kind": "release+dependencies"})
