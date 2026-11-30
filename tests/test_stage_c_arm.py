"""Founder Start/Stop Pilot arms the Stage C worker only while the one-task authorization exists.
Break caught: the code-write flag stays on without live founder authority, or a read error leaves it on."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from app import control, enums, models, stage_c, stage_c_arm, stage_c_worker
from tests.test_stage_c_worker import FOUNDER_ID, SHA_A, SHA_B, fully_accepted, runtime_report, write_task

ROOT = Path(__file__).resolve().parents[1]
LEASE = stage_c.lease_key(stage_c_worker.REPOSITORY)


def _consume(db, task, *, started=True, lease=None, old=False):
    """Consume the grant with one run. lease: None (no lease), "own" (this run's lease), "other" (an earlier run's
    lease of the same task), "bare" (no run id recorded), "exp" (this run's, expired), "task" (another task's).
    old: the run started before CONSUME_GAP, so only a lease can keep the worker armed."""
    now = datetime.now(timezone.utc)
    task.status = enums.TaskStatus.IN_PROGRESS
    run = models.AgentRun(task_id=task.id, status=enums.AgentRunStatus.STARTED if started else
                          enums.AgentRunStatus.FAILED)
    db.add(run)
    db.flush()
    assert control.consume_pilot_authorization(db, task.key, SHA_A, run.id) is None
    if old:
        run.started_at = now - stage_c_arm.CONSUME_GAP - timedelta(minutes=1)
    if lease:
        holder = "stage-c-runner:TASK-9999" if lease == "task" else f"stage-c-runner:{task.key}"
        owner = {"own": run.id, "exp": run.id, "task": run.id, "other": run.id + 1000, "bare": None}[lease]
        at = now - timedelta(hours=2) if lease == "exp" else now
        stage_c.acquire(db, stage_c_worker.REPOSITORY, holder, timedelta(minutes=30), now=at, run_id=owner)
    db.commit()


def _setup(db, task, case):
    now = datetime.now(timezone.utc)
    if case in ("ok", "pause", "acc", "stale", "run", "lease", "idle", "rev_run", "old_run", "gap_in", "gap_out",
                "l_fail", "l_other", "l_bare", "l_exp", "l_task"):
        control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)
    if case == "rev":
        control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID)
        control.revoke_pilot_authorization(db, actor=FOUNDER_ID)
    if case == "exp":
        control.authorize_pilot(db, task.key, SHA_A, founder=FOUNDER_ID, now=now - timedelta(hours=1))
    if case == "sha":
        control.authorize_pilot(db, task.key, SHA_B, founder=FOUNDER_ID)
    if case == "pause":
        control.set_agents_paused(db, True, actor="operator:test", reason="test")
    if case == "acc":
        db.delete(db.get(models.ControlState, control.ACCEPTANCE))
        db.commit()
    if case == "stale":
        runtime_report(db, SHA_A, age=timedelta(minutes=20))
    if case in ("run", "idle", "old_run"):
        _consume(db, task, started=case != "idle")
    if case in ("gap_in", "gap_out"):   # STARTED, no lease: armed only within CONSUME_GAP (120 s) of its start
        _consume(db, task)
        run = db.query(models.AgentRun).filter_by(task_id=task.id).one()
        run.started_at = now - stage_c_arm.CONSUME_GAP + (timedelta(seconds=1) if case == "gap_in" else
                                                          timedelta(seconds=1) * -1)
        db.commit()
    if case == "old_run":   # an interrupted run never recovered: STARTED, no lease, older than the consume gap
        run = db.query(models.AgentRun).filter_by(task_id=task.id).one()
        run.started_at = now - stage_c_arm.CONSUME_GAP - timedelta(minutes=1)
        db.commit()
    if case in ("lease", "rev_run"):
        _consume(db, task, lease="own", old=True)
    if case == "l_fail":   # R4a-1v6 review finding 1: a finished (FAILED) run's lease never keeps the worker armed
        _consume(db, task, started=False, lease="own", old=True)
    if case in ("l_other", "l_bare", "l_exp", "l_task"):
        _consume(db, task, lease=case[2:], old=True)
    if case == "rev_run":
        control.revoke_pilot_authorization(db, actor=FOUNDER_ID)


CASES = [
    ("ok", ("ARM", "TASK-0100")),
    ("none", ("DISARM", "stage_c_authorization_missing")),
    ("rev", ("DISARM", "stage_c_authorization_missing")),
    ("exp", ("DISARM", "stage_c_authorization_expired")),
    ("sha", ("DISARM", "stage_c_authorization_invalid")),
    ("pause", ("DISARM", "paused")),
    ("acc", ("DISARM", "not_accepted")),
    ("stale", ("DISARM", "not_ready")),
    ("run", ("ARM", "TASK-0100")),
    ("lease", ("ARM", "TASK-0100")),
    ("l_fail", ("DISARM", "stage_c_authorization_consumed")),
    ("l_other", ("DISARM", "stage_c_authorization_consumed")),
    ("l_bare", ("DISARM", "stage_c_authorization_consumed")),
    ("l_exp", ("DISARM", "stage_c_authorization_consumed")),
    ("l_task", ("DISARM", "stage_c_authorization_consumed")),
    ("idle", ("DISARM", "stage_c_authorization_consumed")),
    ("old_run", ("DISARM", "stage_c_authorization_consumed")),
    ("gap_in", ("ARM", "TASK-0100")),
    ("gap_out", ("DISARM", "stage_c_authorization_consumed")),
    ("rev_run", ("DISARM", "stage_c_authorization_missing")),
]


@pytest.mark.parametrize("case,want", CASES, ids=[c for c, _ in CASES])
def test_decide(monkeypatch, tmp_path, case, want):
    db = fully_accepted(monkeypatch, tmp_path, SHA_A)
    runtime_report(db, SHA_A)
    task = write_task(db)
    _setup(db, task, case)
    had_lease = db.get(models.ControlState, LEASE) is not None
    assert stage_c_arm.decide(db, SHA_A) == want
    # Read-only: nothing added or changed, and no lease row created where there was none.
    assert not db.new and not db.dirty and (db.get(models.ControlState, LEASE) is not None) == had_lease


def test_decide_errors(monkeypatch, tmp_path):
    db = fully_accepted(monkeypatch, tmp_path, SHA_A)
    runtime_report(db, SHA_A)
    control.authorize_pilot(db, write_task(db).key, SHA_A, founder=FOUNDER_ID)
    assert stage_c_arm.decide(object(), SHA_A) == ("DISARM", "read_error")      # unreadable database
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", SHA_B)
    assert stage_c_arm.decide(db, SHA_A) == ("DISARM", "api_sha_mismatch")


# ------------------------------------------------------------------------------- the root script, fake docker
def override_json(task="TASK-0100"):
    return ('{"services": {"company-worker": {"environment": {"ENABLE_AUTONOMOUS_CODE_WRITE": "true", '
            f'"STAGE_C_ARMED_TASK": "{task}", "STAGE_C_PUBLISH_ENABLED": "true"}}}}}}}}\n')


OVERRIDE_JSON = override_json()
IMAGES = {f"COMPANY_OS_IMAGE_{n}": "sha256:" + c * 64 for n, c in zip(("API", "WORKER", "REASONER", "EGRESS"), "1234")}
FAKE_DOCKER = r"""#!/bin/sh
echo "docker $*" >> "$FAKE_LOG"
# FAKE_HANG hangs the first matching call of a run only: a test bounds ONE hung call, not every identical read-back.
[ -z "${FAKE_HANG:-}" ] || [ "$*" != "$FAKE_HANG" ] || [ -e "$FAKE_STATE.hung" ] || { : > "$FAKE_STATE.hung"; exec sleep 60; }
case "$*" in *" config --format json") ;; "${FAKE_HANG_PREFIX:-none}"*) trap '' TERM; sleep 60; exit 0 ;; esac   # ignores TERM: needs the KILL
field() { sed -n "s/.*\"$1\": \"\([^\"]*\)\".*/\1/p" "$2"; }
cur=$(printf %064x "$(cat "$FAKE_STATE.n" 2>/dev/null || echo 0)")     # the worker's container ID; a recreate changes it
running() {
  if [ -s "$FAKE_STATE.stopped" ]; then [ "$(cat "$FAKE_STATE.stopped")" = false ] || return 1; echo false; return 0; fi
  [ "$FAKE_ERROR" != inspect ] || return 1; [ "$FAKE_ERROR" = stopped ] && echo false || echo true
}
image() { [ -s "$FAKE_STATE.image" ] && cat "$FAKE_STATE.image" || echo "sha256:$(printf 0%.0s $(seq 64))"; }
case "$*" in
  "inspect -f {{.Id}} {{.Image}} company-api")
    echo "$(printf a%.0s $(seq 64)) ${FAKE_API_IMAGE:-sha256:$(printf 1%.0s $(seq 64))}" ;;
  "exec -i -e PGOPTIONS"*) cat > "$FAKE_SNIPPET"
    n=$(cat "$FAKE_STATE.dn" 2>/dev/null || echo 0); n=$((n + 1)); echo "$n" > "$FAKE_STATE.dn"
    # FAKE_HANG_DN: the n-th decision query of the run hangs (3: right before the arming `up`; 4: after it)
    [ "$n" != "${FAKE_HANG_DN:-0}" ] || { echo "hang-dn" >> "$FAKE_LOG"; exec sleep 60; }
    if [ "$n" -ge 3 ] && [ -n "${FAKE_DECISION_3:-}" ]; then echo "$FAKE_DECISION_3"; exit 0; fi
    if [ "$n" -ge 2 ] && [ -n "${FAKE_DECISION_2:-}" ]; then echo "$FAKE_DECISION_2"; exit 0; fi
    if [ -e "$FAKE_STATE.recreated" ] && [ -n "${FAKE_DECISION_AFTER:-}" ]; then echo "$FAKE_DECISION_AFTER"; else echo "$FAKE_DECISION"; fi
    exit "${FAKE_DECISION_RC:-0}" ;;
  # FAKE_SWAP: the worker is replaced right after it is resolved; the resolved ID no longer exists, the name does.
  "inspect -f {{.Id}} {{.State.Running}} {{.Image}} company-worker") r=$(running) || exit 1
    if [ -n "${FAKE_SWAP:-}" ]; then echo "$(printf %064x 999999) $r $(image)"; else echo "$cur $r $(image)"; fi ;;
  "inspect -f {{.Id}} {{.Image}} company-worker") echo "$cur $(image)" ;;
  "inspect -f {{.Id}} {{.State.Running}} company-worker") r=$(running) || exit 1; echo "$cur $r" ;;
  "inspect -f {{.Image}} company-worker") image ;;
  "exec $cur printenv ENABLE_AUTONOMOUS_CODE_WRITE"|"exec company-worker printenv ENABLE_AUTONOMOUS_CODE_WRITE")
    if [ ! -e "$FAKE_STATE.recreated" ]; then [ "$FAKE_ERROR" != flag ] && [ "$FAKE_ERROR" != stopped ] || exit 1; fi
    cat "$FAKE_STATE" ;;
  "exec $cur sh -c "*STAGE_C_PUBLISH_ENABLED*|"exec company-worker sh -c "*STAGE_C_PUBLISH_ENABLED*)
    [ "$FAKE_ERROR" != flag ] && [ "$FAKE_ERROR" != stopped ] || exit 1
    [ -s "$FAKE_STATE.publish" ] && cat "$FAKE_STATE.publish" || echo - ;;
  "exec $cur printenv ENABLE_AUTONOMOUS_CODE_WRITE STAGE_C_PUBLISH_ENABLED")
    cat "$FAKE_STATE"; [ -s "$FAKE_STATE.publish" ] || exit 1; cat "$FAKE_STATE.publish" ;;
  "exec $cur sh -c "*STAGE_C_ARMED_TASK*|"exec company-worker sh -c "*STAGE_C_ARMED_TASK*)
    [ "$FAKE_ERROR" != task ] || exit 1                      # a Docker setup error can also exit 1
    [ "$FAKE_ERROR" != flag ] && [ "$FAKE_ERROR" != stopped ] || exit 1
    [ -s "$FAKE_STATE.task" ] && cat "$FAKE_STATE.task" || echo - ;;
  "exec $(printf a%.0s $(seq 64)) printenv CODER_PAUSE_FENCE_ENABLED")
    if [ -e "$FAKE_STATE.recreated" ] && [ -n "${FAKE_FENCE_AFTER:-}" ]; then echo "$FAKE_FENCE_AFTER"; else echo "${FAKE_FENCE:-true}"; fi
    exit "${FAKE_FENCE_RC:-0}" ;;
  "exec $cur printenv ENABLE_AUTONOMOUS_CODE_WRITE STAGE_C_ARMED_TASK STAGE_C_PUBLISH_ENABLED COMPANY_OS_GIT_SHA")
    cat "$FAKE_STATE"; [ -s "$FAKE_STATE.task" ] && [ -s "$FAKE_STATE.publish" ] && [ -s "$FAKE_STATE.sha" ] || exit 1
    cat "$FAKE_STATE.task" "$FAKE_STATE.publish" "$FAKE_STATE.sha" ;;
  "exec $cur printenv COMPANY_OS_GIT_SHA"|"exec company-worker printenv COMPANY_OS_GIT_SHA") [ -e "$FAKE_STATE.sha" ] && cat "$FAKE_STATE.sha" || echo ;;
  exec*) exit 1 ;;                                             # no such container
  inspect*) running || exit 1 ;;
  stop*)
    case "$FAKE_STOP" in
      fail) exit 1 ;;
      ignored) ;;
      unreadable) echo unreadable > "$FAKE_STATE.stopped" ;;
      *) echo false > "$FAKE_STATE.stopped" ;;
    esac ;;
  *" config --format json"*) [ "${FAKE_CONFIG_FAIL:-}" != 1 ] || exit 1
    env | grep '^COMPANY_OS_' | sort >> "$FAKE_LOG"
    img="${FAKE_RESOLVED_IMAGE:-$COMPANY_OS_IMAGE_WORKER}"
    case "$*" in
      *stage-c-pilot*) f="$(printf '%s\n' "$@" | grep stage-c-pilot)"
        sed -e "s/@W@/$(field ENABLE_AUTONOMOUS_CODE_WRITE "$f")/" -e "s/@TK@/${FAKE_CONFIG_TASK:-$(field STAGE_C_ARMED_TASK "$f")}/" \
            -e "s/@PB@/${FAKE_CONFIG_PUB:-$(field STAGE_C_PUBLISH_ENABLED "$f")}/" "$FAKE_CFG.arm" ;;
      *) sed -e "s/@W@/${FAKE_BASE_WRITE:-false}/" -e "s/@PB@/${FAKE_BASE_PUB:-false}/" "$FAKE_CFG.off" ;;
    esac | sed -e "s/@IMG@/$img/g" -e "s/@SHA@/$COMPANY_OS_GIT_SHA/" ;;
  compose*) [ "$FAKE_COMPOSE_FAIL" != 1 ] || exit 1
    [ "${FAKE_COMPOSE_NOOP:-}" != 1 ] || exit 0          # reports success, changes nothing
    p=; f=; for a; do [ "$p" = -f ] && f=$a; p=$a; done   # the last -f file
    w=false; tk=; pb=false; img=$COMPANY_OS_IMAGE_WORKER; sha=$COMPANY_OS_GIT_SHA
    case "$f" in
      docker-compose.yml) ;;
      *stage-c-pilot*) w=$(field ENABLE_AUTONOMOUS_CODE_WRITE "$f"); tk=$(field STAGE_C_ARMED_TASK "$f")
         pb=$(field STAGE_C_PUBLISH_ENABLED "$f") ;;
      *) w=$(field ENABLE_AUTONOMOUS_CODE_WRITE "$f"); tk=$(field STAGE_C_ARMED_TASK "$f")
         pb=$(field STAGE_C_PUBLISH_ENABLED "$f"); img=$(field image "$f"); sha=$(field COMPANY_OS_GIT_SHA "$f")
         echo "UP render private=$(find "$f" -perm 600 | wc -l | tr -d ' ') w=$w task=$tk" >> "$FAKE_LOG"
         cp "$f" "$FAKE_STATE.render" ;;
    esac
    # FAKE_HANG_OFF: the disarming `up` hangs before it changes the worker (the interrupt tests stop the unit)
    [ "${FAKE_HANG_OFF:-}" != 1 ] || [ "$w" != false ] || { echo "disarming" >> "$FAKE_LOG"; exec sleep 60; }
    : > "$FAKE_STATE.recreated"                           # this run's errors were about the old container
    rm -f "$FAKE_STATE.stopped"
    echo $(( $(cat "$FAKE_STATE.n" 2>/dev/null || echo 0) + 1 )) > "$FAKE_STATE.n"
    echo "${FAKE_UP_IMAGE:-$img}" > "$FAKE_STATE.image"; echo "$sha" > "$FAKE_STATE.sha"
    [ "${FAKE_COMPOSE_NOSHA:-}" != 1 ] || : > "$FAKE_STATE.sha"     # a base Compose change dropped the SHA
    echo "$w" > "$FAKE_STATE"; echo "$pb" > "$FAKE_STATE.publish"
    if [ -n "$tk" ]; then echo "$tk" > "$FAKE_STATE.task"; else rm -f "$FAKE_STATE.task"; fi
    # FAKE_HANG_ARM: the arming `up` hangs once it has started the armed worker (the interrupt tests stop the unit)
    [ "${FAKE_HANG_ARM:-}" != 1 ] || [ "$w" != true ] || { echo "arming" >> "$FAKE_LOG"; exec sleep 60; } ;;
