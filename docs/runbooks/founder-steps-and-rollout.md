# Founder steps and rollout, delivery by delivery

Written 2026-12-03 ~09:00Z by Agent 7 from the repo files, local branches and `gh` read-only calls. No ssh, no push, no
production command was run. Everything marked **UNVERIFIED** could only be read from files, not from the hosts.
SHAs are those found at reading time; the worktrees of Agents 5 and 6 move, so re-check each SHA before acting.

## 0. State as read

| Item | Value | Source |
|---|---|---|
| GitHub `main` = `release/next` | `00c7c80` (merge of #112), both protected | `gh api repos/Seerxo/Acthelm/branches/main`, `.../release/next` |
| `release/next` ruleset | id 27760538 `release-next-founder-only`: rules `update`, `deletion`, `non_fast_forward`, no bypass actor visible to the agent | `gh api repos/Seerxo/Acthelm/rulesets/27760538` |
| Agent GitHub account | `seerxo-agent`, permissions `pull:true push:false admin:false`: cannot push, merge or move `release/next` | `gh api repos/Seerxo/Acthelm --jq .permissions` |
| Production (last read) | ledger seq 10, `6f6bd9a`; signer image built from `b90b008`; `ENABLE_AUTONOMOUS_CODE_WRITE=false`; gateway timer inactive/disabled; host timer active. **UNVERIFIED now** | `80-r112-prepare-founder.sh` preconditions; memory 12-03 10:56 |
| Candidate 00c7c80 on the prod gateway | REVIEW_REFUSED (new gateway vs old signer: HTTP 400 spends an attempt). Rule: never re-tick a rejected SHA | memory 12-03 10:56 |
| Next ledger sequence | **11** (local signed copies in `~/seerxo-gateway` end at `000010-6f6bd9a`) | `ls ~/seerxo-gateway` |
| Signing helper installed | `~/seerxo-gateway/mac-sign-release.sh` sha256 `c322b61b…` = the migration-aware helper with the `next` route (SIGNING docs say "not installed": stale) | `shasum -a 256` |
| Open PRs | #103 #105 #109 #110 #111 #113 #114 #115 #116; #105 f3b343f, #109 ebe1909, #110 15340d8, #111 897cc64, #113 c9e6e6b | `gh pr list` |

**Local heads are NOT what the PRs show.** PR heads are older than the local lines:

| Delivery | Local head (unpushed) | PR head on GitHub | Note |
|---|---|---|---|
| #112 gateway fix | `fix/signer-skew-wait` `0d48898` (3 commits on 00c7c80); `signer-build` `742c92e` = 0d48898 + signer pieces, "not for main" | no PR | `SIGNER_REBUILD_FOR_113.md` still names `86072105` / `f31027a`: stale |
| #113 | `release-prep/otel-on-rev` `47b8461` (on `b644714`, i.e. before the 00c7c80 merge commit) | #113 `c9e6e6b` (4 commits, old otel-only pin) | local = hashed lock, different content |
| #105 | `release-prep/r4a-2` `bbda2ca` (+8 uncommitted files) | #105 `f3b343f` | local has **no migration**; PR still has `b5a7c1e3d902` |
| #109 | `release-prep/r4a-3-v2` `bba70e0` (main merged) | #109 `ebe1909` | lacks `bcad296`/`bbda2ca` of #105 |
| #110 | `release-prep/r4b-v2` `b422b56` | #110 `15340d8` | same |
| C3 | `feat/c3-planner` `c0a37ab` (ec670ea, acd6135, c0a37ab on 00c7c80) | no PR | |
| C6/G3/R4a-2b | no commit: only uncommitted edits in `~/dev/acthelm-105`, `~/dev/acthelm-105-r4a2b` | no PR | cannot be sequenced by SHA yet |

## 1. Procedures used by every delivery

| ID | Step | Who / how | Command or action | Expected |
|---|---|---|---|---|
| P1 | Push branch, open PR | Founder, own GitHub identity (browser or his git credentials). Not `seerxo-agent` (push false). | `git push origin <local>:<remote-branch>`; open PR against `main` | CI (python-tests, frontend) green on the **exact head SHA**. Founder is PR author, so he cannot approve it himself (seen on #112); merge still works |
| P2 | Merge to `main` | Founder, browser, merge commit (as #112 became `00c7c80`) | `gh api repos/Seerxo/Acthelm/branches/main --jq .commit.sha` | the merge SHA M. Release candidate = M, not the branch head |
| P3 | Fast-forward `release/next` | Founder, repo admin; the ruleset blocks update/force, memory says an admin bypass worked once | `git push origin M:release/next` (fast-forward only) | `gh api repos/Seerxo/Acthelm/branches/release/next --jq .commit.sha` = M |
| P4 | Candidate images + build record | Root on prod via `ssh seerxo-admin 'sudo -n bash -s' < script` (Touch ID per ssh connection). Template: `80-r112-prepare-founder.sh` (recipe-neutral) or `77-r4a1v18-prepare-founder.sh` (recipe change). Edit `R`, expected tip and the Alembic expectation first. | script runs `cd $(systemctl show -p WorkingDirectory --value release-host.service); RELEASE_HOST_CONFIG=/etc/release-host/config.json python3 -E -s -m app.release_host prepare --founder <M>` once, never retried | `prepare_rc=0`; `/var/lib/release-host/builds/*.json` has `built_from_sha=M`, `status ready`, 4 images. **Mandatory** when `Dockerfile` or `requirements.txt` differ from the running release (host refuses an automatic build: `release_host.py` `_recipe_changed`); for recipe-neutral releases the active host timer builds, but the 80-script was used for #112 |
| P5 | Gateway tick (review) | Root on prod, founder Touch ID. Timer must be inactive/disabled. | `ssh seerxo-admin 'sudo systemctl start release-gateway.service'` (see `78-r4a1v18-tick.sh`) | HIGH release: decision `FOUNDER_REQUIRED`, draft `/var/lib/release-gateway/founder-queue/<seq6>-<M>.json`. No draft = review did not APPROVE: stop, do not re-tick M. Draft expires 2 h after the review |
| P6 | Sign (Touch ID, Mac) | Founder | `bash ~/seerxo-gateway/mac-sign-release.sh <SEQ> <M> <PARENT=ledger last_sha> <INPUTS_DIGEST> next` (adds `MIGRATION_TO=<head>` only for a migration). It runs `ssh-keygen -Y sign -n seerxo-release` through the Secretive key and verifies it | prints `MANIFEST_SHA256`; copies the pair root-only to `/root/b-prime/<seq6>-<M>.{json,sig}`; SHA/PARENT/INPUTS must come from an independent source (the build record, the 78/81 tick output), not only from the draft |
| P7 | Apply | Root on prod | `ssh seerxo-admin 'sudo bash /root/b-prime/apply-release.sh <SEQ> <M> <MANIFEST_SHA256>'` | `RELEASE VERIFIED: <M>`, outcome `APPLIED`, ledger seq = SEQ, identity ok. The host derives `ACK_COMPOSE` from the signed manifest (`release_host.py:607,1092`): no separate compose step |
| P8 | Install host/gateway bundle | Root on prod, only after P7, only if the release changed `app/release_gateway.py`, `app/release_host.py`, `app/release_gateway_service.py` or `scripts/deploy-company-os.sh` | `install-release-bundle.py install <applied SHA>` from the applied tree (past run: `52-g6-t1-bundle.log`; exact invocation path **UNVERIFIED**, check the log) | `readlink /usr/local/lib/release-host/current` points to a bundle whose `source_sha` = applied SHA; ledger bytes unchanged; timers as before |
| P9 | Generic verification (read-only) | Root | see the per-delivery rows; base set below | |

P9 base set (adapt from `MIGRATION-SIGNING-v14.md` section 5):
```bash
ssh seerxo-admin 'sudo -n bash -s' <<'EOF'
for c in company-api company-worker company-reasoner; do echo "$c $(docker exec $c printenv COMPANY_OS_GIT_SHA) $(docker inspect -f '{{.Image}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' $c)"; done
docker exec company-worker printenv ENABLE_AUTONOMOUS_CODE_WRITE        # false
docker exec company-api printenv CODER_PAUSE_FENCE_ENABLED              # true
docker exec company-api alembic current                                 # head, see section 4
python3 -I -c 'import json;s=json.load(open("/var/lib/release-host/ledger/ledger.json"));i=json.load(open("/var/lib/release-host/ledger/identity.json"));print(s["last_sequence"],s["last_sha"],s.get("pending"),i["ok"],i["last_sha"])'   # SEQ M None True M
systemctl is-active release-gateway.timer; systemctl is-enabled release-gateway.timer   # inactive / disabled
EOF
```

Cross-cutting rules (from `RELEASE_GATEWAY.md`, memory, scripts):
- Everything touching `scripts/*`, `docker-compose.yml`, `Dockerfile`, `requirements.txt`, `migrations/*`, `.github/*`,
  `app/release_*`, `app/review_signer.py` is HIGH and always founder-signed (`FOUNDER_ONLY_PATHS`). The repo template
  policy has only `docs/*` as low risk, and `app/api_auth.py`, `app/stage_c*.py`, `agents/*` are high too (the signed v6
  policy itself is **UNVERIFIED**, not readable here). Assume every delivery below is signed.
- One release at a time: the gateway reviews the cumulative `ledger..M` diff. Capacity test (12-02): a 560 KB combined
  Desk diff exceeded the reviewer. Founder GO: sequential #105, apply, verify, then #109, then #110.
- No `docker prune` of any kind (anchors are deleted by it; memory 11-20).
- A `.env` change alters the release identity (env digest). Stage it and let the next release apply recreate the containers.
- Failed or interrupted apply leaves `pending`: every later release is refused until the founder runs
  `release_host reconcile <statement> <sig>` (RELEASE_GATEWAY.md F4). There is no automatic downgrade; `rollback_to`
  manifests are refused for every signer. **Rollback of any release = a founder-signed forward revert** (new SHA, P1 to P7 again).

## 2. Deliveries in order

### 2.1 #112 gateway fix (`fix/signer-skew-wait` `0d48898`, recipe-neutral)

Content: a lagging or unavailable signer is an uncounted, 72 h bounded wait (`WAITING_FOR_SIGNER`); recipe-neutral cutover; redirects refused. Touches `app/release_gateway.py`, `release_gateway_service.py`, `release_host.py`, `review_signer.py`, docs, tests. No Dockerfile, requirements, compose, migration, script. Needs a new main SHA (it is not on GitHub yet).

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 1 | P1: push `fix/signer-skew-wait` and open PR to main | founder push; CI on exact head | CI all green; PR head SHA = pushed SHA (memory: #57 merged an old head, wait for `headRefOid` = pushed SHA) |
| 2 | P2 merge | browser | main = M1 |
| 3 | P3 `release/next` -> M1 | `git push origin M1:release/next` | ff only, tip = M1 |
| 4 | P4 build | recipe-neutral: host timer builds, or `80-r112-prepare-founder.sh` with `R=M1` and "recipe unchanged vs last_sha" check (Dockerfile/requirements equal 6f6bd9a: true for this change) | build record `ready` |
| 5 | P5 tick, P6 sign (seq 11, parent `6f6bd9a`), P7 apply | as P5-P7 | `RELEASE VERIFIED`; ledger seq 11 = M1 |
| 6 | **P8 bundle install** `install M1` (the new verifier must NOT be installed before M1 is applied; the installer refuses any SHA not applied) | root | `source_sha` = M1 |
| 7 | Signer rebuild (2.2) | | |

Rollback: forward-revert release (recipe-neutral), then P8 again. The installer retains the old flat code but **no documented command restores the previous bundle**: UNVERIFIED, ask before relying on it. No DB change. Data migration: none.

### 2.2 Signer rebuild (`signer-build` `742c92e`; the doc's `f31027a` is stale)

Prod signer is the `b90b008` image. A recipe-changing release carries `dependencies` in its packet; the old signer answers HTTP 400 and the gateway (fixed) waits, GIVEN_UP after 72 h. The signer is **not** part of a release (the deploy driver never recreates it); manual root rebuild by founder GO.

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 1 | Review and push the build commit `signer-build` to any branch on Seerxo/Acthelm with CI green on that head | founder push; **re-record the five `EXP_*` digests** from the final SHA (`/usr/bin/git show <sha>:<file> \| /usr/bin/shasum -a 256`); the digests in `SIGNER_REBUILD_FOR_113.md` belong to `f31027a` | digests recorded |
| 2 | Preconditions: gateway timer inactive; no tick in flight; main signer code equal to the build commit (`git diff signer-build <main> -- app/review_signer.py app/redact.py`) | | |
| 3 | Save `obs-signer-rebuild.sh` filled per `observability/DEPLOY_PROCEDURE.md` section 3 with `EXP_ID=codex`; record rollback target **first**: `docker inspect -f '{{.Config.Image}} {{.Image}}' company-review-signer` | `ssh seerxo-admin 'sudo bash /root/obs-signer-rebuild.sh'` (Touch ID) | the offline check prints `signer image OK: codex, redaction, review_prompt(packet), packet_formats, V1 digest ce99da18`; readiness probe passes; findings log exists mode 0600 |
| 4 | After the recreate | next gateway tick on a recipe-neutral commit | SIGNED or FOUNDER_REQUIRED, never `WAITING_FOR_SIGNER`; attestation `reviewer` = `codex`, `prompt_sha256` = `ce99da18…` |

Rollback (documented): `cenv <b90b008 tag> up -d --no-deps --no-build company-review-signer`, then `[ "$(docker inspect -f '{{.Image}}' company-review-signer)" = "$ROLLBACK_ID" ]`. Findings volume stays. With the fix in place a recipe-changing release then just waits. Env/flags: none. Migration: none.

### 2.3 #113 hashed lock + opentelemetry 1.45.2 (recipe-changing)

Local `47b8461`: `Dockerfile`, `requirements.in`, `requirements.txt` (51 pins, 1124 hashes, `--require-hashes`, binary only), docs, tests. No migration, no compose. Must be rebased/merged onto main after 2.1/2.2 (its base `b644714` predates the 00c7c80 merge commit; the PR on GitHub, `c9e6e6b`, is the old otel-only content and must be replaced). `R113_HASH_PROVENANCE.txt`: `verify-lock-hashes.py` problems 0 on `b644714` content, re-run it on the final SHA.

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 1 | P1, P2, P3 (replace PR #113 content; force-pushing the PR branch is the founder's call) | CI green on exact head | `release/next` = M3 |
| 2 | **P4 `prepare --founder M3` is mandatory** (recipe change). Copy `77-r4a1v18-prepare-founder.sh`, set `R`, expect `Dockerfile` and `requirements.txt` differ, no migration | root, one run, never retried | build record `ready`, **dependency inventory measured**, `pip check` OK |
| 3 | P5 tick (the gateway now reviews with dependency evidence; needs 2.1 + 2.2 done) | | `FOUNDER_REQUIRED`, draft present, evidence block has `dependencies` |
| 4 | P6 sign, P7 apply | | `RELEASE VERIFIED`; ledger seq next |
| 5 | Verify the package change | `docker exec company-api python -c "import importlib.metadata as m;print(m.version('opentelemetry-api'))"` | `1.45.2`; `docker exec company-api pip check` clean (check expected output on the build record, not guessed) |

Rollback: none besides a forward-revert release (also recipe-changing: another `prepare --founder`, evidence, signature). Anchored previous images are used only for an automatic rollback of a **failed apply**. Env/flags: none. Migration: none.

### 2.4 #105 B5 handoff backend (local `bbda2ca`, R4a-2 minimal core)

Content vs `6f6bd9a` among HIGH paths: `.github/workflows/python-tests.yml`, `docker-compose.yml`, `scripts/merge-pr`; app code. **No Dockerfile/requirements change (not recipe-changing), no migration** (commit `7cac384`: "No migration"; head stays `f6c8a2d9e410`). Handoff is OFF by default on both sides. The B5 core needs the Cloudflare app/token (2.4a) before it can be enabled, not before it ships.

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 0 | Local branch must first be committed (8 uncommitted files) and merged with main `00c7c80` + the then-current main | agent work | PR "mergeable" |
| 1 | P1, P2, P3 | | |
| 2 | P4: recipe-neutral, auto build or the 80-script | | build record ready, no `Dockerfile`/`requirements` diff vs running |
| 3 | P5 tick, P6 sign, P7 apply. **No** `MIGRATION_TO` (stale docs `MIGRATION-SIGNING*.md` and `81-r4a2*-tick.sh` still assume `b5a7c1e3d902`; do not use them for this SHA) | | `alembic current` = `f6c8a2d9e410` (unchanged); `docker exec company-api printenv ENABLE_STAGE_C_HANDOFF` = `false` |
| 4 | P8: not needed (no release_* or driver change) | | |

2.4a Cloudflare for the handoff (founder, dashboard; `CLOUDFLARE_HANDOFF_ACCESS_PROCEDURE.md`): create service token `acthelm-handoff-prod-to-stagec` (1 year; copy client id/secret once, never into chat/logs/repo); create a NEW path-scoped self-hosted Access app `acthelm-handoff-machine` on `stagec.seerxo.com`, path `stage-c/handoff-api/*`, policy Service Auth including only that token; copy its AUD. Do NOT add the token to the host-wide `stagec.seerxo.com` app. Verify from prod (read-only): token headers to `/stage-c/handoff-api/<nonexistent>` return 404/403 from the app, no headers give the Access login/403, token headers on `/desk/...` or `/tasks` are refused at the edge.

Rollback: forward-revert; flags OFF means no behaviour change; no schema. Note: `STAGE_C_HANDOFF_ACCESS_AUD` exists only on `bbda2ca` (commit `bcad296`), see section 5 item 2.

### 2.5 #109 backend/API remainder (local `bba70e0`)

Own changes among HIGH paths: `Dockerfile` (one line: signer COPY adds `app/redact.py`) => **recipe-changing => `prepare --founder` and dependency evidence required**, `app/review_signer.py` (codex identity, redaction), `docker-compose.yml` (adds `STAGE_C_PUBLISH_ENABLED: ${STAGE_C_PUBLISH_ENABLED:-false}`), `.github/CODEOWNERS`, `agents/repository_guardian.yaml`, `scripts/stage-c-host-wizard.sh`, `scripts/merge-pr`. No migration. Signer `review_signer.py` changes only reach production through the signer rebuild (2.2), not through this release.

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 0 | Re-merge #105 `bbda2ca` and current main first (section 5 item 2) | | `git grep STAGE_C_HANDOFF_ACCESS_AUD` finds it |
| 1 | P1-P3 after #105 is applied | | |
| 2 | P4 `prepare --founder` (Dockerfile differs) | | recipe `founder`, inventory measured |
| 3 | P5-P7 | | ledger seq next; `docker exec company-worker printenv STAGE_C_PUBLISH_ENABLED` = `false` |
| 4 | Stage C host: nothing yet (see 2.9 for the host steps) | | |

Rollback: forward-revert (recipe-changing: prepare again). Migration none.

### 2.6 #110 Founder Desk (local `b422b56`)

Own HIGH-path changes: `.github/workflows/frontend.yml`, `.github/workflows/python-tests.yml`; `desk/src/**` (App, controls, detail, api.ts, handoff(s), nav, stage-c). Desk bundle is built by the release (`scripts/release-gateway-desk-build`); `desk/` is not low risk (`DESK_BUNDLE_RELEASE.md`), so it is signed. No Dockerfile, requirements, compose or migration diff vs `bba70e0`.

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 1 | P1-P3 after #109 applied | | |
| 2 | P4 (recipe-neutral) | | |
| 3 | P5-P7 | | served `desk.html` equals the desk stage output (as after T2: compare sha256 of `/opt/company-os/app/static/desk.html` in the container with the build record) |
| 4 | Browser | open `desk.seerxo.com` as founder (Access) | Stage C and Handoff pages load; no 403 on `/tasks/{key}/plan` (C3) if C3 is in |

Rollback: forward-revert. Migration none. C9 hunks in `detail.tsx` etc. belong to Agent 6 (C3 adds `<PlanPanel taskKey=...>` there).

### 2.7 C3 objective planner (`feat/c3-planner` `c0a37ab`, based on 00c7c80)

Touches `app/main.py`, `app/worker.py`, `app/api_auth.py` (high), new `app/planner.py`, `app/planner_api.py`, `tests`, docs, new `desk/src/lib/plan*.ts`, `desk/src/pages/plan.tsx`. No Dockerfile/requirements/compose/migration. Must be rebased onto the delivery stack; conflict hunks: `main.py` (import+include+2 founder hooks), `worker.py` (tick, `ready_refusal`, dependency skip), `api_auth.py`/`test_api_auth.py` (3 entries). Planned subtasks are released **only** by the founder identity through the Desk route; operator and admin credential are refused.

| # | Founder-only step | Command / evidence | Verify (expected) |
|---|---|---|---|
| 1 | P1-P3 after #110 (so Desk and handoff exist) | CI | |
| 2 | P4 (recipe-neutral), P5-P7 | | ledger next; `GET /tasks/{key}/plan` with the Desk token: `{"schema":"plan.v1","state":"NONE",...}` |
| 3 | Flags (all default OFF) | `RECONCILER_AUTONOMOUS_PLANNING=true` on the **worker** only to let the tick plan unattended; `REASONER_URL` on the API only if API-side planning is wanted (default OFF, deployment choice). Stage `.env`, let the next release recreate (env digest rule) | worker heartbeat shows `planner: {"ran": true, ...}` after a tick |
| 4 | Per planned subtask (founder, Desk) | `POST /tasks/{subtask}/release-plan-subtask` (needs API and worker same SHA, no other pending Stage C authorization, Stage C acceptance + fresh preflight, flag `ENABLE_AUTONOMOUS_CODE_WRITE` on the Stage C worker) | one `stage-c.authorization.issue` audit row; status READY; later subtask refused until earlier is DONE |

Rollback: forward-revert; flags off stops the tick; BACKLOG subtasks stay inert. Migration none.

### 2.8 C6 auto-merge, G3 auto-close, R4a-2b publication + cleanup

No commit exists (only uncommitted edits in `~/dev/acthelm-105` and `~/dev/acthelm-105-r4a2b`, e.g. `stage_c_merge_gate.py`, `scripts/merge-pr`). Nothing can be sequenced or measured by SHA; this table is a placeholder to be filled when commits exist.

| # | Founder-only step | Note |
|---|---|---|
| 1 | P1-P7 per release, each its own SHA | `scripts/*` and `app/stage_c*.py` are HIGH: signature required |
| 2 | Memory 12-02: R4a-2b is "mandatory before R5", publication stays OFF at backend in the first Desk delivery | `STAGE_C_PUBLISH_ENABLED` default false (compose, #109) |
| 3 | Merge authority is the existing merge gate (`stage_c_merge_gate`, `app/merge_authorization.py`) only | no new authority; founder GO per merge |

Rollback / migrations: UNKNOWN until commits exist; the previous `7cac384` cut removed `tasks.revision` + `b5a7c1e3d902` ("kept in history at b5cbbb5 for a later release"): **if R4a-2b/C6/G3 bring it back, that release needs `MIGRATION_TO=b5a7c1e3d902`, the pre-migration backup of `MIGRATION-SIGNING-v14.md` section 2, and has no downgrade path besides a signed forward revert that keeps the migration file.**

### 2.9 #111 R5 recovery, arming, publication armed with the code write (`897cc64`, PR currently dirty)

Per `docs/runbooks/STAGE_C_ARM_INSTALL.md` (PR head): in-place upgrade of the **existing Stage C host** (not production): no migration (check `git diff --quiet "$PREV" "$R5" -- migrations`), `stage-c-arm` script and systemd timer/service installed outside `/opt/company-os`. R5 is FROZEN (memory 12-01) until the founder reopens it; the wizard is NO-GO.

| # | Founder-only step ([GO] in the runbook) | Command | Verify (expected) |
|---|---|---|---|
| 1 | Pre-checks (read-only) on the Stage C host | `cat /opt/company-os/.pilot-source-sha`; `systemctl is-enabled/is-active stage-c-arm.timer`; `docker exec company-worker sh -c 'printf "%s %s %s\n" "$ENABLE_AUTONOMOUS_CODE_WRITE" "${STAGE_C_ARMED_TASK--}" "${STAGE_C_PUBLISH_ENABLED--}"'` | `false - false`; no live pilot authorization (`companyctl stage-c status`) |
| 2 | Quiet window: `systemctl stop stage-c-arm.timer`; hold the tick lock with `systemd-run --unit=stage-c-arm-upgrade-lock ... flock` | | lock unit active |
| 3 | Images + source SHA to `R5` through the existing pinned-image Stage C update (the path that wrote `pilot-images.env`; evidence `30-stagec-rebuild-1b0626c.log`, `stagec-deploy-25403a1/rebuild.log`) | | `.pilot-source-sha` = R5; `COMPANY_OS_GIT_SHA` = R5 on api, worker, reasoner; `false - false`; `CODER_PAUSE_FENCE_ENABLED` true; `grep -c '^STAGE_C_PUBLISH_ENABLED=' /opt/company-os/.env` = 0 |
| 4 | Install script + units (backup `$B` first) | `install` into `/usr/local/libexec/acthelm-stagec/` and `/etc/systemd/system/` | `stage-c-arm --dry-run` prints `DISARM`, `ENABLE_AUTONOMOUS_CODE_WRITE=false` |
| 5 | Production release of R5 itself | P1-P7 (it changes `scripts/*`, compose, workflows, `app/stage_c*.py`) | as P9 |

Rollback (documented): rerun the Stage C image update back to `$PREV`; if step 4 ran, roll it back first (the script must never run on an older tree); `systemctl stop stage-c-arm-upgrade-lock` and restart the timer if it was active. Production side: forward revert only.

## 3. Pilot/E2E steps that need the founder (after the chain above)

From `PHASEC_E2E_PILOT.md` (PR #111): Desk create -> Release (handoff) -> optional production unpause (only after listing every READY/BACKLOG task: unpausing lets the production worker claim READY work) -> Stage C Start Pilot (`POST /stage-c/authorization`, 30 min, names handoff id, digest and SHA) -> arm (timer, within 20 s `journalctl -t stage-c-arm` shows `action=ARM`) -> READY inside the grant TTL -> founder opens the PR manually (first delivery has publication OFF) -> founder merges. Stage C `host acceptance` (`POST /stage-c/acceptance` via the Desk) must be done for the deployed SHA after every Stage C deploy.

## 4. Alembic heads per line (measured with `git ls-tree`/`git show` on `migrations/versions`)

| Line | Head | Migrations | Production now |
|---|---|---|---|
| main 00c7c80, fix 0d48898, #113 47b8461, C3 c0a37ab | `f6c8a2d9e410` | 12 files | `f6c8a2d9e410` (last read, UNVERIFIED now) |
| #105 local `bbda2ca`, #109 `bba70e0`, #110 `b422b56` | `f6c8a2d9e410` | no new migration | unchanged |
| #105 PR on GitHub `f3b343f`, #109 `ebe1909`, #110 `15340d8` | file list includes `migrations/versions/b5a7c1e3d902_task_revision.py` (head `b5a7c1e3d902`) | adds `tasks.revision INTEGER NOT NULL DEFAULT 0` | not applied |
| #111 `897cc64` | no migrations in the PR file list | none | |

Order if `b5a7c1e3d902` ever returns: after the deliveries that carry it, `alembic upgrade head` runs inside the driver with `ALLOW_MIGRATION` = signed `migration_to`; there is no automatic DB rollback; undo = signed forward revert that keeps the migration file (see `MIGRATION-SIGNING-v14.md` section 6).

## 5. Env flags and the safe enabling order

| Flag | Where | Default | Notes |
|---|---|---|---|
| `ENABLE_STAGE_C_HANDOFF` | prod `.env` (sender) | false | needs `STAGE_C_HANDOFF_URL` (https), `COMPANY_API_TOKEN_HANDOFF` (>=32), worker `STAGE_C_HANDOFF_RELEASE_KEY` (Ed25519 private, 64 hex), client id+secret; refuses to run if `ENABLE_AUTONOMOUS_CODE_WRITE=true` |
| `ENABLE_STAGE_C_HANDOFF_RECEIVER` | Stage C `.env` | false | needs the same token, `STAGE_C_HANDOFF_RELEASE_PUBKEY` (public only), `STAGE_C_HANDOFF_ACCESS_CLIENT_ID`, `STAGE_C_HANDOFF_ACCESS_AUD`; both flags on in one process = disabled |
| `STAGE_C_HANDOFF_ACCESS_CLIENT_SECRET` | prod only | unset | Stage C never gets it |
| `ENABLE_AUTONOMOUS_CODE_WRITE` | prod worker | false (must stay) | Stage C worker only via the arm override |
| `CODER_PAUSE_FENCE_ENABLED` | api | `true` on production (tick precondition `81-*`) | |
| `STAGE_C_PUBLISH_ENABLED` | Stage C worker | false | #109 reads it from `.env`; #111 pins it and sets it only in the arm override (conflict, item 3 below) |
| `STAGE_C_ARMED_TASK` | arm override | unset | |
| `RECONCILER_AUTONOMOUS_PLANNING` | worker | false | C3 tick; |
| `REASONER_URL` | API | unset | API-side planning, deployment choice, OFF |
| `ENABLE_AUTOMATIC_EXTERNAL_RELEASE` | worker | false | |

Safe enabling order: 1) same SHA on production and Stage C (API and worker agree; `/stage-c/authorization` refuses otherwise); 2) Cloudflare app + token (2.4a) and verification; 3) Stage C receiver on (`.env`, recreate through the Stage C update path), read-only probes: no-header request refused, token on a non-machine path refused; 4) production sender on (`.env` staged, next release apply recreates; env digest rule); 5) production `ENABLE_AUTONOMOUS_CODE_WRITE` stays false throughout; 6) code-write and arm only on the Stage C host and only per task by grant; 7) pause fence on; first task harmless (`tests/test_metrics.py`). During the transition keep writes off: no READY write task while the SHA differs between hosts.

