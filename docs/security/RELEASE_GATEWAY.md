# Independent release gateway

Status: **implemented and in use.** Production applies only release manifests that the host-side verifier
(`app/release_host.py`) accepts against the founder-signed policy and the release ledger. The legacy SSH deploy
job is retired; the remaining `ci.yml` is a readiness check that deploys nothing.

## Goal

Agents write code and open pull requests from a fork; the agent account has read-only access to the upstream
repository, so merging stays with the owner. Low-risk changes reach production with no human step. High-risk changes need the founder. And no agent, no repository
change and no GitHub login can put an unapproved commit on production. GitHub Free, no new subscription.

## Trust boundary

| Side | Holds | Can be changed by agents? |
|---|---|---|
| `Seerxo/Acthelm` repository, its workflows and CI results | code, tests, PRs | **yes**: untrusted input to a release |
| Stage C worker, coder container, PostgreSQL rows they write | task state, Stage C review records | **yes**: untrusted |
| `company-reasoner` (separate container: no database, no GitHub token, no Docker socket) | model CLIs only; answers the signer's review request like any /run call. Holds **no** key | reachable by the worker over /run (by design, for Stage B) |
| `company-review-signer` (F1: own uid 10002, no model CLI, no Docker socket, read-only, no route out) | the reviewer signing key; builds the release review itself, validates the answer strictly, signs it | **no**, required (H6) |
| Gateway service (separate Unix user on the host, outside Docker) | gateway private key; its own clone; checks runner | **no**, required (host condition H1–H4) |
| Host verifier + ledger (root-owned, outside the payload) | pinned founder public key; founder-signed policy; release ledger | **no**, required |
| Founder | founder private key (hardware-backed) | **no** |

A merged PR, a green workflow and a `merged_by` login are all on the agent side of the line, so none of them is
release evidence here.