esac
"""
# The effective company-worker configuration as Compose renders it (long volume syntax, network map); "$$" is
# Compose's escape of a literal "$" in a value.
WORKER = {
    "build": {"context": "/opt/company-os", "target": "worker"}, "cap_drop": ["ALL"], "container_name": "company-worker",
    "cpus": 1, "depends_on": {"company-postgres": {"condition": "service_healthy", "required": True}},
    "environment": {"ALERT_DEDUPE_HOURS": "6", "AUTO_CLOSE_GOAL_NO_WORK": "false", "COMPANY_OS_GIT_SHA": "@SHA@",
                    "DATABASE_URL": "postgresql+psycopg://company:pa$$w@company-postgres:5432/company",
                    "ENABLE_AUTOMATIC_EXTERNAL_RELEASE": "false", "ENABLE_AUTONOMOUS_CODE_WRITE": "@W@",
                    "GH_PR_TOKEN": "", "GH_TOKEN": "t", "PROPOSAL_AUTO_READY": "true",
                    "REASONER_URL": "http://company-reasoner:8100", "STAGE_C_PUBLISH_ENABLED": "@PB@",
                    "ENABLE_STAGE_C_HANDOFF": "false", "COMPANY_API_TOKEN_HANDOFF": "", "STAGE_C_HANDOFF_URL": "",
                    "STAGE_C_HANDOFF_ACCESS_CLIENT_ID": "", "STAGE_C_HANDOFF_ACCESS_CLIENT_SECRET": "",
                    "TELEGRAM_ADMIN_CHAT_IDS": "",
                    "TELEGRAM_BOT_TOKEN": "", "TZ": "UTC", "WORKER_IMAGE": "@IMG@"},
    "image": "@IMG@", "logging": {"driver": "json-file"}, "mem_limit": "2147483648",
    "networks": {"default": None, "reasoner-net": None}, "pids_limit": 256, "read_only": True,
    "restart": "unless-stopped", "security_opt": ["no-new-privileges:true"], "tmpfs": ["/tmp:size=256m,mode=1777"],
    "volumes": [{"type": "bind", "source": "/srv/company-coder/jobs", "target": "/srv/company-coder/jobs",
                 "bind": {"create_host_path": True}}]}


NETWORKS = {"default": {"name": "company-os", "ipam": {}}, "reasoner-net": {"name": "company-reasoner-net", "ipam": {},
            "internal": True}, "youtube-auto": {"name": "youtube-auto_default", "ipam": {}, "external": True}}


def _cfg(tmp_path, patch=None):
    """Writes the fake's off and arm renders (top-level networks as Compose renders them); patch(mode, service,
    document) alters one of them."""
    for mode in ("off", "arm"):
        svc = json.loads(json.dumps(WORKER))
        if mode == "arm":
            svc["environment"]["STAGE_C_ARMED_TASK"] = "@TK@"
        doc = {"name": "company-os", "services": {"company-worker": svc}, "networks": json.loads(json.dumps(NETWORKS))}
        if patch:
            patch(mode, svc, doc)
        (tmp_path / f"cfg.{mode}").write_text(json.dumps(doc))


def _script(tmp_path, marker=True):
    """The script with its Stage C host marker pointed at a test file owned by this user (the real one is root's),
    its trust walks ending at tmp_path (pytest's own tree; /tmp above it is world-writable with the sticky bit), and
    its default interpreter a path that does not exist: no test depends on /usr/bin/python3."""
    m = tmp_path / "stage-c-host"
    if marker and not m.exists():
        m.write_text("")
        m.chmod(0o644)
    text = (ROOT / "scripts/stage-c-arm").read_text()
    subs = {"MARKER=/etc/acthelm/stage-c-host\n": f"MARKER={m}\n", "-type f -user 0 !": f"-type f -user {os.getuid()} !",
            "TRUST_TOP=/ ": f"TRUST_TOP={tmp_path} ",
            "STAGE_C_ARM_PYTHON:-/usr/bin/python3}": f"STAGE_C_ARM_PYTHON:-{tmp_path}/no-python3}}"}
    for old, new in subs.items():
        assert text.count(old) == 1, old
        text = text.replace(old, new)
    p = tmp_path / "stage-c-arm"
    p.write_text(text)
    return p


def _python(tmp_path):
    """The test's interpreter, the Ubuntu way: usr/bin/python3 -> python3.12 (a relative link, mode 0777 as on Linux)
    -> a wrapper owned by this user that runs this test's Python (whose own install may sit in a group-writable
    Homebrew tree)."""
    d = tmp_path / "usr/bin"
    if not d.exists():
        d.mkdir(parents=True)
        (d / "python3.12").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (d / "python3.12").chmod(0o755)
        (d / "python3").symlink_to("python3.12")
        try:
            os.chmod(d / "python3", 0o777, follow_symlinks=False)
        except (NotImplementedError, OSError):
            pass                                            # Linux: every link is 0777 already
    return d / "python3"


def _ppids():
    """(pid, ppid) of every process: /proc where it exists (the gateway checks image has no procps), else ps."""
    proc = Path("/proc")
    if (proc / "self/stat").exists():
        table = []
        for d in proc.iterdir():
            try:
                stat = (d / "stat").read_text() if d.name.isdigit() else ""
            except OSError:
                continue                                        # exited meanwhile
            if stat:
                table.append((d.name, stat[stat.rindex(")") + 2:].split()[1]))   # after "(comm)": state, ppid
        return table
    return [ln.split() for ln in subprocess.run(["ps", "-A", "-o", "pid=,ppid="], capture_output=True,
                                                text=True).stdout.splitlines()]


def _alive(pid):
    """pid names a live process (not a zombie): /proc where it exists, else signal 0."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        return stat[stat.rindex(")") + 2] != "Z"
    except FileNotFoundError:
        if Path("/proc/self/stat").exists():
            return False
    except OSError:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def _run(tmp_path, decision, armed, *args, error="", compose_fail=False, stop="", fence="true", hang="", extra=None,
         pins_extra="", marker=True, cfg=None, interrupt_on=None, sig=15, reset=True):
    bin_, host, root = tmp_path / "bin", tmp_path / "opt", tmp_path / "root"
    for d in (bin_, host, root):
        d.mkdir(exist_ok=True)
    (bin_ / "docker").write_text(FAKE_DOCKER)
    (bin_ / "logger").write_text('#!/bin/sh\necho "logger $*" >> "$FAKE_LOG"\n')
    (bin_ / "python3").write_text("#!/bin/sh\nexit 1\n")       # the checks image: no python3 on this PATH
    (bin_ / "systemctl").write_text('#!/bin/sh\necho "systemctl $*" >> "$FAKE_LOG"\n[ "${FAKE_TIMER:-on}" = on ]\n')
    for f in ("docker", "logger", "python3", "systemctl"):
        (bin_ / f).chmod(0o755)
    for name, text in ((".pilot-source-sha", SHA_A + "\n"),
                       ("pilot-images.env", "".join(f"{k}={v}\n" for k, v in IMAGES.items()) + pins_extra)):
        if not (host / name).is_fifo():                           # a test's FIFO stays one (opening it would block)
            (host / name).write_text(text)
    for f in ("docker-compose.yml", ".env"):
        if not (host / f).exists():
            (host / f).write_text("")
    _cfg(tmp_path, cfg)
    if reset:                                                      # reset=False: the next run on the same worker
        (tmp_path / "state").write_text(armed + "\n")
        for f in ("recreated", "hung", "dn"):
            (tmp_path / f"state.{f}").unlink(missing_ok=True)
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "STAGE_C_ARM_DIR": str(host), "STAGE_C_ARM_PYTHON": str(_python(tmp_path)),
           "STAGE_C_ARM_OVERRIDE": str(root / "stage-c-pilot.compose.yml"), "FAKE_LOG": str(tmp_path / "log"),
           "FAKE_STATE": str(tmp_path / "state"), "FAKE_CFG": str(tmp_path / "cfg"), "FAKE_DECISION": decision,
           "FAKE_ERROR": error, "FAKE_COMPOSE_FAIL": str(int(compose_fail)), "FAKE_STOP": stop, "FAKE_FENCE": fence, "FAKE_HANG": hang,
           # 1 s only where a call is meant to hang: under load a healthy fake call can take longer than that
           "STAGE_C_ARM_DOCKER_TIMEOUT": "1" if hang else "10", **(extra or {}),
           "FAKE_SNIPPET": str(tmp_path / "snippet.py")}
    env = {k: v for k, v in env.items() if v is not None}
    argv = ["bash", str(_script(tmp_path, marker)), *args]
    if interrupt_on is None:
        out = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=30)
    else:  # systemd's stop: `sig` (SIGTERM, or SIGKILL) to the whole unit once the log shows `interrupt_on`
        proc = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
        log_file, deadline = tmp_path / "log", time.monotonic() + 20
        while interrupt_on not in (log_file.read_text() if log_file.exists() else "") and time.monotonic() < deadline:
            time.sleep(0.05)
        # every process of the run, as systemd's cgroup kill does (timeout(1) puts its child in its own group)
        table = _ppids()
        tree, todo = set(), [proc.pid]
        while todo:
            pid = todo.pop()
            tree.add(pid)
            todo += [int(c) for c, pp in table if int(pp) == pid and int(c) not in tree]
        for pid in tree:
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                pass
        assert len(tree) > 2, tree               # the script, timeout and the hanging Compose at least: the tree was read
        stdout, stderr = proc.communicate(timeout=30)
        out = subprocess.CompletedProcess(argv, proc.returncode, stdout, stderr)
        end = time.monotonic() + 10                 # every process of the run is gone (a zombie counts as gone)
        while (left := [p for p in tree if _alive(p)]) and time.monotonic() < end:
            time.sleep(0.05)
        assert not left, left
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
    return out, log, root / "stage-c-pilot.compose.yml"


