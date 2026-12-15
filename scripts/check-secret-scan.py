"""Keep the secret scan fail closed while exempting one historical synthetic test URI."""
import hashlib
import json
import sys
from pathlib import Path


def accepted(result):
    git = result.get("SourceMetadata", {}).get("Data", {}).get("Git", {})
    raw = result.get("Raw")
    return (
        result.get("DetectorName") == "URI"
        and result.get("Verified") is False
        and git.get("commit") == "1b999121e97787e99e1a1d004ea10af0c531a913"
        and git.get("file") == "tests/test_review_signer.py"
        and git.get("line") == 428
        and isinstance(raw, str)
        and hashlib.sha256(raw.encode()).hexdigest()
        == "d416ce6367cacdeae2e65cd58f82b95b5c89822fed349a456746170e7694c23f"
    )


def check(path, status):
    if status not in (0, 183):
        return False
    try:
        findings = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return False
    if status == 183 and not findings:
        return False
    return all(accepted(result) for result in findings)


if __name__ == "__main__":
    ok = check(Path(sys.argv[1]), int(sys.argv[2]))
    print("SECRET SCAN PASS" if ok else "SECRET SCAN FAIL")
    raise SystemExit(0 if ok else 1)
