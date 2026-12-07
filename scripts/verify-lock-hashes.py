#!/usr/bin/env python3
"""Check a lock the way the release gateway does: every pin hashed, every --hash a sha256 PyPI publishes for that
exact pinned release (app/release_gateway_service.provenance_evidence, one bounded PyPI JSON request per pin).

Usage: scripts/verify-lock-hashes.py [requirements.txt]
Exit 0: all published. Exit 1: a pin without a hash or a hash PyPI does not publish. Exit 2: PyPI unreachable or
its answer unusable (never a pass). Run it after regenerating the lock; the gateway repeats it for every release
that changes the lock or the Dockerfile.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import release_gateway as rg, release_gateway_service as svc  # noqa: E402


def main(argv: list[str], fetch=svc._pypi_fetch) -> int:
    path = argv[1] if len(argv) > 1 else "requirements.txt"
    try:
        with svc._hard_deadline(svc.PROVENANCE_BUDGET_S + 60):   # the gateway's own hard bound
            out = svc.provenance_evidence(Path(path).read_text(encoding="utf-8"), datetime.now(timezone.utc), fetch)
    except rg.Refused as refused:
        print(f"refused: {refused}")
        return 1
    except Exception as error:
        print(f"unverified: {type(error).__name__}: {error}")
        return 2
    print(f"pins checked: {out['pins']}; hashes checked: {out['hashes']}; problems: 0; "
          f"response_sha256: {out['response_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
