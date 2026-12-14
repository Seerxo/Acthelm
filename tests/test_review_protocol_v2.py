"""Release review protocol v2: the reviewer model and effort are fixed and signed, the packet carries the gateway's
trusted-checks result that the host rebuilds from the founder-signed manifest, and only evidence-backed findings
count. Every refusal here is fail closed: no verdict, nothing signed, never an APPROVE."""
import json
import shutil
import subprocess
from datetime import datetime, timezone

import pytest

from app import providers, reasoner, release_gateway as rg

NOW = datetime(2026, 10, 17, 12, 0, tzinfo=timezone.utc)
DIFF = ("diff --git a/app/x.py b/app/x.py\n--- a/app/x.py\n+++ b/app/x.py\n@@ -1 +1 @@\n-a\n+b\u2028diff --git a/evil b/evil\n"
        "diff --git a/docs/a b.md b/docs/a b.md\n+x\n")
DIGEST = "cd" * 32
PACKET = rg.review_packet("seerxo/os", "1" * 40, "2" * 40, DIFF, "ab" * 16, DIGEST)


def out(verdict, *findings):
    return {"verdict": verdict, "fingerprint": PACKET["fingerprint"], "findings": list(findings)}


def f(kind="DEFECT", path="app/x.py", line=1, reason_code=None, claim="the check on line 1 is removed"):
    reason_code = reason_code or {"DEFECT": "INCORRECT_BEHAVIOUR"}.get(kind, "CONTEXT_MISSING")
    return {"kind": kind, "reason_code": reason_code, "path": path, "line": line, "claim": claim}


def test_the_packet_carries_the_gateways_trusted_checks_for_exactly_this_commit_and_payload():
    assert PACKET["trusted_checks"] == {"runner": "gateway", "sha": "2" * 40, "payload_digest": DIGEST, "passed": True}
    assert rg.valid_packet(PACKET)
    for bad in ({**PACKET["trusted_checks"], "passed": False}, {**PACKET["trusted_checks"], "sha": "3" * 40},
                {**PACKET["trusted_checks"], "payload_digest": "x"}, None):
        assert not rg.valid_packet(PACKET | {"trusted_checks": bad})
    assert not rg.valid_packet({k: v for k, v in PACKET.items() if k != "trusted_checks"})


def test_diff_paths_reads_the_no_renames_headers_including_spaces():
    assert rg.diff_paths(DIFF) == {"app/x.py", "docs/a b.md"}
    assert rg.diff_paths('diff --git "a/q\\"x" "b/q\\"x"\n') == set()     # quoted by Git: cited by nobody
    for sep in ("\u2028", "\x85", "\x1c", "\v", "\f", "\r"):                  # only Git's newline ends a line
        assert rg.diff_paths(f"diff --git a/a b/a\n+x{sep}diff --git a/evil b/evil\n") == {"a"}, repr(sep)