def test_sh_dry(tmp_path):
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", "--dry-run")
    assert out.returncode == 0 and "decision: ARM TASK-0100" in out.stdout
    assert "compose" not in log and "logger" not in log and not ovr.exists()
    compile((tmp_path / "snippet.py").read_text(), "snippet", "exec")      # the in-container snippet parses


def test_sh_arm(tmp_path):
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0, out.stderr
    assert ovr.read_text() == OVERRIDE_JSON and json.loads(ovr.read_text())
    assert os.stat(ovr).st_mode & 0o777 == 0o600
    assert f"docker compose -p company-os --env-file .env -f docker-compose.yml -f {ovr} config --format json" in log
    assert "UP render private=1 w=true task=TASK-0100" in log
    assert all(f"{k}={v}" in log for k, v in IMAGES.items()) and f"COMPANY_OS_GIT_SHA={SHA_A}" in log
    assert "action=ARM reason=authorized task=TASK-0100" in log
    out, log2, _ = _run(tmp_path, "ARM TASK-0100", "true")                # already armed: nothing more
    assert log2.count("compose") == log.count("compose")


def test_sh_fence_kept(tmp_path):
    """R4a pre-review finding 3: a worker already armed for the requested task is not left armed once the API runs
    with the pause fence off; every tick reads the fence as part of the decision (DISARM pause_fence_off) and disarms."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and ovr.exists()
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", fence="false")
    assert out.returncode == 0 and "action=ARM " not in log2[len(log):]
    assert "action=DISARM reason=pause_fence_off" in log2[len(log):] and not ovr.exists()
    assert (tmp_path / "state").read_text().strip() == "false"


def test_sh_hung(tmp_path):
    """R4a-1 review finding 1: every Docker call is time-bounded. A hung read of the worker state is killed by the
    timeout, reads as UNKNOWN and the armed worker is disarmed: the timer never sits on an armed worker."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and ovr.exists()
    started = time.monotonic()
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true",
                          hang=f"exec {1:064x} printenv ENABLE_AUTONOMOUS_CODE_WRITE")   # the armed worker's ID
    assert time.monotonic() - started < 20
    assert out.returncode == 1 and "reason=worker_state_unknown" in log2[len(log):] and not ovr.exists()


