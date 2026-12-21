#!/usr/bin/env python3
"""Read the release reviewer's exact answers from a copy of the findings log, offline.

For the founder and each enrolled operator, on their own machine, with their own audit key. Never on the server: the
audit private key must not reach it. Copy /var/lib/review-signer/findings.jsonl off the host first.

Each record is printed as JSON with its plaintext metadata and "answer": the reviewer's whole structured answer, also
for INVALID (never signed) ones. A well-formed approval has a null answer: an invalid review always keeps one.

Trust model. A copy of the log is only as authentic as the channel it was copied over. This reader checks that each
record is internally consistent; it authenticates only what carries a founder signature:
  - a founder audit recovery record (SSH signature, --founder-key);
  - the V1 history prefix (founder-signed boundary).
Nothing in the log authenticates an APPROVE record, and a sealed answer proves confidentiality, not origin: anyone
holding a recipient certificate can seal one. An opened rejection is therefore checked against its own record
(verdict, fingerprint, finding count, kinds, reason codes, lines), but an edited copy can still turn a record into a
well-formed approval or drop records. The authenticated release decisions are the gateway ledger's signed
attestations: compare approvals with the ledger, and take the copy over a trusted channel.
Missing required evidence, failed sealing, malformed records and decryption failures are reported with exit status 1.
Readable metadata is still printed. This reader does not authenticate the entire log or detect every record deletion. Standard library and OpenSSL 3 or later only: the `openssl` macOS
ships is LibreSSL, which cannot open these records.

Usage: read-review-findings.py LOG PRIVATE_KEY

Historical V1 records require the boundary options together with --founder-key:
  --boundary --boundary-signature --release-sha --image-id --previous-container

A founder audit recovery record is accepted only if its SSH signature verifies against --founder-key (namespace
acthelm-review-audit-recovery-v1); without --founder-key it is reported as unverified (exit status 1).

The founder public key must be independently trusted.
Without the boundary options, only V2 records are accepted.
"""
import argparse
import hashlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit_boundary



V2_FIELDS = frozenset({
    "at", "reviewer", "verdict", "base", "sha",
    "nonce", "fingerprint", "packet_sha256",
    "findings", "model", "finding_locations",
    "finding_lines", "finding_reasons",
    "finding_claims_cms", "audit_recipient_sha256",
    "finding_count", "findings_truncated",
})


REASON_CODES = {
    "DEFECT": (
        "INCORRECT_BEHAVIOUR",
        "CONTROL_WEAKENED",
        "CREDENTIAL_EXPOSURE",
        "DATA_LOSS",
        "PRIVILEGE_ESCALATION",
        "EVIDENCE_INCONSISTENCY",
    ),
    "INSUFFICIENT_CONTEXT": (
        "CONTEXT_MISSING",
        "SECURITY_QUESTION_OPEN",
    ),
}


def is_hex(value, length):
    return (
        isinstance(value, str)
        and re.fullmatch(
            rf"[0-9a-f]{{{length}}}", value
        ) is not None
    )


def validate_v2(entry, cms):
    if set(entry) | {"finding_claims_cms"} != V2_FIELDS:
        raise ValueError("invalid V2 record fields")

    verdict = entry["verdict"]

    if verdict not in ("APPROVE", "REJECT", "INVALID"):
        raise ValueError("invalid verdict")

    for field in ("at", "reviewer"):
        value = entry[field]
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"invalid {field}")

    for field, length in (
        ("base", 40),
        ("sha", 40),
        ("fingerprint", 64),
    ):
        if not is_hex(entry[field], length):
            raise ValueError(f"invalid {field}")

    nonce = entry["nonce"]
    if (
        not isinstance(nonce, str)
        or re.fullmatch(r"[0-9a-f]{32,64}", nonce) is None
    ):
        raise ValueError("invalid nonce")

    packet_hash = entry["packet_sha256"]
    recipient = entry["audit_recipient_sha256"]
    model = entry["model"]

    if verdict == "INVALID":
        if packet_hash is not None or model is not None:
            raise ValueError("invalid unsigned metadata")
    else:
        if not is_hex(packet_hash, 64):
            raise ValueError("invalid packet_sha256")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("invalid model")

    if recipient is not None and not is_hex(recipient, 64):
        raise ValueError("invalid audit recipient digest")

    if (verdict != "INVALID" or cms is not None) and recipient is None:
        raise ValueError("missing audit recipient digest")

    count = entry["finding_count"]
    truncated = entry["findings_truncated"]

    if type(count) is not int or count < 0:
        raise ValueError("invalid finding count")

    if type(truncated) is not bool or truncated != (count > 50):
        raise ValueError("invalid truncation metadata")

    findings = entry["findings"]
    locations = entry["finding_locations"]
    lines = entry["finding_lines"]
    reasons = entry["finding_reasons"]

    for values in (findings, locations, lines, reasons):
        if not isinstance(values, list):
            raise ValueError("invalid finding metadata")

    if not all(
        isinstance(value, str) and value
        for value in findings + reasons
    ):
        raise ValueError("invalid finding codes")

    if verdict in ("APPROVE", "INVALID"):
        expected = (
            [] if verdict == "APPROVE"
            else ["invalid_review_output"]
        )
        if count or findings != expected or locations or lines or reasons:
            raise ValueError("inconsistent finding metadata")

        if verdict == "APPROVE" and cms is not None:
            raise ValueError("unexpected sealed approval")

    else:
        selected = min(count, 50)

        if count == 0 or cms is None:
            raise ValueError("missing required sealed answer")

        if not all(
            len(values) == selected
            for values in (findings, locations, lines, reasons)
        ):
            raise ValueError("inconsistent finding lengths")

        for kind, reason in zip(findings, reasons):
            if reason not in REASON_CODES.get(kind, ()):
                raise ValueError("invalid finding reason code")

        for location, line in zip(locations, lines):
            if location is None:
                if line is not None:
                    raise ValueError("invalid global finding location")
            elif (
                type(location) is not int or location < 0
                or type(line) is not int or line < 0
            ):
                raise ValueError("invalid finding location")