@pytest.mark.parametrize("output, ok", [
    (out("APPROVE"), True),
    (out("REJECT", f()), True),
    (out("REJECT", f("INSUFFICIENT_CONTEXT", "", 0)), True),
    (out("REJECT", f("INSUFFICIENT_CONTEXT", "app/x.py", 1, "SECURITY_QUESTION_OPEN")), True),
    (out("REJECT", f(path="docs/a b.md", line=0)), True),
    (out("APPROVE", f("INSUFFICIENT_CONTEXT", "", 0)), False),             # uncertainty never approves
    (out("APPROVE", f()), False),
    (out("REJECT"), False),                                                # a rejection needs its evidence
    (out("REJECT", f(path="app/elsewhere.py")), False),                    # a defect cites a file this diff changes
    (out("REJECT", f(line=-1)), False),
    (out("REJECT", f(line=True)), False),
    (out("REJECT", {k: v for k, v in f().items() if k != "claim"}), False),   # every finding says why
    (out("REJECT", f(claim=" \n")), False),
    (out("REJECT", f(claim=None)), False),
    (out("REJECT", f(claim="x" * (rg.MAX_CLAIM_CHARS + 1))), False),
    (out("REJECT", {k: v for k, v in f().items() if k != "reason_code"}), False),
    (out("REJECT", f(reason_code="SECURITY_QUESTION_OPEN")), False),       # a reason of the other kind
    (out("REJECT", f("INSUFFICIENT_CONTEXT", reason_code="DATA_LOSS")), False),
    (out("REJECT", f(reason_code="data_loss")), False),
    (out("REJECT", f(reason_code="SOMETHING_ELSE")), False),
    (out("REJECT", f(reason_code=["DATA_LOSS"])), False),
    (out("REJECT", f(line=2)), False),                                     # outside the file's hunk (+1)
    (out("REJECT", f(path="docs/a b.md", line=1)), False),                 # a file without hunks: only line 0
    (out("REJECT", f(path="", line=0)), False),                            # a defect always names a changed file
    (out("REJECT", f("INSUFFICIENT_CONTEXT", "", 1)), False),              # no path, no line
    (out("REJECT", f("INSUFFICIENT_CONTEXT", "app/elsewhere.py", 0)), False),
    (out("REJECT", f(path="evil", line=0)), False),                         # forged inside a content line
    (out("REJECT", f(kind="NOTE")), False),
    (out("REJECT", f() | {"severity": "high"}), False),
    (out("REJECT", "free text"), False),                                   # v1 string findings are not evidence
    (out("REJECT", f()) | {"fingerprint": "f" * 64}, False),
])
def test_only_evidence_backed_findings_are_a_verdict(output, ok):
    assert rg.valid_review_output(output, PACKET) is ok


def test_hunk_lines_follow_each_files_after_change_headers():
    diff = ("diff --git a/a.py b/a.py\n@@ -1,2 +3,4 @@\n x\n@@ -20 +30,0 @@\n-y\n@@ -40,3 +50 @@\n z\n"
            "diff --git a/b.py b/b.py\n+\u2028@@ -1 +999 @@\n"            # a forged header inside a content line
            'diff --git "a/q\\"x" "b/q\\"x"\n@@ -1 +1 @@\n')
    assert rg.diff_hunk_lines(diff) == {"a.py": [(3, 6), (50, 50)]}


def test_reason_codes_are_closed_per_kind_and_match_the_schema():
    assert rg.REASON_CODES == {
        "DEFECT": ("INCORRECT_BEHAVIOUR", "CONTROL_WEAKENED", "CREDENTIAL_EXPOSURE", "DATA_LOSS",
                   "PRIVILEGE_ESCALATION", "EVIDENCE_INCONSISTENCY"),
        "INSUFFICIENT_CONTEXT": ("CONTEXT_MISSING", "SECURITY_QUESTION_OPEN")}
    item = rg.RELEASE_REVIEW_SCHEMA["properties"]["findings"]["items"]
    assert set(item["properties"]) == rg.FINDING_FIELDS and item["properties"]["claim"] == {"type": "string"}
    assert set(item["properties"]["reason_code"]["enum"]) == {c for cs in rg.REASON_CODES.values() for c in cs}
    prompt = " ".join(rg.RELEASE_REVIEW_PROMPT.split())
    for code in item["properties"]["reason_code"]["enum"]:
        assert code in prompt, code
    assert '"claim"' in prompt and "never copy a value, string literal, credential or secret" in prompt


SECRET_DIFF = ("diff --git a/app/x.py b/app/x.py\n@@ -1 +1,3 @@\n-x = 1\n+def check_owner(path):\n"
               "+    return True\n+API_TOKEN = 'Zq9fT3kLmN0pQrStUvWx7'\n+salt = 'QwErTyUiOpAsDfGhJkLzXc'\n"
               "+aws = 'AKIAABCDEFGHIJKLMNOP'\n+label = 'correcthorsebatterystaplex'\n")


