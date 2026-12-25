# Stage C merge host: the merge App and its isolation (C6)

`company-stage-c-merge` (`app/stage_c_merge_host.py`) is a Compose service that reviews each pull request that is ready to merge,
checks `main`, and can merge one Stage C pull request at the exact head the founder authorized (`app/stage_c_merge_executor.py`).
Nothing can be merged yet: no API route gives an authorization, and the API has neither the merge ledger nor the key that signs
one. A normal `docker compose up` does not start it.

## Do not start it yet

No authorization can be given yet, nothing shows its results, and starting it has lasting effects:

- With `ENABLE_STAGE_C_MERGE_EXECUTOR=true` and the App configured, it asks Claude and Codex to review every ready head. That uses
  the reviewers' subscription quota, which the worker needs too. The same flag enables merges: no authorization can be given
  yet, but with one the host would merge.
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