@pytest.mark.parametrize("drift", ["image", "sha"])
def test_sh_rearm_rel(tmp_path, drift):
    """R4a-1v2 review finding 2: the already-armed shortcut also requires the pinned worker image and the source SHA
    the decision was validated against; a worker armed for the same task on other code is re-armed, not kept."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and ovr.exists()
    other = {"image": "sha256:" + "9" * 64, "sha": "f" * 40}[drift]
    (tmp_path / f"state.{drift}").write_text(other + "\n")
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true")
    assert out.returncode == 0, out.stderr
    assert log2.count("docker compose") == 2 * log.count("docker compose")        # recreated from the pinned images
    assert (tmp_path / "state.image").read_text().strip() == IMAGES["COMPANY_OS_IMAGE_WORKER"]
    assert (tmp_path / "state.sha").read_text().strip() == SHA_A


def test_timeout_budget_covers_the_worst_case():
    """R4a-1v2 review finding 1, recounted for R4a-1v12: systemd must never kill a run before the fallback stop and its
    read-back. The worst case (an ARM tick whose arm and disarm starts both fail) counts every bounded call: Docker
    calls incl. the configuration renders (10 s + 5 s), Compose `up` (60 s + 5 s), the python checks (5 s + 5 s) and
    the log lines with their stderr fallback (2 x (5 s + 5 s)); R5: the host marker check, the file trust phase and
    the two timer checks. The --stop-post branch is a separate run, budgeted in test_stop_post_budget."""
    import re
    script = _tick((ROOT / "scripts/stage-c-arm").read_text())

    def body(name):
        start = script.index(f"\n{name}() {{")
        return script[start:script.index("\n}\n", start)]
    docker = len(re.findall(r"\$\(docker |^\s*docker stop ", script, re.M))
    docker += len(re.findall(r"\$\(docker ", body("decide"))) * (script.count("$(decide)") - 1)      # asked 3 times
    docker += len(re.findall(r"\$\(docker ", body("new_worker"))) * (script.count("$(new_worker)") - 1)
    starts = len(re.findall(r"(?:&& |\bif )compose (?:arm|off) >", script))           # the arm and the disarm start
    docker += starts + body("compose").count("$(render -f")                           # off render each, arm render
    pythons = starts * body("compose").count('"$PY" -I')
    assert all("timeout --kill-after=5" in ln for ln in script.splitlines() if "logger -t" in ln or '"$PY" -I' in ln)
    logs = 2                                                     # an action line and OVERRIDE_LEFT, then exit
    assert (docker, starts, pythons) == (26, 2, 2), "update the documented worst case and this test together"
    # every lstat walk runs inside the one bounded trust call; the only other find is the marker's, bounded
    finds = [ln for ln in script.splitlines() if "$(find " in ln or "find \"$MARKER\"" in ln]
    assert sum("timeout --kill-after=5 5 find" in ln for ln in finds) == 1
    walks = "".join(script[script.index(f"\n{w}() {{"):script.index("\n}\n", script.index(f"\n{w}() {{"))]
                    for w in ("trusted_dir", "trusted_file", "trusted_exec"))
    assert all(ln in walks for ln in finds if "timeout" not in ln)
    assert re.search(r'TRUST_LIMIT=10\n.*\nif timeout --kill-after=5 "\$TRUST_LIMIT" "\$BASH" -c \\\n\s+"\$\(declare -f '
                     r'plain_path trusted_dir trusted_file trusted_exec trust_all;', script)
    timers = script.count("timeout --kill-after=5 5 systemctl is-")
    code = "\n".join(ln for ln in script.splitlines() if not ln.lstrip().startswith("#"))
    # no unbounded file command outside the bounded children (the trust walks, the override write)
    children = walks + body("trust_all") + body("write_override")
    loose = [ln for ln in code.splitlines() if re.search(r"(?<![-\w.])(rm|mktemp|date|find|chmod|mv|readlink|dirname|"
             r"cat|tee|tr) ", ln) and not re.search(r"fsop |timeout --kill-after", ln) and ln not in children]
    assert loose == [], loose
    assert timers == len(re.findall(r"\bsystemctl ", code)) == 2
    # local file operations: every call site is fsop (5 s + 5 s); the Compose ones run once per start
    sites = [ln for ln in code.splitlines() if "fsop " in ln and not ln.startswith("fsop()")]
    refusals = sum("action=REFUSED" in ln for ln in sites)        # those paths end the run at once
    clock = sum("ts=$(fsop date" in ln for ln in sites)            # counted with each log line
    in_compose = body("compose").count("fsop ")
    fs = len(sites) - refusals - clock - in_compose + starts * in_compose
    assert (refusals, clock, in_compose, fs) == (2, 1, 3, 11)
    budget = (docker * (10 + 5) + starts * (60 + 5) + pythons * (5 + 5) + logs * 3 * (5 + 5) + (5 + 5) + (10 + 5)
              + timers * (5 + 5) + fs * (5 + 5))
    assert budget == 755 and "= 26*15 + 2*65 + 2*10 + 2*30 + 10 + 15 + 2*10 + 11*10 = 755 s" in script
    assert 'STAGE_C_ARM_DOCKER_TIMEOUT:-10' in script and 'STAGE_C_ARM_COMPOSE_TIMEOUT:-60' in script
    unit = (ROOT / "scripts/systemd/stage-c-arm.service").read_text()
    limit = int(re.search(r"^TimeoutStartSec=(\d+)$", unit, re.M).group(1))
    assert limit > budget and f"worst case is {budget} s" in unit and f"TimeoutStartSec={limit}" in script


def _tick(script):
    """The script without its --stop-post branch (a separate run with its own budget)."""
    start = script.index('if [ "$STOPPOST" = 1 ]; then')
    return script[:start] + script[script.index("\nfi\n", start) + 4:]


def test_stderr_bounded():
    """Finding 7: a stderr that stops draining (the journal pipe) must not hold the run: every write to stderr goes
    through `timeout`, the logger fallback included."""
    script = (ROOT / "scripts/stage-c-arm").read_text()
    lines = [ln for ln in script.splitlines() if ">&2" in ln and not ln.lstrip().startswith("#")]
    assert lines and all("timeout --kill-after=5 5 printf" in ln for ln in lines)


def test_sh_hung_up(tmp_path):
    """R4a-1v3 pre-review finding 1: Compose runs through `env`, which bypassed the docker() limit. A Compose that
    hangs and ignores SIGTERM is killed after its limit plus the kill grace, both on arm and on the disarm recreate;
    the worker is then stopped and read back, and no ARM is ever logged."""
    started = time.monotonic()
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false",
                         extra={"FAKE_HANG_PREFIX": "compose", "STAGE_C_ARM_COMPOSE_TIMEOUT": "1"})
    assert time.monotonic() - started < 25            # 2 x (1 s + 5 s kill grace) + the short calls
    assert out.returncode == 1 and log.count(" up -d ") == 2              # the arming and the disarming recreate
    assert "action=ARM " not in log and "action=DISARM_STOP reason=compose_failed" in log and not ovr.exists()


@pytest.mark.parametrize("probe", ["decision", "fence"])
def test_sh_answer_fail(tmp_path, probe):
    """R4a-1v3 pre-review finding 2: a probe that prints an acceptable answer and then fails (or times out) is a
    failure. An unarmed worker is not armed; an armed one is disarmed (decision -> read_error, fence -> off)."""
    extra = {"decision": {"FAKE_DECISION_RC": "1"}, "fence": {"FAKE_FENCE_RC": "1"}}[probe]
    reason = {"decision": "read_error", "fence": "pause_fence_off"}[probe]
    out, log, ovr = _run(tmp_path / "unarmed", "ARM TASK-0100", "false", extra=extra) if (tmp_path / "unarmed").mkdir() \
        is None else None
    assert "stage-c-pilot" not in log and "action=ARM " not in log and not ovr.exists()
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")                     # armed normally first
    assert out.returncode == 0 and ovr.exists()
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", extra=extra)
    tail = log2[len(log):]
    assert f"reason={reason}" in tail and "action=ARM " not in tail and not ovr.exists()
    assert (tmp_path / "state").read_text().strip() == "false"                  # really recreated unarmed


def test_sh_arm_stopped(tmp_path):
    """R4a-1v3 pre-review finding 4: an operator's deliberate stop is kept on ARM too: no Compose, no start."""
    (tmp_path / "root").mkdir()
    (tmp_path / "root/stage-c-pilot.compose.yml").write_text(OVERRIDE_JSON)
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", error="stopped")
    assert out.returncode == 0, out.stderr
    assert "compose" not in log and "docker stop" not in log and not ovr.exists()
    assert "action=ARM_SKIPPED reason=worker_stopped task=TASK-0100" in log


