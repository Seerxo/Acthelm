# Threat model

Acthelm runs AI agents that read untrusted text, write code and prepare releases. This document
lists the trust boundaries, the threats at each one, the control that addresses it, and whether that
control is **tested** in this repository or is an **assumption** about the deployment.

A test in this repository is a tripwire: anyone who can change the repository can change the test. The
real boundaries are the ones enforced outside it (GitHub permissions, the host verifier, the signed
policy, credential separation). See [RELEASE_GATEWAY.md](RELEASE_GATEWAY.md).

## Boundaries

```
public source → CI runner → artifact → release gateway → production host → database
                                                              ↘ agent sandbox → model provider
```

## 1. Public source → CI runner

| Threat | Control | Evidence |
|---|---|---|
| A malicious pull request runs code on company infrastructure | Every job runs on a fresh GitHub-hosted `ubuntu-24.04` VM; no self-hosted label is allowed | Tested: `tests/test_trust_boundary.py::test_every_workflow_runs_on_a_github_hosted_runner` |
| A pull request gains secrets or write access | No workflow names a secret; every token is read-only; privileged triggers (`pull_request_target`, `workflow_run`, comment triggers) are forbidden | Tested: `test_secrets_are_named_only_where_allowed`, `test_write_scopes_are_only_the_allowed_ones`, `test_no_privileged_trigger` |
| A compromised or moved action tag | Every third-party action is pinned to a full commit SHA | Tested: `test_every_action_is_pinned_to_a_full_commit` |
| Checkout credentials persist into later steps | `persist-credentials: false` on checkouts | Tested for the readiness workflow; reviewed for the others |
| Secrets committed by a contributor | TruffleHog on every pull request and push; `.gitignore` covers keys, `.env`, dumps | Workflow `secret-scan`; GitHub push protection is an **assumption** until enabled on the repository |
| Vulnerable dependencies | OSV scan on dependency changes and weekly; pinned versions | Workflow `dependency-scan` |

## 2. CI result → merge

| Threat | Control | Evidence |
|---|---|---|
| A change merges without passing tests | Required checks `python-tests`, `frontend-tests` and `trufflehog` on the exact head commit, enforced by branch protection on `main`; `scripts/merge-pr` refuses pending, failed or other-commit evidence | Tested: `tests/test_ci_status_gate.py`, `tests/test_merge_pr.py`. Branch protection is a repository setting, not tested here |
| An agent merges its own work | The coding agent's account is read-only on the repository and publishes only to a fork | Verified at runtime by the Stage C preflight (`app/stage_c_preflight.py`, `app/stage_c_credential_boundary.py`) |
| An unexpected push to `main` | `app/main_guard.py` detects commits that did not come through a recorded merge | Detection only; prevention depends on branch protection |

## 3. Merge → production (release gateway)

| Threat | Control | Evidence |
|---|---|---|
| A merged change deploys itself | Merging deploys nothing. Production applies only a manifest the host-side verifier checks against the founder-signed policy and the ledger | Tested: `tests/test_release_gateway.py`, `tests/test_release_host.py`, `tests/test_release_acceptance.py` |
| A low-risk release changes executable images | A gateway (non-founder) release may not change the running image identities | Tested: `tests/test_release_acceptance.py` (image drift refusals) |
| Replay or rollback of an old manifest | Sequence numbers, parent SHA and expiry are part of the signed manifest; the ledger is append-only | Tested in the release host suite |
| Interrupted release | Journalled phases, anchored rollback images, recovery refuses to continue on an inconsistent ledger | Tested: `tests/test_release_acceptance.py`, `tests/test_deploy_fence_and_rollback_anchor.py` |

## 4. Agent sandbox → model provider

