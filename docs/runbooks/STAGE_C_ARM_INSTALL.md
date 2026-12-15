# Stage C arm/disarm: in-place upgrade, enable, verify, roll back

This upgrades the **existing, operational** Stage C host in place to this release and installs the arm/disarm
component (`scripts/stage-c-arm`, `scripts/systemd/stage-c-arm.service`, `scripts/systemd/stage-c-arm.timer`).
It is not a rebuild of the environment: `.env`, the database, the named volumes, the coder logins, the Cloudflare
tunnel and Access stay as they are. Never run `stage-c-host-wizard.sh prep` for this and never repeat the
standalone pilot. Root on the Stage C host only (`/etc/acthelm/stage-c-host` exists, no production release ledger).
**[GO]** marks a founder-authorized step; every other step is read-only. Never print `.env` values or the
override's contents: key names, booleans and lengths only.

Why the timer matters: the timer is the only thing that arms the worker, and it is also what disarms it after Stop
Pilot, expiry or a finished run. The script arms only while `stage-c-arm.timer` is enabled **and** active
(`timer_inactive` otherwise), and the service's `ExecStopPost=` fail-safe (`stage-c-arm --stop-post`) leaves the
worker off or stopped after any run that did not end with success, SIGKILL included. Between ticks the worker's own
grant check (`control.write_authorization_denial`) refuses any write without the armed task's live one-task grant.

| Repository file | Installed as | Owner, mode |
|---|---|---|
| `scripts/stage-c-arm` | `/usr/local/libexec/acthelm-stagec/stage-c-arm` | root:root 0755 |
| `scripts/systemd/stage-c-arm.service` | `/etc/systemd/system/stage-c-arm.service` | root:root 0644 |
| `scripts/systemd/stage-c-arm.timer` | `/etc/systemd/system/stage-c-arm.timer` | root:root 0644 |

The script lives outside `/opt/company-os`, so an image update never changes what root runs until this procedure
installs it. Shell setup for every step: `R5=<the 40-hex release SHA>`; `ARM=/usr/local/libexec/acthelm-stagec/stage-c-arm`.

## 1. Pre-checks (read-only; any mismatch: stop)
```bash
test -f /etc/acthelm/stage-c-host && ! test -e /var/lib/release-host/ledger/ledger.json && echo stage-c-host
cat /opt/company-os/.pilot-source-sha                       # the running source; record it as PREV
systemctl is-enabled stage-c-arm.timer; systemctl is-active stage-c-arm.timer   # record both (may be absent)
docker exec company-worker sh -c 'printf "%s %s %s\n" "$ENABLE_AUTONOMOUS_CODE_WRITE" "${STAGE_C_ARMED_TASK--}" "${STAGE_C_PUBLISH_ENABLED--}"'
#   false - false      (or "false - " on a tree before this release)
test -e /root/stage-c-pilot.compose.yml || test -L /root/stage-c-pilot.compose.yml && echo OVERRIDE-PRESENT || echo no-override
/opt/company-os/scripts/companyctl stage-c status           # no live pilot authorization, code_write_flag false
git -C <a clone> diff --quiet "$PREV" "$R5" -- migrations && echo no-migration    # otherwise stop: not in scope
```
B5 handoff (production Desk to this host), read-only, prints only flags and a length:
```bash
docker exec company-api sh -c 'printf "receiver=%s sender=%s token_len=%s\n" "${ENABLE_STAGE_C_HANDOFF_RECEIVER-unset}" "${ENABLE_STAGE_C_HANDOFF-unset}" "${#COMPANY_API_TOKEN_HANDOFF}"'
#   receiver=true sender=unset token_len>=32 when production is meant to hand tasks to this host
```
Revoking a live grant needs no GO (Stage C Desk Stop Pilot, or `companyctl stage-c revoke`); wait for
`action=DISARM` in `journalctl -t stage-c-arm` and repeat the checks.

## 2. [GO] Quiet window: timer stopped, tick lock held
```bash
systemctl stop stage-c-arm.timer 2>/dev/null || true       # stop, never mask
systemd-run --unit=stage-c-arm-upgrade-lock --property=RuntimeMaxSec=4h \
  /usr/bin/flock -w 700 /run/stage-c-arm.lock /bin/sleep 14400
systemctl is-active stage-c-arm-upgrade-lock               # active; a running tick finishes first (TimeoutStartSec)
```
Rollback: `systemctl stop stage-c-arm-upgrade-lock`, then start the timer again if it was active.

