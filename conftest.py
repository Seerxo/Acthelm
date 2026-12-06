"""Repository-wide pytest guard (root conftest: applies to tests/ and evals/ alike).

Stage C checks run pytest with -rp, one `PASSED <node id>` line per test, into a launcher stdout bound of 1 MiB that
fails closed when it overflows. A parametrize value used as its own id (a 1 MiB string) once made every checks run
overflow, so collection refuses oversized ids here."""
import pytest
import hashlib
from copy import copy

MAX_NODE_ID = 8192                 # characters in one node id
MAX_PASSED_LINES = 512 * 1024      # bytes of all `PASSED <id>\n` lines: half the launcher's stdout bound


def compact_pass_id(nodeid):
    """Stable compact report identity; retain the exact test file."""
    path, sep, _ = nodeid.partition("::")

    if not sep:
        return nodeid

    digest = hashlib.sha256(nodeid.encode()).hexdigest()[:24]
    compact = f"{path}::test_case_{digest}"

    return compact if len(compact.encode()) < len(nodeid.encode()) else nodeid


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_terminal_summary(terminalreporter):
    """Compact only successful reports, never execution or failure IDs."""
    original = terminalreporter.stats.get("passed")

    if original is None:
        return (yield)

    reports = []

    for report in original:
        compact = copy(report)
        compact.nodeid = compact_pass_id(report.nodeid)
        reports.append(compact)

    terminalreporter.stats["passed"] = reports

    try:
        return (yield)
    finally:
        terminalreporter.stats["passed"] = original


@pytest.hookimpl(trylast=True)     # after xdist and other plugins have finished rewriting node ids
def pytest_collection_modifyitems(config, items):
    if long := [item.nodeid[:80] for item in items if len(item.nodeid) > MAX_NODE_ID]:
        raise pytest.UsageError(f"test ids longer than {MAX_NODE_ID} chars (give parametrize ids=): {long[:3]}")
    compact_ids = [compact_pass_id(item.nodeid) for item in items]

    if len(set(compact_ids)) != len(compact_ids):
        raise pytest.UsageError("duplicate compact test report identities")

    total = sum(
        len(("PASSED " + nodeid + "\n").encode())
        for nodeid in compact_ids
    )
    if total > MAX_PASSED_LINES:
        raise pytest.UsageError(f"`PASSED <id>` lines total {total} bytes, over {MAX_PASSED_LINES}: shorten ids")
