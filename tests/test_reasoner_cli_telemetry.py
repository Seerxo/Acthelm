from app import providers, reasoner
from app.providers import Health


class Captured(providers.Provider):
    def health_check(self):
        return Health.AVAILABLE, None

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


def test_cold_cache_does_not_probe_cli():
    p = Captured(name="codex", binary="codex", environ={})
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(args)
        raise AssertionError("run must not probe CLI version")

    p.runner = forbidden

    status, out = reasoner.run({"codex": p}, BODY)

    assert status == 200
    assert out["cli_version"] is None
    assert out["health"] == "AVAILABLE"
    assert calls == []


def test_health_populates_cache_and_run_only_reads_it():
    p = Captured(name="codex", binary="codex", environ={})
    calls = []

    def runner(*args):
        calls.append(args)
        return 0, "codex-cli 0.159.2\n", ""

    p.runner = runner

    health = reasoner.health({"codex": p})

    assert health["codex"]["version"] == "codex-cli 0.159.2"
    assert len(calls) == 1
    assert calls[0][2] == 10

    status, out = reasoner.run({"codex": p}, BODY)

    assert status == 200
    assert out["cli_version"] == "codex-cli 0.159.2"
    assert len(calls) == 1


def test_failed_version_probe_preserves_run_result():
    p = Captured(name="codex", binary="codex", environ={})
    calls = []

    def runner(*args):
        calls.append(args)
        raise OSError("version unavailable")

    p.runner = runner

    assert p.version() is None

    status, out = reasoner.run({"codex": p}, BODY)

    assert status == 200
    assert out["cli_version"] is None
    assert out["health"] == "AVAILABLE"
    assert len(calls) == 1