## 3. [GO] Images and source SHA to this release (the existing pinned-image path)
Run the founder's Stage C image update for `$R5`, the same path that wrote the current `pilot-images.env` and
`.pilot-source-sha`. It builds the four images from the public main commit, writes their IDs to `pilot-images.env`
(each `COMPANY_OS_IMAGE_*=sha256:<64 hex>` exactly once) and `$R5` to `.pilot-source-sha`, swaps `/opt/company-os` to
the release tree and keeps `.env`, `backups`, `facts`, volumes and the database; it recreates `company-worker` from
`docker-compose.yml` only (unarmed: this release pins `STAGE_C_PUBLISH_ENABLED: "false"` and the write flag `"false"`)
and `company-api` with `ops/company-coder-pause.compose.yml` (pause fence on). Verify:
```bash
cat /opt/company-os/.pilot-source-sha                                             # $R5
for c in company-api company-worker company-reasoner; do docker exec $c printenv COMPANY_OS_GIT_SHA; done   # $R5 x3
docker exec company-worker sh -c 'printf "%s %s %s\n" "$ENABLE_AUTONOMOUS_CODE_WRITE" "${STAGE_C_ARMED_TASK--}" "${STAGE_C_PUBLISH_ENABLED--}"'
#   false - false
docker exec company-api printenv CODER_PAUSE_FENCE_ENABLED                         # true
docker inspect -f '{{index .Config.Labels "com.docker.compose.project.config_files"}}' company-worker   # docker-compose.yml only
grep -c '^STAGE_C_PUBLISH_ENABLED=' /opt/company-os/.env || true                   # 0: publication is never from .env
```
Rollback: run the same image update back to `$PREV` (the previous tree and `pilot-images.env` are kept by it). If
step 4 already ran, roll step 4 back first: this script must never run on a tree older than this release.

## 4. [GO] Install the script and the units
```bash
B=/var/lib/acthelm-stagec/install-backups/$(date -u +%Y%m%dT%H%M%SZ); install -d -m 0700 "$B"
for f in /usr/local/libexec/acthelm-stagec/stage-c-arm /etc/systemd/system/stage-c-arm.service \
         /etc/systemd/system/stage-c-arm.timer; do test -e "$f" && cp -p "$f" "$B/"; done; ls -l "$B"   # record $B
# the Stage C host marker: the script refuses (exit 4) without it; on a host that has it, this changes nothing
test -f /etc/acthelm/stage-c-host || { install -d -o root -g root -m 0755 /etc/acthelm \
  && install -o root -g root -m 0644 /dev/null /etc/acthelm/stage-c-host; }
stat -c '%U %a %F' /etc/acthelm /etc/acthelm/stage-c-host   # root 755 directory / root 644 regular empty file
install -d -o root -g root -m 0755 /usr/local/libexec/acthelm-stagec
install -o root -g root -m 0644 /opt/company-os/scripts/systemd/stage-c-arm.service /etc/systemd/system/stage-c-arm.service
install -o root -g root -m 0644 /opt/company-os/scripts/systemd/stage-c-arm.timer   /etc/systemd/system/stage-c-arm.timer
systemctl daemon-reload
install -o root -g root -m 0755 /opt/company-os/scripts/stage-c-arm "$ARM"
cmp /opt/company-os/scripts/stage-c-arm "$ARM" && sha256sum "$ARM" /etc/systemd/system/stage-c-arm.{service,timer}
systemd-analyze verify /etc/systemd/system/stage-c-arm.service /etc/systemd/system/stage-c-arm.timer
for p in FragmentPath DropInPaths NeedDaemonReload TimeoutStartUSec TimeoutStopUSec SuccessExitStatus; do
  printf '%s=%s\n' $p "$(systemctl show -p $p --value stage-c-arm.service)"; done
#   /etc/systemd/system/stage-c-arm.service, (empty), no, 13min 20s, 6min, a list containing 75
systemctl show -p ExecStart -p ExecStopPost --value stage-c-arm.service
#   flock -n -E 75 /run/stage-c-arm.lock $ARM ; /bin/sh -c '... flock -w 30 /run/stage-c-arm.lock $ARM --stop-post ...'
$ARM --dry-run; echo "exit=$?"
#   decision: DISARM <reason> (not_accepted until step 6)
#   worker:   ENABLE_AUTONOMOUS_CODE_WRITE=false STAGE_C_ARMED_TASK=- STAGE_C_PUBLISH_ENABLED=false running=true
#   exit=0
```
Rollback: `systemctl stop stage-c-arm.timer`; copy each file in `$B` back to its path with the owner and mode of the
table above; `systemctl daemon-reload`. A file `$B` lacks was not installed before: remove it. Then restore the timer
state recorded in step 1.

