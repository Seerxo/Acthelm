"""E10 dependency admission: a recipe-changing release ships only founder-prepared images whose measured api
inventory is exactly the lock; recipe-neutral releases are unchanged. Plus the pure provenance/OSV validators."""
import io
import tarfile
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app import release_gateway as rg, release_gateway_service as svc, release_host as host
from tests.test_dependency_inventory import _inventory_tar
from tests.test_release_gateway import (LOW, NOW, PARENT, SHA, STATE, _keys, bound, facts, keys,  # noqa: F401
                                        manifest, policy, refused, release, signed_review)

RECIPE = [*LOW, "requirements.txt"]
NEW_INPUTS = "ab" * 32
IMAGES = bound(SHA)
LOCK = "demo==1.0\nwinonly==2.0 ; sys_platform == 'win32'\n"
PACKAGES = [["demo", "1.0"], ["pip", "25.0.1"]]


def record(**over):
    return {"status": "ready", "inputs_digest": NEW_INPUTS, "images": IMAGES, "recipe": "founder",
            "installed": {"image": IMAGES["api"], "packages": PACKAGES}} | over


def recipe_release(keys, policy, *, rec=None, host_over=None, signer="founder", **m_over):
    m = manifest(approver=signer, changed_paths=RECIPE, images=IMAGES) | m_over
    host_facts = facts(changed_paths=RECIPE, inputs_digest=NEW_INPUTS, lock=LOCK,
                       build_record=record() if rec is None else rec) | (host_over or {})
    return release(keys, policy, m, signer, host=host_facts)


# --------------------------------------------------------------------------- recipe-neutral compatibility

def test_recipe_neutral_releases_need_no_inventory(keys, policy):
    assert release(keys, policy, manifest())["sha"] == SHA                       # gateway, running images
    neutral = {"status": "ready", "inputs_digest": NEW_INPUTS, "images": IMAGES}  # no recipe, no installed
    assert release(keys, policy, manifest(approver="founder", images=IMAGES), "founder",
                   host=facts(inputs_digest=NEW_INPUTS, build_record=neutral))["sha"] == SHA


# --------------------------------------------------------------------------- recipe-changing releases

def test_a_recipe_change_with_the_exact_measured_inventory_is_admitted(keys, policy):
    assert recipe_release(keys, policy)["sha"] == SHA


def _installed(**over):
    return {"image": IMAGES["api"], "packages": PACKAGES} | over


@pytest.mark.parametrize("rec,match", [
    (None, "images not prepared by this host"),                           # existing image binding refuses first
    ({"status": "building"}, "build record is not ready"),
    ({"inputs_digest": "ef" * 32}, "different image inputs"),
    ({"recipe": "auto"}, "founder prepared"),
    ({"recipe": None}, "founder prepared"),
    ({"installed_problem": "the api image inventory failed: boom"}, "inventory is missing: the api image"),
    ({"installed": None}, "measured package inventory"),
    ({"installed": _installed(extra=1)}, "measured package inventory"),
    ({"installed": _installed(image="api")}, "measured package inventory"),
    ({"installed": _installed(packages=[])}, "measured package inventory"),
    ({"installed": _installed(packages=[["pip", "25.0.1"], ["demo", "1.0"]])}, "measured package inventory"),
    ({"installed": _installed(packages=[["demo", "1.0"], ["demo", "1.1"]])}, "measured package inventory"),
    ({"installed": _installed(packages=[["Demo", "1.0"], ["pip", "25.0.1"]])}, "measured package inventory"),
    ({"installed": _installed(packages=[["demo", 1.0], ["pip", "25.0.1"]])}, "measured package inventory"),
    ({"installed": _installed(image=bound(PARENT)["api"])}, "not for the exact api image"),
    ({"images": {**IMAGES, "api": bound(PARENT)["api"]}}, "build record"),   # _check_images: record != manifest
    ({"installed": _installed(packages=[["demo", "1.1"], ["pip", "25.0.1"]])}, "does not install exactly the lock"),
    ({"installed": _installed(packages=[["pip", "25.0.1"]])}, "missing: demo"),
    ({"installed": _installed(packages=[*PACKAGES, ["winonly", "2.0"]])}, "not in the lock: winonly==2.0"),
])
def test_a_recipe_change_fails_closed_without_complete_matching_inventory(keys, policy, rec, match):
    refused(match, recipe_release, keys, policy, rec=record(**rec) if rec is not None else {"none": True})


def test_the_inventory_must_be_bound_to_the_api_image_the_manifest_names(keys, policy):
    other = {**IMAGES, "api": bound(PARENT)["api"]}
    rec = record(images=other, installed=_installed(image=other["api"]))
    refused("differ from the host's build record", recipe_release, keys, policy, rec=rec)  # existing image check
    # Even if a record and inventory agree with each other, both must name the manifest's api image.
    refused("not for the exact api image", rg._check_dependencies, manifest(images=IMAGES),
            facts(changed_paths=RECIPE, inputs_digest=NEW_INPUTS, lock=LOCK, build_record=rec))


@pytest.mark.parametrize("lock,match", [
    (None, "could not read requirements.txt"),
    ("demo>=1.0\n", "not an exact == pin"),
    ("\n", "empty"),
])
def test_an_unreadable_or_malformed_lock_fails_closed(keys, policy, lock, match):
    refused(match, recipe_release, keys, policy, host_over={"lock": lock})