def valid_finding(f):
    """The per-finding rules release_gateway.valid_review_output applies before anything is signed: an allowlisted
    kind and reason code, a non-empty claim of at most 1000 characters, an integer line, and a global location (empty
    path) only for INSUFFICIENT_CONTEXT at line 0. Whether a path is in the diff needs the diff, so it is not checked."""
    return (isinstance(f, dict) and set(f) == {"kind", "reason_code", "path", "line", "claim"}
            and isinstance(f["kind"], str) and isinstance(f["reason_code"], str)
            and f["reason_code"] in REASON_CODES.get(f["kind"], ())
            and isinstance(f["path"], str) and type(f["line"]) is int and f["line"] >= 0
            and isinstance(f["claim"], str) and bool(f["claim"].strip()) and len(f["claim"]) <= 1000
            and (f["path"] != "" or (f["kind"] == "INSUFFICIENT_CONTEXT" and f["line"] == 0)))


def check_answer(entry, answer):
    """A sealed rejection is the answer its record describes; anything else is refused. An invalid review's answer is
    whatever the reviewer returned, so it has no structure to check."""
    if entry["verdict"] != "REJECT":
        return
    selected = answer.get("findings") if isinstance(answer, dict) else None
    ok = (isinstance(answer, dict) and set(answer) == {"verdict", "fingerprint", "findings"}
          and answer["verdict"] == "REJECT" and answer["fingerprint"] == entry["fingerprint"]
          and isinstance(selected, list) and len(selected) == entry["finding_count"]
          and all(valid_finding(f) for f in selected))
    if ok:
        head = selected[:50]
        ok = ([f["kind"] for f in head] == entry["findings"]
              and [f["reason_code"] for f in head] == entry["finding_reasons"]
              and all((loc is None) == (f["path"] == "") and (loc is None or f["line"] == line)
                      for f, loc, line in zip(head, entry["finding_locations"], entry["finding_lines"])))
    if not ok:
        raise ValueError("sealed answer does not match its record")


def open_answer(cms: str, key: str):
    # The key alone, no -recip: openssl then tries every recipient entry. With a certificate it picks one by issuer and
    # serial number, and two enrolled certificates may share those.
    r = subprocess.run(["openssl", "cms", "-decrypt", "-inform", "PEM", "-inkey", key],
                       input=cms.encode(), capture_output=True, timeout=60)
    # openssl can print unauthenticated bytes before it reports a bad tag: use its output only after success.
    if r.returncode != 0:
        detail = (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["no detail"])[-1]
        raise ValueError(f"cannot be opened with this key, or was altered (openssl: {detail})")
    return json.loads(r.stdout)


RECOVERY_NAMESPACE = "acthelm-review-audit-recovery-v1"


