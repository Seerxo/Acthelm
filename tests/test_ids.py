"""The root conftest shortens long automatic parametrize ids (the PASSED-evidence budget), never the tests."""
import importlib.util
import pathlib


def test_long_auto_ids_short_unique_stable():
    spec = importlib.util.spec_from_file_location("root_conftest", pathlib.Path(__file__).parents[1] / "conftest.py")
    c = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(c)
    mk = lambda v: c.pytest_make_parametrize_id(None, v, "x")          # noqa: E731
    assert mk("short") is None and mk(7) is None and mk(True) is None and mk(None) is None   # default ids kept
    a, b = mk("branches:\n  seerxo/acthelm: main\n" + "x" * 500), mk("branches:\n  seerxo/acthelm: main\n" + "y" * 500)
    assert a != b and a == mk("branches:\n  seerxo/acthelm: main\n" + "x" * 500)                # unique and stable
    assert len(a) <= 15 and a.isascii() and "\n" not in a and a.startswith("bran~") and len(a.split("~")[1]) == 10
    assert len(mk(10 ** 70)) <= 15 and len(mk(b"\xff" * 64)) <= 15