Stage C's pre-push privacy gate is a separate publication control, not release authority. It scans
outgoing history and public text before a fork push or missing-PR creation, with fail-closed errors
and exact-SHA binding (`app/stage_c_runner.py`, `tests/test_stage_c_privacy_gate.py`). Its overlap
thresholds and residual limits are documented in [SECURITY.md](../../SECURITY.md#security-layers-are-separate).
Stage C never merges or deploys; auto-merge remains off. This gate changes none of the signing rules below.

## Keys and when the founder is involved

| Key | Signs | When |
|---|---|---|
| Founder | the policy (which enrols the gateway public key); HIGH-risk releases; migrations; rollbacks; the production baseline (`seerxo-bootstrap`); a ledger recovery (`seerxo-ledger-recovery`) | install, policy change, critical operations: not per release |
| Gateway | LOW-risk releases, after `gateway_approve` passes | automatically, 24/7 |
| Reviewer key (in `company-review-signer`) | review attestations: verdict + fingerprint of one exact release diff and nonce | per release, automatically |
| Agent keys | nothing the host accepts | — |

The founder key need not be touched for a low-risk release.

**Who decides what (P1-3, founder-approved 2026-10-17).** Risk is classified only by the founder-signed policy,
never by a model: migration, auth, deploy and rollback paths stay HIGH. Every release needs all gateway checks and an
independent reviewer APPROVE of the exact diff; HIGH additionally needs the founder's signature. The reviewer judges
correctness and safety of the diff (no category veto, so a correct migration can be approved); it is told that risk
class, signatures and approvals are irrelevant, and its packet carries none of them. A reviewer REJECT cannot be
overridden by a founder signature (no override exists). Missing or ambiguous evidence, an untrusted diff or a failed
verification refuses. Rollback is a new reviewed commit that descends from the applied release (a revert); pointing
production at an older tree is refused for every signer, so no emergency bypass exists. Changing the prompt changes
`REVIEW_PROMPT_SHA256`, which invalidates attestations made under the old instructions.

**Risk is an allow-list.** A change is LOW only if every path is plain normalised ASCII, matches the policy's
`low_risk_paths` and no `high_risk_paths` pattern. Everything else is HIGH. A deny-list protects file names, not
behaviour: a new package or compiled `.so` can shadow `app/api_auth.py`, and
`app/__init__.py`, `app/models.py` or `tests/*` reach high-risk code by import or execution. The proposed v1
policy therefore auto-releases `docs/*` only. Widening it (Desk, backend modules) is a founder-signed policy
change, and needs a reason the widened paths cannot reach privileged code: the Desk runs in the founder's
Access-authenticated browser, so a Desk change can act as the founder unless approval routes re-authenticate. A stolen gateway key still cannot ship a high-risk
path or a migration, because the host re-classifies the change from its own diff.

## Release flow

1. The founder merges a PR to `main` (merging is not releasing).
2. Gateway fetches the exact commit into its own clone, computes the payload digest with the same file list and
   `sha256  path` listing as `deploy-company-os.sh`, and the changed paths since the last applied release.
3. Gateway runs the checks itself in an offline container from its own image (reuses the Stage C checks container:
   `--network=none`, read-only), never trusting the repository's workflow results.
4. Gateway asks `company-review-signer` over its Unix socket (`POST /review`, gateway-signed, fresh, single-use
   nonce) to review the exact diff from the applied release. The signer builds the prompt itself
   (`RELEASE_REVIEW_PROMPT` + packet), asks `company-reasoner` /run on review-net, accepts only an answer with the
   exact schema, a known verdict and this packet's fingerprint, and signs an attestation (namespace `seerxo-review`)
   binding reviewer, packet digest (diff, commits, nonce), instruction digest, verdict and fingerprint. A caller can
   send no verdict, no prompt and no extra field. The gateway builds the manifest and calls `gateway_approve`.
   Low risk → signs with namespace `seerxo-release`. High risk → queues for the founder.
   Dependency evidence (a release that changes `Dockerfile` or `requirements.txt`; the packet field `dependencies`,
   null otherwise, also copied to `manifest.evidence.dependencies`, bound by the attestation's `packet_sha256`).
   What each part proves, and what it does not:
   - `pins` / `pins_changed`: the commit's `requirements.txt`, every logical line one `==` pin with optional
     `--hash=sha256:` options (uv's `--generate-hashes` format; anything else refused), and its difference from the
     running release (version or environment marker; hashes are left out, a hash-only change shows in the diff). The
     host re-parses both blobs from its own clone and refuses any difference. The release's lock must carry a hash on
     every pin (`parse_pins(hashed=True)`, gateway and host).
   - `installed`: the name and version each `*.dist-info/METADATA` states in the bound api image's
     `/usr/local/lib/python3.12/site-packages`, read by root in `prepare --founder` only (never by the timer)
     (`release_host.api_inventory`: `docker create`, a streamed, size-bounded (also in entries kept,
     `MAX_SITE_MEMBERS`, RECORD text, `MAX_RECORD_TOTAL`, and RECORD rows, `MAX_RECORD_ROWS` per RECORD and
     `MAX_RECORD_CLAIMS` in total)
     `docker cp`, `docker rm`; never started). Every file streamed is hashed: each must match the sha256 and size
     of one row of a pip `RECORD` in the same image (the RECORD itself and the base's `README.txt`, pinned by
     hash, excepted). Any `.pyc`, link, unrecorded file, member outside site-packages or named twice, egg or
     top-level `.pth` is refused (the current lock installs no `.pth`: observed 2026-12-02); recorded bytecode may
     only be absent. The running Dockerfile installs with bytecode compilation, so the first recipe-changing release
     must install with `--no-compile` (and hash checking) or its inventory is refused. This proves only consistency
     inside the image: RECORDs and METADATA come from the same image and are not authenticated against the wheels or
     PyPI, so a build step can change a package's files together with its RECORD and METADATA. It must be exactly the
     pins whose markers hold on the target
     (CPython 3.12.15 Linux, x86_64 and aarch64 alike; an unknown marker is refused) plus `BASE_PACKAGES` (pip
     25.0.1, taken from the pinned `python:3.12-slim` digest). A record without it waits (the next prepare or
     founder preparation measures it, never a timer tick); a mismatch is refused before any attempt is counted.
   - `install`: the gateway's copy of the build record's status (must be `ready`), recipe, attempt and times; the
     host verifier independently checks `inputs_digest`, `installed` and every install field against the build record.
   - MEASURED per release (gateway and host, each refused on failure): every pin hashed; site-packages RECORD
     consistency (above); installed == lock + base pip; `provenance`; `osv` (below).
   - `provenance`: `release_gateway_service.provenance_evidence`, after the checks pass, fetches
     `https://pypi.org/pypi/<name>/<version>/json` for every pin (stdlib, `PYPI_TIMEOUT_S`, `MAX_PYPI_RESPONSE`,
     at most `MAX_PROVENANCE_PINS`) and requires every lock hash to be one of that release's published sha256
     digests, from an answer about that project (`info.name`) and version served by `https://pypi.org/pypi/` (a
     redirect is refused before it is followed, for OSV too), within `PROVENANCE_BUDGET_S` for all requests together
     (OSV: `OSV_BUDGET_S`); every read waits at most what is left of that budget and an answer that completes after
     it is not used. Hard bound: the whole evidence phase (OSV + PyPI) runs under a SIGALRM timer in the gateway's
     main thread (`EVIDENCE_HARD_DEADLINE_S`) that interrupts even a blocked socket read. A genuine transport timeout
     refunds the attempt; a local persistence timeout or verification failure consumes it. `requirements.txt` is read only after Git
     reports its size (`cat-file -s`, at most `MAX_LOCK_BYTES`), by the gateway and the host, and the host reads the
     lock blobs only for a recipe-changing release. The inventory container is removed with its volumes
     (`docker rm -v`). Lock lines are capped (`MAX_LOCK_LINE`) and split by a linear token scan (no backtracking).
   - Recipe change: one rule, `rg.recipe_paths_changed` / `rg.recipe_changed`, decides it for the gateway, the
     verifier and the host's prepare and inventory alike: any git change (content, exec bit, add, delete) to
     `Dockerfile`, `requirements.txt`, `requirements.in` or `.dockerignore` (it decides what COPY sees), with the same diff
     scope everywhere.
   - Capacity: the gateway measures the exact request the signer sends to company-reasoner
     (`rg.reasoner_request_bytes`, the reasoner's `MAX_BODY` = `rg.REASONER_MAX_BODY`) before asking. Too large: a
     final PACKET_TOO_LARGE for the founder, not sent; a 413 from the signer or reasoner before any model is asked is
     the same outcome. Neither counts as a reviewer rejection on the base. A #113-shaped packet measured 125,456
     bytes.
   - Each `*.dist-info` directory must name the distribution and version its METADATA states, once: a METADATA with a
     duplicate `Name` or `Version` header refuses the inventory. OSV and PyPI answers with a duplicate JSON key are not
     understood (infrastructure retry), and every OSV batch entry is exactly `{id, modified}` strings.
   - OSV: one fail-closed batch query; the evidence is the advisory IDs per name==version (see the OSV paragraph
     below). No advisory detail is fetched and no fixed version or affected range is stated or parsed.
   - The connect, the header wait, the chunk framing and every body receive of an evidence fetch each wait at most
     what is left of the check's deadline (the socket timeout is set from it before every blocking call), and
     `scripts/verify-lock-hashes.py` (PyPI only) runs under a hard deadline of `PROVENANCE_BUDGET_S` + 60 s
     (660 s); the gateway's evidence phase (PyPI and OSV) under `EVIDENCE_HARD_DEADLINE_S` (960 s).
   - The host's timer never archives, builds or measures a recipe-changing candidate: `prepare --founder` is the
     only place that builds and measures. Every release read from git (`git archive`, `ls-tree`, `cat-file`)
     is streamed through a bounded loop: the bytes actually transferred are counted (`MAX_PAYLOAD_BYTES`, git is
     killed past it), one wall-clock budget (`ARCHIVE_BUDGET_S`) kills a stalled git, and the entry count is capped
     (`MAX_PAYLOAD_ENTRIES`); neither the tree listing nor the tar is held, so memory does not grow with the input.
   - A failed build record carries its reason (`problem`); the gateway shows it as FOUNDER_ACTION_REQUIRED, never
     as "still preparing".
     A hash PyPI does not publish is REFUSED (never reviewed). Genuine transient network failures wait without
     spending an attempt; permanent HTTP, TLS, size or format failures consume the attempt budget. The evidence states `pins`, `hashes`, `queried_at` and a digest of
     the answers; the host recounts pins and hashes from its own clone. `scripts/verify-lock-hashes.py` runs the
     same function by hand after the lock is regenerated.
   - NOT MEASURED, no guarantee (diff text for the reviewer): that PyPI's published artifacts are benign; the
     Dockerfile (including whether the install uses `--require-hashes --only-binary=:all:`), the base image, apt
     packages, the desk stage, the interpreter and whether it uses that directory, everything outside site-packages
     in the api image (standard library, console scripts, `/app`), the worker and other images, and any rebuild
     without a recipe change. Where pip checks the hashes they prove only that downloaded artifacts are
     byte-identical to the locked ones: not the absence of vulnerabilities, not post-install integrity, not
     whole-image evidence.
   - `osv`: the gateway's own query of `api.osv.dev` (stdlib, bounded) at `queried_at`, after the checks pass; an
     error blocks review; transient transport failures wait, other verification failures consume attempts.
   Cutover without a deadlock: a packet with no dependency evidence keeps the running format byte for byte (no
   `dependencies` key) and the running instructions (`RELEASE_REVIEW_PROMPT_V1`, sha256 `ce99da18…`). So this
   transition release (reviewed by the running gateway and signer) and every release that does not change the
   recipe pass any mix of old and new gateway, signer and host verifier. A recipe-changing release carries evidence:
   the new packet shape and the full prompt, and the verifier derives the expected prompt from the packet it
   rebuilds, so a downgraded attestation is refused. A signer that predates that shape refuses it before asking the
   model, and the gateway recognises this from an explicit signal, not from the status code: HTTP 400 with exactly
   the older signer's refusal (`OLD_SIGNER_REFUSAL`, no `packet_formats`), for a packet with dependency evidence that
   the gateway's own `rg.valid_packet` accepts (`SignerLagging`). A missing or not-ready signer (`SignerUnavailable`:
   no socket, connect error, 503) is treated the same way. Then the commit waits for the signer
   (`WAITING_FOR_SIGNER`, with the number of declines and since when, both stamped at the decline itself): the
   attempt is refunded (MAX_ATTEMPTS is not
   spent), the signer is asked again at most every `SIGNER_RETRY_INTERVAL` (1 h, each try re-runs the checks), and
   after `SIGNER_WAIT_WINDOW` (72 h) from the first decline the commit is GIVEN_UP for the founder. Rebuilding the
   signer within that window lets the same commit proceed. Any other decline (a 400 from a signer that states its
   `packet_formats`, i.e. a malformed request; 403; 409) is counted as before: MAX_ATTEMPTS retries, then GIVEN_UP.
   Nothing passes silently.
   Install order for the release that introduces this. It changes no recipe file: its Dockerfile, requirements.txt
   and requirements.in are byte-identical to production 6f6bd9a, so it carries no dependency evidence, is reviewed in
   the running packet format, and both the old and the new verifier accept it (also when it is re-verified later).
   Then: (1) the running host verifier applies it (old-format review, no dependency check); (2)
   `scripts/install-release-bundle.py` installs the new host and gateway bundles, and it refuses any SHA that is not
   already applied, so the new verifier is never in place first; (3) the founder rebuilds the signer at any time (it
   accepts both formats). The new verifier never accepts a recipe change without evidence. A new gateway facing an
   old signer waits for it (`WAITING_FOR_SIGNER`, above), bounded by `SIGNER_WAIT_WINDOW`.
   Prerequisite for the first recipe-changing release: production's signer (image built from b90b008) predates
   dependency evidence, and the release deploy never rebuilds the signer. Before that release, the founder rebuilds
   the signer from a commit that has the enrolled identity (`REVIEWER_ID = "codex"`, redaction) and per-packet prompt
   selection (`rg.review_prompt(packet)`), by the founder-GO manual procedure
   (`artifacts/e2e-2026-11-19/observability/DEPLOY_PROCEDURE.md`; `SIGNER_REBUILD_FOR_113.md`). The image is built
   from the branch `signer-build` (not main): this release's signer plus findings redaction and the signer COPY of
   `app/redact.py`. In main now: `REVIEWER_ID = "codex"` (as production's b90b008 signer and policy v6),
   `rg.review_prompt(packet)` and `packet_formats` in every 400; this release changes no recipe file, so the signer
   stage of the Dockerfile is production's. Redaction and the COPY line reach main with #109; from then on main's
   signer files (`app/review_signer.py`, `app/redact.py`, the Dockerfile `review-signer` stage) must equal
   `signer-build`'s.
   Signer identity (what is proven and what the founder re-verifies). The identity switch is tested in both
   directions (`tests/test_release_gateway.py::test_signer_identity`, and the
   cutover tests whose old-signer fixture signs `claude-reviewer`): a policy enrolling only `codex` accepts the new
   signer's attestation and refuses `claude-reviewer`; a policy enrolling only `claude-reviewer` refuses the new
   signer's. `docs/security/evidence/signer-identity-2026-12-03.txt` holds the read-only production facts the
   founder collected on 2026-12-02/03 (policy v6 enrols only `codex`; the running signer image tag
   `company-os-review-signer:b90b008d09d86b27d9a125a28cb2ce6b7372d30c` reports `codex`), copied exactly. That file
   proves only what was read on those days; it is not live. The founder can re-verify any time, read-only, on the
   host with `scripts/check-signer-identity.sh` (policy identities, container image and state, the signer's
   REVIEWER_ID/PROVIDER; no key material is printed). The rebuilt signer image is built from the branch
   `signer-build`, outside this diff; its identity is the same `codex` as the running one, so enrolled policy v6
   keeps accepting it. A host whose policy enrolled `claude-reviewer` would refuse it (fail closed).
   Signer deployment constraint (historical rollback packets). The installed b90b008 signer, and the signer
   commits on the fork branches `release-prep/signer-2stage` (b9d49db) and `release-prep/signer-findings`
   (130a205), are V1-only: for any packet with dependency evidence they answer exactly `OLD_SIGNER_REFUSAL`, so the
   gateway waits (`SignerLagging`, uncounted, 72 h). A signer built from main between 6089dd2 and b1a9d88 states
   `packet_formats` but its `rg.valid_packet` predates `historical_source`: it would refuse a historical rollback
   packet as malformed, which is counted (GIVEN_UP after MAX_ATTEMPTS). The signer must therefore never be built
   from those commits; the rebuild source must accept historical packets (this release's `rg.valid_packet`
   or later). The branch `signer-build` was not found on any remote read on 2026-12-06; the founder confirms the
   rebuild source before the first recipe-changing release.
   A recipe-changing rollback remains a new forward commit requiring trusted checks,
   independent review, founder approval and host verification. Previously applied,
   fully hashed recipes may reuse verified archived evidence only with identical
   build inputs and bound image IDs. Legacy unhashed recipes are not eligible.
   Fresh OSV and PyPI queries are mandatory for every rollback candidate.
   For all recipe-changing releases, the host refuses query evidence older than two hours or future-dated beyond clock skew.
   Normal releases and rollbacks share the same evidence collection path.
   Genuine transport outages wait without spending an attempt.
   Transient classes (`transient_evidence_error`): timeouts (including the budgets and the hard deadline while querying), connection refused/reset/aborted, DNS failure, a connection closed mid-stream (`ssl.SSLEOFError`, `ssl.SSLZeroReturnError`, `http.client.IncompleteRead`) and HTTP 408, 429 and 5xx; certificate and other TLS failures and every other HTTP status (including 400) are counted.
   Permanent HTTP, TLS and local persistence failures (`ObservationPersistenceError`: a fresh OSV answer that
   cannot be added to the gateway's record) count toward MAX_ATTEMPTS.
   Archived inventory is reusable; archived query results are not.
   Signed gateway observations are accumulated in a host-protected monotonic
   record. Older observations cannot remove recorded advisories.
   Every recipe-changing release consumes dependency security observations and verified applied archives,
   regardless of whether its build inputs match an earlier release. The gateway and host refuse target pairs
   recorded as vulnerable, including newly observed vulnerabilities. The gateway requires host acknowledgement
   before review. Archived evidence reuse still requires identical build inputs and image identity.
   Releases without recipe changes do not wait for observation acknowledgement.
   An observation already pending when a recipe change is first seen:
   `WAITING_FOR_OBSERVATIONS`, re-checked on every tick before any checks, network query or counted attempt (the
   re-check reads the host record and republishes the signed envelope locally), `founder_attention` 72 h after
   the first wait. An observation found by this recipe change's own fresh OSV query: `WAITING_FOR_EVIDENCE`, the
   attempt refunded, retried at most every `EVIDENCE_RETRY_INTERVAL` (1 h), `founder_attention` after 72 h. A gateway crash between recording an observation and publishing it is repaired
   by the next tick, which republishes the record.
   The host imports observation envelopes at the start of every step. An invalid envelope (link, non-regular file,
   oversized, malformed JSON or shape, a signature that does not verify under the current gateway key) is not
   imported, is reported on stderr, and blocks nothing. A missing, unreadable or invalid root record, or a failed
   write of it, fails closed: BLOCKED, the manifest stays in its inbox. For a recipe change, a record or archive failure
   is BLOCKED (host, manifest kept) or FOUNDER_ACTION_REQUIRED (gateway, uncounted, commit not decided); only a
   known vulnerable target is a final refusal. A historical build record prepared for another commit is
   FOUNDER_ACTION_REQUIRED naming `prepare --founder <sha> --retry`.
   Malformed historical evidence responses count toward MAX_ATTEMPTS.
   Ordinary evidence outages retain hourly retries and escalation after 72 h.
   A REJECT is never overridden. There is no emergency bypass.
   Observation envelopes are scoped to the active gateway public key.
   Previously accepted observations remain in the root-protected record.
   Before key rotation, the founder must drain unacknowledged observations
   and preserve gateway state. Old envelopes cannot authorize new observations.
   The host records the repository, branch and public signing keys used
   at manifest admission in protected pending state and applied history.
   Historical archives verify against that original authority, including
   after a rebase or key rotation. The archive cannot supply its own authority.
   Applied reconciliation preserves the original context. Historical keys
   do not authorize new manifests. Reuse of historical build evidence still
   requires the current policy version and signing authority to match.
   Missing or corrupted expected archives remain fail-closed.
   Legacy archives without recorded authority retain strict current-policy
   verification; deployments with such archives require migration before
   governance transitions. The initial deployment requires no legacy
   dependency archives. Known vulnerability observations remain monotonic.
   Residual risk: the gateway checks the advisory IDs of its own OSV answers before recording them, but the host
   import checks only shape (non-empty strings, size cap) and signature, not the pair or ID format and not OSV;
   the record has no removal mechanism. Whoever holds a valid gateway key (including a compromised one)
   can record advisories that persist after rotation and refuse recipe changes targeting the named pairs (fail closed, never
   an approval).
   Limitations: recipe-changing releases wait during OSV or PyPI outages. The initial
   transition from an unhashed recipe has no eligible historical hashed
   rollback target.
   Distinct from rollback: recovery of an interrupted or failed apply. The anchored rollback images only restore the
   previous release's images when an apply is interrupted or fails (journalled phases, founder recovery of the
   ledger); they do not undo an applied release.
   OSV fails closed: only `{}` (the API's empty answer) or `{"vulns": [...]}` of `{id, modified}` entries count;
   an unexpected field, page token or missing entry is counted infrastructure, a transport outage waits uncounted
   (transient classes above); neither is ever "no vulnerabilities".
   The OSV evidence is the advisory IDs per pinned or installed name==version from that one batch query (at most
   `MAX_OSV_VULNS` IDs, each a plain identifier); target pairs with listed advisory IDs are refused before review. Advisory details, affected
   ranges and fixed versions are not fetched, so none is stated or implied: an unlisted pair means "OSV knows of no
   advisory", nothing about fixes.
   Invariants of the dependency evidence (each backed by a fail-closed check and a test): (I1) every claim in the
   review prompt and here is enforced by the gateway or host, or stated as not measured; (I2) no OSV answer the
   gateway does not fully understand yields "no vulnerability"; (I3) every file in the api image's
   site-packages matches a RECORD row in the same image, except the RECORD files themselves and the pinned base-image
   README.txt (exempt from the hash comparison) (consistency only, not authenticity), or the inventory is
   refused; (I4) the installed set is exactly
   the lock (markers for CPython 3.12.15 Linux) plus the base image's pip, or the release is refused.
   Inventory: `prepare --founder` is the single place that measures it, synchronously and only for a recipe-changing
   release (only they carry dependency evidence), before the build record says `ready`. A Docker failure (create/cp/rm
   exit, cp timeout, transport) or a content refusal (.pth, egg, bad METADATA) exits non-zero and fails the record with
   its reason; nothing is recorded as success, and nothing re-measures later (no timer path, no attempt counter, no
   index). The founder reruns `prepare --founder <sha> --retry`. A recipe-changing release proceeds only with a
   `ready` record, written by prepare for exactly this commit (`built_from_sha`) and image inputs, that carries a
   successful inventory equal to the lock; the gateway (FOUNDER_ACTION_REQUIRED naming `prepare --founder`, uncounted)
   and the host verifier (refusal) both require it.
5. `release_transaction` on the host, under one exclusive lock: refuse unless bootstrapped and production runs
   exactly the ledger's release (BLOCKED, nothing written); load the founder-signed policy (no older than the
   newest applied), `verify_release` against the host's own fetch (`git_changed_paths`: `--no-renames -z`, so a
   rename lists both paths and no name is C-quoted), mark the ledger `pending`, apply with the existing driver,
   require production to run exactly the new release, append to the history, record. A crash, a failed apply or a
   wrong post-apply identity leaves `pending`: every later release is refused until the founder reconciles.

## What the host verifier refuses (each has a test)

| Attack | Refused because |
|---|---|
| Replay an applied manifest | its digest is in the ledger; sequence must exceed the last |
| No baseline, or ledger deleted/lost | not bootstrapped → nothing releases, founder-signed releases included; only a founder-signed bootstrap (new host) or recovery (host with history) re-opens it; unreadable ledger refuses all |
| Production changed outside the gateway (legacy deploy, manual `docker compose up`, retag) | running image IDs differ from the ledger → BLOCKED before verify, nothing written |
| Driver says success but production did not switch | post-apply identity must be exactly the new release on api, worker and reasoner, else the ledger stays `pending` |
| Replay a bootstrap or recovery statement, or use one on another host/policy/history | single use (digest in history), bound to machine-id, policy digest or history digest, 24 h maximum validity |
| Crash between apply and record | `pending` marker refuses every later release until the founder reconciles |
| Two releases at once | one `flock` spans verify, apply and record |
| Replay an older founder-signed policy | ledger keeps `min_policy_version`; older policies refused |
| Shadowing module, import-reachable file, test or skill change, odd or quoted path, rename hiding a file | allow-list + normalisation + host diff with both sides of a rename |
| Forged or replayed review: agent/founder key, reviewer not enrolled or a coder identity, another diff/commit/base/nonce, REJECT, wrong fingerprint, other instructions, stale or future attestation, extra fields, signature swapped between attestations | `verify_review`: enrolled reviewer key in the founder-signed policy, packet rebuilt from the verifier's own diff, fixed instruction digest |
| Founder-signed release without a review | the signed independent review is required for every approver |
| Recipe change without dependency evidence, evidence on a release that changes no recipe, evidence for another commit or image inputs, an inventory other than the host's own build record or of another api image, an installed set other than the lock plus the base packages, evidence changed or stripped after review | `_check_dependencies` against the host's own changed paths, `inputs_digest` and build record; `packet_sha256` |
| Ill-typed policy (`"false"`, `"40"`, `[]`, `null`) or ill-typed manifest (`True` as 1, numbers as timestamps) | strict types; refused, never coerced |
| Reorder / roll back / fork | `parent_sha` must equal the applied release and the commit must descend from it |
| Edit the manifest after signing | signature over canonical bytes fails; non-canonical encodings refused |
| Wrong commit, wrong payload, other repo/branch | host recomputes SHA, digest, repository, branch |
| Hide a high-risk file in the change list | host diff must equal the manifest's paths |
| Gateway-signed high-risk path or migration | host re-classifies; migrations are founder-only |
| Policy listing infrastructure as low risk | `docker-compose.yml`, `migrations/*`, `Dockerfile`, `scripts/*` and `ops/*` are always HIGH (`FOUNDER_ONLY_PATHS`) |
| Compose change or schema migration through the host | before `pending`: the host's `docker-compose.yml` must equal the applied release's file, otherwise BLOCKED until the founder reconciles the host (fail closed); a founder-signed compose change passes the host file's own hash as `ACK_COMPOSE`; `migration_to` must equal the single Alembic head the host reads at that commit |
| Migration file the host cannot read exactly | every `migrations/versions/*.py` must assign a 12-hex `revision` and a literal `down_revision` once at top level and nowhere else; helper modules, other revision formats and subdirectories are refused, so such a file must never reach an applied release through a legacy deploy (it would block every gateway release after it) |
| Agent key, wrong role key, policy signature reused as release | per-role key and per-purpose namespace |
| CI from repository workflows as test evidence | only `runner: gateway` checks bound to SHA and digest count |
| Reviewer = author; review of another commit; founder approving own change | independent, exact-commit review required |
| Expired, future-dated, over-long or naive-time manifest | time checks with bounded skew and lifetime |
| Policy signed by the gateway, tampered policy, policy disabling checks or review, gateway key = founder key | policy must be founder-signed and cannot lower the floor |

Mutation check: removing any one of twenty checks (eleven verifier checks, nine hardening checks from the
independent review) fails at least one test.

## Production identity, bootstrap and recovery (eaec910)

**Identity is what root reads from Docker, never what anyone claims.** `release_host.observe_production` runs
`docker inspect` on `company-api`, `company-worker` and `company-reasoner` and takes each running container's
content-addressed image ID (`.Image`, `sha256:` + 64 hex). Tags, labels and `Config.Image` never count (a tag can be
moved by anyone with the Docker socket). `COMPANY_OS_GIT_SHA` from the container's env is a consistency check only.
A stopped, missing or uninspectable component is left out, so the check fails closed.
Identity also includes a digest of each container's configuration (`release_host.security_config`), read with
`docker inspect --type container`: all of `Config` and `HostConfig` except a short documented volatile list
(container hostname, image tag, labels, console wiring), every mount with all its fields, the names of the attached
networks, and the environment as a digest of the sorted `NAME=value` list (so `LD_PRELOAD` or `PYTHONPATH` count;
values are never stored, only the combined digest). Set-like lists are sorted and null/[]/{} are one absence, so a
reordering never blocks. The same image run privileged, with `/var/run/docker.sock` or `/` mounted, as uid 0, on an
extra network, with other sysctls, devices or DNS, or with another command is not the recorded release. Because the
environment counts, rotating a secret in `.env` and recreating a container BLOCKs until the founder re-baselines.
Bootstrap and recovery statements name the configuration digests (`configs`) the founder attests, printed read-only
by `python3 -m app.release_host observe`; production must match them. An apply records the configuration observed
after it (from the released compose file, which is high risk).
**What the lock does not cover:** Docker is not under the ledger lock. The guarantee is: identical before (else
BLOCKED) and identical to the new release after (else pending); a Docker-socket holder could change a container
between observations, which the next step detects. H1 is what excludes that.
`release_gateway.identity_problem` compares that with the ledger's `last_sha` and `images`: all three components,
well-formed IDs, equal IDs, equal SHA, or a reason.

**Where it is enforced.**
- `release_transaction`: before verify (mismatch → `Refused("BLOCKED: …")`, ledger untouched, manifest kept in the
  inbox) and after apply (anything but exactly the new SHA's images on all three → `RuntimeError`, ledger stays
  `pending`). The recorded `images` come from that post-apply observation, not from the manifest.
- `release_host.step`: writes the identity report first; mismatch and not pending → `BLOCKED`, nothing applied, moved
  or discarded.
- Append-only history (`<ledger>.history`, one canonical JSON object per line, opened `O_APPEND`): every `bootstrap`,
  `applied` and `recovery` event with digest, SHA, sequence, images and policy floor; an `applied` event also records
  the release's verified `payload_digest` (G4 rollback evidence). It is what recovery rebuilds from. It is not hash-chained; its integrity rests on root ownership and on the founder reviewing the exact history
  whose digest the recovery statement signs.

**Bootstrap (`seerxo-bootstrap`, founder only).** No ledger means not bootstrapped: nothing releases, a
founder-signed release included. `release_host bootstrap <statement> <sig>` (never from the timer) accepts one
canonical statement `{kind: bootstrap, host_id, repository, branch, policy_sha256, release_sha, images, nonce,
issued_at, expires_at}` signed by the pinned founder key in its own namespace, bound to this host's
`/etc/machine-id`, the exact policy bytes, the release SHA and the three image IDs, valid at most 24 h, and only if
production runs exactly that right now. It refuses on any host that has a ledger **or** a history file, so it can
never reset an existing host.

**Recovery (`seerxo-ledger-recovery`, founder only, separate key purpose).** For a lost or unreadable ledger on a
host with history. The statement `{kind: recovery, host_id, repository, branch, history_sha256, last_sha,
last_sequence, images, nonce, issued_at, expires_at}` is bound to the digest of the exact history file the founder
reviewed. `seen`, the sequence floor and the policy floor are rebuilt from that history, so a recovery can never make
an applied manifest valid again or lower the sequence or the policy version; the statement's digest is recorded, so
it is single use; production must run exactly the stated release. It refuses an intact ledger.

**Re-baselining after an out-of-band change.** After a legacy deploy or a manual change the host is BLOCKED and
stays so: bootstrap refuses (ledger and history exist) and recovery refuses (ledger intact). The founder, as root,
moves the ledger aside (`mv <ledger> <ledger>.blocked-<date>`, kept as evidence), inspects what runs, and signs a
recovery statement for the current history digest naming the SHA and image IDs that now run and a `last_sequence`
at or above every manifest still in the inboxes.

**Reconcile of `pending` (F4, `seerxo-ledger-reconcile`, founder only).** `release_host reconcile <statement>
<sig>` closes exactly one started, unrecorded release. The statement `{kind: reconcile, host_id, repository, branch,
pending_digest, outcome, release_sha, images, configs, nonce, issued_at, expires_at}` names the pending digest and
what happened: `applied` (production runs the pending manifest's commit: the record failed after the switch) or
`failed`/`abandoned` (production still runs the previously recorded release). The named release, image IDs and
configuration digests must be what runs now (`release_host observe`). The pending digest joins `seen` and the
sequence floor rises to the pending manifest's, so that manifest can never be applied again; the manifest is renamed
`.applied` or `.failed`; a `reconcile` event is appended to the history. It applies nothing and reviews nothing (an
`applied` outcome only records a release the host verified, with its review, before marking it pending); it is single
use (pending is cleared) and expires within 24 h. A host in any other state (production runs neither release) needs
the re-baselining recovery above.

An applied reconcile retains the policy version verified before `pending`, in both ledger and history; a missing
pending policy version refuses instead of allowing an older policy to be replayed after an interrupted release.

**Rebase onto another repository (`seerxo-ledger-rebase`, founder only).** Moves the release chain to a repository
with a different history (for example a sanitized public copy) without deploying anything and without changing the
old repository: the histories need not share a commit or a tree. The founder points a new host config at the new
repository and a new policy that names it, the running commit is fetched (pinned) into the new clones, then
`release_host rebase <statement> <sig> <old config>` runs. The statement `{kind: rebase, host_id, repository, branch,
old_repository, old_last_sha, old_last_sequence, old_payload_digest, history_sha256, base_sha, policy_sha256, images,
configs, nonce, issued_at, expires_at}` is checked against:

- the running release: the intact, settled ledger (no `pending`), its applied release and sequence, the exact history
  file, the recorded image and configuration identity (which must also be what runs now), and `old_payload_digest`,
  which must equal both the payload digest the host recorded when it applied that release and the host's own
  recomputation from the old clone;
- the new policy, whose version must be **above** every policy applied so far;
- the new chain: `base_sha` is on the new repository's branch and the running commit is present in the new clone.

The effect is append-only: a `ledger.json.pre-rebase-<sequence>-<digest prefix>` copy, a `rebase` history event,
`last_sha`, the sequence floor and `seen` kept, the policy floor raised, `chain_base = base_sha` as the parent the next
manifest must name.

**The first release after a rebase** is computed and reviewed from what **runs**, not from `base_sha`: the host and
the gateway diff `last_sha` (the old history's running commit) against the candidate, restricted to the deployed
payload (`DEPLOY_PATHS`; files outside it are never shipped). Every byte that changes in production is therefore in
the reviewed diff, and the manifest still binds the candidate's full payload digest. Until it is applied, only the
founder may sign (the gateway refuses to sign and the host refuses a gateway signature). Applying it replaces
`chain_base`; a failed or abandoned reconcile keeps it; recovering a lost ledger restores it when the history's last
move is that rebase. Going back before the first new release is a second rebase with a still newer policy, checked
the same way. The diff is computed and reviewed on the host only; nothing from the old repository is published.

**Identity report: the gateway reads, never repairs.** Each `release_host` step (and each bootstrap/recovery) writes
`identity_report` (`{checked_at, ok, problem, last_sha, pending}`) atomically, root-owned, mode 0640 with the directory's group. The gateway
service only reads it and prepares no candidate unless it is fresh (at most 15 min old, at most 1 min in the
future, timezone-aware), `ok` is `true`, `pending` is `false` and `last_sha` is the ledger's release. A missing,
malformed, stale, failing or foreign report means WAITING. The gateway has no code path that writes the ledger,
the history or the report, holds no founder key, and cannot bootstrap or recover: a mismatch needs the founder.

Mutation check (2026-10-17, S1, measured at commit 8bd7a8c, before P2-4 changed identity_problem): 57 single-guard mutations of identity, transaction, bootstrap, statement,
recovery, host step/report and the gateway's report reader, each run against the gateway, service and host suites.
39 were killed at first; 18 survived and each got a test (missing component in the recorded images, tag instead of
image ID, ledger-without-history bootstrap, non-hex release SHA, unsigned policy at bootstrap, statement kind,
canonical bytes, lifetime, image ID format, recovery without history, seen digests and policy floor rebuilt from
history, non-hex recovery SHA, report `pending` and post-apply refresh, future-dated and naive reports) and is now
killed. One survivor is equivalent: the recovery replay check (`digest in seen`) cannot fire, because a used
statement is bound to a history digest that its own recovery event has already changed; it stays as defence in
depth. The S1 defect found: files written by `_write_atomic` were 0600 (mkstemp), so the gateway user could never
read the ledger or report; now 0640 with the directory's group (regression test asserts the mode and group).

## Host conditions required for automatic releases

- H1 Agent containers have no Docker socket, no root on the host, no `CAP_SYS_ADMIN`, and cannot write the
  verifier, ledger, policy, `allowed_signers` or the gateway user's home. Any of these false → **BLOCKED**.
- H2 The gateway runs as its own Unix user outside Docker; its private key is readable only by that user.
- H3 The deploy path accepts only a verified manifest: no repository secret or agent credential can open a shell
  on production.
- H4 The host fetches the commit with a read-only credential of its own.
- H5 The trusted checks image is built by the gateway from a founder-approved Dockerfile digest, not taken from the
  repository's latest build.
- H6 (F1) The reviewer private key exists only in `company-review-signer`: `/etc/review-signer/key` on the host,
  owned by uid 10002 with mode 0600, mounted read-only; the signer refuses a key readable by others, a symlink, or a
  missing gateway public key (`/etc/review-signer/gateway.pub`). The signer runs no model CLI, has no Docker socket,
  drops all capabilities, is read-only, and sits only on the internal `review-net` with `company-reasoner`; the
  worker is not on that network and no agent container mounts `/etc/review-signer` or `/run/review-signer-socket`.
  The socket (0660) is shared only with the gateway user's group. Host checks: `stat` of the key and socket,
  `docker inspect company-review-signer` (User, Mounts, NetworkSettings, CapDrop, ReadonlyRootfs), no
  `docker exec` for agent identities. `app/reasoner.py`, `app/providers.py` and `app/review_signer.py` are high risk.
- H7 (identity) The ledger, its history and the identity report are root-owned and written only by
  `release_host` (0640, group = the gateway's group via the directory, `root:<gateway group>` 2750: the gateway
  user must read the ledger and the report, and every parent directory must be traversable by it; others get nothing); the gateway user cannot write them or their directories. `/etc/machine-id` is stable. The three
  identity containers keep the names `company-api`, `company-worker`, `company-reasoner`, and no agent can run
  `docker` (H1), since a Docker-socket holder could recreate a container with the recorded image ID.
  Not covered by identity: `company-review-signer`, `company-reasoner-egress`, `company-postgres`, `cloudflared`,
  the host's `.env` and cron. The deploy driver does not recreate `company-review-signer`, so how the signer image is
  updated and pinned is UNKNOWN (H6 relies on it).
- H8 (root-side layout) Before anything is read or written, every step and every founder bootstrap/recover
  command checks (`untrusted_layout`) that each of these is a real directory (no symlink in any existing component),
  owned by root and not group- or world-writable, as are all its parents: the ledger's directory
  (`root:<gateway group>` 2750: group-readable, not group-writable), the identity report's directory, `rejected/`
  and `run_root` (`/run/company-os-deploy`, root 0700). Each inbox may itself be owned and written by the gateway,
  but its parents must pass the same check (the founder pre-creates the outbox inside a root-owned parent so the
  gateway cannot replace it with a link). Any failure answers BLOCKED with nothing touched, not even the identity
  report. Inbox entries: only regular files with one hard link, at most 1 MiB, opened without following links; a
  directory, FIFO or symlink entry is skipped and never moved. Dependency observation envelopes in the inboxes are
  read the same way; an invalid one is reported and not imported, and never blocks a step (release flow, step 4).
  The ledger lock is root-only (0600).
- H9 (install) The timer and the `bootstrap`/`recover` commands run with `WorkingDirectory` set to the root-owned
  install directory: `python3 -m app.release_host` resolves `app` from the current directory, so running it from
  `/opt/company-os` would import the deploy payload as root.
- H6 residual: the worker can still call `company-reasoner` /run with the same instructions and get an unsigned
  verdict, i.e. it can tune a diff against the reviewer model offline. That cannot be removed while Stage B uses the
  same reasoner; it is bounded by "a rejected base goes to the founder", by the allow-list (docs/* only) and by
  the signer accepting only gateway requests. Widening the allow-list must weigh this.

## Known gaps (not closed by this change)

- G1 (done in code, 2026-10-17): `app/release_host.py`, run by root on the production host from a timer. It takes
  the lowest-sequence manifest from the gateway outbox or the founder inbox, fetches main into the host's own clone
  (read-only credential), computes commit-on-main, payload digest, changed paths, release diff and ancestry itself,
  and runs `release_transaction`. Apply builds the staged transport's three files (src.tgz, main.sha256, the
  driver's root-side script) from that clone and runs the existing driver attached: exit 0 or the ledger stays
  `pending` and nothing else is applied. Refused manifests move to `rejected/` with their reason; a pending host
  never moves or discards anything. No workflow, runner or SSH key takes part.
  It is installed root-owned outside the payload, with the pinned founder key, a timer and a read-only clone
  credential. `tests/test_trust_boundary.py` keeps two strict xfail markers documenting that the GitHub-identity
  checks of the readiness workflow are not the release authority.
- G2 (done in code, 2026-10-17; key moved to company-review-signer by F1): reviews are signed by a key that only the signer holds and are bound to
  the exact release diff and a gateway nonce; database review rows are no longer evidence. The reviewer public key is enrolled in the signed policy.
- G3 (done in code, 2026-10-17): `app/release_gateway_service.py`, one candidate per tick: fetch main into its own
  clone; stop unless main descends from the applied release; changed paths, diff and payload digest
  (`payload_listing`, the deploy script's exact file list) from its own clone; its own checks; a signed review with
  a fresh nonce; LOW → `gateway_approve` + sign → outbox (`.json` renamed in last); HIGH, migration or auto-release
  off → unsigned draft in the founder queue. Each commit is decided once (no repeated checks or model calls);
  counted infrastructure failures retry at most `MAX_ATTEMPTS` times; genuine evidence transport outages follow their separate hourly wait policy; a pending host release or no applied release stops it.
  After the reviewer rejects a candidate, every later candidate on the same release base goes to the founder (a
  trivial new commit does not buy a new review). A review whose outcome is unknown (a transport error or a 502/500 after the signer may have
  asked the model) counts the same as a rejection on that base and decides the commit (REVIEW_UNKNOWN); only a review
  that was certainly not asked (no socket, connect error, signer 400/403/409/503) is retried, bounded: a missing,
  not-ready or lagging signer waits uncounted within SIGNER_WAIT_WINDOW, anything else counts toward MAX_ATTEMPTS.
  The state file
  is fsynced with its directory, and the attempt is counted before checks and review run. Ticks hold an exclusive lock; a malformed state file refuses;
  freshness of the review and the manifest's lifetime start after the review, not at the start of the tick; git
  runs without hooks or textconv. The systemd timer, the gateway user, its clone credential (the
  clone must be the gateway user's own, mode 0700) and its checks container are set up by the owner on the host (H2, H4, H5). A signed manifest the host has not applied before it expires needs the founder.
- Host liveness (F2–F4, founder-approved 2026-10-18, done in code): F2 every failure once `pending` names the
  manifest is APPLY_FAILED with the manifest and signature kept; an invalid entry is REJECTED; infrastructure before
  pending (fetch, git, unreadable policy) is RETRY_LATER with nothing moved. Admission (`rg.admit_manifest`: JSON
  of any nesting depth, shape, canonical form, approver, signature, pending, replay, sequence, bootstrap, parent)
  runs before `host_facts`, so an unsigned, malformed, replayed, reordered or stale manifest is REJECTED before
  anything consults host state and is never kept as BLOCKED at the head of the queue; `verify_release` repeats it
  under the ledger lock. An inbox file whose JSON cannot be parsed (nesting included) sorts last and is rejected in
  its turn; it never stops a step. F3 the release directory is
  `<sha>.<8 hex>` under the pinned `run_root` `/run/company-os-deploy`, exactly what the driver accepts. F4 founder
  reconcile (above).
- Documented, not fixed (founder decision pending): `release_host.default_run` runs the driver with no timeout, so a
  hung driver holds the ledger lock and the timer's next step forever (fail closed: nothing else is applied). The
  gateway's own checks (`default_checks`) still export the tree with `git archive`, so its checks could run on
  `.gitattributes`-substituted bytes; the host now refuses to ship such an archive (P2-5), so this can only make a
  check disagree, never ship different bytes. The legacy client-side driver has the same `git archive` behaviour.
- G4 Rollback (founder rule, 2026-10-18): only as a NEW, auditable, forward release: a commit on main that
  descends from the applied release (normally a revert) and goes through the full path, reviewer APPROVE of its exact
  diff plus the founder's signature whenever it touches shipped code (every shipped path is HIGH, P2-7). Pointing
  production at an older tree directly is refused for every signer (`commit does not descend`), and there is no
  emergency bypass and no automatic rollback. A release that declares itself a rollback (optional manifest field
  `rollback_to`) is refused for every signer (2026-10-31): configuration identity includes each release's
  COMPANY_OS_GIT_SHA, so no earlier release's recorded configuration can equal production and a history check could
  only refuse every real rollback. Recovery is the forward revert above; a failed deploy keeps the driver's own
  automatic restore of the previous images.


## Image binding and recovery

Manifest v2 binds the immutable image IDs of API, worker, reasoner and reasoner egress before signing. The host
requires a complete ready build record for the exact input digest, local image presence and retention anchors
before pending. Apply uses the checked installed driver and never builds or pulls. Its resolved Compose images
and post-switch container IDs must equal the signed map. The old three-component founder statement format stays
compatible; the separate four-component binding is retained in pending, ledger and history.

The installed host is one root-owned versioned bundle: the host verifier, gateway verifier, shared identity module,
package marker and driver are all hashed in BUNDLE.json. Runtime modules must resolve inside that bundle, and
normal operations require it to be installed as current. Manual prepare, apply, GC and maintenance Compose calls
share the install/build locks. Maintenance supports the existing wizard/password operations; custom global
configuration options and rebuild/pull requests are refused.

The concrete installer is scripts/install-release-bundle.py. The cutover helper must delegate to its install
operation rather than copy flat Python files. It drains timers/services and manual commands, takes the install
lock, requires the exact applied SHA with no pending release, stages complete bundles, retains old flat code,
switches current and the compatibility app links, and preserves the ledger bytes. Existing service working
directories continue to resolve app through current/app. Only previously active timers restart; failure leaves
them stopped. Build records inherit the trusted ledger directory's gateway group, stay root-writable only, and
the installer exercises the gateway principal's read-only access. Installation and all production commands remain
founder actions.

The first transition runs under the old verifier. Stage the reviewed candidate M0 without switching current,
then run that staged module's prepare --founder --bootstrap M0. Only this explicit operation may use staged code;
release steps, observe and founder ledger operations refuse it. Config inspection uses non-secret placeholders
for required Compose credentials; the clean build context never loads the production .env. After the four
images exist, prepare a pins-only compose commit M with the same image-input digest. Fully test/review M and sign
its v1 bootstrap manifest under the old verifier. Its driver checks the signed pins against the root-owned ready
bootstrap record, consumes the attempt once, and never rebuilds. Only after M is applied may the founder install
its bundles; subsequent releases use v2. Policy/rebase/public release signatures remain separate decisions.

For failed or interrupted deployment recovery, the backup contains a standard-library identity checker and a
durable baseline: old SHA, four image IDs/configuration digests, PostgreSQL revision/schema digest and dump hash.
The previous compose tag is retained for legacy WORKER_IMAGE provenance. Only exact restoration plus the health
gate and a completely readable unchanged dump can yield ROLLED_BACK_VERIFIED. Live business data is retained;
this is not a database restore claim. A changed schema, missing evidence or identity mismatch never passes.

Before any schema-changing migration, a marker is fsynced with its directory. An attempted migration prevents
automatic rollback from starting previous code against an unverified database: the journal remains PARTIAL and
requires explicit manual database recovery evidence. No automatic downgrade or destructive database restore is
provided. A schema-neutral release skips Alembic upgrade entirely.

Release acceptance still requires a real disposable Docker/PostgreSQL recovery drill for the exact candidate
and installed image-store behavior. The fake-host acceptance suite proves control flow; it is not this drill.

The hosted CI engine rehearsal (`tests/test_release_recovery_docker.py`) executes the production prepare,
forward Compose switch, rollback handler/core, source/cron restore and interrupted-journal recovery paths with
four disposable test images. It injects partial Compose and cron-install failures, verifies all four previous
image/configuration identities and schema, and restores the PostgreSQL dump into a separate disposable database.
It also refuses schema drift and attempted migration. Nested switch/cron failures explicitly invoke rollback;
Bash's top-level ERR trap alone does not inherit into those functions.
The drill runs only on ephemeral hosted runners, with no host mounts or public ports. Provider health and host
CLI installation are explicit fixtures: it does not execute the whole signed host apply transaction, the
production application's health checks, or a production release. A passing exact-candidate hosted run is required;
the test's existence does not replace candidate-image and production-host acceptance.

## Upgrading a v1 host (no binding-capable verifier yet)

A host whose installed verifier predates image binding writes pending releases without images. Such a host applies a
release in bootstrap mode, whose expected image IDs are the `x-bound-images` pins in the release's own compose,
checked against a root-written `bootstrap: true` ready record (`prepare --founder --bootstrap`); after that release is
applied, `install-release-bundle.py install <applied SHA>` installs its bundle. Without pins the driver ABORTs and
nothing changes. (The 2026-10-31 public cutover instead used a one-time founder-signed exception; it is not a
supported procedure.)
