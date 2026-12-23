"""Repository-wide pytest guard (root conftest: applies to tests/ and evals/ alike).

Stage C checks run pytest with -rp, one `PASSED <node id>` line per test, into a launcher stdout bound of 1 MiB that
fails closed when it overflows. A parametrize value used as its own id (a 1 MiB string) once made every checks run
overflow, so collection refuses oversized ids here."""
import hashlib
import re

import pytest

MAX_NODE_ID = 8192                 # characters in one node id
MAX_PASSED_LINES = 640 * 1024      # bytes of all `PASSED <id>\n` lines: 5/8 of the launcher's stdout bound; a passing run
                                   # prints about 10 KB besides them (progress, warnings, summary)


AUTO_ID_MAX = 20                   # longer automatic parametrize ids are shortened (explicit ids= are untouched)


def pytest_make_parametrize_id(config, val, argname):
    """A long str, bytes or int VALUE used as its own id (a 70-digit number, a YAML document, a command line) becomes a short
    readable prefix plus 40 bits of the value's SHA-256: printable, and the same in every run because it depends on the
    value alone. Were two values of one test ever to share it, pytest numbers them in parameter order. The test and its
    assertions are unchanged; only the `PASSED <id>` evidence line gets shorter (the launcher keeps only its file part)."""
    if isinstance(val, (str, bytes, int)) and not isinstance(val, bool):
        text = val.decode("utf-8", "backslashreplace") if isinstance(val, bytes) else str(val)
        if len(text) > AUTO_ID_MAX:
            head = re.sub(r"[^A-Za-z0-9_.:@-]+", "_", text[:4])
            return f"{head}~{hashlib.sha256(text.encode('utf-8', 'surrogatepass')).hexdigest()[:10]}"
    return None


@pytest.hookimpl(trylast=True)     # after xdist and other plugins have finished rewriting node ids
def pytest_collection_modifyitems(config, items):
    if long := [item.nodeid[:80] for item in items if len(item.nodeid) > MAX_NODE_ID]:
        raise pytest.UsageError(f"test ids longer than {MAX_NODE_ID} chars (give parametrize ids=): {long[:3]}")
    total = sum(len(("PASSED " + item.nodeid + "\n").encode()) for item in items)
    if total > MAX_PASSED_LINES:
        raise pytest.UsageError(f"`PASSED <id>` lines total {total} bytes, over {MAX_PASSED_LINES}: shorten ids")