| Threat | Control | Evidence |
|---|---|---|
| Prompt injection in repository files or task text steers the coder | The coder has no GitHub credentials, writes only to a scoped path list, and its output is reviewed by a different provider before publication | Scope and fingerprint tested in `tests/test_stage_c_*.py`; review quality is an **assumption** |
| Network exfiltration from the coder | The coder container reaches only the model provider hosts through an egress proxy | Verified at runtime by preflight acceptance checks (`acceptance:egress`, `direct_egress_blocked`, `random_hosts_blocked`) |
| Credential theft from the sandbox | Provider logins are mounted separately from GitHub credentials; the coder cannot read the worker token | Runtime acceptance check `credential_isolation` |
| Private task text or credentials leak through a public fork | The pre-push privacy gate in `app/stage_c_runner.py` scans every commit new to the target branch relative to upstream main, including commit objects, full changed blobs and paths, plus public PR/commit text. Errors and unscannable content stop publication; the scan binds to the pushed SHA and remote lease. Repairs and missing-PR recovery are gated too | Coverage: `tests/test_stage_c_privacy_gate.py`. Not verified: semantic privacy or arbitrary secrets; homoglyphs, encodings, rewording, translation, junk-word insertion and fragments below both the 8-word and 64-character thresholds can pass. Indexed fields exclude the title and generated `improvement` evidence; unrelated private facts and already published history are not protected. Contiguous base Python code, excluding comments/literals, is exempt from overlap matching. No live fork acceptance is established by these local tests |
| Runaway cost | No metered API keys; a quota limit means waiting; no automatic purchases | Policy in `agents/cost_policy.yaml`, enforced by provider configuration |

## 5. API and Desk

| Threat | Control | Evidence |
|---|---|---|
| Unauthenticated access to the API or Desk | Production is reachable only through an authenticated tunnel; routes have scoped policies; founder-only actions require a verified identity assertion | Tested: `tests/test_api_auth.py`, `tests/test_approval_identity.py` |
| The B5 handoff service token reaches the Desk or other routes | The handoff machine routes (`/stage-c/handoff-api/*`) have their own path-scoped Access application. `verify_service` accepts only assertions for its AUD (`STAGE_C_HANDOFF_ACCESS_AUD`), never the Desk's; founder routes accept only the Desk AUD. Without the handoff AUD the machine routes stay off | Tested: `tests/test_cloudflare_access.py::test_handoff_service_and_founder_use_separate_access_applications`. Not verified: the Cloudflare Access application and its path scope (edge configuration) |
| Model/provider text exposes data through the Desk | `app/redact.py` masks credential shapes at write and read boundaries, with fixed placeholders on errors or oversized input; `app/worker.py` redacts stored output and audits, and `app/desk.py` filters legacy reads and allowlists task-detail context/artifacts. `app/main.py` sets security headers and a script-hash CSP, discovering inline scripts with `html.parser` | Coverage: `tests/test_desk_data_exposure.py`. Not verified: complete detection of secrets or private prose, every browser's CSP enforcement, or live deployment configuration. Inline styles remain allowed; parser/browser script-data escape differences are bounded by a built-bundle test, not a general HTML parsing guarantee |
| Cross-site writes or DNS rebinding inherit a trusted peer's authority | `app/api_auth.py` checks Origin/Sec-Fetch-Site on writes before dispatch, including log mode. Browser writes require the configured Desk Host or a fixed loopback endpoint, so a matching attacker Host/Origin pair is refused | Coverage: `tests/test_api_auth.py`, `tests/test_desk_data_exposure.py`. Not verified: live DNS, tunnel/proxy configuration or real-browser behavior. Requests with neither browser header use caller authentication instead; same-origin malicious scripts are outside this control |
| An agent or operator tampers with goals to steer planning | `app/main.py` requires the verified founder for goal creation and editing and audits that principal, treating supplied actor fields as metadata; `app/api_auth.py` enforces founder scope even in log mode. The agent pause also stops `app/business_reconciler.py` and `app/experiment_scheduler.py` | Coverage: `tests/test_founder_authorization.py`, `tests/test_goals.py`, `tests/test_business_reconciler.py`, `tests/test_experiment_scheduler.py`. Not verified: compromised founder sessions, direct database writes, production identity configuration or live pause behavior; read access to goals is not made founder-only |
| SQL injection | SQLAlchemy ORM; the two raw SQL statements in `app/` use bound parameters | Reviewed: no SQL in `app/` is built with f-strings, `%` or `.format` |
| Path traversal in release archives | Archive paths are validated; mode and scope are checked | Tested: `tests/test_release_archive_permissions.py`, `tests/test_release_host_hardening.py` |