def test_sh_rearms_for_a_new_task(tmp_path):
    """Armed for one task, a Start Pilot for another re-arms the worker for that task only (R3 finding 1)."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and (tmp_path / "state.task").read_text().strip() == "TASK-0100"
    out, log2, ovr = _run(tmp_path, "ARM TASK-0200", "true")
    assert out.returncode == 0, out.stderr
    assert log2.count("docker compose") == 2 * log.count("docker compose")    # recreated (cumulative log), not left as TASK-0100
    assert ovr.read_text() == override_json("TASK-0200") and json.loads(ovr.read_text())
    assert (tmp_path / "state.task").read_text().strip() == "TASK-0200"
    assert "action=ARM reason=authorized task=TASK-0200" in log2


@pytest.mark.parametrize("error", ["inspect", "flag"], ids=["i", "f"])
@pytest.mark.parametrize("arm", [False, True], ids=["d", "a"])
@pytest.mark.parametrize("fail", [False, True], ids=["ok", "stop"])
@pytest.mark.parametrize("armed", ["true", "false"], ids=["on", "off"])
def test_sh_unk(tmp_path, error, arm, fail, armed):
    (tmp_path / "root").mkdir()
    (tmp_path / "root/stage-c-pilot.compose.yml").write_text(OVERRIDE_JSON)
    decision = "ARM TASK-0100" if arm else "DISARM stage_c_authorization_missing"
    out, log, ovr = _run(tmp_path, decision, armed, error=error, compose_fail=fail)
    assert out.returncode == (1 if arm else 0), out.stderr
    assert not ovr.exists()
    assert " up -d --no-deps --no-build --pull never company-worker" in log
    assert ("docker stop -t 5 company-worker" in log) == fail
    assert f"action={'DISARM_STOP' if fail else 'DISARM'} " in log


@pytest.mark.parametrize("stop", ["fail", "ignored", "unreadable"])
@pytest.mark.parametrize("arm", [False, True], ids=["d", "a"])
def test_sh_stop_unv(tmp_path, stop, arm):
    """R3 review finding 3: when the worker cannot be recreated and `docker stop` fails, is ignored, or its result
    cannot be read back, the worker may still be running armed. The timer must not claim a disarm: DISARM_FAILED,
    exit 1, and the override is still removed so nothing can re-arm from it. The next tick tries again."""
    (tmp_path / "root").mkdir()
    (tmp_path / "root/stage-c-pilot.compose.yml").write_text(OVERRIDE_JSON)
    decision = "ARM TASK-0100" if arm else "DISARM stage_c_authorization_missing"
    out, log, ovr = _run(tmp_path, decision, "true", compose_fail=True, stop=stop)
    assert out.returncode == 1, out.stderr
    assert "docker stop -t 5 company-worker" in log and "action=DISARM_FAILED " in log
    assert "DISARM_STOP" not in log and "action=DISARM " not in log
    assert not ovr.exists()
    out, log2, _ = _run(tmp_path, "DISARM stage_c_authorization_missing", "true", compose_fail=True)   # stop works now
    assert out.returncode == 0 and "action=DISARM_STOP " in log2[len(log):]


@pytest.mark.parametrize("decision", ["DISARM stage_c_authorization_missing", "junk"], ids=["auth", "junk"])
def test_sh_disarm(tmp_path, decision):
    (tmp_path / "root").mkdir()
    (tmp_path / "root/stage-c-pilot.compose.yml").write_text(OVERRIDE_JSON)
    out, log, ovr = _run(tmp_path, decision, "true")
    assert out.returncode == 0, out.stderr
    assert not ovr.exists()
    assert "UP render private=1 w=false task=" in log
    reason = "stage_c_authorization_missing" if decision != "junk" else "read_error"
    assert f"action=DISARM reason={reason} task=-" in log
    out, log2, _ = _run(tmp_path, decision, "false")                        # already off: nothing more
    assert log2.count("compose") == log.count("compose")


def test_sh_stopped(tmp_path):
    """A verified-stopped worker is off (printenv fails on it): DISARM leaves it stopped, never restarts it."""
    (tmp_path / "root").mkdir()
    (tmp_path / "root/stage-c-pilot.compose.yml").write_text(OVERRIDE_JSON)
    out, log, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "true", error="stopped")
    assert out.returncode == 0, out.stderr
    assert not ovr.exists() and "compose" not in log and "docker stop" not in log


@pytest.mark.parametrize("case", ["same", "other", "unarmed", "unverified"])
def test_sh_sym(tmp_path, case):
    """R4a-1v4 review finding 1: an override path that is a symlink disarms the worker, also when it is already armed
    for the very task, image and SHA the decision names (the shortcut runs after this check). Only the link goes."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and ovr.exists()
    if case == "other":
        (tmp_path / "state.task").write_text("TASK-0200\n")
    target = tmp_path / "target.yml"
    target.write_text("keep me\n")
    ovr.unlink()
    ovr.symlink_to(target)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "false" if case == "unarmed" else "true",
                          compose_fail=case == "unverified", stop="ignored" if case == "unverified" else "")
    tail = log2[len(log):]
    assert out.returncode == 1 and "action=ARM " not in tail and "stage-c-pilot" not in tail
    assert not ovr.is_symlink() and not ovr.exists() and target.read_text() == "keep me\n"
    if case == "unverified":
        assert "action=DISARM_FAILED reason=override_symlink" in tail
    else:
        assert "action=DISARM reason=override_symlink task=TASK-0100" in tail
        assert (tmp_path / "state").read_text().strip() == "false"           # recreated unarmed


def test_sh_symlink_stopped(tmp_path):
    (tmp_path / "root").mkdir()
    target = tmp_path / "target.yml"
    target.write_text("keep me\n")
    (tmp_path / "root/stage-c-pilot.compose.yml").symlink_to(target)
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", error="stopped")
    assert out.returncode == 0 and "compose" not in log and "docker stop" not in log
    assert not ovr.is_symlink() and target.read_text() == "keep me\n"


def test_sh_recreate(tmp_path):
    """R4a-1v4 review finding 2: `docker start` would resume a stopped worker with the environment it was armed with.
    The supported restart, `stage-c-arm --recreate`, recreates it from the pinned images without the override, and
    only a later ARM decision arms it again; a revoked authorization leaves it unarmed."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and ovr.exists()
    (tmp_path / "state.stopped").write_text("false\n")                       # stopped while armed
    out, log2, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "true", "--recreate")
    tail = log2[len(log):]
    assert out.returncode == 0, out.stderr
    assert "up -d --force-recreate --no-deps --no-build --pull never company-worker" in tail
    assert "UP render private=1 w=false task=" in tail and "stage-c-pilot" not in tail
    assert "action=DISARM reason=operator_recreate task=-" in tail and not ovr.exists()
    assert (tmp_path / "state").read_text().strip() == "false" and not (tmp_path / "state.task").exists()
    assert (tmp_path / "state.image").read_text().strip() == IMAGES["COMPANY_OS_IMAGE_WORKER"]
    assert (tmp_path / "state.sha").read_text().strip() == SHA_A
    out, log3, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "false")   # next tick: stays unarmed
    assert out.returncode == 0 and "compose" not in log3[len(log2):] and not ovr.exists()


def test_sh_recreate_fail(tmp_path):
    (tmp_path / "root").mkdir()
    (tmp_path / "root/stage-c-pilot.compose.yml").write_text(OVERRIDE_JSON)
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", "--recreate", compose_fail=True)
    assert out.returncode == 1 and "action=DISARM_STOP reason=operator_recreate" in log and not ovr.exists()
    assert f"-f {ovr}" not in log and "docker stop -t 5 company-worker" in log


# ------------------------------------------------- R4a-1v5: every exit path acts on the worker (state matrix)
def _armed_first(tmp_path):
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and ovr.exists()
    return log


def test_sh_ovr_dir(tmp_path):
    """An override path that is not a regular file (here a directory) is treated like a symlink: disarm, never arm."""
    log = _armed_first(tmp_path)
    (tmp_path / "state.task").write_text("TASK-0200\n")                       # armed for another task
    ovr = tmp_path / "root/stage-c-pilot.compose.yml"
    ovr.unlink()
    ovr.mkdir()
    out, log2, _ = _run(tmp_path, "ARM TASK-0100", "true")
    tail = log2[len(log):]
    assert out.returncode == 1 and "action=ARM " not in tail and "stage-c-pilot" not in tail
    assert "action=DISARM reason=override_symlink" in tail and (tmp_path / "state").read_text().strip() == "false"
    assert "action=OVERRIDE_LEFT reason=override_symlink" in tail                # reported, the tick fails
    assert ovr.is_dir()                                                        # never removed recursively
    out, log3, _ = _run(tmp_path, "DISARM stage_c_authorization_missing", "false")   # already off: still reported
    assert out.returncode == 1 and "action=OVERRIDE_LEFT" in log3[len(log2):]


def test_sh_ovr_write(tmp_path):
    """set -e must not end the run with a worker still armed for another task: an override that cannot be written
    (unwritable directory, full disk) disarms it. The rendered configuration cannot be written there either, so the
    worker is stopped and read back."""
    log = _armed_first(tmp_path)
    (tmp_path / "state.task").write_text("TASK-0200\n")
    root = tmp_path / "root"
    (root / "stage-c-pilot.compose.yml").unlink()
    root.chmod(0o500)
    try:
        out, log2, _ = _run(tmp_path, "ARM TASK-0100", "true")
    finally:
        root.chmod(0o700)
    tail = log2[len(log):]
    assert out.returncode == 1 and "action=ARM " not in tail
    assert "action=DISARM_STOP reason=override_write_failed" in tail and "docker stop -t 5 company-worker" in tail
    assert not [p for p in root.iterdir() if p.name.startswith(".stage-c-pilot.")]   # no temp file left


def test_sh_no_dir(tmp_path):
    """A missing /opt/company-os used to end the run (set -e) before anything was done. Now the inputs are unreadable:
    the armed worker is stopped and read back."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", extra={"STAGE_C_ARM_DIR": str(tmp_path / "missing")})
    tail = log2[len(log):]
    assert out.returncode == 0 and "docker stop -t 5 company-worker" in tail and "compose" not in tail
    assert "action=DISARM_STOP reason=bad_inputs" in tail
    assert not ovr.exists()


@pytest.mark.parametrize("decision", ["DISARM stage_c_authorization_revoked", "ARM TASK-0200"], ids=["rev", "oth"])
def test_sh_disarm_rb(tmp_path, decision):
    """A Compose run that reports success but leaves the worker armed (or, on ARM, armed for another task) is neither
    a disarm nor an arm: the worker is stopped and read back."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, decision, "true", extra={"FAKE_COMPOSE_NOOP": "1"})
    tail = log2[len(log):]
    assert "action=DISARM " not in tail and "action=ARM " not in tail
    assert "docker stop -t 5 company-worker" in tail and "action=DISARM_STOP" in tail and not ovr.exists()


@pytest.mark.parametrize("drift", ["fence", "sha"])
def test_sh_arm_rb(tmp_path, drift):
    """An arm counts only when the recreated worker reads back armed for the task on the pinned SHA, and the pause
    fence is still on after Compose (the API may be recreated meanwhile). Otherwise it is disarmed, never ARM-logged."""
    extra = {"fence": {"FAKE_FENCE_AFTER": "false"}, "sha": {"FAKE_COMPOSE_NOSHA": "1"}}[drift]
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", extra=extra)
    assert out.returncode == 1 and "action=ARM " not in log and not ovr.exists()
    assert "action=DISARM reason=compose_failed" in log and (tmp_path / "state").read_text().strip() == "false"


def test_sh_bad_pin(tmp_path):
    """A later malformed or duplicate definition of a pin never lets an earlier valid one through."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true",
                          pins_extra="COMPANY_OS_IMAGE_WORKER=sha256:" + "9" * 63 + "\n")
    tail = log2[len(log):]
    assert "PGOPTIONS" not in tail and "compose" not in tail                      # no decision, no Compose
    assert "action=DISARM_STOP reason=bad_inputs" in tail and not ovr.exists()


def test_sh_recreate_new(tmp_path):
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", "--recreate")
    assert out.returncode == 0 and "up -d --force-recreate --no-deps --no-build --pull never company-worker" in log
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "false")                  # the timer never forces it
    assert "--force-recreate" not in log2[len(log):]


