#!/usr/bin/env python3
"""Check that every --hash in requirements.txt is a sha256 PyPI itself publishes for that exact pinned release.

Usage: scripts/verify-lock-hashes.py [requirements.txt]

For each `name==version` pin it fetches https://pypi.org/pypi/<name>/<version>/json (stdlib, one request per pin,
bounded in time and size) and requires every lock hash to be one of the release's published `digests.sha256`, and
at least one hash per pin. Prints one line per problem and a summary; exits 0 only when nothing is wrong. Network or
format errors are failures, never a pass. This proves the lock names PyPI's published artifacts; it says nothing
about vulnerabilities (OSV) or about what an image contains after the install (release_host.api_inventory).
"""
import json
import re
import sys
import urllib.request

PYPI = "https://pypi.org/pypi"
TIMEOUT_S, MAX_RESPONSE, MAX_PINS = 30, 8 << 20, 512
_LINE = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9.!+-]+)(?:\s*;.*?)?"
                   r"((?:\s+--hash=sha256:[0-9a-f]{64})*)")


def lock_hashes(text: str) -> list[tuple[str, str, set[str]]]:
    """(name, version, hashes) per logical line; anything that is not a pin with sha256 hashes raises ValueError."""
    pins = []
    for line in re.sub(r"\\\n", " ", text).splitlines():
        line = re.split(r"(?:^|\s)#", line, maxsplit=1)[0].strip()
        if not line:
            continue
        m = _LINE.fullmatch(line)
        if not m:
            raise ValueError(f"not a hashed == pin: {line[:80]}")
        pins.append((m[1], m[2], set(re.findall(r"sha256:([0-9a-f]{64})", m[3]))))
    if not pins or len(pins) > MAX_PINS:
        raise ValueError(f"{len(pins)} pins (expected 1..{MAX_PINS})")
    return pins


def fetch_pypi(name: str, version: str) -> dict:
    with urllib.request.urlopen(f"{PYPI}/{name}/{version}/json", timeout=TIMEOUT_S) as response:
        raw = response.read(MAX_RESPONSE + 1)
    if len(raw) > MAX_RESPONSE:
        raise ValueError("PyPI answer too large")
    return json.loads(raw)


def verify(text: str, fetch=fetch_pypi) -> tuple[list[str], int, int]:
    """(problems, pins checked, hashes checked)."""
    problems, hashes = [], 0
    pins = lock_hashes(text)
    for name, version, locked in pins:
        if not locked:
            problems.append(f"{name}=={version}: no --hash")
            continue
        try:
            answer = fetch(name, version)
            files = answer["urls"]
            if answer["info"]["version"] != version or not isinstance(files, list) or not files:
                raise ValueError("not this release or no files")
            published = {f["digests"]["sha256"] for f in files}
        except Exception as error:      # any failure to read PyPI's answer is a failure, never a pass
            problems.append(f"{name}=={version}: PyPI answer unusable ({type(error).__name__})")
            continue
        hashes += len(locked)
        problems += [f"{name}=={version}: sha256:{h} is not published by PyPI" for h in sorted(locked - published)]
    return problems, len(pins), hashes


def main(argv: list[str]) -> int:
    path = argv[1] if len(argv) > 1 else "requirements.txt"
    try:
        problems, pins, hashes = verify(open(path, encoding="utf-8").read())
    except (OSError, ValueError) as error:
        print(f"verify-lock-hashes: {error}")
        return 1
    for problem in problems:
        print(problem)
    print(f"pins checked: {pins}; hashes checked: {hashes}; problems: {len(problems)}")
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
