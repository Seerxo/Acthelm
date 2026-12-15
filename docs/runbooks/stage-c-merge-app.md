# Stage C merge executor: the GitHub App, its isolation and the founder setup (C6)

The executor merges a Stage C PR only under a per-task founder merge grant for the exact head and only after every Stage C
gate (reviewer APPROVE for that head, reviewer is not the coder, exact-head CI, delivery evidence, handoff lease margin). It
adds nothing to GitHub's own gate: main stays protected, the founder's Code Owner approval, last-push approval and required
checks still decide every merge. The App is not on any bypass list and cannot approve a PR.

## What the App may do (the exact minimal set)

| Permission | Level | Why |
|---|---|---|
| Contents | write | `PUT /repos/{o}/{r}/pulls/{n}/merge`; GitHub's permissions table lists Contents: write for it (checked 2026-12-03) |
| Pull requests | write | `gh pr merge` calls the GraphQL `mergePullRequest` mutation; also what the founder's brief asked for. If setup step (c) shows Contents alone suffices, drop it: change `MERGE_PERMISSIONS` in `app/stage_c_merge_app.py` and the App's setting |
| Metadata | read | implicit for every App |

Nothing else: no Checks, Statuses, Administration, Workflows, Actions, Secrets, Issues. The installation token request names
`repositories: ["Acthelm"]` and exactly those two permissions; the executor rejects any answer that carries more.

## Safety statements (honest)

- Contents: write lets the App push to UNPROTECTED branches and tags of Seerxo/Acthelm. The executor only ever calls the merge
  endpoint with `--match-head-commit <the founder-typed head>`, and main is protected.
- Residual exposure: the App's private key lives on the Stage C host. Anyone who obtains it can mint tokens for that
  repository with those two permissions (not past main's protection). Mitigations: key owned by root, mode 0440 on a dedicated group,
  read-only mount into the worker service only, installation limited to Seerxo/Acthelm, tokens live minutes and are revoked at once,
  easy revoke (below).

## Isolation table (checked by `tests/test_stage_c_merge_isolation.py` and `test_stage_c_merge_app.py`)

| Claim | Evidence |
|---|---|
| The worker is not root and needs no root to read the key | Dockerfile `worker` stage `USER worker` (uid 10001); compose: `read_only`, `cap_drop: ALL`, `no-new-privileges`. The key is `root:<dedicated gid> 0440`; the executor refuses any other owner, uid 10001 included; the worker gets the group via `group_add` |
| Only the worker can read it | the key mount (`/run/secrets/stage-c-merge-app.pem:ro`) and `group_add` exist on `company-worker` only; no other service has any `STAGE_C_MERGE_APP_*` setting |
| The coder cannot read it | the coder is a separate `docker run` container (`scripts/company-coder-launch`): read-only, `cap_drop ALL`, own PID and IPC namespace (`--ipc=private`, no `--pid`), no docker socket, mounts only the job copy and the ack directory, env only HOME/proxy/Claude token. It shares the worker's numeric uid 10001, which is why the key is readable through the dedicated group and not through uid 10001 |
| Model-driven Stage C reviewers cannot read it | Codex/Claude reviewers run in `company-reasoner` (own container, no key, no mount) |
| No shared path | the only path shared between worker and launcher is `/srv/company-coder/jobs`; the key must live outside it (host `/etc/acthelm/`) and is in no image (`Dockerfile` has no key) |
| No /proc or socket route | separate PID namespaces; no `docker.sock` mount anywhere in compose |
| The key never leaves the minting function | `read_key` reads the file per request; `gh`/`git` children get a minimal environment (PATH, HOME, LANG, `GH_TOKEN` = the short-lived token), not the worker's environment or the key path; `AppAuthError` is raised `from None` with no key or response body; the audit and task context never hold token or key |
| Residual | code running as the worker in the worker container (git/gh children) can read the key; the worker never executes repository or coder content (checks run in the launcher's container). A host process in group <gid> could too: keep that group empty |

## Token lifetime and revocation (two separate things)

1. Deleting the App's private key in GitHub stops NEW tokens (the JWT is refused) but does NOT end installation tokens already
   minted (valid up to 1 hour).
2. So the executor revokes its token itself, right after each merge attempt (`DELETE /installation/token`, also on UNKNOWN,
   timeout or error), never reuses or caches one, and requests nothing longer than GitHub's 1-hour maximum. If revocation fails it
   retries 3 times with backoff, records `token_revoke_failed` (failure class only), shows "installation token revocation failed;
   token expires by <time>" in the Desk state (`merge_warnings`) until then, and the merge result is unchanged.
3. Revoke procedure: delete the key in the App settings AND suspend (or uninstall) the installation. Live tokens die within 1 hour
   at the latest, immediately when the executor's revoke call ran. Then unset `ENABLE_STAGE_C_MERGE_EXECUTOR`.

## Founder setup (nothing here is run by the agent)

1. GitHub, Seerxo, Settings, Developer settings, GitHub Apps, New: name `acthelm-stagec-merge`, webhook OFF, repository permissions
   exactly the table above, "Only on this account".
2. Install it on Seerxo/Acthelm only ("Only select repositories"). Note the App id and the installation id (URL).
3. Generate a private key (downloaded once). On the Stage C host, as root through seerxo-admin (Touch ID), without the chat:
   `install -d -m 0755 /etc/acthelm && groupadd -g 10003 acthelm-merge-key && install -o root -g 10003 -m 0440 <key.pem> /etc/acthelm/stage-c-merge-app.pem`
   (copy it with the pbpaste/scp pattern, then delete the download). Keep group 10003 empty.
4. Stage the Stage C host `.env` (digest rule: let the next release recreate the worker): `STAGE_C_MERGE_APP_ID`,
   `STAGE_C_MERGE_APP_INSTALLATION_ID`, `STAGE_C_MERGE_APP_KEY_HOST=/etc/acthelm/stage-c-merge-app.pem`,
   `STAGE_C_MERGE_APP_KEY_FILE=/run/secrets/stage-c-merge-app.pem`. Leave `ENABLE_STAGE_C_MERGE_EXECUTOR=false`.
5. Verify, then enable:
   - (a) dry call: an installation token lists only Acthelm and only contents/pull_requests (+metadata);
   - (b) a merge attempt on a throwaway PR without the founder's approval is refused by GitHub's protection;
   - (c) a merge after the founder's approval and green CI works (this also proves whether Pull requests: write is needed);
   - (d) delete the key: minting fails and the executor refuses (fail closed);
   - (e) a minted token used after `DELETE /installation/token` is rejected by GitHub;
   - (f) after key deletion minting fails;
   - (g) after suspending the installation, minting and any live token fail.
   Only then set `ENABLE_STAGE_C_MERGE_EXECUTOR=true`.
