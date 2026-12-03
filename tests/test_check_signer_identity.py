"""scripts/check-signer-identity.sh is read-only and prints identities, never keys."""
import json
import os
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "check-signer-identity.sh"


def test_the_check_prints_the_enrolled_identities_and_the_running_signer_without_any_key(tmp_path):
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({"version": 6, "reviewer_keys": {"codex": "ssh-ed25519 SECRETKEYMATERIAL"},
                                  "coders": ["claude"]}))
    config = tmp_path / "config.json"
    config.write_text(json.dumps({"policy": str(policy), "repository": "seerxo/seerxo-os", "branch": "release/next"}))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "docker.log"
    (bin_dir / "docker").write_text(f'#!/bin/sh\necho "$@" >> {log}\ncase "$1" in inspect) echo "image tag  : t";;'
                                    f' exec) echo "REVIEWER_ID codex PROVIDER codex";; esac\n')
    (bin_dir / "docker").chmod(0o755)
    out = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, check=True,
                         env={**os.environ, "RELEASE_HOST_CONFIG": str(config), "PATH": f"{bin_dir}:{os.environ['PATH']}"})
    assert "['codex']" in out.stdout and "REVIEWER_ID codex PROVIDER codex" in out.stdout
    assert "SECRETKEYMATERIAL" not in out.stdout + out.stderr
    assert [w for w in log.read_text().split() if w in ("inspect", "exec", "run", "rm", "stop", "cp", "kill")] == ["inspect", "exec"]   # only reads
