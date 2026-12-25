"""Until the API can give a merge authorization, nothing can: the merge host is present, off, and has no authority to use."""
import re
from pathlib import Path

import yaml

from app import main

ROOT = Path(__file__).resolve().parents[1]


def test_no_route_and_no_code_gives_or_withdraws_a_merge_authorization():
    assert not [r.path for r in main.app.routes if re.search(r"/merge\b|main-watch", r.path)]
    source = {p.name: p.read_text() for p in (ROOT / "app").glob("*.py")}
    assert {n for n, s in source.items() if re.search(r"\b(issue_grant|revoke_grant|record_issued)\(", s)} == {"stage_c_merge_grant.py", "merge_authority.py"}


def test_only_the_merge_host_has_the_ledger_and_the_signing_key_and_it_is_not_started():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    for name in ("STAGE_C_MERGE_GRANT_KEY", "merge-authority"):
        assert [n for n, s in services.items() if name in repr(s)] == ["company-stage-c-merge"], name
    host = services["company-stage-c-merge"]
    assert host["profiles"] == ["stage-c-merge"] and host["environment"]["ENABLE_STAGE_C_MERGE_EXECUTOR"].endswith(":-false}")