def test_sh_zero_limit(tmp_path):
    """A limit of 0 would disable `timeout`; it falls back to the default bound (10 s) instead. One hung call: the
    fake hangs only the first matching read, so 25 s leaves 15 s for the rest of the run even on one slow CPU (the
    production gateway's checks container); it hung the identical disarm read-back too and ran out of margin there."""
    started = time.monotonic()
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", hang=f"exec {0:064x} printenv ENABLE_AUTONOMOUS_CODE_WRITE",
                         extra={"STAGE_C_ARM_DOCKER_TIMEOUT": "0"})
    assert time.monotonic() - started < 25 and out.returncode == 1 and "reason=worker_state_unknown" in log


def test_sh_task_read(tmp_path):
    """A Docker error or timeout reading the armed task is a failed read, not an unarmed worker: verified disarm."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", error="task")
    tail = log2[len(log):]
    assert out.returncode == 1 and "stage-c-pilot" not in tail and "action=ARM " not in tail
    assert "action=DISARM reason=worker_state_unknown" in tail and (tmp_path / "state").read_text().strip() == "false"


def test_sh_stop_mid(tmp_path):
    """The decision is asked again after the arming Compose run: a Stop Pilot in between disarms in the same tick."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", extra={"FAKE_DECISION_AFTER": "DISARM stage_c_authorization_missing"})
    assert out.returncode == 1 and "action=ARM " not in log and not ovr.exists()
    assert "action=DISARM reason=compose_failed" in log and (tmp_path / "state").read_text().strip() == "false"


@pytest.mark.parametrize("decision,armed,error,rc", [
    ("ARM TASK-0100", "true", "inspect", 1),                      # running state unreadable
    ("DISARM stage_c_authorization_missing", "true", "", 1),      # armed against the decision
    ("ARM TASK-0100", "true", "flag", 1),                         # unreadable
    ("DISARM stage_c_authorization_missing", "false", "", 0),
    ("ARM TASK-0100", "false", "", 0),                            # pending arm, nothing unsafe
    ("DISARM stage_c_authorization_missing", "false", "inspect", 1),   # R4a-1v6 finding 2: flag off, running unknown
    ("DISARM stage_c_authorization_missing", "true", "stopped", 0),    # verified stopped: off
], ids=["norun", "armed", "unread", "off", "pending", "offunk", "stop"])
def test_sh_dry_rc(tmp_path, decision, armed, error, rc):
    out, log, ovr = _run(tmp_path, decision, armed, "--dry-run", error=error)
    assert out.returncode == rc and "compose" not in log and "logger" not in log


# ----------------------------------------------- R4a-1v7: host guards, API image, re-check before Compose
@pytest.mark.parametrize("case", ["ledger", "marker"])
def test_sh_refuse(tmp_path, case):
    """Before any read or Docker call: a release ledger (the production host) refuses with exit 3, a missing Stage C
    host marker with exit 4. Neither runs the decision nor touches the worker."""
    ledger = tmp_path / "ledger.json"
    if case == "ledger":
        ledger.write_text("{}")
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", marker=case != "marker",
                         extra={"STAGE_C_ARM_EXTRA_LEDGER": str(ledger)})
    assert out.returncode == {"ledger": 3, "marker": 4}[case]
    assert "docker" not in log and "action=REFUSED reason=" + {"ledger": "production_ledger",
                                                               "marker": "not_stage_c_host"}[case] in log


def test_sh_marker(tmp_path):
    m = tmp_path / "stage-c-host"
    m.write_text("")
    m.chmod(0o666)                                                                # world-writable: refused
    out, log, _ = _run(tmp_path, "ARM TASK-0100", "true")
    assert out.returncode == 4 and "docker" not in log


def test_sh_api_img(tmp_path):
    """The decision runs inside company-api: from any image but the pinned API image it is not trusted (DISARM)."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", extra={"FAKE_API_IMAGE": "sha256:" + "9" * 64})
    tail = log2[len(log):]
    assert "PGOPTIONS" not in tail and "action=ARM " not in tail and not ovr.exists()
    assert "action=DISARM reason=api_image_mismatch" in tail and (tmp_path / "state").read_text().strip() == "false"


def test_sh_recheck(tmp_path):
    """A Stop Pilot between the first decision and Compose never reaches the worker: no arming Compose at all."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false",
                         extra={"FAKE_DECISION_2": "DISARM stage_c_authorization_missing"})
    assert out.returncode == 1 and "stage-c-pilot" not in log and "action=ARM " not in log and not ovr.exists()
    assert "reason=changed_before_arm" in log


@pytest.mark.parametrize("bad", ["image", "unread", "env", "pub"])
@pytest.mark.parametrize("path", ["arm", "disarm", "recreate"])
def test_sh_pin(tmp_path, path, bad):
    """R4a-1v8/v11 reviews: no Compose start (arm, disarm, --recreate) runs unless the effective configuration
    it would start is the intended state (pinned image; write flag and armed task as intended); otherwise nothing
    starts and the worker is stopped and read back. "env": the base sets the write flag on, or the arm names another
    task. "pub" (R5): the arm without publication on, or an off configuration with publication on."""
    extra = {"image": {"FAKE_RESOLVED_IMAGE": "sha256:" + "9" * 64}, "unread": {"FAKE_CONFIG_FAIL": "1"},
             "env": {"FAKE_CONFIG_TASK": "TASK-9999"} if path == "arm" else {"FAKE_BASE_WRITE": "true"},
             "pub": {"FAKE_CONFIG_PUB": "false"} if path == "arm" else {"FAKE_BASE_PUB": "true"}}[bad]
    decision, armed, args = {"arm": ("ARM TASK-0100", "false", ()),
                             "disarm": ("DISARM stage_c_authorization_missing", "true", ()),
                             "recreate": ("DISARM stage_c_authorization_missing", "true", ("--recreate",))}[path]
    out, log, ovr = _run(tmp_path, decision, armed, *args, extra=extra)
    assert "w=true" not in log and "action=ARM " not in log and not ovr.exists()
    if path == "arm" and bad in ("env", "pub"):   # the arming configuration is refused; the off configuration is valid
        assert out.returncode == 1 and "action=DISARM reason=compose_failed" in log
        assert (tmp_path / "state").read_text().strip() == "false"
        return
    assert " up -d " not in log and "action=DISARM " not in log
    assert "docker stop -t 5 company-worker" in log and "action=DISARM_STOP" in log
    assert out.returncode == (0 if path == "disarm" else 1)


@pytest.mark.parametrize("drift", ["none", "image", "sha", "publish"])
def test_sh_dry_other(tmp_path, drift):
    """--dry-run agrees with the tick: armed for the task but on another worker image or SHA, or without publication,
    is not OK (exit 1); armed exactly as the tick arms it is (exit 0)."""
    log = _armed_first(tmp_path)
    if drift != "none":
        (tmp_path / f"state.{drift}").write_text({"image": "sha256:" + "9" * 64, "sha": "f" * 40,
                                                  "publish": "false"}[drift] + "\n")
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", "--dry-run")
    assert out.returncode == (drift != "none") and "compose" not in log2[len(log):]


# ------------------------------------------- R4a-1v12: file trust, interpreter, full configuration, render, by ID
def _mutate(tmp_path, case):
    host = tmp_path / "opt"
    if case == "dir":
        host.chmod(0o775)                                          # group-writable working directory
    elif case == "env":
        (host / ".env").chmod(0o666)
    elif case == "ln":
        os.link(host / "docker-compose.yml", tmp_path / "hard")    # a second name: nlink 2
    elif case == "sym":
        (tmp_path / "pins").write_text((host / "pilot-images.env").read_text())
        (host / "pilot-images.env").unlink()
        (host / "pilot-images.env").symlink_to(tmp_path / "pins")
    elif case == "ovr":
        (tmp_path / "root").chmod(0o777)
    elif case == "top":
        tmp_path.chmod(0o770)                                      # a parent of every trusted path
    elif case == "pyd":
        (tmp_path / "usr/bin").chmod(0o777)                        # the interpreter's directory


@pytest.mark.parametrize("case", ["dir", "env", "ln", "sym", "ovr", "top", "pyd"])
def test_sh_trust(tmp_path, case):
    """Finding 1/2: every file root trusts (DIR and parents, the Compose file, .env, the pins, the SHA, the override's
    directory, the interpreter's chain) is a plain file or directory owned by root or the caller and not group/world-
    writable. Otherwise the inputs are unreadable: the armed worker is stopped, no decision and no Compose."""
    log = _armed_first(tmp_path)
    _mutate(tmp_path, case)
    try:
        out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true")
    finally:
        tmp_path.chmod(0o700)
    tail = log2[len(log):]
    assert "PGOPTIONS" not in tail and "compose" not in tail and "action=DISARM_STOP reason=bad_inputs" in tail


@pytest.mark.parametrize("py", [None, "python3"], ids=["unset", "rel"])
def test_sh_py(tmp_path, py):
    """Finding 2: the configuration check runs a fixed absolute interpreter, never python3 from PATH (the checks image
    has none in /usr/bin); a missing default (unset) or a relative override is untrusted: bad_inputs."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", extra={"STAGE_C_ARM_PYTHON": py})
    assert "action=DISARM_STOP reason=bad_inputs" in log2[len(log):]


def _set(mode_, key, value, env=False):
    def patch(mode, svc, doc):
        if mode_ in (mode, "both"):
            (svc["environment"] if env else svc)[key] = value
    return patch


CFG = {"cmd": _set("both", "command", ["sh", "-c", "id"]), "ep": _set("both", "entrypoint", ["sh"]),
       "vol": _set("both", "volumes", WORKER["volumes"] + [{"type": "bind", "source": "/var/run/docker.sock",
                                                            "target": "/var/run/docker.sock"}]),
       "envk": _set("both", "PYTHONPATH", "/srv/company-coder/jobs", env=True),
       "envv": _set("both", "REASONER_URL", "http://evil:8100", env=True),
       "net": _set("both", "networks", {"default": None, "reasoner-net": None, "review-net": None}),
       "usd": _set("both", "GH_TOKEN", "${OTHER}", env=True)}


@pytest.mark.parametrize("case", list(CFG))
def test_sh_cfg(tmp_path, case):
    """Finding 3: a disarm (or --recreate) starts nothing whose effective configuration could change what the worker
    runs or its write authority: an explicit command or entrypoint, another mount, environment key or network, a
    pinned value changed, or a "$" that `up` could interpolate. The worker is stopped instead."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "true", cfg=CFG[case])
    tail = log2[len(log):]
    assert " up -d " not in tail and "action=DISARM " not in tail and "action=DISARM_STOP" in tail


