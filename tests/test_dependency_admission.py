"""E10 dependency admission: a recipe-changing release ships only founder-prepared images whose measured api
inventory is exactly the lock; recipe-neutral releases are unchanged. Plus the pure provenance/OSV validators."""
import itertools
import io
import json
import tarfile
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app import release_gateway as rg, release_gateway_service as svc, release_host as host
from tests.test_dependency_inventory import _inventory_tar
from tests.test_release_gateway import (LOW, NOW, PARENT, RUNNING_RECORD, SHA, STATE, _keys, bound,  # noqa: F401
                                        facts, keys, manifest, observed, policy, refused, release, scope_of, seed,
                                        signed_review, transact)

RECIPE = [*LOW, "requirements.txt"]
NEW_INPUTS = "ab" * 32
IMAGES = bound(SHA)
LOCK = f"demo==1.0 --hash=sha256:{'a' * 64}\nwinonly==2.0 ; sys_platform == 'win32' --hash=sha256:{'b' * 64}\n"
PREVIOUS = "demo==0.9\n"                         # the running release's lock: the baseline's is not hash-pinned
PACKAGES = [["demo", "1.0"], ["pip", "25.0.1"]]
INSTALL = ("status", "recipe", "attempt", "built_at", "built_from_sha")


def measured(osv_over=None, provenance_over=None):
    """The gateway's own network answers, the only dependency evidence the manifest carries."""
    return {"osv": {"source": "api.osv.dev", "queried_at": NOW.isoformat(), "response_sha256": "d" * 64,
                    "vulnerable": {}} | (osv_over or {}),
            "provenance": {"source": "pypi.org", "queried_at": NOW.isoformat(), "response_sha256": "c" * 64,
                           "pins": 2, "hashes": 2} | (provenance_over or {})}


def record(**over):
    return {"status": "ready", "inputs_digest": NEW_INPUTS, "images": IMAGES, "recipe": "founder", "attempt": 1,
            "built_at": NOW.isoformat(), "built_from_sha": SHA,
            "installed": {"image": IMAGES["api"], "packages": PACKAGES}} | over


def dependencies(rec, inputs=NEW_INPUTS, measurements=None):
    """The packet's "dependencies" written out by hand (not by rg): the host's rebuild must equal it exactly."""
    return {"sha": SHA, "inputs_digest": inputs, "install": {k: rec.get(k) for k in INSTALL},
            "installed": rec.get("installed"), "pins": [["demo", "1.0", ""], ["winonly", "2.0", "sys_platform == 'win32'"]],
            "pins_changed": [["demo", "0.9", "1.0"], ["winonly", None, "2.0 ; sys_platform == 'win32'"]],
            **(measurements or measured())}


def evidence(rec, inputs=NEW_INPUTS, measurements=None, **review):
    """Trusted checks, the gateway's measurements and a review of the dependency packet built from them."""
    measurements = measurements or measured()
    return {"trusted_checks": manifest()["evidence"]["trusted_checks"], "dependency_measurements": measurements,
            "review": signed_review(dependencies=dependencies(rec, inputs, measurements), **review)}


def recipe_release(keys, policy, *, rec=None, host_over=None, signer="founder", **m_over):
    built = record() if rec is None else rec
    m = manifest(approver=signer, changed_paths=RECIPE, images=IMAGES, evidence=evidence(built)) | m_over
    host_facts = facts(changed_paths=RECIPE, inputs_digest=NEW_INPUTS, lock=LOCK, previous_lock=PREVIOUS,
                       build_record=built) | (host_over or {})
    return release(keys, policy, m, signer, host=host_facts)


# --------------------------------------------------------------------------- E12: every release, new or reused images

NEUTRAL_LOCK = "demo==1.0\n"                     # what record()'s PACKAGES install, without a recipe change
REUSED = [  # (record override, refusal) for the running images' own record, as a gateway release reuses them
    ({}, None),                                                            # measured for PARENT: never restamped
    ({"installed": None}, "measured package inventory"),
    ({"installed_problem": "boom"}, "inventory is missing"),
    ({"recipe": "auto"}, "founder prepared"),
    ({"status": "failed"}, "ready build record"),
    ({"images": IMAGES}, "not for the exact api image"),                   # re-prepared to other images since
    ({"installed": {"image": IMAGES["api"], "packages": PACKAGES}}, "not for the exact api image"),
]
NEW = [  # (record override, refusal) for new images a recipe-neutral founder release names
    ({}, None),
    ({"built_from_sha": PARENT}, None),                                    # same inputs, honest provenance kept
    ({"installed": None}, "measured package inventory"),
    ({"installed_problem": "boom"}, "inventory is missing"),
    ({"installed": {"image": IMAGES["api"], "packages": [["demo", "1.1"], ["pip", "25.0.1"]]}},
     "does not install exactly the lock"),
]


