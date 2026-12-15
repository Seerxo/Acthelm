"""E03 static API image inventory measurement."""
import base64
import hashlib
import io
import tarfile
from pathlib import Path
from types import SimpleNamespace

from app import release_host as host


def _inventory_tar():
    files = {
        "demo.py": b"# static fixture\n",
        "demo-1.0.dist-info/METADATA": b"Metadata-Version: 2.1\nName: demo\nVersion: 1.0\n\n",
    }
    rows = []
    for name, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append([name, f"sha256={digest}", str(len(data))])
    rows.append(["demo-1.0.dist-info/RECORD", "", ""])
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        record = "\n".join(",".join(row) for row in rows).encode()
        for name, data in [*files.items(), ("demo-1.0.dist-info/RECORD", record)]:
            info = tarfile.TarInfo(f"site-packages/{name}")
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return output.getvalue()


def test_api_inventory_reads_stopped_image_and_never_runs_candidate_code():
    tar = _inventory_tar()
    calls, popen_calls = [], []

    def docker(argv, **kwargs):
        calls.append(argv)
        if argv[1] == "create":
            return SimpleNamespace(returncode=0, stdout="c" * 64)
        return SimpleNamespace(returncode=0, stdout="")

    class Proc:
        stdout = io.BytesIO(tar)
        returncode = None
        def wait(self, timeout=None):
            self.returncode = 0
            return 0
        def poll(self):
            return self.returncode
        def kill(self):
            self.returncode = -9

    def popen(argv, **kwargs):
        popen_calls.append(argv)
        return Proc()

    result = host.api_inventory("sha256:" + "1" * 64, docker=docker, popen=popen)
    assert result == {"image": "sha256:" + "1" * 64, "packages": [["demo", "1.0"]]}
    assert calls[0][1:3] == ["create", "--network"]
    assert calls[-1][1:3] == ["rm", "-v"]
    assert "cp" in popen_calls[0] and all("run" not in call for call in calls + popen_calls)


def test_api_stage_installs_the_lock_without_writing_bytecode():
    # api_inventory refuses any .pyc in site-packages, so the recipe must never compile: a recipe change that drops
    # --no-compile or PYTHONDONTWRITEBYTECODE would only fail at prepare time on the host.
    text = (Path(__file__).parents[1] / "Dockerfile").read_text().replace("\\\n", " ")
    stage = text.split(" AS api\n", 1)[1].split("\nFROM ", 1)[0].splitlines()
    installs = [n for n, line in enumerate(stage) if "pip install" in line]
    assert len(installs) == 1, "the api stage must install dependencies in exactly one RUN"
    flags = stage[installs[0]].split()
    assert stage[installs[0]].startswith("RUN python -m pip install ")
    assert {"--no-compile", "--require-hashes", "--only-binary=:all:"} <= set(flags)
    assert "PYTHONDONTWRITEBYTECODE=1" in [w for line in stage[:installs[0]] if line.startswith("ENV ") for w in line.split()]
    assert not any("compileall" in line or "py_compile" in line for line in stage)