## 6. Data at rest

| Threat | Control | Evidence |
|---|---|---|
| Backup disclosure | Backups are encrypted with `age` before they leave the host; the private key is held offline by the owner | Tested: `tests/test_backup_encryption.py`; restore drills are run by the owner |
| Data loss | Daily dumps, off-site copies, weekly restore tests into a disposable database | Tested: `tests/test_restore_test.py`, `tests/test_backup_*.py` |

## Known residual risks

- **GitHub settings are not code.** Branch protection on `main` requires `python-tests`,
  `frontend-tests` and `trufflehog`, an up-to-date branch and one approving review, but it is not
  versioned here and no test detects a change to it. The review setting, secret scanning push protection and Actions approval
  policies are not verified from this repository.
- **Single owner.** The founder login is the final merge and release authority; a compromise of that
  account or its signing key bypasses the human gate. The gateway key can release low-risk paths on its own.
- **Third-party apps.** Any GitHub App with write access to the repository can push to it. Keep app
  permissions minimal.
- **Release driver timeout.** The host verifier runs the deploy driver without its own time limit; a hung
  driver leaves the release `pending` until the owner reconciles it (fail-closed, but not self-healing).
- **Model review is not a proof.** Independent review lowers, but does not remove, the risk of a
  harmful change in a scoped path.