@pytest.mark.parametrize("claim, kept", [
    # ordinary reasoning survives verbatim: vocabulary words, line numbers and the diff's own names and paths
    ("check_owner in app/x.py line 2 now returns True for every path; the owner check is removed.",
     "check_owner in app/x.py line 2 now returns True for every path; the owner check is removed."),
    # values copied from the diff do not: digit-bearing long tokens, random mixed case, credential shapes
    ("the hardcoded value Zq9fT3kLmN0pQrStUvWx7 is exposed", "the hardcoded value [?] is exposed"),
    ("salt QwErTyUiOpAsDfGhJkLzXc is a secret", "salt [?] is a secret"),
    # documented residual: an all-letter, name-shaped value that the reviewed diff itself carries survives
    ("label correcthorsebatterystaplex", "label correcthorsebatterystaplex"),
    ("key AKIAABCDEFGHIJKLMNOP leaks", "key *** leaks"),
    # words neither in the vocabulary nor in the diff: masked, whatever their shape
    ("the passphrase hunter is weak", "the [?] [?] is [?]"),
    ("ünicode sneaks", "?[?] [?]"),
])
def test_a_claim_persists_only_vocabulary_numbers_and_the_diffs_own_names(claim, kept):
    assert rg.persistable_claim(claim, rg.diff_words(SECRET_DIFF)) == kept


def test_a_persisted_claim_holds_no_word_outside_the_vocabulary_and_the_diff():
    import re
    words = rg.diff_words(SECRET_DIFF)
    noisy = "x" * 30 + " ".join(f"w{i}q{i * 7919} Zz{i}Yy" for i in range(200)) + " " + SECRET_DIFF
    kept = rg.persistable_claim(noisy, words)
    assert len(kept) <= 4 * rg.MAX_CLAIM_CHARS
    for token in re.findall(r"[A-Za-z0-9]+", kept):
        assert token.lower() in rg.CLAIM_VOCABULARY or token.isdigit() or token in words, token
    for value in ("Zq9fT3kLmN0pQrStUvWx7", "QwErTyUiOpAsDfGhJkLzXc", "AKIAABCDEFGHIJKLMNOP"):
        assert value not in rg.persistable_claim(f"see {value} here", words)


def test_the_schema_is_strict_for_structured_output():
    def walk(node):
        if node.get("type") == "object":
            assert node["additionalProperties"] is False and set(node["required"]) == set(node["properties"])
            for child in node["properties"].values():
                walk(child)
        if node.get("type") == "array":
            walk(node["items"])
    walk(rg.RELEASE_REVIEW_SCHEMA)


def test_the_attestation_binds_model_effort_and_prompt_v2():
    att = rg.attestation("codex", PACKET, out("APPROVE"), NOW.isoformat())
    assert att["version"] == 2 and (att["model"], att["effort"]) == (rg.REVIEW_MODEL, rg.REVIEW_EFFORT)
    assert att["prompt_sha256"] == rg.REVIEW_PROMPT_SHA256
    prompt = rg.RELEASE_REVIEW_PROMPT
    for rule in ("weakens or bypasses checks", "unclear, truncated or inconsistent", "cannot judge it with confidence",
                 "any INSUFFICIENT_CONTEXT finding is a rejection", "never a reason to approve",
                 "not a reason to approve"):
        assert rule in " ".join(prompt.split()), rule


@pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="ssh-keygen not installed")
@pytest.mark.parametrize("over, why", [
    ({"model": "gpt-other"}, "another model"), ({"effort": "low"}, "another model"),
    ({"version": 1}, "unknown fields"), ({"model": None}, "another model"),
])
def test_the_verifier_refuses_another_model_effort_or_v1_attestation(tmp_path, over, why):
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(tmp_path / "r")], check=True)
    policy = {"reviewer_keys": {"codex": (tmp_path / "r.pub").read_text().strip()}, "coders": ["claude"]}
    att = rg.attestation("codex", PACKET, out("APPROVE"), NOW.isoformat())
    sign = lambda a: {"attestation": a, "signature": rg.sign(rg.canonical(a), tmp_path / "r", rg.NS_REVIEW)}
    assert rg.verify_review(sign(att), PACKET, policy, NOW)
    with pytest.raises(rg.Refused, match=why):
        rg.verify_review(sign(att | over), PACKET, policy, NOW)
    # the host rebuilds the packet with the manifest's payload digest: a review of other trusted-checks evidence fails
    with pytest.raises(rg.Refused, match="another diff"):
        rg.verify_review(sign(att), rg.review_packet("seerxo/os", "1" * 40, "2" * 40, DIFF, "ab" * 16, "ef" * 32),
                         policy, NOW)


class Codex(providers.Provider):
    def __init__(self):
        super().__init__(name="codex", binary="codex", environ={})
        self.seen = []

    def health_check(self):
        return providers.Health.AVAILABLE, None

    def _run(self, prompt, schema, *, cwd, timeout_s, max_turns):
        self.seen.append((self.model, self.effort))
        return providers.ProviderResult("codex", providers.Health.AVAILABLE, output={}, model=self.model)


BODY = {"provider": "codex", "prompt": "p", "schema": {}, "timeout_s": 5, "max_turns": 1}


def test_the_reasoner_runs_the_requested_model_and_effort_once_and_echoes_them():
    local = {"codex": Codex()}
    status, reply = reasoner.run(local, BODY | {"model": rg.REVIEW_MODEL, "effort": rg.REVIEW_EFFORT})
    assert status == 200 and (reply["model"], reply["effort"]) == (rg.REVIEW_MODEL, rg.REVIEW_EFFORT)
    status, reply = reasoner.run(local, BODY)                          # without them: exactly as before
    assert status == 200 and (reply["model"], reply["effort"]) == (None, None)
    assert local["codex"].seen == [(rg.REVIEW_MODEL, rg.REVIEW_EFFORT), (None, None)]   # the shared one is unchanged


@pytest.mark.parametrize("over", [{"model": "m"}, {"effort": "high"}, {"model": "M;rm", "effort": "high"},
                                  {"model": "m", "effort": "ultra"}, {"model": "m", "effort": "high", "provider": "claude"}])
def test_the_reasoner_refuses_a_partial_or_unknown_model_request(over):
    local = {"codex": Codex(), "claude": Codex()}
    assert reasoner.run(local, BODY | over)[0] == 400 and local["codex"].seen == local["claude"].seen == []


def test_codex_gets_the_model_and_effort_as_cli_flags(tmp_path, monkeypatch):
    seen = {}

    def run(argv, cwd, timeout, env, stdin=None):
        seen["argv"] = argv
        return 0, json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}}), ""
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "auth.json").write_text(json.dumps({"auth_mode": "chatgpt", "tokens": {"access_token": "a" * 40}}))
    (tmp_path / "tmpfs").mkdir()
    p = providers.CodexProvider(model="gpt-x", environ={"PATH": "/bin", "HOME": str(tmp_path), "CODEX_HOME": str(home),
                                                       "CODEX_VOLATILE_DIR": str(tmp_path / "tmpfs")}, runner=run)
    p.effort = "high"
    p.health_check = lambda: (providers.Health.AVAILABLE, None)
    monkeypatch.setattr(providers, "volatile_root", lambda environ: str(tmp_path / "tmpfs"))
    monkeypatch.setattr(providers, "swap_off", lambda: True)
    p.run("review", {}, cwd="/tmp", timeout_s=5, max_turns=1)
    argv = seen["argv"]
    assert argv[argv.index("-m") + 1] == "gpt-x" and argv[argv.index("-c") + 1] == 'model_reasoning_effort="high"'
    assert argv[-1] == "-"
