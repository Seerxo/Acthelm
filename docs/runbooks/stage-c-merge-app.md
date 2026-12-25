# Stage C merge from the Desk: the merge App, its isolation and the founder setup (C6)

The founder authorizes the merge of one Stage C task's PR in the Desk (task detail, "Merge" panel: type the exact head
again). That records a merge grant for exactly that head (`POST /tasks/{key}/merge`, verified founder only, at most 30
minutes, audited, spent once). The merge host (`company-stage-c-merge`, `app/stage_c_merge_host.py`) then runs
`stage_c_merge_executor.tick` every 30 s:

0. beforehand, the merge host's OWN review (`app/merge_review.py`): it reads the complete change from GitHub by base and
   head commit, asks Claude and Codex over a network the worker is not on, and records each verdict in the ledger. Both
   must approve. Before Codex is shown a change it answers a short question without it. When it then reports that its subscription
   quota is used up, and this merge host never asked it about this change or this PR, a separate Claude run is asked in its place and recorded as
   `claude-reviewer`; the Merge panel says so. That is the weaker check: Claude also writes the code, so both approvals can come from
   the model that wrote it, and your own look at the change counts for more. A rejection counts for that head and for the same change (the diff) under every task, PR and commit: close the PR;
   only a changed diff is reviewed anew. The panel lists each such refusal with its task, PR and commit. Without both approvals no grant is issued and no merge is made. A change
   the reviewers cannot see completely is never reviewed: a merge commit in the branch, a binary or non-UTF-8 file, a bare
   carriage return, or one that is too large. The Merge panel says why a head has no verdict yet;
1. grant: present, for this head, not expired, not revoked, not spent, and its issuer matches the audited founder grant;
2. `stage_c_merge_gate.authorize` on live GitHub facts: independent review APPROVE for that head, reviewer not the coder,
   CI success on the exact head, delivery evidence for that commit;
3. mint one installation token (below) and read from GitHub that
   - `main` has an active ruleset that requires a pull request and the three checks named in step 4 on an up-to-date branch (strict),
   - GitHub says that the App may not bypass that ruleset (`current_user_can_bypass` is `never`),
   - the PR is still open at that head against `main`, and
   - `main`'s tip is the reviewed base and the branch contains it.
   Otherwise nothing is spent and the Desk says why, also after the authorization expired, until you authorize again or revoke. If `main` moved, close the PR and continue in a new task, which starts
   from the current `main`: a new head pushed to the PR blocks this task (`stage_c_ci.ingest`). Then spend the grant (in the ledger, then in the
   database), authorize again (same authorization id) and, holding the ledger lock and the task's row lock, make the same four
   reads again: a refusal here is settled as "no call". The merge call names the commit and `main`. If `main` moves, a
   check turns red, or the PR is closed or retargeted between the last read and the call, GitHub itself refuses the merge under that
   ruleset, unless another open PR against `main` has the same commit: then exactly that reviewed commit is merged through that PR;
4. merge that commit into `main` (`POST /repos/Seerxo/Acthelm/merges`, `base=main`, `head=<head>`) with only that token in its
   environment, bounded by `timeout`; GitHub then shows the PR as merged;
5. revoke the token; read the PR again; record `improvement.merge_completed` only if GitHub says merged at that head by
   the App's own login (history `merge_path: stage_c_merge_app`, `merged_by` the App) or by the founder (`founder_github`). A timed-out call is UNKNOWN,
   never "not merged".

## What is and is not guaranteed (no atomicity across GitHub and the database)

- Before the call, the grant is recorded as spent in the ledger and then a merge ATTEMPT (head, App login, authorization
  id) is committed, under the task row lock and then the grant row lock. The Stage C worker judges a PR only under the same task lock and leaves a
  PR with an open attempt to the executor, so both never judge one merge.
- Revocation: the final grant re-read takes the grant row lock and holds it through the call. A revocation before it
  prevents the call; one during it waits for the bounded call, then lands. The call's outcome is GitHub's.