@pytest.mark.parametrize("over,match", REUSED, ids=itertools.count())
def test_reused_images(keys, policy, over, match):
    host = facts(build_record={**RUNNING_RECORD, **over})
    if match:
        refused(match, release, keys, policy, manifest(), host=host)
    else:
        assert release(keys, policy, manifest(), host=host)["sha"] == SHA


@pytest.mark.parametrize("over,match", NEW, ids=itertools.count())
def test_new_images(keys, policy, over, match):
    host = facts(inputs_digest=NEW_INPUTS, lock=NEUTRAL_LOCK, build_record=record(**over))
    m = manifest(approver="founder", images=IMAGES)
    if match:
        refused(match, release, keys, policy, m, "founder", host=host)
    else:
        assert release(keys, policy, m, "founder", host=host)["sha"] == SHA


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
], ids=itertools.count())
def test_recipe_change_no_inventory_closed(keys, policy, rec, match):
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
], ids=["unreadable", "not-pinned", "empty"])
def test_an_unreadable_or_malformed_lock_fails_closed(keys, policy, lock, match):
    refused(match, recipe_release, keys, policy, host_over={"lock": lock})


def test_reusing_the_running_images_does_not_skip_dependency_admission(keys, policy):
    """requirements.in alone: inputs and images unchanged, so _check_images returns early; the gate still runs. A
    record restamped as built from this commit for the running images is the misleading reuse: refused, as is an
    honest one (built_from_sha PARENT), whose packet could not be of this commit's build."""
    reuse = {"changed_paths": [*LOW, "requirements.in"], "inputs_digest": STATE["bound_inputs"], "lock": LOCK,
             "previous_lock": PREVIOUS}
    rec = record(inputs_digest=STATE["bound_inputs"], images=bound(PARENT),
                 installed={"image": bound(PARENT)["api"], "packages": PACKAGES})
    m = manifest(approver="founder", changed_paths=reuse["changed_paths"],
                 evidence=evidence(rec, STATE["bound_inputs"]))
    refused("ready build record", release, keys, policy, m, "founder", host=facts(**reuse, build_record=None))
    for built in (rec, {**rec, "built_from_sha": PARENT}):
        refused("leaves the image inputs unchanged", release, keys, policy, m, "founder",
                host=facts(**reuse, build_record=built))
    assert recipe_release(keys, policy)["sha"] == SHA          # a recipe change with its own new images still passes


def test_existing_signature_review_and_risk_checks_still_come_first(keys, policy):
    refused("founder-signed release is required", recipe_release, keys, policy, signer="gateway")
    refused("high-risk", recipe_release, keys, policy, signer="gateway",          # gateway can never ship a recipe
            images=STATE["bound_images"], host_over={"inputs_digest": STATE["bound_inputs"]})
    refused("not signed by the founder key", recipe_release, keys, policy, signer="agent",
            approver="founder")
    refused("does not approve", recipe_release, keys, policy,
            evidence=evidence(record(), output={"verdict": "REJECT", "fingerprint": "x", "findings": []}))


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


# --------------------------------------------------------------------------- V1 integration: the rebuilt packet

def test_a_legacy_review_cannot_stand_in_for_a_recipe_change(keys, policy):
    legacy = {"trusted_checks": manifest()["evidence"]["trusted_checks"], "dependency_measurements": measured(),
              "review": signed_review()}
    refused("review is about another diff", recipe_release, keys, policy, evidence=legacy)
    # The packet's own instructions are signed in: a dependency packet reviewed with the legacy prompt is refused.
    deps = dependencies(record())
    legacy_prompt = evidence(record(), att_over={"prompt_sha256": rg.REVIEW_PROMPT_SHA256})
    refused("review used other instructions", recipe_release, keys, policy,
            evidence=legacy_prompt)
    assert rg.review_prompt_sha256(rg.review_packet("seerxo/os", PARENT, SHA, "", "ab" * 16, deps, payload_digest="cd" * 32)) \
        != rg.REVIEW_PROMPT_SHA256