## 6. Contradictions and missing steps found

1. **Local lines vs PRs.** PR heads #105 `f3b343f`, #109 `ebe1909`, #110 `15340d8`, #113 `c9e6e6b` are not the local heads (`bbda2ca`, `bba70e0`, `b422b56`, `47b8461`). Pushing one without the other overwrites reviewed content.
2. **#109/#110 do not contain #105's later commits.** `STAGE_C_HANDOFF_ACCESS_AUD` is in `bbda2ca` (and its compose) but not in `bba70e0`/`b422b56` (`git grep` empty; `bbda2ca` is not an ancestor of `bba70e0`). Re-merge before pushing #109, otherwise the Cloudflare design (machine routes verify the path-scoped AUD) is missing.
3. **`STAGE_C_PUBLISH_ENABLED`:** #109 compose: `${STAGE_C_PUBLISH_ENABLED:-false}` (the `.env` can turn publication on); #111 pins `"false"` and states "publication is never from .env" (`grep -c ... .env` must be 0). Different semantics on one line: resolve before either ships; first delivery requires publication OFF.
4. **Migration documents are stale.** `MIGRATION-SIGNING*.md` and `81-r4a2*-tick.sh` assume `b5a7c1e3d902`/`d234d56`/`376ae96`; local #105 has no migration; PR #105 still has it.
5. **`SIGNER_REBUILD_FOR_113.md` is stale:** names `86072105`/`f31027a` and the five digests; current: fix `0d48898`, `signer-build` `742c92e`; the doc also says the helper is not installed on the Mac, yet `c322b61b` is installed.
6. **Dockerfile one-liner in #109 makes it recipe-changing** (needs `prepare --founder` + signer able to read `dependencies`): the signer rebuild must precede #109 as well as #113. `R112_ORDER_CHECK.md` ("first Desk releases change no dependency set") only covers requirements.
7. **Bundle install (P8)** is required only when a release changes the host/gateway code (2.1); the exact invocation path and a bundle rollback are not documented (UNVERIFIED).
8. **Sequence numbers:** next is 11 only if no other release was applied; read the ledger before signing. Draft expiry is 2 h after review: backup/steps with deadlines first.
9. **C6/G3/R4a-2b have no commits**; #111 PR is "dirty" against main and R5 is frozen.
10. **Prod gateway state for `00c7c80`** is REVIEW_REFUSED with an attempt spent; a new SHA (the fix merge M1) gets a fresh attempt budget, 00c7c80 must not be re-ticked.
11. `release/next` is currently `00c7c80`; moving it to M1 is a fast-forward of the current tip; if the founder instead merges the fix on top of other work, the gateway reviews the cumulative diff.
12. `seerxo-agent` has no push permission: every push, PR merge and `release/next` move is the founder's own action (browser or his credentials); there is no agent path.