- Settling: once the merge call may have been made (the ledger holds its record, written before it), only GitHub showing the PR merged settles the attempt (recorded once;
  if another path such as scripts/merge-pr recorded it, only the attempt is settled). An open PR, a moved or restored
  head, a closed PR (it can be reopened), an exit code and elapsed time settle nothing. The attempt stays IN_FLIGHT, then
  UNRESOLVED after 24 h; both are shown in the Desk's Needs you, and the host keeps reading GitHub for both. A merge
  GitHub shows that cannot be recorded stays open with the refusal shown, and is never merged again.
- NOT_MERGED means that the host knows it made no call: GitHub was unreadable, `main` had moved or its ruleset was gone, or the gate, task or grant refused, after
  the spend and before the call; or the host stopped in between, and on a later pass found the spend in the ledger without
  a call record. A new grant is then accepted for the task, with one exception: if writing the call's record itself
  failed half way, or while it was written the authorization expired or was withdrawn, a rejection was recorded, agents were paused or the database was locked, the ledger may already hold it, and the Desk answers "a merge call may already have been
  made for this task", or "for this PR at this head". Close the PR and continue in a new task.
- A host that stops after the ledger's spend and before the database commit leaves a grant that looks live and is refused
  (shown in Needs you): authorize the merge again.
- The Desk shows the merge host's own heartbeat, from the ledger, on the Stage C page ("Merge host") without any grant:
  enabled, disabled (not enabled, or no heartbeat for 3 minutes, because it does not run or one pass takes longer; the line says which of the two), paused (agents paused:
  nothing runs but the check of `main`, reconciliation included; read again before a grant is spent and once more right before the merge call, which then is
  not made), cooling (an App auth failure: no MERGE token is minted for 5 minutes; reads of open attempts go on) or
  github_unreadable (its last reads failed).

GitHub's own gate is part of this: without the main ruleset (step 4 below) nothing is merged. Required checks apply to the App (it may be
the one actor allowed to update `main`, and the ruleset of step 4 still requires a pull request from it; it never bypasses the checks) and it cannot approve a PR. If `main` requires an approving or Code Owner review (`.github/CODEOWNERS` names the founder for
`.github/`, `agents/`, the release, auth and signer files), GitHub refuses the App's merge until that review exists: the
grant is spent before the call and a refusal cannot be told from a lost answer, so no new grant follows it. Approve the PR
in GitHub BEFORE authorizing the merge in the Desk; after such a refusal, merge it yourself (recovery 1 below). Merging without GitHub at all
needs a founder decision on branch protection; this code does not change it. Every other merge path (scripts/merge-pr, the GitHub UI) still needs the founder's own merge to be
recorded as authorized: `stage_c_merge_gate.complete` accepts the App's login only when the executor passes it.

## What the App may do

The host requests three token shapes, each limited to `repositories: ["Acthelm"]` and exactly its permissions; a broader answer is
refused and that token revoked:

| Token | Permissions | Used for |
|---|---|---|
| merge | Contents: write, Pull requests: read | one merge: four reads before the authorization is spent, the same four right before the call, and the call |
| read | Pull requests, Actions, Commit statuses: read | one pull request's state and checks, or one proof, at most every ten minutes, that GitHub can be read |
| diff | Contents, Pull requests: read | one exact commit's diff, or one check of `main` |

Metadata: read is implicit, and no token can change a pull request. Each token is revoked after its use. The merge host has no other GitHub credential (no `GH_TOKEN`;
`tests/test_stage_c_merge_reader.py::test_merge_service_has_no_github_token`).

## What `main` must enforce

The merge call names `main` and the reviewed commit. That `main` did not move after the last read is GitHub's to enforce, so
`read_base` refuses the merge, before anything is spent, unless `main` has an active ruleset that

- requires a pull request and the checks `python-tests`, `frontend-tests` and `trufflehog` on an up-to-date branch (strict), and
- the App cannot bypass (GitHub must answer `current_user_can_bypass: never` for the merge token).

## Who can read the key