@pytest.mark.parametrize("host_over,match", [
    ({"previous_lock": "demo==0.8\n"}, "review is about another diff"),            # pins_changed is the host's own
    ({"inputs_digest": "ce" * 32, "build_record": record(inputs_digest="ce" * 32)}, "review is about another diff"),
    ({"lock": "demo==1.0\nwinonly==2.0 ; sys_platform == 'win32'\n"}, "without --hash"),
    ({"build_record": record(built_from_sha=PARENT)}, "prepared for another commit"),
    ({"build_record": record(attempt=2)}, "review is about another diff"),           # install copied from the record
], ids=["prev-lock", "inputs", "no-hash", "other-sha", "attempt"])
def test_the_host_rebuilds_every_dependency_fact_itself(keys, policy, host_over, match):
    refused(match, recipe_release, keys, policy, host_over=host_over)


@pytest.mark.parametrize("unreadable", [True, False], ids=["none", "absent"])
def test_missing_previous_lock_fact_refuses(unreadable):
    # _lock_text gives None for an unreadable or oversized running lock: refused, never read as an empty lock.
    host = facts(changed_paths=RECIPE, inputs_digest=NEW_INPUTS, lock=LOCK, build_record=record())
    if unreadable:
        host["previous_lock"] = None
    else:
        host.pop("previous_lock", None)
    m = manifest(changed_paths=RECIPE, images=IMAGES, evidence=evidence(record()))
    refused("running release's requirements.txt", rg._dependency_packet, m, host, NOW)
    refused("running release's requirements.txt", rg.observation_scope, record()["installed"], NEW_INPUTS, LOCK,
            host.get("previous_lock"))


@pytest.mark.parametrize("measurements,match", [
    ({}, "PyPI provenance and OSV evidence"),
    ({"osv": measured()["osv"]}, "PyPI provenance and OSV evidence"),
    (measured(provenance_over={"hashes": 3}), "every pin and hash"),
    (measured(provenance_over={"queried_at": (NOW - timedelta(days=2)).isoformat()}), "stale"),
    (measured(osv_over={"vulnerable": {"evil==1": ["X-1"]}}), "did not query"),
    (measured(osv_over={"source": "elsewhere"}), "another source"),
], ids=["empty", "osv-only", "hash-count", "stale", "unqueried", "other-src"])
def test_the_gateways_measurements_are_checked_against_the_hosts_lock_and_inventory(keys, policy, measurements,
                                                                                     match):
    ev = evidence(record()) | {"dependency_measurements": measurements}
    refused(match, recipe_release, keys, policy, evidence=ev)


def test_known_vulnerabilities_use_the_measured_inventory_not_changed_from_versions(keys, policy):
    rec = record()
    m = manifest(changed_paths=RECIPE, images=IMAGES,
                 evidence=evidence(rec, measurements=measured(osv_over={"vulnerable": {"demo==0.9": ["OSV-old"]}})))
    host_facts = facts(changed_paths=RECIPE, inputs_digest=NEW_INPUTS, lock=LOCK, previous_lock=PREVIOUS,
                       build_record=rec)
    rg.check_known_vulnerabilities(m, host_facts, {"winonly==2.0": ["OSV-w"]})       # neither is installed
    refused(r"demo==1.0 \(OSV-now\)", rg.check_known_vulnerabilities, m, host_facts, {"demo==1.0": ["OSV-now"]})
    refused(r"demo==1.0 \(OSV-z\)", rg.check_known_vulnerabilities, m, host_facts, {"demo==1.0.0": ["OSV-z"]})
    m["evidence"]["dependency_measurements"]["osv"]["vulnerable"] = {"pip==25.0.1": ["OSV-pip"]}
    refused(r"pip==25.0.1 \(OSV-pip\)", rg.check_known_vulnerabilities, m, host_facts, None)