## 5. [GO] Enable and start the timer, release the window
```bash
systemctl stop stage-c-arm-upgrade-lock
systemctl enable --now stage-c-arm.timer
systemctl is-enabled stage-c-arm.timer; systemctl is-active stage-c-arm.timer      # enabled / active
systemctl list-timers stage-c-arm.timer --no-pager                                 # NEXT within about 20 s
# after one tick (about 30 s):
systemctl show -p Result -p ExecMainStatus stage-c-arm.service                     # Result=success ExecMainStatus=0
systemctl --failed --no-pager | grep stage-c-arm || echo none-failed
journalctl -t stage-c-arm --since -5min -o cat | grep -E 'DISARM_FAILED|OVERRIDE_LEFT|REFUSED' || echo clean
```
The fail-safe path, safe while the worker is unarmed (it changes nothing when the worker reads back off):
```bash
flock -w 30 /run/stage-c-arm.lock "$ARM" --stop-post; echo "exit=$?"   # exit=0
journalctl -t stage-c-arm -n 1 -o cat                                   # ... action=CHECKED_OFF reason=unclean_exit task=-
```
An idle tick that already matches the decision logs nothing. Rollback: `systemctl disable --now stage-c-arm.timer`,
then step 4's rollback.

## 6. Host acceptance for this release (the existing per-deploy rule)
The arm decision requires host acceptance for exactly the deployed source SHA, so until it exists every tick decides
`DISARM not_accepted` (the safe direction). As after every deploy: `stage-c-host-wizard.sh accept` records the
candidate (the `accept` mode only; never `prep`), then the founder accepts it through Access
(`POST /stage-c/acceptance`). This is not a pilot: it runs no task.

## 7. B5 handoff after the upgrade (read-only)
The upgrade does not touch `.env`, the tunnel or Access, so the receiver keeps the state recorded in step 1. Repeat
step 1's B5 line and Stage C `GET /stage-c/state`. Delivery from production needs `ENABLE_STAGE_C_HANDOFF_RECEIVER=true`
and `COMPANY_API_TOKEN_HANDOFF` (the same value as production's, at least 32 characters) in this host's `.env`, no
sender flag here, and production's sender configured for this host's URL; changing `.env` is a separate **[GO]**
step followed by recreating `company-api` with the pause fence overlay.

## Disabling, uninstalling or rolling back the component (never leave an armed worker without its timer)
1. Stop Pilot (or `companyctl stage-c revoke`); wait for `action=DISARM` in `journalctl -t stage-c-arm`.
2. **[GO]** `systemctl disable --now stage-c-arm.timer`. From here no run arms (`timer_inactive`).
3. **[GO]** `flock -w 30 /run/stage-c-arm.lock "$ARM" --recreate; echo "exit=$?"`: exit 0 and `action=DISARM
   reason=operator_recreate` (the worker recreated from the pinned images without the override, verified unarmed);
   exit 1 means it was stopped instead (`DISARM_STOP`) or not confirmed (`DISARM_FAILED`: stop and investigate).
4. Verify, read-only:
   ```bash
   "$ARM" --dry-run; echo "exit=$?"
   #   worker:   ENABLE_AUTONOMOUS_CODE_WRITE=false STAGE_C_ARMED_TASK=- STAGE_C_PUBLISH_ENABLED=false running=true
   #   exit=0
   test -e /root/stage-c-pilot.compose.yml || echo no-override
   systemctl is-enabled stage-c-arm.timer; systemctl is-active stage-c-arm.timer      # disabled / inactive
   ```
5. **[GO]** Remove the units (uninstall) or restore the backup `$B` (rollback, step 4's rollback), then:
   ```bash
   rm -f /etc/systemd/system/stage-c-arm.service /etc/systemd/system/stage-c-arm.timer "$ARM"   # uninstall only
   systemctl daemon-reload
   systemctl reset-failed stage-c-arm.service 2>/dev/null || true
   systemctl list-units --all 'stage-c-arm*' --no-pager                                  # nothing loaded (uninstall)
   ```
   The host marker stays: it identifies the host, not the component.

If the timer was stopped any other way while the worker was armed, run
`flock -w 30 /run/stage-c-arm.lock "$ARM" --stop-post` at once: it leaves a worker that reads back off as it is
(`CHECKED_OFF`) and stops anything else (`DISARM_STOP`; `--recreate` later restarts it unarmed).