| Claim | Evidence |
|---|---|
| Only the merge host gets the key | the `/run/secrets/stage-c-merge-app.pem:ro` mount, `group_add` and every `STAGE_C_MERGE_APP_*` setting exist on `company-stage-c-merge` only (`tests/test_stage_c_merge_isolation.py`) |
| The worker, coder and reasoner never see it | none of them mounts it or gets the group; the coder is a separate `docker run` with only its job copy and ack dir; the reasoner (called by the worker, the review signer and the merge host) has no mount of it; no service mounts `docker.sock` |
| Not readable through another service's uid | the key is `root:<dedicated gid> 0440`; `read_key` refuses a key owned by its own uid, group- or world-writable modes, symlinks and the process's primary group |
| The merge host executes no repository or model content | it reads diffs and sends them to the reviewers as text; `gh` children get PATH/HOME/LANG and the short-lived token, not the database URL or key path |
| The key is in no image and no shared path | Dockerfile has no key; host path `/etc/acthelm/`, outside `/srv/company-coder` |
| Profile-gated, off by default | the service has `profiles: ["stage-c-merge"]`; `ENABLE_STAGE_C_MERGE_EXECUTOR` defaults to false and is ignored without App id and installation id; without a usable key every token request fails, so nothing merges |

Residual: root on the host, and any host process in the dedicated group, can read the key. Keep that group empty.

The database is NOT a boundary: the API, the worker and the merge host share one database credential (a superuser). So the
founder's authority is kept outside it, in the merge authority ledger (`app/merge_authority.py`): a host directory mounted
into the API and the merge host only, holding a file for each grant issued, withdrawn, spent or called, the reviews, the
tokens that may still be valid and the merge host's own state. A compromised
worker holding the database credential:

| Attempt | Result |
|---|---|
| Write a merge grant, or change the PR, head, expiry or issuer of a real one | refused: the API signs each grant (`STAGE_C_MERGE_GRANT_KEY`, API and merge host only) and records it as issued |
| Restore an older grant the founder replaced | refused: a new grant withdraws every older one of the task |
| Undo a spend or a revocation, delete the row in between, or swap it while the founder revokes | refused: the spend is in the ledger before the database commit, and the ledger decides; a revocation voids every grant issued for the task, whatever the database says |
| Erase an unresolved attempt, or move it to another task, to obtain a second grant | refused: a task, or a PR at a head, with a recorded merge call never gets another grant or call |
| Hold the task's or grant's row lock while the founder revokes | the withdrawal is already in the ledger, where the merge host reads it last; the merge host's lock waits, and those of issuing and revoking in the API, end after 5 seconds: the merge host tries again on its next pass, a request to the API is answered with an error and is to be repeated |
| Relabel a rejected PR and head to another task | refused: a rejection counts for the head under every task |
| Write a malformed task or grant row | no merge follows from it, and the others are handled. A live row that is not what the API issued, or an authorization refused because the task's text or a review changed, is shown in Needs you. A worker that deletes the grant row, marks it used or withdrawn, or changes the task's status, stage or recorded head stops the merge without a warning there: the merge is then not made. While a task's publication record is unreadable, the merge gate refuses every merge and names that task: it could be the same PR |
| Erase the warning about a token that may still be valid, or fake the merge host's heartbeat | shown anyway: both are in the ledger |
| Write a spent grant and an open attempt, so that a merge by the App is recorded as authorized | refused by the merge host: the App counts as the merger only if the ledger recorded the call for that signed grant, under the login the merge host itself signed; shown in Needs you |
| Break the database lock held through the merge call | a revocation still waits: it takes the ledger's own lock |
| Forge the recorded review or delivery evidence | no merge follows: the merge host relies on its own two reviews of that head, kept in the ledger (`tests/test_merge_review.py`) |
| Change the objective or criteria after the review | refused: the record keeps the reviewed text, checked again under the task lock before the call; the Desk shows the founder that text |
| Hide a merge call or a change of main from the Desk | shown anyway: the merge host checks main and every call on GitHub, keeps the result in the ledger, and the API reads it from there (`app/main_watch.py`); a check that stops is shown after 45 minutes. If `main` was rewritten, or moved further than 500 commits, the Desk asks you to accept its current head as the new start |
| Write a task's merge history directly | possible, and not evidence: the authoritative history is GitHub's answer for each call in the ledger, shown in the task's Merge panel |
| Edit the objective or criteria BEFORE the review | not prevented: the founder reads the reviewed text in the Merge panel before typing the head |

