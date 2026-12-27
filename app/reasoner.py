"""Stage B model runtime, outside the control plane (company-reasoner container).

Its callers are the worker, the review signer and the merge host. The worker holds DATABASE_URL, the Telegram token and
the Stage C GitHub token. Filtering
the child environment (providers.child_env) is defence in depth, not a boundary: a model
CLI in the same container can still read the container's files and reach its networks.
So the CLIs run here instead, with only the provider logins: no database network, no
control-plane secrets, no Docker socket. A caller sends one bounded JSON request and
gets a ProviderResult back (providers.RemoteProvider).

    POST /run     {provider, prompt, schema, timeout_s, max_turns, web_search?} -> ProviderResult
    GET  /health  {provider: {health, why, version}}

Reachable only on three internal networks, each joined by one caller: reasoner-net (company-worker), review-net
(company-review-signer) and merge-review-net (company-stage-c-merge). ponytail: network membership is the caller check; add a shared token if another service joins.

Usage: python -m app.reasoner   (port REASONER_PORT, default 8100)
"""
import json
import os
import socket
import tempfile
import time
import urllib.request
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from app import liveness, providers

MAX_BODY = 2_000_000          # a larger request is refused: no answer, so no approval
MAX_TIMEOUT_S = 1800
MAX_TURNS = 20
# The only caller that may ask for web_search: the worker sends nothing but a question from the agent's contract with it
# (app/worker._web_question). The review signer and the merge host send reviews and never search.
WEB_SEARCH_CALLER = "company-worker"
# No served liveness probe for this long: exit so docker restarts the reasoner (app/liveness.py).
HANG_EXIT_S = float(os.environ.get("REASONER_HANG_EXIT_S", "300"))


def may_search(address: str) -> bool:
    """Whether a connection comes from the worker. Docker's DNS gives its address on reasoner-net, the only network it
    shares with this container; the caller cannot choose either. An unknown name means no."""
    try:
        return address in socket.gethostbyname_ex(WEB_SEARCH_CALLER)[2]
    except OSError:
        return False


def run(local: dict[str, providers.Provider], body: dict, caller: str = "") -> tuple[int, dict]:
    """Validate one request and run it. `caller` is the connection's address, never part of the body.
    Returns (http status, payload)."""
    prov = local.get(body.get("provider"))
    if prov is None:
        return 400, {"error": f"unknown provider {body.get('provider')!r}"}
    prompt, schema = body.get("prompt"), body.get("schema")
    timeout_s, max_turns, web_search = body.get("timeout_s"), body.get("max_turns"), body.get("web_search", False)
    if not (isinstance(prompt, str) and isinstance(schema, dict)
            and isinstance(timeout_s, int) and 0 < timeout_s <= MAX_TIMEOUT_S
            and isinstance(max_turns, int) and 0 < max_turns <= MAX_TURNS
            and isinstance(web_search, bool)):
        return 400, {"error": "prompt, schema, timeout_s and max_turns are required and bounded"}
    if web_search and not may_search(caller):
        return 403, {"error": "web search is for the worker only"}
    # Same as the worker did before: an empty scratch directory, nothing to read in it.
    with tempfile.TemporaryDirectory(prefix="reasoner-") as scratch:
        result = prov.run(prompt, schema, cwd=scratch, timeout_s=timeout_s, max_turns=max_turns,
                          **({"web_search": True} if web_search else {}))
    # Cache-only diagnostic metadata: no CLI probe on the run path.
    # Unknown until populated by an existing version lookup.
    return 200, {**asdict(result), "health": result.health.value,
                 "cli_version": prov.cached_version()}


def health(local: dict[str, providers.Provider]) -> dict:
    out = {}
    for name, prov in local.items():
        h, why = prov.health_check()
        out[name] = {"health": h.value, "why": why,
                     "version": prov.version() if h in providers.RUNNABLE_HEALTH else None}
    return out


def handler(local: dict[str, providers.Provider]):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/live":       # the server loop answers; runs no CLI
                return self._send(200, {"live": True})
            if self.path == "/health":
                return self._send(200, health(local))
            self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/run":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("content-length") or 0)
            if not 0 < length <= MAX_BODY:
                return self._send(413, {"error": "body missing or too large"})
            try:
                body = json.loads(self.rfile.read(length))
            except json.JSONDecodeError:
                return self._send(400, {"error": "body is not JSON"})
            self._send(*run(local, body if isinstance(body, dict) else {}, self.client_address[0]))

        def log_message(self, fmt, *args):  # prompts never reach the log; method/path/status do
            print(f"reasoner {self.command} {self.path} {args[1] if len(args) > 1 else ''}", flush=True)

    return Handler


def live_progress(url: str, clock=time.monotonic):
    """Progress = the last time this server answered its own /live (for liveness.watch)."""
    last = [clock()]
    # Never through HTTP(S)_PROXY: the reasoner's egress proxy filters its own loopback address.
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def progress() -> float:
        with direct.open(url.rstrip("/") + "/live", timeout=10) as r:
            if r.status == 200:
                last[0] = clock()
        return last[0]
    return progress


def main() -> None:
    # Local CLIs only: this process must never forward to another reasoner.
    local = providers.default_providers({k: v for k, v in os.environ.items() if k != "REASONER_URL"})
    port = int(os.environ.get("REASONER_PORT", "8100"))
    server = ThreadingHTTPServer(("0.0.0.0", port), handler(local))
    liveness.start(live_progress(f"http://127.0.0.1:{port}"), limit_s=HANG_EXIT_S)
    server.serve_forever()


if __name__ == "__main__":
    main()
