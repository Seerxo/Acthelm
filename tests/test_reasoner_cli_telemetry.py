from app import providers, reasoner
from app.providers import Health


class Captured(providers.Provider):
    def health_check(self):
        return Health.AVAILABLE, None

    def version(self):
        return "codex-cli 0.159.2"

    def _run(self, *args, **kwargs):
        return providers.ProviderResult(
            self.name, Health.AVAILABLE, output={}
        )


BODY = {
    "provider": "codex",
    "prompt": "test",
    "schema": {},
    "timeout_s": 5,
    "max_turns": 1,
}


def test_cli_version_reported():
    p = Captured(name="codex", binary="codex", environ={})
    status, out = reasoner.run({"codex": p}, BODY)
    assert status == 200
    assert out["cli_version"] == "codex-cli 0.159.2"


def test_version_failure_preserves_result():
    class BrokenVersion(Captured):
        def version(self):
            raise RuntimeError("version unavailable")

    p = BrokenVersion(name="codex", binary="codex", environ={})
    status, out = reasoner.run({"codex": p}, BODY)
    assert status == 200
    assert out["cli_version"] is None
    assert out["health"] == "AVAILABLE"