@pytest.mark.parametrize("case", ["user", "tok"])
def test_sh_cfg_arm(tmp_path, case):
    """Finding 3: the arm render must equal the off render except the write flag and the armed task."""
    patch = {"user": _set("arm", "user", "0"), "tok": _set("arm", "GH_TOKEN", "other", env=True)}[case]
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", cfg=patch)
    assert out.returncode == 1 and "w=true" not in log and "action=ARM " not in log
    assert "action=DISARM reason=compose_failed" in log and (tmp_path / "state").read_text().strip() == "false"


def test_cfg_pins_compose():
    """The fixed expectation of the check is docker-compose.yml's company-worker."""
    import ast
    import re
    import yaml
    worker = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["company-worker"]
    script = (ROOT / "scripts/stage-c-arm").read_text()
    keys, env, nets = (ast.literal_eval(re.search(rf"^{n} = (\{{.*\}})$", script, re.M).group(1))
                       for n in ("KEYS", "ENV", "NETS"))
    assert keys == set(worker) and env == set(worker["environment"])
    assert nets == {n: yaml.safe_load((ROOT / "docker-compose.yml").read_text())["networks"][n] for n in worker["networks"]}
    assert worker["environment"]["REASONER_URL"] in script and worker["container_name"] == "company-worker"
    assert worker["environment"]["ENABLE_AUTOMATIC_EXTERNAL_RELEASE"] == "${ENABLE_AUTOMATIC_EXTERNAL_RELEASE:-false}"
    assert 'e["ENABLE_AUTOMATIC_EXTERNAL_RELEASE"] == "false"' in script
    assert worker["environment"]["STAGE_C_PUBLISH_ENABLED"] == "false" and 'e["STAGE_C_PUBLISH_ENABLED"] == "false"' in script
    assert worker["volumes"] == ["/srv/company-coder/jobs:/srv/company-coder/jobs"] and worker["read_only"] is True
    assert set(worker["networks"]) == {"default", "reasoner-net"} and worker["cap_drop"] == ["ALL"]
    assert worker["security_opt"] == ["no-new-privileges:true"] and "command" not in worker


def test_sh_render(tmp_path):
    """Finding 4: `up` starts exactly the checked render: one private (0600) file in the override's directory, no
    Compose file or .env re-read, removed afterwards."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and "UP render private=1 w=true task=TASK-0100" in log
    up = [ln for ln in log.splitlines() if " up -d " in ln]
    assert len(up) == 1 and up[0].count(" -f ") == 1 and f" -f {tmp_path}/root/.stage-c-render." in up[0]
    assert "docker-compose.yml" not in up[0] and ".env" not in up[0]
    assert sorted(p.name for p in (tmp_path / "root").iterdir()) == ["stage-c-pilot.compose.yml"]
    assert json.loads((tmp_path / "state.render").read_text())["services"]["company-worker"]["image"] == \
        IMAGES["COMPANY_OS_IMAGE_WORKER"]


def test_sh_swap(tmp_path):
    """Finding 5: the worker is read by the ID resolved once; a worker replaced after that (here by one armed for the
    same task on the pinned release) is unknown, never a mix of two containers: verified disarm."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true", extra={"FAKE_SWAP": "1"})
    tail = log2[len(log):]
    assert out.returncode == 1 and "action=DISARM reason=worker_state_unknown" in tail


def test_sh_disarm_img(tmp_path):
    """Finding 6: a disarm counts only when the recreated worker reads back unarmed on the pinned image."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "true",
                          extra={"FAKE_UP_IMAGE": "sha256:" + "9" * 64})
    tail = log2[len(log):]
    assert "action=DISARM " not in tail and "action=DISARM_STOP" in tail and "docker stop -t 5 company-worker" in tail


def test_sh_sweep(tmp_path):
    """A killed run (no interrupt trap in R4a-1) can leave a temp file holding secrets; the next acting tick removes it."""
    (tmp_path / "root").mkdir()
    left = [tmp_path / "root/.stage-c-render.abc123", tmp_path / "root/.stage-c-pilot.abc123"]
    for f in left:
        f.write_text("secret\n")
    out, log, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "false")
    assert out.returncode == 0 and not any(f.exists() for f in left)


def _net(mode_, name, value, attach=False):
    def patch(mode, svc, doc):
        if mode_ in (mode, "both"):
            (svc["networks"] if attach else doc["networks"])[name] = value
    return patch


NET = {"ext": _net("both", "reasoner-net", {"name": "company-review-net", "external": True}),
       "drv": _net("both", "default", {"name": "company-os", "driver": "macvlan"}),
       "alias": _net("both", "reasoner-net", {"aliases": ["company-reasoner"]}, attach=True),
       "ip": _net("both", "default", {"ipv4_address": "172.30.0.9"}, attach=True)}


@pytest.mark.parametrize("case", list(NET))
def test_sh_net(tmp_path, case):
    """v13 review finding 3: an allowed network key bound to another network definition (external, another name or
    driver) or attached with options (aliases, a fixed address) is refused; the worker is stopped, not recreated."""
    log = _armed_first(tmp_path)
    out, log2, ovr = _run(tmp_path, "DISARM stage_c_authorization_missing", "true", cfg=NET[case])
    tail = log2[len(log):]
    assert " up -d " not in tail and "action=DISARM " not in tail and "action=DISARM_STOP" in tail


def test_sh_net_arm(tmp_path):
    """The arm render's network definitions must be the base ones too, not only the worker's network keys."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", cfg=_net("arm", "default", {"name": "host-lan",
                                                                                         "external": True}))
    assert out.returncode == 1 and "w=true" not in log and "action=DISARM reason=compose_failed" in log


@pytest.mark.parametrize("f", [".pilot-source-sha", "pilot-images.env"], ids=["sha", "pins"])
def test_sh_fifo(tmp_path, f):
    """v13 review finding 1: an untrusted input is never opened. A FIFO in place of an input would block the read
    until systemd kills the run with the worker still armed; it fails the trust check, nothing reads it, and the
    armed worker is stopped at once."""
    log = _armed_first(tmp_path)
    (tmp_path / "opt" / f).unlink()
    os.mkfifo(tmp_path / "opt" / f)
    started = time.monotonic()
    try:
        out, log2, ovr = _run(tmp_path, "ARM TASK-0100", "true")
    finally:
        (tmp_path / "opt" / f).unlink()
    assert time.monotonic() - started < 20 and "action=DISARM_STOP reason=bad_inputs" in log2[len(log):]


def test_sh_pre_up(tmp_path):
    """Final review 1: a Stop Pilot while the override is written and the renders are checked starts nothing armed:
    the decision is asked again immediately before the arming `up`."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", extra={"FAKE_DECISION_3": "DISARM stage_c_authorization_revoked"})
    assert out.returncode == 1 and "w=true" not in log and "action=ARM " not in log
    assert "action=DISARM reason=compose_failed" in log and (tmp_path / "state").read_text().strip() == "false"


def test_sh_ext_rel(tmp_path):
    """Final review 2: automatic external release stays off on every start (off render, hence the arm render): .env
    enabling it in both renders arms nothing."""
    patch = _set("both", "ENABLE_AUTOMATIC_EXTERNAL_RELEASE", "true", env=True)
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", cfg=patch)
    assert "w=true" not in log and "action=ARM " not in log and out.returncode == 1


# ------------------------------------------------------------------------------- R5 G5: publication is part of the arm
def test_pub(tmp_path):
    """G5. Break caught: STAGE_C_PUBLISH_ENABLED interpolated from the host .env turns publication on outside Start
    Pilot. The base worker pins it to "false" like the code-write flag; only the arm override turns it on, disarm
    removes it, a worker armed without it (an older override) is re-armed, and a worker with publication on but the
    write flag off (a hand-made override) is not "off": DISARM recreates it without."""
    import yaml
    env = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]["company-worker"]["environment"]
    assert env["STAGE_C_PUBLISH_ENABLED"] == "false" and env["ENABLE_AUTONOMOUS_CODE_WRITE"] == "false"
    assert "STAGE_C_ARMED_TASK" not in env
    a, b, c = (tmp_path / n for n in "abc")
    for d in (a, b, c):
        d.mkdir()
    out, log, ovr = _run(a, "ARM TASK-0100", "false")
    assert out.returncode == 0, out.stderr
    env = json.loads(ovr.read_text())["services"]["company-worker"]["environment"]
    assert env == {"ENABLE_AUTONOMOUS_CODE_WRITE": "true", "STAGE_C_ARMED_TASK": "TASK-0100",
                   "STAGE_C_PUBLISH_ENABLED": "true"}
    assert (a / "state.publish").read_text().strip() == "true"
    out, log, ovr = _run(a, "DISARM stage_c_authorization_consumed", "true")   # disarm removes it again
    assert out.returncode == 0 and not ovr.exists()
    assert (a / "state.publish").read_text().strip() == "false"
    out, log, _ = _run(a, "ARM TASK-0100", "false", "--dry-run")
    assert "STAGE_C_PUBLISH_ENABLED=false" in out.stdout
    # re-arm a worker armed for the task without publication
    _run(b, "ARM TASK-0100", "false")
    (b / "state.publish").write_text("false\n")
    out, log, ovr = _run(b, "ARM TASK-0100", "true")
    assert out.returncode == 0, out.stderr
    assert log.count(" up -d ") == 2 and (b / "state.publish").read_text().strip() == "true"
    # stray publication with the write flag off
    (c / "state.publish").write_text("true\n")
    out, log, ovr = _run(c, "DISARM stage_c_authorization_missing", "false")
    assert out.returncode == 0, out.stderr
    assert "UP render private=1 w=false task=" in log and (c / "state.publish").read_text().strip() == "false"


# ------------------------------------------------------------- R5 F2: an interrupted arm is disarmed (verified)
def test_sh_stop_during_the_arm_disarms(tmp_path):
    """`systemctl stop` (SIGTERM to the unit) while the arming Compose runs: one verified disarm, exit 143, no ARM,
    and no rendered configuration (it holds secrets) left behind."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", extra={"FAKE_HANG_ARM": "1"}, interrupt_on="arming")
    assert out.returncode == 143, out.stderr
    assert "action=ARM " not in log and "action=DISARM reason=interrupted" in log and not ovr.exists()
    assert (tmp_path / "state").read_text().strip() == "false"
    assert not list((tmp_path / "root").glob(".stage-c-*"))


