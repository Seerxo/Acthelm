"""The Founder Desk page is put together from the committed parts of its build (desk/build.mjs, app/static/desk/)."""
import re
from pathlib import Path

import pytest

from app import main

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("page.html", "fonts.css", "app.css", "libs.js", "charts.js", "app.js")


def test_the_page_holds_every_part_unchanged_and_in_order():
    at = [main._DESK_PAGE.index((main._STATIC / "desk" / name).read_text()) for name in PARTS[1:]]
    assert at == sorted(at)                                  # the app needs the charts, and both need the libraries
    page = main._InlineScripts()
    page.feed(main._DESK_PAGE)
    page.close()
    assert page.scripts[-3:] == [(main._STATIC / "desk" / n).read_text() for n in PARTS[3:]]
    assert "<!--desk:" not in main._DESK_PAGE and len(re.findall(r'<meta name="desk-build" content="[0-9a-f]{12}"', main._DESK_PAGE)) == 1


def test_no_part_can_end_its_own_tag():
    for name in PARTS[1:]:
        assert not re.search(r"</(script|style)|<!--", (main._STATIC / "desk" / name).read_text(), re.I), name


def test_exactly_the_parts_of_the_page_are_committed():
    assert {p.name for p in (main._STATIC / "desk").iterdir()} == set(PARTS)


@pytest.mark.parametrize("text", ["", "<!--desk:styles-->", "<!--desk:styles--><!--desk:scripts--><!--desk:scripts-->"])
def test_a_page_without_exactly_one_place_for_each_part_is_refused(tmp_path, text):
    for name in PARTS:
        (tmp_path / name).write_text(text if name == "page.html" else "x")
    with pytest.raises(RuntimeError, match="must contain"):
        main._desk_page(tmp_path)
