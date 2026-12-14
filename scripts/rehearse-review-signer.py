#!/usr/bin/env python3
"""Offline signer integration rehearsal using disposable keys only."""

import base64
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time

from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from app import release_gateway as rg
from app import review_signer as rs


SENTINEL = "PRIVATE_SOURCE_REHEARSAL_SENTINEL"
DIFF = "diff --git a/docs/a.md b/docs/a.md\n@@ -0,0 +1 @@\n+x\n"


class Reasoner(BaseHTTPRequestHandler):
    calls = []

    def do_POST(self):
        body = json.loads(
            self.rfile.read(int(self.headers["Content-Length"]))
        )

        assert self.path == "/run"
        assert body["model"] == rg.REVIEW_MODEL
        assert body["effort"] == rg.REVIEW_EFFORT
        assert body["provider"] == "codex"

        packet = json.loads(
            body["prompt"][len(rg.RELEASE_REVIEW_PROMPT):]
        )

        self.calls.append(packet["nonce"])

        output = {
            "verdict": "APPROVE",
            "fingerprint": packet["fingerprint"],
            "findings": [],
        }

        if packet["nonce"] == "cd" * 16:
            output["verdict"] = "REJECT"
            output["findings"] = [{
                "kind": "DEFECT",
                "reason_code": "CONTROL_WEAKENED",
                "path": "docs/a.md",
                "line": 1,
                "claim": "line 1 removes the check; token " + SENTINEL,
            }, {
                "kind": "INSUFFICIENT_CONTEXT",
                "reason_code": "SECURITY_QUESTION_OPEN",
                "path": "",
                "line": 0,
                "claim": "it is unclear whether the value is validated",
            }]

        if packet["nonce"] == "ef" * 16:
            # An unknown location is no verdict, whatever the claim.
            output["verdict"] = "REJECT"
            output["findings"] = [{
                "kind": "DEFECT",
                "reason_code": "CONTROL_WEAKENED",
                "path": SENTINEL,
                "line": 424242,
                "claim": "ordinary diagnostic; password=" + SENTINEL,
            }]

        data = json.dumps({
            "provider": "codex",
            "health": "AVAILABLE",
            "model": rg.REVIEW_MODEL,
            "effort": rg.REVIEW_EFFORT,
            "output": output,
        }).encode()

        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class UnixConnection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=20)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(20)
        self.sock.connect(self.path)


def keypair(path):
    subprocess.run([
        "ssh-keygen", "-q", "-t", "ed25519",
        "-N", "", "-f", str(path),
    ], check=True)

    return Path(str(path) + ".pub").read_text().strip()


