# Stage C merge host: the merge App and its isolation (C6)

`company-stage-c-merge` (`app/stage_c_merge_host.py`) is a Compose service that reviews each pull request that is ready to merge,
checks `main`, and can merge one Stage C pull request at the exact head the founder authorized (`app/stage_c_merge_executor.py`).
The verified founder gives that authorization through the API (`POST /tasks/{key}/merge`: one signed grant for the exact head typed
again, at most 30 minutes, audited, spent once). The Desk has no page for it yet. A normal `docker compose up` does not start the
merge host, and without it nothing is merged: an authorization then expires unused.

## Do not start it yet

The Desk shows neither its reviews nor its merges, nor what went wrong with one, and starting it has lasting effects:

- With `ENABLE_STAGE_C_MERGE_EXECUTOR=true` and the App configured, it asks Claude and Codex to review every ready head. That uses
  the reviewers' subscription quota, which the worker needs too. The same flag enables merges: with an
  authorization of the founder the host merges.
- Each verdict is written to `/var/lib/acthelm-merge-authority/host` and stays. A rejection is final for that commit and for the
  same change under any other commit, pull request or task.
- If the host stops in the middle of a review, or an answer is lost, that change is never reviewed again either: the lost answer
  may have been a rejection. Only a changed diff is reviewed anew.
- Without the flag it asks no reviewer. With the App configured it still checks `main` every ten minutes, and its first check
  fixes the commit from which every later one counts.

Do not delete files from the directory to undo any of this: a missing record cannot be told from a record that was never made.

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

## If a merge call's outcome is unknown

The authorization is recorded as spent, and the call as made, before the call. If GitHub then does not show the merge, the attempt
stays open and nothing is called again. The host keeps reading the pull request and records the merge when GitHub shows it, also
when the founder merged it. A closed pull request proves nothing: it can be opened again.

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
| Write a malformed task or grant row | no merge follows from it, and the others are handled. While a task's publication record is unreadable, the merge gate refuses every merge and names that task: it could be the same PR |
| Erase the record of a token that may still be valid, or fake the merge host's heartbeat | no effect: both are in the ledger |
| Write a spent grant and an open attempt, so that a merge by the App is recorded as authorized | refused by the merge host: the App counts as the merger only if the ledger recorded the call for that signed grant, under the login the merge host itself signed |
| Break the database lock held through the merge call | a revocation still waits: it takes the ledger's own lock |
| Forge the recorded review or delivery evidence | no merge follows: the merge host relies on its own two reviews of that head, kept in the ledger (`tests/test_merge_review.py`) |
| Change the objective or criteria after the review | refused: the record keeps the reviewed text, checked again under the task lock before the call; `GET /tasks/{key}/merge` returns that text |
| Hide a merge call | no effect: the merge host checks every call on GitHub, keeps the result in the ledger, and the API reads it from there (`app/main_watch.py`) |
| Write a task's merge history directly | possible, and not evidence: the authoritative history is GitHub's answer for each call in the ledger (`GET /tasks/{key}/merge`) |
| Edit the objective or criteria BEFORE the review | not prevented: the founder is to read the reviewed text (`GET /tasks/{key}/merge`) before typing the head |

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
missing `host/`: an API that starts then stays unhealthy.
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

## Withdraw an authorization, or stop everything

Each of these works without a page for merges in the Desk:

- Pause agents in the Desk, or run `sudo companyctl stage-c stop` on the host: withdraws every unused authorization.
- One task, on the host: `docker exec company-api curl -s -X POST http://localhost:8000/tasks/<TASK key>/merge/revoke`.
  `"revoked": true` says that a live authorization was withdrawn; `attempt` names the state of a merge already started.
- Every start of the API withdraws every unused authorization, so each release does.
- Do nothing: an authorization expires after at most 30 minutes, and without the merge host nothing uses it.

## Founder setup (once; nothing here is run by an agent)

Only step 3 is needed now, before this release. Steps 1, 2 and 4 can wait until the Desk shows the merges.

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
   voids unspent grants, and leaves the merge of a still open attempt to your own review) therefore also goes with a release.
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
5. Do not start the merge host yet (above).
6. Every start of the API withdraws the authorizations given before it, and `/health` answers 503 until that is done and no merge
   call is under way, so a release is accepted only after it. Without the ledger nothing can be withdrawn,
   so `/health` stays 503: the directory is required even while merging is off. If it or its `host/` is missing, the deploy
   stops before any migration or container switch: its first container of the new release (`alembic heads`) has these mounts. The
   ledger of releases then still holds that release as pending: it needs the founder's signed reconcile and a new manifest
   ([RELEASE_GATEWAY.md](../security/RELEASE_GATEWAY.md)), not only the directory. While
   `/health` answers 503, the `companyctl` commands that need the API (`brief`, `approve` and others) stop too, but not
   `companyctl stage-c stop`. Never delete, replace or restore the directory
   while the merge host runs: it would keep the old one, where a new API can withdraw nothing. Stop `company-stage-c-merge` also
   before a release that returns to code without this ledger, and while the API is down for longer: until an API starts, an
   authorization stays usable to its expiry (at most 30 minutes). Stop it with `sudo docker stop company-stage-c-merge`: this
   works also while a release is pending, when `compose-bound.sh` refuses every command.

## Known limits (accepted for V1)

- While the merge host or the API waits for a stalled database it can hold the ledger's lock. A revocation then answers after 2
  minutes that it is not durable yet: the grants of the task are already withdrawn in the ledger, and an authorization that
  still waits is refused by the API. Try it again until it is confirmed.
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