The merge host cannot issue a grant, undo a revocation or answer a warning for the founder (next paragraph). It is still
trusted with the merge itself: it holds the App key, which can merge a pull request without any grant, and it writes the
records of its own work, so a compromised one could merge, and its own check of main (`app/main_watch.py`) would then prove
nothing. What remains against it is outside it: the rules GitHub enforces on `main` for the App, `app/main_guard.py` in the
worker (a Telegram message for every merge the founder did not make), and before anything reaches production the
release gateway, with the founder's signature for all but documentation. That is why it runs no repository or model content and shares its uid and App key with no
other service, and the ledger directory only with the API.

The directory is root:10004 0750 and holds the API's records: grants issued and withdrawn, and the founder's answers. The API
container runs as root with default capabilities; the merge host is uid 10004 and can only read there, so it can neither
change such a record nor occupy its name. Its own records and state are in `host/` (10004:10004 0700) inside it, where a grant
or an answer does not count. The outer directory is refused when it has another owner or others can write it, and so is a
missing `host/`: an API that starts then stays unhealthy, and if it breaks later the Desk says so in Needs you.
`tests/test_merge_ledger_ownership.py` proves this with both real users in CI.
Issuing, revoking and the merge call each hold the ledger's lock, taken before any row lock, until their database half is committed; a revocation is written to the ledger
once before it waits for that lock, and again under it.
No directory, or any error: no grant is issued, no call is made; a revocation is applied to the database and reported as
incomplete (503). A lost directory voids unspent grants. Do not empty it: it is the only record the worker cannot change.
It is not in the nightly backup: a lost directory also loses the recorded merge calls, reviews and acknowledgements, and an older
copy must never be put back while the merge host runs, because it would lack the latest withdrawals.
The merge host runs as its own uid 10004 (no other service, the coder included, uses it) in its own container and
PID namespace; while `gh` runs, its environment holds the short-lived token, readable only to that uid or root.
The key file is protected by its group.
Recovery for an unsettled attempt (no new grant is ever accepted for that task); one of:
1. Merge the PR yourself (scripts/merge-pr or GitHub). The merge host records it from GitHub. NOT available while a ruleset
   lets only the App update `main`: GitHub refuses everyone else, the founder included. Use 2.
2. Give up on it: close the PR, wait for Needs you to say the PR is closed, then press "Revoke merge authorization" on
   the task in the Desk. The task becomes ABANDONED; continue in a new task (an abandoned task cannot publish again).
   This needs a merge host that can read GitHub: while it is paused, stopped or `github_unreadable`, restore that first,
   then press revoke again. Do not reopen the old PR. The host keeps watching it: a reopened PR or a late merge is shown in Needs you.
A merge-token INTENT record is written to the ledger before each mint (without it nothing is minted) and removed when
GitHub confirms the revocation or nothing was minted. It holds no token material. A host that stops anywhere in between leaves it, and the Desk shows "merge token may be unrevoked"
until the latest expiry such a token can have, whatever happens to the attempt or the grant afterwards; this covers a
token request that timed out after GitHub minted one. (Read tokens are revoked after each read. One whose
revocation fails is shown the same way: as read-only only if GitHub's answer passed every check, otherwise as a token of
unverified permissions, which may be able to write.)

| What can go wrong | Merge token | Read token |
|---|---|---|
| Request not answered, or answered unusably (GitHub may have minted one) | shown (the kept INTENT) | shown, unverified permissions |
| Refused by the checks, revocation failed | shown, unverified permissions | the same |
| Accepted, revocation failed | shown | shown, read-only |
| GitHub definitely refused, or confirmed the revocation | nothing to show | the same |
| Host stops while it holds one | shown (the kept INTENT) | not shown: it was requested read-only and expires within the hour |

What the table calls shown is in Needs you, from the ledger, until the latest expiry the token can have (GitHub's, plus a
clock margin; for a refused token also when GitHub stated more than an hour, and its documented hour when no expiry was
readable). Per task and kind of token the longest-lived one is listed. Only a token whose permissions, repository and expiry GitHub confirmed as requested is ever used.

## Tokens and revocation

Each merge mints a fresh token (never cached) and revokes it right after (`DELETE /installation/token`, also on error or
timeout; three attempts in all, one for a token its checks refused; failure class only in the audit). To shut the App off: delete its private key in GitHub AND suspend
the installation, then set `ENABLE_STAGE_C_MERGE_EXECUTOR=false` and recreate the merge host (the command in step 5 below;
a restart keeps the old environment). Withdrawing one grant: Desk or
`POST /tasks/{key}/merge/revoke`.