def main():
    assert os.getuid() == 10002
    assert rg.ATTESTATION_VERSION == 2

    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)

        reviewer = keypair(root / "reviewer")
        gateway = keypair(root / "gateway")
        founder = keypair(root / "founder")

        # Disposable audit recipient, authorized by the disposable founder key.
        # Only this rehearsal holds the audit private key; the signer gets
        # the certificate, the founder signature and the founder public key.
        subprocess.run([
            "openssl", "genpkey", "-algorithm", "EC",
            "-pkeyopt", "ec_paramgen_curve:P-256",
            "-out", str(root / "audit.key"),
        ], check=True, capture_output=True)
        subprocess.run([
            "openssl", "req", "-new", "-x509",
            "-key", str(root / "audit.key"),
            "-subj", "/CN=rehearsal-audit", "-days", "1",
            "-out", str(root / "audit.pem"),
        ], check=True, capture_output=True)
        (root / "audit.pem.sig").write_text(rg.sign(
            (root / "audit.pem").read_bytes(),
            root / "founder", rs.NS_AUDIT_RECIPIENT,
        ))

        server = ThreadingHTTPServer(("127.0.0.1", 0), Reasoner)

        threading.Thread(
            target=server.serve_forever,
            daemon=True,
        ).start()

        sock = root / "signer.sock"

        env = os.environ | {
            "REVIEW_SIGNING_KEY": str(root / "reviewer"),
            "REVIEW_REQUESTER_KEY": str(root / "gateway.pub"),
            "REVIEW_AUDIT_RECIPIENT": str(root / "audit.pem"),
            "REVIEW_AUDIT_RECIPIENT_SIG": str(root / "audit.pem.sig"),
            "REVIEW_FOUNDER_KEY": str(root / "founder.pub"),
            "REVIEW_SIGNER_SOCKET": str(sock),
            "REASONER_URL":
                f"http://127.0.0.1:{server.server_port}",
        }

        signer = subprocess.Popen(
            [sys.executable, "-m", "app.review_signer"],
            env=env,
        )

        try:
            deadline = time.monotonic() + 20

            while not sock.exists():
                assert signer.poll() is None
                assert time.monotonic() < deadline
                time.sleep(0.1)

            def packet(nonce):
                return rg.review_packet(
                    "fixture/repo", "1" * 40, "2" * 40,
                    DIFF, nonce, payload_digest="3" * 64,
                )

            def request(p):
                stamp = datetime.now(timezone.utc).isoformat()

                body = {
                    "packet": p,
                    "issued_at": stamp,
                    "request_signature": rg.sign(
                        rg.review_request(p, stamp),
                        root / "gateway",
                        rg.NS_REVIEW_REQUEST,
                    ),
                }

                conn = UnixConnection(str(sock))

                try:
                    conn.request(
                        "POST", "/review",
                        json.dumps(body),
                        {"Content-Type": "application/json"},
                    )
                    response = conn.getresponse()
                    return response.status, json.loads(response.read())
                finally:
                    conn.close()

            p = packet("ab" * 16)

            legacy = dict(p)
            legacy.pop("trusted_checks")

            assert request(legacy)[0] == 400
            assert Reasoner.calls == []
            print("LEGACY PACKET REFUSAL: PASS")

            status, answer = request(p)

            assert status == 200

            policy = {
                "reviewer_keys": {"codex": reviewer},
                "coders": ["claude"],
            }

            rg.verify_review(
                answer, p, policy,
                datetime.now(timezone.utc),
            )

            print("SIGNED V2 APPROVAL: PASS")

            assert request(p)[0] == 409
            print("NONCE REPLAY REFUSAL: PASS")

            rejected = packet("cd" * 16)
            status, answer = request(rejected)

            assert status == 200
            assert answer["attestation"]["verdict"] == "REJECT"

            assert rg.verify(
                rg.canonical(answer["attestation"]),
                answer["signature"],
                reviewer,
                rg.NS_REVIEW,
            )

            try:
                rg.verify_review(
                    answer, rejected, policy,
                    datetime.now(timezone.utc),
                )
            except rg.Refused:
                pass
            else:
                raise AssertionError("REJECT accepted")

            print("SIGNED REJECTION ENFORCEMENT: PASS")

            status, answer = request(packet("ef" * 16))

            assert status == 502
            assert "signature" not in answer

            print("INVALID OUTPUT REFUSAL: PASS")

            raw = Path(
                "/var/lib/review-signer/findings.jsonl"
            ).read_text()

            entries = [
                json.loads(line)
                for line in raw.splitlines()
            ]

            assert [e["verdict"] for e in entries] == [
                "APPROVE", "REJECT", "INVALID"
            ]

            assert entries[1]["findings"] == [
                "DEFECT", "INSUFFICIENT_CONTEXT"
            ]
            assert entries[1]["finding_locations"] == [0, None]
            assert entries[1]["finding_lines"] == [1, None]
            assert entries[1]["finding_reasons"] == [
                "CONTROL_WEAKENED",
                "SECURITY_QUESTION_OPEN",
            ]
            assert entries[2]["findings"] == ["invalid_review_output"]
            assert entries[2]["finding_reasons"] == []
            assert "finding_claims" not in entries[1]
            # An invalid answer is unsigned, but its claim is kept sealed.
            assert entries[2]["finding_claims_cms"].startswith(
                "-----BEGIN CMS-----")
            opened = subprocess.run([
                "openssl", "cms", "-decrypt", "-inform", "PEM",
                "-recip", str(root / "audit.pem"),
                "-inkey", str(root / "audit.key"),
            ], input=entries[1]["finding_claims_cms"].encode(),
                capture_output=True, check=True)
            assert json.loads(opened.stdout) == [
                "line 1 removes the check; token " + SENTINEL,
                "it is unclear whether the value is validated",
            ]
            invalid = subprocess.run([
                "openssl", "cms", "-decrypt", "-inform", "PEM",
                "-recip", str(root / "audit.pem"),
                "-inkey", str(root / "audit.key"),
            ], input=entries[2]["finding_claims_cms"].encode(),
                capture_output=True, check=True)
            assert json.loads(invalid.stdout) == [
                "ordinary diagnostic; password=" + SENTINEL,
            ]
            print("SEALED CLAIM EXACT RECOVERY: PASS")

            # With this image's OpenSSL: a changed GCM tag or ciphertext
            # byte is refused, and another recipient's key opens nothing.
            pem = entries[1]["finding_claims_cms"].splitlines()
            der = base64.b64decode("".join(pem[1:-1]))
            for at in (len(der) - 1, len(der) - 30):
                bad = bytearray(der)
                bad[at] ^= 1
                tampered = subprocess.run([
                    "openssl", "cms", "-decrypt", "-inform", "DER",
                    "-recip", str(root / "audit.pem"),
                    "-inkey", str(root / "audit.key"),
                ], input=bytes(bad), capture_output=True)
                assert tampered.returncode != 0 and not tampered.stdout
            subprocess.run([
                "openssl", "genpkey", "-algorithm", "EC",
                "-pkeyopt", "ec_paramgen_curve:P-256",
                "-out", str(root / "other.key"),
            ], check=True, capture_output=True)
            stranger = subprocess.run([
                "openssl", "cms", "-decrypt", "-inform", "PEM",
                "-inkey", str(root / "other.key"),
            ], input=entries[1]["finding_claims_cms"].encode(),
                capture_output=True)
            assert stranger.returncode != 0 and not stranger.stdout
            print("SEALED CLAIM TAMPER AND RECIPIENT REFUSAL: PASS")
            assert "ordinary diagnostic" not in raw
            assert "removes the check" not in raw
            assert "424242" not in raw
            assert SENTINEL not in raw
            assert len(Reasoner.calls) == 3

            print("LOG CONFIDENTIALITY: PASS")
            print("SIGNER INTEGRATION REHEARSAL: PASS")

        finally:
            signer.terminate()
            signer.wait(timeout=10)
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    main()