def main(log: str, key: str, *, trusted_boundary=None, founder_key=None) -> int:
    version = subprocess.run(["openssl", "version"], capture_output=True, text=True).stdout
    if not version.startswith("OpenSSL ") or int(version.split()[1].split(".")[0]) < 3:
        sys.exit(f"OpenSSL 3 or later is required; this openssl is {version.strip() or 'unknown'}")
    failed = 0
    data = Path(log).read_bytes()
    prefix_size = 0

    if trusted_boundary is not None:
        try:
            prefix_size = audit_boundary.verify_prefix(
                data, trusted_boundary
            )
        except (ValueError, TypeError, RecursionError) as error:
            print(f"audit boundary refused: {error}", file=sys.stderr)
            return 1

    offset = 0

    with io.BytesIO(data) as lines:
        for number, line in enumerate(lines, 1):
            offset += len(line)

            if not line.endswith(b"\n"):
                failed = 1
                print(
                    f"record {number}: incomplete record",
                    file=sys.stderr,
                )
                continue
            try:
                entry = audit_boundary.decode(line)
            except ValueError:
                failed = 1
                print(f"record {number}: not a JSON record", file=sys.stderr)
                continue
            if not isinstance(entry, dict):
                failed = 1
                print(f"record {number}: not a JSON object", file=sys.stderr)
                continue

            if offset <= prefix_size:
                entry = audit_boundary.validate_v1(entry)
                entry["answer"] = None
                entry["audit_format"] = "V1_LEGACY_UNSEALED"
                print(json.dumps(entry, indent=2, sort_keys=True))
                continue

            if "audit_recovery" in entry:
                # A founder recovery statement ending an audit failure. It acknowledges the failure; the records it
                # follows stay reported as they are. A copy of the log is not trusted: the statement must bind the
                # exact preceding bytes and carry the founder's signature.
                recovery = entry.get("audit_recovery")
                try:
                    statement = json.loads(recovery["statement"])
                    marker = statement.get("pending_marker_sha256", "") if isinstance(statement, dict) else ""
                    bound = (isinstance(statement, dict)
                             and set(statement) == {"action", "findings_log_sha256", "pending_marker_sha256"}
                             and statement["action"] == "resolve-audit-failure"
                             and statement["findings_log_sha256"]
                             == hashlib.sha256(data[:offset - len(line)]).hexdigest()
                             and (marker is None or (isinstance(marker, str) and len(marker) == 64
                                                     and all(c in "0123456789abcdef" for c in marker)))
                             and set(entry) == {"audit_recovery"} and set(recovery) == {"statement", "signature"})
                except (TypeError, KeyError, ValueError):
                    bound = False
                if not bound:
                    failed = 1
                    print(f"record {number}: audit recovery does not bind the preceding log", file=sys.stderr)
                elif founder_key is None:
                    failed = 1
                    print(f"record {number}: audit recovery signature not verified: --founder-key is required",
                          file=sys.stderr)
                elif not audit_boundary.verify_founder_signature(
                        recovery["statement"].encode(), recovery["signature"], founder_key, RECOVERY_NAMESPACE):
                    failed = 1
                    print(f"record {number}: audit recovery is not signed by the founder", file=sys.stderr)
                entry["answer"] = None
                print(json.dumps(entry, indent=2, sort_keys=True))
                continue

            present = "finding_claims_cms" in entry
            cms = entry.pop("finding_claims_cms", None)
            try:
                if "answer" in entry:
                    raise ValueError("unexpected plaintext answer")
                verdict = entry.get("verdict")
                findings = entry.get("findings", [])

                if not isinstance(findings, list):
                    raise ValueError("invalid findings metadata")

                if not present:
                    raise ValueError("missing sealed-answer field")

                if ("answer_not_sealed" in findings
                        or "answer_sha256" in entry
                        or "answer_bytes" in entry):
                    raise ValueError("incomplete audit evidence: answer not sealed")

                validate_v2(entry, cms)

                if cms is None:
                    if verdict == "APPROVE":
                        if findings or entry.get("finding_count") != 0:
                            raise ValueError("inconsistent approval metadata")
                    else:   # the signer seals every invalid answer, even an empty envelope
                        raise ValueError("missing required sealed answer")
                else:
                    if not isinstance(cms, str) or not cms.strip():
                        raise ValueError("invalid sealed-answer field")
                    answer = open_answer(cms, key)
                    check_answer(entry, answer)
                    entry["answer"] = answer

            except (ValueError, OSError, subprocess.TimeoutExpired) as error:
                failed = 1
                entry["answer"] = None
                print(f"record {number}: {error}", file=sys.stderr)
            entry.setdefault("answer", None)
            print(json.dumps(entry, indent=2, sort_keys=True))
    return failed


def cli():
    parser = argparse.ArgumentParser(
        description="Read offline review audit evidence."
    )

    parser.add_argument("log")
    parser.add_argument("private_key")
    parser.add_argument("--boundary", type=Path)
    parser.add_argument("--boundary-signature", type=Path)
    parser.add_argument("--founder-key", type=Path)
    parser.add_argument("--release-sha")
    parser.add_argument("--image-id")
    parser.add_argument("--previous-container")

    args = parser.parse_args()

    supplied = (
        args.boundary,
        args.boundary_signature,
        args.release_sha,
        args.image_id,
        args.previous_container,
    )

    if any(supplied) and not (all(supplied) and args.founder_key):
        parser.error(
            "all boundary authentication and transition "
            "identity arguments must be supplied together, with --founder-key"
        )

    boundary = None

    try:
        if all(supplied) and args.founder_key:
            boundary = audit_boundary.verify_authorization(
                args.boundary,
                args.boundary_signature,
                args.founder_key,
            )

            boundary = audit_boundary.verify_transition(
                boundary,
                args.release_sha,
                args.image_id,
                args.previous_container,
            )

        return main(
            args.log,
            args.private_key,
            trusted_boundary=boundary,
            founder_key=args.founder_key,
        )

    except (
        ValueError,
        OSError,
        TypeError,
        RecursionError,
        subprocess.SubprocessError,
    ) as error:
        print(f"audit reader refused: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(cli())