def test_reusing_the_running_images_does_not_skip_dependency_admission(keys, policy):
    """requirements.in alone: inputs and images unchanged, so _check_images returns early; the gate still runs."""
    reuse = {"changed_paths": [*LOW, "requirements.in"], "inputs_digest": STATE["bound_inputs"], "lock": LOCK}
    m = manifest(approver="founder", changed_paths=reuse["changed_paths"])
    refused("ready build record", release, keys, policy, m, "founder", host=facts(**reuse, build_record=None))
    rec = record(inputs_digest=STATE["bound_inputs"], images=bound(PARENT),
                 installed={"image": bound(PARENT)["api"], "packages": PACKAGES})
    assert release(keys, policy, m, "founder", host=facts(**reuse, build_record=rec))["sha"] == SHA


def test_existing_signature_review_and_risk_checks_still_come_first(keys, policy):
    refused("founder-signed release is required", recipe_release, keys, policy, signer="gateway")
    refused("high-risk", recipe_release, keys, policy, signer="gateway",          # gateway can never ship a recipe
            images=STATE["bound_images"], host_over={"inputs_digest": STATE["bound_inputs"]})
    refused("not signed by the founder key", recipe_release, keys, policy, signer="agent",
            approver="founder")
    bad = signed_review(output={"verdict": "REJECT", "fingerprint": "x", "findings": []})
    refused("does not approve", recipe_release, keys, policy,
            evidence={"trusted_checks": manifest()["evidence"]["trusted_checks"], "review": bad})


# --------------------------------------------------------------------------- pure evidence validators (not wired)

HASHED = f"demo==1.0 --hash=sha256:{'a' * 64} \\\n  --hash=sha256:{'b' * 64}\n"


def provenance(**over):
    return {"source": "pypi.org", "queried_at": NOW.isoformat(), "response_sha256": "c" * 64, "pins": 1,
            "hashes": 2} | over


def test_provenance_evidence_must_be_fresh_complete_and_for_this_lock():
    rg.check_provenance_evidence(provenance(), HASHED, NOW)
    rg.check_provenance_evidence(svc.provenance_evidence(HASHED, NOW, lambda n, v: (
        b'{"info": {"name": "demo", "version": "1.0"}, "urls": [{"digests": {"sha256": "' + b"a" * 64
        + b'"}}, {"digests": {"sha256": "' + b"b" * 64 + b'"}}]}')), HASHED, NOW)    # the producer's own shape
    for bad, match in [(None, "missing"), (provenance(extra=1), "missing"), (provenance(source="evil"), "source"),
                       (provenance(response_sha256="x"), "source"), (provenance(pins=2), "every pin"),
                       (provenance(hashes=1), "every pin"), (provenance(pins=True, hashes=2), "every pin"),
                       (provenance(queried_at=(NOW - timedelta(days=2)).isoformat()), "stale"),
                       (provenance(queried_at=(NOW + timedelta(hours=1)).isoformat()), "future"),
                       (provenance(queried_at="2026-12-09T00:00:00"), "timezone")]:
        refused(match, rg.check_provenance_evidence, bad, HASHED, NOW)
    refused("without --hash", rg.check_provenance_evidence, provenance(), "demo==1.0\n", NOW)


def osv(**over):
    return {"source": "api.osv.dev", "queried_at": NOW.isoformat(), "response_sha256": "d" * 64,
            "vulnerable": {"demo==1.1": ["OSV-1"]}} | over


def test_osv_evidence_must_be_fresh_and_name_only_queried_versions():
    queries = rg.osv_queries([["demo", "1.0"]], [["demo", "1.1", ""]], [["demo", "1.0", "1.1"]])
    assert queries == [("demo", "1.0"), ("demo", "1.1")]
    assert rg.check_osv_evidence(osv(), queries, NOW) == {"demo==1.1": ["OSV-1"]}
    assert rg.check_osv_evidence(osv(vulnerable={}), queries, NOW) == {}
    for bad, match in [(None, "missing"), (osv(extra=1), "missing"), (osv(source="evil"), "source"),
                       (osv(vulnerable={"other==9": ["OSV-1"]}), "did not query"),
                       (osv(vulnerable={"demo==1.1": []}), "malformed"),
                       (osv(vulnerable={"demo==1.1": ["B", "A"]}), "malformed"),
                       (osv(vulnerable={"demo==1.1": ["bad id!"]}), "malformed"),
                       (osv(vulnerable=[]), "malformed"),
                       (osv(queried_at=(NOW - timedelta(days=2)).isoformat()), "stale")]:
        refused(match, rg.check_osv_evidence, bad, queries, NOW)


# --------------------------------------------------------------------------- bytecode refusal is preserved

def test_api_inventory_still_refuses_bytecode():
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as archive, tarfile.open(fileobj=io.BytesIO(_inventory_tar())) as src:
        for member in src.getmembers():
            archive.addfile(member, src.extractfile(member))
        info = tarfile.TarInfo("site-packages/__pycache__/demo.cpython-312.pyc")
        info.size = 4
        archive.addfile(info, io.BytesIO(b"\x00" * 4))

    class Proc:
        stdout, returncode = io.BytesIO(out.getvalue()), None
        def wait(self, timeout=None):
            self.returncode = 0
            return 0
        def poll(self):
            return self.returncode
        def kill(self):
            self.returncode = -9

    def docker(argv, **kwargs):
        return SimpleNamespace(returncode=0, stdout="c" * 64 if argv[1] == "create" else "")

    refused("bytecode", host.api_inventory, "sha256:" + "1" * 64, docker=docker, popen=lambda *a, **k: Proc())