- **Dependency evidence limits** (recipe-changing releases; `docs/security/RELEASE_GATEWAY.md`, evidence
  `dependencies`). Each item is stated to the reviewer as not measured.
  - *Hard bounds on external input* (gateway tick lock and host memory): the evidence phase (OSV + PyPI) is cut by
    a SIGALRM wall-clock deadline that interrupts a blocked read (transient transport timeouts refund the attempt; verification failures count); redirects are refused; answers,
    RECORD text, RECORD rows, site-packages entries and `requirements.txt` (size from Git before reading) are
    capped; lock lines are capped and parsed linearly; the review request is measured against the reasoner's limit
    before it is sent; the OSV batch answer must be exactly well-formed (advisory IDs per pin only: no advisory detail or fixed version is fetched) or there is no evidence. Not bounded here: the
    release diff, which the gateway and host read whole before checking `MAX_REVIEW_DIFF` (pre-existing review
    path).
  - *R1 In-image consistency, not wheel authenticity.* A build step after the install could change a package's
    files together with its RECORD and METADATA. Bound: such a step is a Dockerfile change, hence a recipe change
    with evidence and review (`.dockerignore` counts as recipe: it decides what COPY sees); `.pyc`, links, unrecorded files
    and `.pth` are refused; every file except the RECORD files and the pinned base-image README.txt must match a RECORD row;
    duplicate METADATA `Name`/`Version` headers are refused; installed set == lock.
    Removing it needs the host to fetch each wheel and compare (new machinery). Control: CODEOWNERS on
    `/Dockerfile`; `tests/test_release_host.py::test_inventory_verifies_every_file_against_its_record`.
  - *R2 Rebuilds without a recipe change are not measured* (apt packages, desk stage). Bound: the base image is pinned
    by digest and desk uses its npm lockfile; Python packages are `==` pins, and once the lock is hash-pinned and
    installed with `--require-hashes --only-binary=:all:` (the next recipe change) a rebuild can only install the
    same artifacts. Removing it needs inventory on every build or an apt snapshot mirror (scope change).
    Control: every release diff is reviewed; `dependency-scan.yml`.
  - *R3 Lock hash provenance is checked against PyPI only when a release changes the recipe.* For those releases
    the gateway requires every hash to be one PyPI publishes for the pinned release (`provenance`, refused
    otherwise; the host recounts). Bound: a lock change is always a recipe change. What remains: PyPI's own answer
    is trusted at query time. Control: `tests/test_verify_lock_hashes.py`,
    `tests/test_release_gateway_service.py::test_deps_a_lock_hash_pypi_does_not_publish_is_refused_and_never_reviewed`.
  - *R4 A malicious artifact on PyPI with no published advisory.* Bound: exact versions and hashes; OSV reports
    only known advisories. Not removable by a lock. Control: one reviewed pin bump per release.
  - *R5 The release that introduces dependency evidence carries none.* It changes no recipe file (Dockerfile,
    requirements.txt and requirements.in are production's), so it takes the unchanged path under the old and the new
    verifier and is reviewed in the running packet format. The first recipe-changing release after it (the hashed
    lock) is the first evidenced packet, with provenance; rolling that back is a new reviewed, fully evidenced recipe
    change (`docs/security/RELEASE_GATEWAY.md`). Control:
    `tests/test_release_gateway_service.py::test_deps_simulated_113_carries_full_evidence_including_provenance`,
    `tests/test_release_gateway.py::test_the_evidence_release_passes_the_new_verifier_too`.
  - *R6 Rolling back an applied recipe-changing release needs full evidence* (founder decision 2026-12-03). It is a
    new reviewed forward commit that re-pins in hashed form; restoring an earlier unhashed recipe is refused. A transient
    PyPI or OSV access failure (including the evidence deadline) never counts toward the 3 attempts: the commit waits
    (`WAITING_FOR_EVIDENCE`, retried hourly, founder attention after 72 h). A malformed or unverifiable answer still counts;
    after the third that commit is `GIVEN_UP` and is never retried. Only a NEW commit (new SHA) gets a fresh budget.
    No emergency bypass. A rollback (build inputs equal to an applied release's) prepared fresh gets the same
    known-vulnerability and archive checks as one that reuses archived evidence; an unverifiable archive or host
    observation record blocks it (founder action), it never skips the check. A previously applied hashed recipe may reuse
    verified build identity and inventory, but never archived OSV or PyPI query
    results. Both queries must be current. Permanent HTTP and TLS failures
    consume the attempt budget. Recipe-changing rollback waits during outages. Recovery of an interrupted or failed apply is separate (anchored images restore the previous images;
    they never undo an applied release).
- **B5 handoff: an external write that has already started can outlive its authority.** Authority means a current
  handoff lease, no withdrawal and no revocation. It is re-checked immediately before each external write for an
  import: the push and PR creation (`stage_c_runner.publish`, `before_publish`) and the GitHub merge call
  (`scripts/merge-pr` re-authorizes after the typed confirmation).
  - *Merge bound:*
    - The merge gate passes only while the lease has MERGE_LEASE_MARGIN left: CLOCK_SKEW 60 s + MERGE_RECHECK_TIMEOUT
      20 s + MERGE_CALL_TIMEOUT 30 s + 2 x MERGE_KILL_GRACE 2 s + 6 s = 120 s. At the last check, production's last
      signed "open" is therefore at most 180 s old by Stage C's clock, and at most 240 s by production's.
    - `scripts/merge-pr` runs that check last, after the prompt and every GitHub read. Both the re-check and the merge
      call run under `timeout -k 2`: the re-check's answer arrives within 22 s and the merge call ends within 32 s,
      and only a local receipt comparison separates them. The local call ends at most 294 s after that "open".
      Production applies a close only after 360 s (OPEN_WINDOW + CLOCK_SKEW), which leaves at least 66 s.
    - Remaining case: GitHub completes a merge it accepted although merge-pr did not see it succeed. That covers a call
      that timed out, and any other failure after GitHub accepted the request (an error exit, a dropped connection).
      This is detected and resolved, not prevented:
      - After any failed or timed-out merge call, merge-pr re-reads the PR state a bounded number of times. If it is
        still not merged, or the state cannot be read, it exits UNKNOWN (code 3) and records nothing either way.
      - An unreadable state before the merge call refuses the merge.
      - The Stage C reconcile reads GitHub's PR state on every pass and records the merge when GitHub shows it, whatever
        merge-pr saw.
      - Recording a merge needs no current authority, only the immutable binding: the merged head is the delivery
        evidence commit (`merge_denial(recording=True)` in `complete`, `ingest` and the MERGE_NOT_RECORDED recovery).
        A withdrawal, close or lease lapse after the merge never leaves it unrecorded.
      - A re-run never merges a PR GitHub already merged; it only verifies and records it.
      - Acthelm does NOT attribute a merge to a specific invocation. GitHub cannot tell a merge-pr merge from a UI
        merge by the same founder account.
        - The control is preventive: authorize before the merge, merge-pr's re-check right before the bounded merge
          call (the receipt must match, else no merge call), the lease margin, head == delivery evidence commit,
          founder-only merge, bounded calls and UNKNOWN handling.
        - The record is a fact log plus a detective flag.
      - Stage C records each import merge once, at its first observation (`stage_c_handoff.merge_observation`). merge-pr's
        merge-complete and the reconcile both use that same function, so there is no ordering race between them.
        - The record holds the head, the authorization issued for it (`authorization_issued`, if any), and
          `observed_with_authority_standing`.
        - That last field is Stage C's own current state at that moment: not withdrawn, no revocation after the
          evidence, lease current. No GitHub timestamp is compared with any clock.
      - Observed with the authority not standing, the merge is recorded with the durable MERGE_AFTER_AUTHORITY flag
        and needs-founder ("observed after the authority ended"). False positives are possible and fail-safe: a merge
        made in time but observed only after the end is flagged, and a founder look clears it. Detection latency is the
        reconcile interval.
      - A UI merge inside a short lease lapse that a renewal covers before the next reconcile is not flagged. The
        preventive gates still refuse any Stage C or merge-pr merge during a lapse. A merge in GitHub's UI by the
        founder is outside Acthelm's authority control by nature, so the flag is informational.
      - The flag:
        - It gets an `improvement.merge_after_authority` audit.
        - Stage C's Desk shows MERGE_AFTER_AUTHORITY and needs-founder. Both derive from the durable record (the MERGED
          evidence, else the append-only audit), never from `task.error`, so a later error such as a main-CI failure
          cannot hide it.
        - Production's Desk does not see the flag once the task is closed there: production stops reading Stage C's
          report after the close. That visibility comes with #109/#110.
        - merge-pr reports it.
      - Where it ends depends on whether the task was ever ready to merge:
        - Observed at READY_TO_MERGE: recorded as MERGED, flagged.
        - Earlier: no READY_TO_MERGE is written after the fact. It stays BLOCKED
          (`Merge not recorded: merged outside the handoff's authority, before READY_TO_MERGE`) for the founder.
  - *Push and PR-creation bound:*
    - The authority check runs last, after the privacy re-checks and the remote-head lookup, immediately before the
      push. It runs again immediately before the PR creation.
    - A write starts only with PUBLISH_LEASE_MARGIN of the lease left (`publication_denial`, the same lease facts as
      the merge gate):
      - push: CLOCK_SKEW 60 s + the push's hard bound 120 s (`_git` subprocess timeout) + 10 s = 190 s;
      - PR creation: 60 s + 60 s (`gh_pr_opener` timeout) + 10 s = 130 s.
    - The local call therefore ends at least 10 s before production's earliest close (OPEN_WINDOW + CLOCK_SKEW after
      its last "open"). The subprocess timeouts kill the process, so a hung process cannot overrun that.
    - A lease too short refuses the write, and the task is retried under a fresh lease.
    - The remote write is not bounded the same way: GitHub may complete an accepted push or PR creation after the
      local timeout.
    - That late completion is detected and resolved, not prevented. The next publication attempt's recovery path finds
      the remote branch at the recorded commit and looks the PR up (`find_pr`, `pr_absent`); an unresolved state stays
      BLOCKED with PR_FAILED for the founder. A PR created without authority cannot merge (merge gate).
  - *Why it stays:* there is no atomic transaction across the Stage C database, production's clock and GitHub.
  - *Compensating control:*
    - Pushes go only to the fork's `task/<KEY>` branch, with a read-only upstream token.
    - A PR without authority cannot merge: the merge gate runs at authorize, again before the merge call, and at
      completion.
    - Withdrawal and revocation are append-only.
  - *Evidence:*
    - `tests/test_b5.py::test_first_desk_chain` (`revoke_mid`, `revoke_after_push`, `recover_revoked`, `withdrawn`,
      `revoked`; the short-lease refusal in `merge`).
    - `tests/test_merge_pr.py` (`test_stage_c_merge_reauthorizes_right_before_the_merge_call`,
      `test_merge_timeout_then_remote_success_is_verified_and_completed`,
      `test_merge_timeout_with_remote_not_merged_stays_unknown`,
      `test_unknown_merge_that_completed_later_is_never_merged_again`,
      `test_merge_call_bound_matches_the_gate_margin`, `test_authority_recheck_immediately_precedes_the_merge_call`,
      `test_a_slow_authority_recheck_refuses_the_merge`).
    - `test_first_desk_chain[merged_withdrawn, blocked_withdrawn]`: a merge is recorded after the founder's close;
      `[merge]` checks the call order (check, then push; check, then PR creation).