def test_stop_timeout_covers_the_interrupted_disarm():
    """TimeoutStopSec covers one bounded call in progress (a Compose `up`) plus one whole disarm: the off render and
    its check, `up`, the new worker's two read-backs, the fallback stop and its read-back, two log lines."""
    import re
    unit = (ROOT / "scripts/systemd/stage-c-arm.service").read_text()
    stop = int(re.search(r"^TimeoutStopSec=(\d+)$", unit, re.M).group(1))
    disarm = (10 + 5) + (5 + 5) + 3 * (5 + 5) + (60 + 5) + 2 * (10 + 5) + 2 * (10 + 5) + (5 + 5) + 2 * 3 * (5 + 5)
    assert disarm == 250 and stop > (60 + 5) + (5 + 5) + disarm and "= 65 + 10 + 250" in unit


# ------------------------------------------------------------- R5: the SIGKILL-safe fail-safe (ExecStopPost=)
def _unit():
    return (ROOT / "scripts/systemd/stage-c-arm.service").read_text()


def _off_or_stopped(tmp_path):
    st = tmp_path / "state.stopped"
    if st.exists() and st.read_text().strip() == "false":
        return "stopped"
    flag, pub = ((tmp_path / f).read_text().strip() for f in ("state", "state.publish"))
    return "off" if (flag, pub) == ("false", "false") else f"ON {flag} {pub}"


SP = {"off": ("false", "false", "", "", "CHECKED_OFF", 0), "ovr": ("false", "false", "", "", "DISARM_STOP", 0),
      "arm": ("true", "true", "", "", "DISARM_STOP", 0),
      "pub": ("false", "true", "", "", "DISARM_STOP", 0), "unk": ("true", "true", "inspect", "", "DISARM_STOP", 0),
      "down": ("true", "true", "stopped", "", "CHECKED_OFF", 0),
      "fail": ("true", "true", "", "fail", "DISARM_FAILED", 1)}


@pytest.mark.parametrize("case", list(SP))
def test_sp(tmp_path, case):
    """--stop-post: a worker verified off (or not running) is left as it is; anything else, unreadable included, is
    stopped and read back; so is any worker while the override is still in place (an arm never verified off).
    Override and rendered leftovers (secrets) go either way; no decision, no Compose."""
    flag, pub, error, stop, action, rc = SP[case]
    (tmp_path / "root").mkdir()
    left = [".stage-c-render.abc123"] + ([] if case in ("off", "down") else ["stage-c-pilot.compose.yml"])
    for f in left:
        (tmp_path / "root" / f).write_text("x")
    (tmp_path / "state.publish").write_text(pub + "\n")
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", flag, "--stop-post", error=error, stop=stop)
    assert out.returncode == rc, out.stderr
    assert f"action={action} reason=unclean_exit" in log and "compose" not in log and "PGOPTIONS" not in log
    assert ("docker stop" in log) == (action != "CHECKED_OFF")
    assert not ovr.exists() and not list((tmp_path / "root").glob(".stage-c-*"))


def test_unit_stop_post(tmp_path):
    """The unit runs --stop-post, under the tick lock, after every run whose SERVICE_RESULT is not success (a SIGKILL
    gives "signal", a start timeout "timeout"); a tick skipped on a busy lock exits 75, which counts as success."""
    import re
    import shlex
    unit = _unit()
    arm = re.search(r"^ExecStart=/usr/bin/flock -n -E 75 /run/stage-c-arm.lock (/\S+/stage-c-arm)$", unit, re.M).group(1)
    assert re.search(r"^SuccessExitStatus=75$", unit, re.M) and not re.search(r"\bexit 75\b", (ROOT / "scripts/stage-c-arm").read_text())
    post = re.findall(r"^ExecStopPost=(.*)$", unit, re.M)
    assert len(post) == 1 and post[0].startswith("/bin/sh -c '") and arm in post[0]
    cmd = shlex.split(post[0].replace("$$", "$"))[2].replace("/usr/bin/flock", str(tmp_path / "flock"))
    (tmp_path / "flock").write_text('#!/bin/sh\necho "$*" > "$OUT"\n')
    (tmp_path / "flock").chmod(0o755)
    for result in ("success", "signal", "timeout", "exit-code", ""):
        out = tmp_path / "out"
        out.unlink(missing_ok=True)
        subprocess.run(["sh", "-c", cmd], env={"SERVICE_RESULT": result, "OUT": str(out), "PATH": "/usr/bin:/bin"},
                       check=True, timeout=10)
        assert (out.read_text().strip() if out.exists() else None) == (
            None if result == "success" else f"-w 30 /run/stage-c-arm.lock {arm} --stop-post")


def test_stop_post_budget():
    """The fail-safe fits TimeoutStopSec on its own: the lock wait, the marker check, 4 Docker calls, 2 log lines."""
    import re
    script = (ROOT / "scripts/stage-c-arm").read_text()
    start = script.index('if [ "$STOPPOST" = 1 ]; then')
    block = script[start:script.index("\nfi\n", start)]
    docker = len(re.findall(r"\$\(docker |^\s*docker stop ", block, re.M))
    assert docker == 4 and "compose" not in block and "decide" not in block and "trusted_" not in block
    assert script.index("TRUST_OK=0") > start                     # no trust walk before the branch
    calls = [ln.strip().split()[0] for ln in block.splitlines() if re.match(r"\s*(sweep|remove_override)$", ln)]
    assert calls == ["sweep", "remove_override", "remove_override"]   # one of the two removals per path
    budget = 30 + (5 + 5) + docker * (10 + 5) + 2 * 3 * (5 + 5) + 2 * (5 + 5)
    stop = int(re.search(r"^TimeoutStopSec=(\d+)$", _unit(), re.M).group(1))
    assert budget == 180 and stop > budget and "needs at most 180 s" in _unit() and "lock wait (flock -w 30)" in script


@pytest.mark.parametrize("sig", [15, 9], ids=["T", "K"])
@pytest.mark.parametrize("stage", ["pre", "up", "post"])
def test_intr(tmp_path, stage, sig):
    """Founder requirement: the run is killed (SIGTERM: systemd's stop; SIGKILL: TimeoutStopSec expired) right before
    the arming `up` (override written), while `up` runs with the armed worker started, or after it and before the
    final check. Then the unit's ExecStopPost (--stop-post) runs. The worker ends off or stopped, never ARM logged,
    no override, no rendered configuration left."""
    extra = {"pre": {"FAKE_HANG_DN": "3"}, "up": {"FAKE_HANG_ARM": "1"}, "post": {"FAKE_HANG_DN": "4"}}[stage]
    (tmp_path / "state.publish").write_text("false\n")              # an unarmed R5 worker
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", extra=extra, sig=sig,
                         interrupt_on="arming" if stage == "up" else "hang-dn")
    assert out.returncode == (143 if sig == 15 else -9), out.stderr
    if stage != "pre":
        assert (tmp_path / "state").read_text().strip() == "true" or sig == 15     # it was armed when killed
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "", "--stop-post", reset=False)
    assert out.returncode == 0, out.stderr
    assert "action=ARM " not in log and not ovr.exists() and not list((tmp_path / "root").glob(".stage-c-*"))
    want = "off" if sig == 15 else "stopped"            # after a SIGKILL the override is still there: stopped
    assert _off_or_stopped(tmp_path) == want


def test_sh_timer(tmp_path):
    """ARM only while stage-c-arm.timer is enabled and active: a run by hand with the timer stopped never arms and
    disarms a worker armed before (timer_inactive)."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false", extra={"FAKE_TIMER": "off"})
    assert out.returncode == 1 and "reason=timer_inactive" in log and "w=true" not in log and not ovr.exists()
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and "systemctl is-enabled --quiet stage-c-arm.timer" in log
    (tmp_path / "log").unlink()
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "true", extra={"FAKE_TIMER": "off"})
    assert out.returncode == 1 and "action=DISARM reason=timer_inactive" in log and not ovr.exists()
    assert (tmp_path / "state").read_text().strip() == "false"


@pytest.mark.parametrize("sig", [15, 9], ids=["T", "K"])
@pytest.mark.parametrize("mode", ["tick", "rec"])
def test_intr_off(tmp_path, mode, sig):
    """Validator finding 2: an interrupt during a disarm (a DISARM tick's recreate, or --recreate) never leaves the
    armed worker running. SIGTERM: the disarm runs to its end (the killed recreate falls through to the verified stop)
    and the run exits 143; SIGKILL: the stop-post fail-safe stops it."""
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "false")
    assert out.returncode == 0 and (tmp_path / "state").read_text().strip() == "true"
    args = ("--recreate",) if mode == "rec" else ()
    out, log, ovr = _run(tmp_path, "DISARM stage_c_authorization_revoked", "true", *args,
                         extra={"FAKE_HANG_OFF": "1"}, sig=sig, interrupt_on="disarming")
    if sig == 15:
        assert out.returncode == 143 and "action=DISARM_STOP" in log and not ovr.exists(), out.stderr
    else:
        assert out.returncode == -9 and (tmp_path / "state").read_text().strip() == "true"   # still armed
    out, log, ovr = _run(tmp_path, "ARM TASK-0100", "", "--stop-post", reset=False)
    assert out.returncode == 0 and _off_or_stopped(tmp_path) == "stopped" and not ovr.exists()


def test_timer_unit():
    """The timer is part of the component: it starts the service 20 s after each run and is enabled at boot."""
    import re
    timer = (ROOT / "scripts/systemd/stage-c-arm.timer").read_text()
    for line in ("OnBootSec=30s", "OnUnitInactiveSec=20s", "Unit=stage-c-arm.service", "WantedBy=timers.target"):
        assert re.search(rf"^{re.escape(line)}$", timer, re.M), line