## 7. C6 merge executor (GitHub App) - founder steps

Full runbook: `docs/runbooks/stage-c-merge-app.md` (on `feat/c6-merge`). Summary, in order:
1. Create the GitHub App `acthelm-stagec-merge` (owner Seerxo, webhook OFF, Contents: write + Pull requests: write, Metadata read
   implicit, nothing else, "Only on this account"); install on Seerxo/Acthelm only; generate the private key once.
2. Put the key on the Stage C host as root through seerxo-admin (Touch ID), `root:10003 0440` in `/etc/acthelm/`, never through chat; group 10003 stays empty.
3. Stage the Stage C `.env` (STAGE_C_MERGE_APP_ID, _INSTALLATION_ID, _KEY_HOST, _KEY_FILE); the next Stage C release recreates the worker (env digest rule). Compose carries the worker-only key mount and `group_add`.
4. Verify (a) token lists only Acthelm + two permissions, (b) no-approval merge refused by protection, (c) approved + green merge works,
   (d) key deleted -> executor fails closed, (e) token unusable after DELETE /installation/token, (f) minting fails after key deletion,
   (g) suspended installation fails both. Then `ENABLE_STAGE_C_MERGE_EXECUTOR=true`.
Rollback: unset the flag; revoke = delete the key AND suspend/uninstall the installation (live tokens die within 1 h, at once when revoked by the executor).
