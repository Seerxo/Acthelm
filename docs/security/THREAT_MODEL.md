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
    No emergency bypass. Every recipe change receives the same known-vulnerability and archive checks,
    irrespective of build-input digest equality or historical evidence reuse. An unverifiable archive or host
    observation record blocks the release; known vulnerable target pairs are refused before review. A previously applied hashed recipe may reuse
    verified build identity and inventory, but never archived OSV or PyPI query
    results. Both queries must be current. Permanent HTTP and TLS failures
    consume the attempt budget. Recipe-changing releases wait during outages. Recovery of an interrupted or failed apply is separate (anchored images restore the previous images;
    they never undo an applied release).