- **B5 handoff: per-task revocation.** The founder (only; POST `/stage-c/tasks/{key}/revoke-authority`, never an
  operator, admin or Desk token) records an append-only, task-scoped revocation, optionally for one delivery head.
  - *Effect:* `merge_denial`, `run_denial`, `grant_denial` and `publication_denial` refuse that task whenever the
    revocation is newer than its delivery evidence or grant issue. Only a NEW audited issuance or delivery after it
    is unaffected.
  - It is keyed by the task, never by the singleton grant row: another task's authorization never clears or shadows
    it, and it survives restarts.
  - *In-flight operations:* a push, PR creation or merge already in flight is never restarted. Its run is recorded
    pending-unknown, and the reconcile reads GitHub for the delivery commit's PRs and records the facts once
    (`investigate_revoked`).
  - *Evidence:* `tests/test_b5.py::test_task_revocation`, `test_task_revocation_in_flight`.
- **B5 handoff: a green import PR waits while production's lease is stale or short.**
  - *Bound:* after a renewal outage, until the next successful renewal. Failed renewals back off up to MAX_BACKOFF
    (15 min), so a green PR can wait about that long after the outage ends, plus one reconcile tick. While production
    withholds its "open" (the task changed, dependencies open, project not active, gate held, or agents paused), the PR
    waits indefinitely until the founder acts.
  - *Why it stays:* intended and fail-safe. A stale lease may mean production closed or changed the task.
  - *Compensating control:* `stage_c_ci.ingest` waits (`LEASE_WAIT`, which names the lease as the reason) instead of
    blocking, and the merge gate refuses while the lease is stale or short. The specific production-side reason is on
    production's Desk, not on Stage C.
  - *Evidence:* `test_first_desk_chain[merge]`, the lease-lapse and short-lease steps.
