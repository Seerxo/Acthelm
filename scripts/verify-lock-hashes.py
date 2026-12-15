#!/usr/bin/env python3
"""Check that a hash-pinned requirements lock names hashes published for each exact PyPI release."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import release_gateway as rg, release_gateway_service as svc  # noqa: E402


def main(argv: list[str], fetch=svc._pypi_fetch) -> int:
    path = argv[1] if len(argv) > 1 else "requirements.txt"
    try:
        result = svc.provenance_evidence(Path(path).read_text(encoding="utf-8"), datetime.now(timezone.utc), fetch)
    except rg.Refused as error:
        print(f"refused: {error}")
        return 1
    except Exception as error:
        print(f"unverified: {type(error).__name__}: {error}")
        return 2
    print(f"pins checked: {result['pins']}; hashes checked: {result['hashes']}; problems: 0; "
          f"response_sha256: {result['response_sha256']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
