"""The parts of the Desk's build (desk/build.mjs) that are committed so far; nothing serves them yet."""
import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app import main

ROOT = Path(__file__).resolve().parents[1]
PARTS = ROOT / "app/static/desk"


def test_the_committed_parts_are_the_ones_the_build_writes():
    if not (ROOT / "desk/build.mjs").is_file():
        return                                       # an image has no desk/ sources
    names = json.loads(re.search(r"(?m)^const COMMITTED = (\[.*?\])", (ROOT / "desk/build.mjs").read_text())[1])
    assert {p.name for p in PARTS.iterdir()} == set(names)


def test_no_part_can_end_its_own_tag():
    for part in PARTS.iterdir():
        assert not re.search(r"</(script|style)|<!--", part.read_text(), re.I), part.name


def test_no_part_is_served_yet():
    client = TestClient(main.app, client=("127.0.0.1", 50000))
    assert client.get("/").text == (ROOT / "app/static/desk.html").read_text()
    for part in PARTS.iterdir():
        for url in (f"/desk/{part.name}", f"/static/desk/{part.name}", f"/{part.name}"):
            assert client.get(url).status_code in (401, 403, 404), url