- **B5 handoff: a delivery can be sent just after a close or expiry.** `_deliver` re-checks the release under the task
  lock (`delivery_denial`) and then sends. A close or release expiry committed after that check is linearized after
  the send.
  - *Bound:* the local deadline (DEADLINE_S, 15 s) stops waiting for the reply. It does not hard-bound name resolution,
    connect or TLS setup, so the request can leave production later than 15 s after the check. It is not a strict time
    bound; it is one request per attempt.
  - *Why it stays:* the check and the HTTP request cannot be one transaction.
  - *Compensating control:* the close queues a signed withdrawal, which Stage C applies to the import (it is never run
    without a fresh grant and a current "open"), and production never sends "open" for a closed task.
  - *Evidence:* `test_deliver_expiry_race`, `test_deliver_close_race`.
- **R4a-2b automatic publication (off by default).** It is enabled only by `ENABLE_STAGE_C_AUTO_PUBLISH=true` on
  both sides, and only for a coding grant the founder armed (`auto_publish`, part of the audited issue record).
  - *Bound:*
    - Every GitHub write of an import (push, PR creation) needs a single-use permit that production committed. The
      permit is bound to task, run, grant, lease, commit and kind of write, and arrives in a signed "open".
    - The run waits at most PERMIT_WAIT (about 3 min) for it. An outage or a close means no permit and nothing
      published.
    - The same per-write timing residual as B1 applies after each permit.
  - *Why it stays:* the permit and the GitHub write cannot be one transaction.
  - *Compensating control:*
    - Production signs no permit after a close.
    - A close after any permit stays CLEANUP_PENDING until both hold: Stage C closed the PRs this service opened
      (only PRs whose head is a commit it was permitted to publish; every page is read), and production's own
      GitHub read shows no open PR of the branch.
    - The founder cannot short-cut that.
    - After a withdrawal, the cleanup also covers the delivery-evidence commits. A push or PR creation that GitHub
      completed after its local timeout, or a founder-granted publication, is found and closed even when no permit
      outcome recorded it. With the feature off, that discovery does not run: it stays the #105 residual.
  - *Detection:* Desk `close_state` CLEANUP_PENDING; `handoff.publish_permit`, `handoff.publish_permit_used`,
    `handoff.cleanup` and `handoff.cleanup_verified` audits.
  - *Evidence:* `tests/test_r4a2b.py`.
