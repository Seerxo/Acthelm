"""requirements.txt keeps the OpenTelemetry API outside GHSA-mf5v-w3w3-f6cg's affected range (<= 1.45.1; patched in
1.45.2), as the only OpenTelemetry distribution, and every pin satisfies what that package and its sole consumer
declare: opentelemetry-api 1.45.2 needs typing-extensions>=4.5.0; fastapi 0.162.0 needs opentelemetry-api>=1.44.0
and typing-extensions>=4.8.0. Break caught: a pin back into the affected range, a second OpenTelemetry package pinned
at a mismatched version, or a typing-extensions pin below what they require."""
from pathlib import Path

from packaging.version import Version

PINS, MARKED, SEEN = {}, set(), []
for line in (Path(__file__).resolve().parents[1] / "requirements.txt").read_text().splitlines():
    spec, _, marker = line.split("#")[0].partition(";")
    if "==" in spec:
        name, version = spec.split("==")
        name = name.strip().lower().replace("_", "-")
        SEEN.append(name)
        if marker.strip():   # a conditional pin may not apply in production: never let it stand in for one
            MARKED.add(name)
        PINS[name] = Version(version.strip())


def test_each_package_is_pinned_once():
    """A second pin would silently replace the first here; pip would refuse or pick per marker."""
    assert len(SEEN) == len(set(SEEN)), sorted({n for n in SEEN if SEEN.count(n) > 1})


def test_opentelemetry_pin():
    assert [n for n in PINS if n.startswith("opentelemetry")] == ["opentelemetry-api"]
    assert not MARKED & {"opentelemetry-api", "fastapi", "typing-extensions"}   # unconditional, so they apply in production
    assert PINS["opentelemetry-api"] >= Version("1.45.2")            # first patched release of the advisory
    assert PINS["opentelemetry-api"] >= Version("1.44.0")            # fastapi 0.162.0's requirement
    assert PINS["fastapi"] == Version("0.162.0")                     # the requirement above is that release's
    assert PINS["typing-extensions"] >= Version("4.8.0")             # >= 4.5.0 (otel api) and >= 4.8.0 (fastapi)
