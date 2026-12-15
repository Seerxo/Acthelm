#!/usr/bin/env python3
"""Read the release reviewer's exact answers from a copy of the findings log, offline.

For the founder and each enrolled operator, on their own machine, with their own audit key. Never on the server: the
audit private key must not reach it. Copy /var/lib/review-signer/findings.jsonl off the host first.

Each record is printed as JSON with its plaintext metadata and "answer": the reviewer's whole structured answer, also
for INVALID (never signed) ones; null when nothing was sealed. A record this key cannot open is reported and the exit
status is 1; its other fields are still printed. Standard library and openssl only.

Usage: read-review-findings.py LOG CERTIFICATE PRIVATE_KEY
"""
import json
import subprocess
import sys


def open_answer(cms: str, cert: str, key: str):
    r = subprocess.run(["openssl", "cms", "-decrypt", "-inform", "PEM", "-recip", cert, "-inkey", key],
                       input=cms.encode(), capture_output=True, timeout=60)
    # openssl can print unauthenticated bytes before it reports a bad tag: use its output only after success.
    if r.returncode != 0:
        raise ValueError("cannot be opened with this key, or was altered")
    return json.loads(r.stdout)


def main(log: str, cert: str, key: str) -> int:
    failed = 0
    with open(log, encoding="utf-8") as lines:
        for number, line in enumerate(lines, 1):
            entry = json.loads(line)
            cms = entry.pop("finding_claims_cms", None)
            try:
                entry["answer"] = open_answer(cms, cert, key) if cms else None
            except ValueError as error:
                failed = 1
                print(f"record {number}: {error}", file=sys.stderr)
            print(json.dumps(entry, indent=2, sort_keys=True))
    return failed


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
