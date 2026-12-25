# Stage C merge host: the merge App and its isolation (C6)

`company-stage-c-merge` (`app/stage_c_merge_host.py`) is a Compose service that reviews each pull request that is ready to merge
and checks `main`, on its own and out of the worker's reach. It cannot merge: it has no merge call, and it requests no token that
can write. A normal `docker compose up` does not start it.

## Do not start it yet

Nothing reads its results yet, and starting it has lasting effects:

- With `ENABLE_STAGE_C_MERGE_EXECUTOR=true` and the App configured, it asks Claude and Codex to review every ready head. That uses
  the reviewers' subscription quota, which the worker needs too.
- Each verdict is written to `/var/lib/acthelm-merge-authority/host` and stays. A rejection is final for that commit and for the
  same change under any other commit, pull request or task.
- If the host stops in the middle of a review, or an answer is lost, that change is never reviewed again either: the lost answer
  may have been a rejection. Only a changed diff is reviewed anew.
- Without the flag it asks no reviewer. With the App configured it still checks `main` every ten minutes, and its first check
  fixes the commit from which every later one counts.

Do not delete files from the directory to undo any of this: a missing record cannot be told from a record that was never made.

## What the App may do

The host requests two token shapes, each limited to `repositories: ["Acthelm"]` and exactly its permissions; a broader answer is
refused and that token revoked:

| Token | Permissions (all read) | Used for |
|---|---|---|
| read | Pull requests, Actions, Commit statuses | one proof, at most every ten minutes, that GitHub can be read |
| diff | Contents, Pull requests | one exact commit's diff, or one check of `main` |

Metadata: read is implicit. Each token is revoked after its use. The merge host has no other GitHub credential (no `GH_TOKEN`;
`tests/test_stage_c_merge_reader.py::test_merge_service_has_no_github_token`). The App itself needs no write permission for this.

## Who can read the key

| Claim | Evidence |
|---|---|
| Only the merge host gets the key | the `/run/secrets/stage-c-merge-app.pem:ro` mount, `group_add` and every `STAGE_C_MERGE_APP_*` setting exist on `company-stage-c-merge` only (`tests/test_stage_c_merge_isolation.py`) |
| The worker, coder and reasoner never see it | none of them mounts it or gets the group; the coder is a separate `docker run` with only its job copy and ack dir; the reasoner (called by the worker, the review signer and the merge host) has no mount of it; no service mounts `docker.sock` |
| Not readable through another service's uid | the key is `root:<dedicated gid> 0440`; `read_key` refuses a key owned by its own uid, group- or world-writable modes, symlinks and the process's primary group |
| The merge host executes no repository or model content | it reads diffs and sends them to the reviewers as text; `gh` children get PATH/HOME/LANG and the short-lived token, not the database URL or key path |
| The key is in no image and no shared path | Dockerfile has no key; host path `/etc/acthelm/`, outside `/srv/company-coder` |
| Profile-gated, off by default | the service has `profiles: ["stage-c-merge"]`; `ENABLE_STAGE_C_MERGE_EXECUTOR` defaults to false and is ignored without App id and installation id; without a usable key every token request fails |

Residual: root on the host, and any host process in the dedicated group, can read the key. Keep that group empty.
