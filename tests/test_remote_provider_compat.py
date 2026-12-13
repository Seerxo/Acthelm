"""A worker must keep working when the reasoner it calls is newer: the two containers restart one after another
during a release apply, so an unknown result field is ignored, never a BROKEN provider."""
from app import providers
from app.providers import Health


def test_a_worker_reading_a_newer_reasoner_ignores_fields_it_does_not_know():
    class Client:
        def post(self, *a, **kw):
            class R:
                status_code = 200

                def raise_for_status(self):
                    pass

                def json(self):
                    return {"provider": "codex", "health": "AVAILABLE", "output": {"verdict": "APPROVE"},
                            "input_tokens": 7, "a_field_from_the_future": 1}
            return R()

    p = providers.RemoteProvider("codex", "http://reasoner", client=Client(), environ={})
    p.health_check = lambda: (Health.AVAILABLE, None)
    r = p._run("p", {}, cwd="/tmp", timeout_s=5, max_turns=1)
    assert r.ok and r.input_tokens == 7 and r.output == {"verdict": "APPROVE"}