def test_version_spelling_blocked():
    """An advisory under another spelling of the same release still blocks it; another release does not."""
    same = rg._same_release
    assert same("Demo_x==1.0") == same("demo-x==1.0.0") == same("demo.x==v1") and same("a==1.0RC1") == same("a==1-rc.1")
    assert same("a==1.0c1") == same("a==1rc1") and same("a==1.0") != same("a==1.0.1") and same("a==10") != same("a==1")
    assert same("a==1.0") != same("a==1.0.post1") and same("a==1.0") != same("b==1.0")
    assert same("a==1.0-1") == same("a==1.0.post1") == same("a==1-r1") == same("a==1.0.rev.1") != same("a==11")
    assert same("a==1.0.post") == same("a==1.0-post0") and same("a==1.0dev") == same("a==1.0.dev0")
    assert same("a==1.0rc") == same("a==1rc0") and same("a==1.0+Local_1") == same("a==1+local.1")
    assert same("a==1.0-1") != same("a==1.0") and same("a==1.0.post1") != same("a==1.0.post2")
    assert len({same(f"a=={v}") for v in ("1", "1a1", "1b1", "1rc1", "1.post1", "1.dev1", "1+l", "1.0.1", "11")}) == 9
    assert same("a==1!1.0") == same("a==01!1.0.0") != same("a==1.0") == same("a==0!1") and same("a==2!1") != same("a==1!1")


@pytest.mark.parametrize(
    "host_facts",
    [
        {"changed_paths": []},
        {"changed_paths": [], "lock": None},
        {"changed_paths": [], "lock": ""},
        {"changed_paths": [], "lock": " \n"},
    ],
    ids=["missing", "null", "empty", "blank"],
)
def test_missing_dependency_lock_fails_closed(host_facts):
    with pytest.raises(rg.Refused, match="dependency lock"):
        rg.check_known_vulnerabilities(
            {"evidence": {}}, host_facts, {}
        )


# --------------------------------------------------------------------------- E12: the observation is the host's scope

def _new_images_host():
    return facts(inputs_digest=NEW_INPUTS, lock=NEUTRAL_LOCK, build_record=record())


@pytest.mark.parametrize("scope_over,host", [
    ({"image": IMAGES["api"]}, None),                       # another api image than the one the release starts
    ({"inputs_digest": NEW_INPUTS}, None),                  # other build inputs
    ({"queries_sha256": "9" * 64}, None),                   # another query list
    ({}, facts(previous_lock="fixture-dependency==0.9\n")),  # the host's own pins_changed adds a replaced version
    ({}, "new"),                                            # observed the running image; the release starts new ones
], ids=itertools.count())
def test_observation_scope(keys, tmp_path, scope_over, host):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    m = manifest(approver="founder", images=IMAGES) if host == "new" else manifest()
    host = _new_images_host() if host == "new" else host or facts()
    m["evidence"]["dependencies"] = observed(keys, ledger, SHA, scope=scope_of(facts()) | scope_over)
    refused("does not cover this release's measured api image", transact, keys, ledger, m,
            "founder" if m["approver"] == "founder" else "gateway", host=host)
    assert "pending" not in json.loads(ledger.read_text())


def test_new_images_observed_in_scope(keys, tmp_path):
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    m = manifest(approver="founder", images=IMAGES)
    m["evidence"]["dependencies"] = observed(keys, ledger, SHA, scope=scope_of(_new_images_host()))
    assert transact(keys, ledger, m, "founder", host=_new_images_host())["sha"] == SHA


def test_unscoped_receipt(keys, tmp_path, monkeypatch):
    """An acknowledgement in the earlier (pre-scope) shape stays readable history but never authorizes a release."""
    ledger = tmp_path / "ledger.json"
    seed(ledger, STATE)
    append = rg._append_history
    with monkeypatch.context() as patch:
        patch.setattr(rg, "_append_history", lambda path, event: append(path, {
            k: v for k, v in event.items() if k not in rg.OBSERVATION_SCOPE_FIELDS}))
        old = observed(keys, ledger, SHA)
    assert "queried_at" in rg.observation_imports(ledger)[0] and "image" not in rg.observation_imports(ledger)[0]
    m = manifest()
    m["evidence"]["dependencies"] = old
    refused("no matching host acknowledgement", transact, keys, ledger, m)
    m["evidence"]["dependencies"] = observed(keys, ledger, SHA)              # a fresh scoped one: admitted
    assert transact(keys, ledger, m)["sha"] == SHA