- **R4a-2b: a PR creation whose outcome is unknown stays CLEANUP_PENDING.**
  - *Bound:* a state, not a time window. "No PR found", an unreadable answer or elapsed time never resolve it. It is
    resolved only when GitHub lists a PR of that commit, now closed, or by the founder.
  - *Why it stays:* a crashed run cannot prove whether GitHub created the PR.
  - *Evidence:* `test_cleanup_unresolved`.
- **B5 handoff: a CI repair of an imported task is not published.**
  - *Bound:* a state, not a time window. The task ends BLOCKED (PR_FAILED, recovery mismatch) or waits in REVIEW, and
    nothing is pushed.
  - *Why it stays:* repair publication of an import is automatic publication, which is R4a-2b scope.
  - *Compensating control:* the founder closes the PR and the task or re-releases it, and the Desk shows the block.
  - *Evidence:* `stage_c_runner.publish` recovery path requires the remote head to equal the recorded commit.
- **B5 handoff: privacy scan coverage.** Private task text can pass the scan if it is disguised (homoglyphs,
  encodings, rewording, translation) or split into fragments under 8 words or 64 characters.
  - *Bound:* the documented heuristic ceiling in `stage_c_runner`.
  - *Compensating control:* the founder reviews the PR before merging, and the credential pattern scan also runs.
  - *Evidence:* `tests/test_stage_c_privacy_gate.py`, `test_first_desk_chain[private]`.
- **B5 handoff: re-delivery under a new founder coding grant.** Another founder coding grant writes new delivery
  evidence for the same local commit; `delivery_commit` is idempotent.
  - *Bound:* one explicit founder action per grant.
  - *Why it is not removed:* it is a founder decision, not a bypass. `merge_denial` binds to the newest evidence and
    refuses after any later revocation of this task's grant.
  - *Evidence:* `test_merge_binding`, `test_first_desk_chain[revoked]`.
