"""The merge host only reads, is not started, and nothing gives a merge authorization."""
import re
from pathlib import Path

import yaml

from app import main

ROOT = Path(__file__).resolve().parents[1]


def test_no_route_and_no_code_gives_or_withdraws_a_merge_authorization():
    assert not [r.path for r in main.app.routes if re.search(r"/merge\b|main-watch", r.path)]
    assert not [p.name for p in (ROOT / "app").glob("*.py") if re.search(r"\bmerge_authority\.(record_issued|record_call|record)\(", p.read_text())]


def test_only_the_merge_host_has_the_ledger_and_it_is_not_started():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    assert [n for n, s in services.items() if "merge-authority" in repr(s)] == ["company-stage-c-merge"]
    assert not [n for n, s in services.items() if "GRANT_KEY" in repr(s)]
    host = services["company-stage-c-merge"]
    assert host["profiles"] == ["stage-c-merge"] and host["environment"]["ENABLE_STAGE_C_MERGE_EXECUTOR"].endswith(":-false}")