## Founder setup (once; nothing here is run by an agent)

1. GitHub, Seerxo org, Settings, Developer settings, GitHub Apps, New GitHub App: name `acthelm-stagec-merge`, webhook off,
   repository permissions exactly the table above, "Only on this account". Install it on Seerxo/Acthelm only. Note the App
   id and the installation id (the number at the end of the installation's settings URL).
2. "Generate a private key" (downloads one `.pem`). Put it on the host in one step, from the Mac, through the existing
   Touch ID admin path, then delete the download:
   `ssh seerxo-admin 'sudo sh -c "getent group acthelm-merge-key || groupadd -g 10003 acthelm-merge-key; install -d -m 0755 /etc/acthelm; install -o root -g 10003 -m 0440 /dev/stdin /etc/acthelm/stage-c-merge-app.pem"' < ~/Downloads/<app>.private-key.pem`
   (if sudo asks for a password it needs a terminal: `scp` the file to a 0700 directory first, run the same `install`
   from it with `ssh -t`, then `shred -u` the copy).
3. BEFORE the release that ships the merge authority ledger is applied: create the directory,
   `sudo install -d -o root -g 10004 -m 0750 /var/lib/acthelm-merge-authority`,
   `sudo install -d -o 10004 -g 10004 -m 0700 /var/lib/acthelm-merge-authority/host`, and add to the host `.env`:
   `STAGE_C_MERGE_GRANT_KEY` (random, at least 32
   characters, never shown to an agent; created on the host in one step:
   `sudo sh -c 'umask 077; grep -q "^STAGE_C_MERGE_GRANT_KEY=." <env file> || printf "\nSTAGE_C_MERGE_GRANT_KEY=%s\n" "$(openssl rand -hex 32)" >> <env file>'`).
   Before signing that release, `sudo stat -c '%u:%g %a' /var/lib/acthelm-merge-authority /var/lib/acthelm-merge-authority/host`
   must show `0:10004 750` and `10004:10004 700`.
   The path is fixed in `docker-compose.yml` for both services. That release's deploy gives directory and key to `company-api`. Never recreate `company-api` by hand for this: its environment and
   mounts are part of the recorded production identity, so the next release would be BLOCKED. Changing the key (which
   voids unspent grants, and leaves the merge of a still open attempt to your own review) therefore also goes with a release. The merge host is not part of that identity: once that release is live, add
   `STAGE_C_MERGE_APP_ID`, `STAGE_C_MERGE_APP_INSTALLATION_ID`,
   `STAGE_C_MERGE_APP_KEY_HOST=/etc/acthelm/stage-c-merge-app.pem`, `STAGE_C_MERGE_APP_KEY_GID=10003`,
   `ENABLE_STAGE_C_MERGE_EXECUTOR=false` and start `company-stage-c-merge` with the command in step 5.
   The scheduled `app.main_guard` check (scripts/company-os.cron) goes on beside it. It alerts by Telegram whenever `main`
   moved by a merge you did not make yourself, so also after a Desk merge. It runs every 15 minutes and sends one message for
   all changes since the last run; the event under Activity in the Desk names the PRs. Any change you did not authorize is an incident. The merge host's own check reports in the Desk, from the ledger.
   After a rewrite of `main`, accepting the new head in the Desk moves the merge host's check only: `app.main_guard` stays
   degraded (events in the Desk, no Telegram) until its `main-guard` row in `control_state` is deleted and it starts anew.
   Delete it right after accepting: if the old head is pushed again first, that check is content with it and only the merge
   host's reports it. That one remembers the last 1000 commits it found on `main`, none from before its first check: an
   older merge of yours taken off `main` and pushed again is still taken for yours.
4. MANDATORY before the merge host is enabled: a ruleset on `main` that requires a pull request and status checks with
   "Require branches to be up to date before merging" and has an EMPTY bypass list. GitHub, not this code, refuses a merge once
   `main` has moved or no open pull request against `main` has that commit;
   without the rule the merge host merges nothing. Check it:
   `gh api repos/Seerxo/Acthelm/rules/branches/main --jq '.[] | select(.type == "pull_request" or .type == "required_status_checks")'`
   must show both with the same `ruleset_id`, and
   `strict_required_status_checks_policy: true` and all three checks `python-tests`, `frontend-tests` and `trufflehog` (the host
   refuses a rule that lacks one; GitHub enforces them at the moment of the merge), and for its `ruleset_id`
   `gh api repos/Seerxo/Acthelm/rulesets/<id> --jq '[.enforcement, .bypass_actors, .current_user_can_bypass]'` must show
   `active`, `[]` and `never`. The App must never be a bypass actor of THAT ruleset: the merge host then merges nothing.
   GitHub shows the list itself only to an administrator. A separate ruleset may let only the App update `main`, with
   the App in its bypass list as "Always" ("For pull requests only" refuses the merge call); the ruleset above still binds it.
5. Verify before enabling, with the merge host running and `ENABLE_STAGE_C_MERGE_EXECUTOR=false`: the Desk's Stage C page
   shows "Merge host: Running, disabled; reads GitHub" with a fresh heartbeat within a minute or two, and Needs you does not
   say "The merge host is not checking main". Both need the App id, installation, key and read permissions to be right; "cannot read
   GitHub" means one of them is not (if GitHub answers a token request with other permissions than the table, it is
   refused: fix the App's permissions, not the check). This proves the read permissions only: a missing `Contents: write` shows at the
   first merge, which is then not made (`APP_AUTH_FAILED` in Needs you). Then set `ENABLE_STAGE_C_MERGE_EXECUTOR=true` in the host `.env` and recreate
   only the merge host (a restart keeps the old environment), from `/opt/company-os`:
   `sudo env COMPANY_OS_GIT_SHA=<deployed sha> scripts/compose-bound.sh --profile stage-c-merge up -d --no-deps company-stage-c-merge`
   The page then shows "Enabled". Without a grant nothing is merged.
6. After EVERY release, run the same command with the new deployed sha (pause agents first and wait for a running review, see
   the known limits): a release does not recreate the merge host. Until
   you do, it merges nothing the new release authorizes: each authorization is signed with the API's release, the host refuses
   another than its own, and the Desk says so (`merge_host_other_release`). It still records merges already made and checks
   `main`. An authorization given before the release is withdrawn in the ledger when the new API starts, so the old host cannot
   use it either: authorize again. Every start of the API does this, and `/health` answers 503 until it is done and no merge
   call is under way, so a release is accepted only after it. Without the ledger nothing can be withdrawn,
   so `/health` stays 503: the directory is required even while merging is off. If it or its `host/` is missing, the deploy
   stops before any migration or container switch: its first container of the new release (`alembic heads`) has these mounts. The
   ledger of releases then still holds that release as pending: it needs the founder's signed reconcile and a new manifest
   ([RELEASE_GATEWAY.md](../security/RELEASE_GATEWAY.md)), not only the directory. While
   `/health` answers 503, the `companyctl` commands that need the API (`brief`, `approve` and others) stop too, but not
   `companyctl stage-c stop`. Never delete, replace or restore the directory
   while the merge host runs: it would keep the old one, where a new API can withdraw nothing. Stop `company-stage-c-merge` also
   before a release that returns to code without this ledger, or without `claude-reviewer` (next paragraph), and while the API is down for longer: until an API starts, an
   authorization stays usable to its expiry (at most 30 minutes). Stop it with `sudo docker stop company-stage-c-merge`: this
   works also while a release is pending, when `compose-bound.sh` refuses every command.
   Going back to a release without `claude-reviewer`: a revert keeps that name in `merge_authority._REVIEW` and goes on counting its
   rejections. Older code does not see them, so a change it rejected could be approved and merged, and an ask of it that is still open
   stops every review. If older images are restored, also by a release that rolled back, stop the merge host and keep it stopped while this lists anything:
   `sudo grep -rl '"claude-reviewer"' /var/lib/acthelm-merge-authority/host --include='*.review' --include='*.review-try'`
   Resume agents only when `company-reasoner` runs the same release as the worker and the merge host: an older one also calls other
   refusals, such as a billing problem, a used-up quota, and Claude would then review in Codex's place.
   Also after a change of the database password (scripts/rotate-postgres-password.sh recreates only the API and the worker),
   run the command of step 5 again.

Undo, in this order: stop the merge host as above; remove the `STAGE_C_MERGE_APP_*` lines and
`ENABLE_STAGE_C_MERGE_EXECUTOR` from the host `.env`; delete the key file; delete the App's key and suspend the installation in
GitHub. The ledger directory and `STAGE_C_MERGE_GRANT_KEY` stay: `company-api` needs the directory.

## Known limits (accepted for V1)

- A merge GitHub refuses at the call (`main` moved after the last read, or its rules changed) uses up the task's merge call:
  no new grant follows for that task.
- An administrator can change or disable the ruleset, or add a bypass actor. The merge host refuses when the
  rule is missing or not strict or the App itself may bypass it; it does not see that somebody else may.
- While GitHub shows a merge that cannot be recorded, each pass may write the same audit rows again.
- A reviewer that gave no verdict for a head (no quota, for Codex only when the run in its place gave none either, no login, an outage or a timeout without an answer, an approval of
  another change) is asked again after 5, 10,
  20, 40, 80 and 160 minutes, then every 4 hours. So after a long outage a review can take up to 4 hours to come.
- Do not start a release while a merge is under way: the new API is healthy only after it ended, and the release rolls back if
  that takes longer than about a minute. The same happens when the database stalls while the merge host works.
- A reviewer's answer counts once it is in the ledger. While the ledger cannot be written, the merge host keeps a rejection in memory
  and asks for no review until it is written. When the merge host or the reasoner stops during a review, or an
  answer that was or may have been given does not arrive (a lost connection, an error after it) or holds no verdict, it may have been
  a rejection: that change is never reviewed again, under any commit, PR or task, and cannot be merged. Close the PR; only a changed diff is reviewed anew. So before a release, a reboot or recreating either of them: pause agents in the Desk (no new review starts), wait
  a minute, then wait until this lists nothing but names you know as lost, and resume afterwards. A reviewer answers within 6 minutes; a name listed longer
  is a lost answer, unless the Desk shows that reviewer's verdict for the commit:
  `sudo grep -rlE '"open": ?true' /var/lib/acthelm-merge-authority/host --include='*.review-try'`
- While the merge host or the API waits for a stalled database it can hold the ledger's lock. A revocation then answers after 2
  minutes that it is not durable yet: the grants of the task are already withdrawn in the ledger, and an authorization that
  still waits is refused by the API. Try it again until the Desk confirms it.
- Pausing agents in the Desk, or `companyctl stage-c stop`, first withdraws every unused merge authorization in the ledger, before it
  asks the database, which a worker can keep locked. It then waits at most 5 seconds for each lock in the database (an error says that
  the pause may not be stored), withdraws once more and waits for a merge call under way: once it answers without an error, no merge can follow until agents are
  resumed and you authorize again. One exception: `companyctl stage-c stop` runs in its own process and cannot tell the API to refuse an
  authorization request that already waits there. The API then refuses it because agents are paused, unless a compromised worker has
  forged that row back by then. So if you suspect the worker, pause in the Desk as well, or stop the merge host. If the Desk reports an error, do not resume: run `sudo companyctl stage-c stop`, or stop the merge host: `docker stop company-stage-c-merge`. Do the latter too when the API does not
  answer a revocation at all: a worker can use up the API's connections, and an authorization lasts at most 30 minutes.
- The merge host can also hold that lock for as long as it runs, for example when somebody has taken it over. The API then gives
  no authorization, a revocation or a pause withdraws in the ledger first and answers that it is not durable, and an API that
  starts stays unhealthy (a release rolls back). Stop the merge host: `docker stop company-stage-c-merge`.
- An authorization that reaches the API after a revocation, for example from a slow browser, is a new decision.
- Which key a task has is a database value. Revoke the task that the authorization's answer named: "nothing to revoke" for another
  task key says nothing about that authorization.
- The merge token is revoked after the merge host's database work. If the database stalls there, the token can live up to its hour;
  it stays in the merge host, and Needs you shows it.
- `main.state` keeps every merge call. After about a thousand of them it reaches the ledger's size limit, the check of `main`
  then stops and Needs you says so.
- Every open attempt is read from GitHub again on every pass (30 s), however old it is.
