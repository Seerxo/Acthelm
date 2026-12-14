# Review V2 coordinated cutover rehearsal

This file records evidence for one signer source only: build
commit 683efd322d96aef55fded65edc12e520a3382a79. It is changed
only by its evidence-only descendant commit. Evidence for
earlier signer source was removed; it is not evidence for this
candidate. All times are UTC, 2026-12-14.

The code candidate is bc8fe9d6aebddc6b1f06372080756d7bd2aec330,
a child of the build commit. It changes only
scripts/activate-review-signer.py, its test and
REVIEW_PROTOCOL_V2_TRANSITION.md. The signer and reasoner build
inputs are identical in the build commit and the candidate.

The release SHA is the evidence-only child of the code
candidate that adds this text; a commit cannot name its own
SHA. It changes only this file, so it has the candidate's
signer and reasoner build inputs. scripts/verify-signer-
provenance.py checks this at activation: the build commit must
be an ancestor of the release SHA with identical build inputs.

## Build identity

    BUILD_SHA=683efd322d96aef55fded65edc12e520a3382a79
    BUILD_TREE=23bba082d791231bf27512c206a2dac39de1f7a7
    IMAGE=sha256:5bcfa49c6f45d77719503a58e183c97407cf11f62c4451431582e986ec8e2f8a
    BUILD_STARTED=2026-12-14T14:42:31Z
    BUILD_FINISHED=2026-12-14T14:44:01Z

Signer build inputs (BUILD_INPUTS.sha256, the
scripts/verify-signer-provenance.py INPUTS):

    3671611bc9b75cc5d8fad31cc552cb6160d30b4f40ca76a0cde358fcf84ea879  Dockerfile
    e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  app/__init__.py
    55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53  app/redact.py
    6bdf44c9b179e50fac56375299fc633a2580c936d783bd65935ac0f60716f2c5  app/release_gateway.py
    0a725201e85560a383399ec85f5b0d8d17b905fa436e800d409f619b813a0211  app/review_signer.py

The context was `git archive` of the build commit, with
directories 0755 and files 0644, built with
`docker buildx build --platform linux/amd64 --target
review-signer` on Docker 29.5.2 in a fresh Colima aarch64 VM,
so amd64 was emulated. The daemon used the classic overlay2
image store, so the image ID is the archive's configuration
digest, as scripts/verify-signer-provenance.py requires. The
builder cache was empty: every step ran.

This is not the founder's native builder. Activation needs
founder-signed provenance for an image the founder accepts. A
founder rebuild gives a different image ID; this evidence then
does not describe that image.

## Artifact hashes

    PROVENANCE_ARTIFACTS.sha256  b92df6d2d293d840d581d4671cc1ae7d59eec3a0bde3eb51de7b9cfde6d02fc7
    SHA256SUMS                   1bc68a3d4a9b67ac40517180a623c327c026d665f197c755abba87cc9c9e8986
    review-signer.tar            3b4365b7b17e1e2bd273f079315df5fae11d087316725ce9e55f0f5adc9ee44a
    image-inspect.json           e664d849a0243b961e88405299d15944d01c39c84f333768e1fc1cf97f4a5ab2
    build.log                    579f573a7cbc5f0c6ac363768f5113d4a0c56ec723444ffd1f50d3883ab422ac
    docker-version.txt           75b6ea7daf9f638b31a2c1a44e3ff360774a17641e2eb1e8911629e74fbebc35
    BUILD_INPUTS.sha256          493078ed97c06407e4348368484b5696d3e5878e30973692845208d146645947
    SOURCE_SHA                   07a602b55f769de28238f3c4a30c795dd81cc36047f3ee3eb68203235af39871
    SOURCE_TREE                  461fd0cb18cdc8e69306eea94c4280944e683868649eaf31195275d28c663b2f
    IMAGE_ID                     3c00864ec9c7078e232aa78f3437a58c00e36904e163702b81e3c4f34c63c797
    BUILD_STARTED_UTC            4f0cd8df0733e051c6ddc7e6031563364658317db773eefde6e0e8439d8fff4d
    BUILD_FINISHED_UTC           579d612a6a15829079a0d80cca1673af43b6821d9011a85920aa11bfccba8156
    scanner-version.txt          64b2398a1191f37ec4021ba799444e1b7a31e0451f6ec7a2f4adb130b5934b00
    vulnerability-report.json    3e7125ef639fffd49843964a659f9aea0f65a15e57bc9c16216c23c0c3114af5
    native-smoke.log             6a0e707b9ca20992ff50d733901adde470f90adc65bc210e572167d1587e7421

scripts/verify-signer-provenance.py statement(), run from the
evidence-only descendant's copy with that commit as the release
SHA, accepted this evidence: the build commit is an ancestor,
its tree matches, the five build inputs are identical at both
commits, and the archive configuration and every layer digest
match the image ID. No founder signature was made.

## Vulnerability scan

Trivy 0.77.0, vulnerability database updated
2026-12-13T19:11:20Z, Debian 13.8, scanning the saved image
archive. No suppression was applied.

- CRITICAL: 1 (CVE-2026-60002, openssh-client 1:10.0p1-7+deb13u4)
- HIGH: 52
- MEDIUM: 77
- LOW: 94
- UNKNOWN: 16
- Total: 240 findings, none with a reported fixed version.

These are scanner findings, not unique CVEs, and are not
declared resolved. The critical finding, CVE-2026-60002, is a
use-after-free in the ssh client when a server changes its host
key during key re-exchange. The signer never runs ssh: its
subprocesses are ssh-keygen -Y sign and verify, and openssl cms
and x509, all local. It sits on an internal network with no
route out (see the egress check below). The other findings were
not analysed one by one. None of this establishes
non-exploitability, and the image is not claimed safe: founder
risk authorization must bind this exact report before
activation.

## Runtime smoke

Started 2026-12-14T14:44:34Z on this image. With
disposable keys, no network, read-only root, all capabilities
dropped and a 256 MiB limit:

- Unix socket startup as uid 10002: PASS
- No audit recipient installed: every request refused, HTTP 503
- CapEff 0, CapBnd 0, NoNewPrivs 1: PASS

## Live reasoner compatibility

    SIGNER_IMAGE=sha256:5bcfa49c6f45d77719503a58e183c97407cf11f62c4451431582e986ec8e2f8a
    REASONER_IMAGE=sha256:d789c9bae94c0ea85be75b811ac8bcfa4c41ee57412904332bcec9ad2655faf9
    CODEX_CLI=codex-cli 0.159.2
    RUN_1=2026-12-14T14:45:13Z..14:45:39Z  TRANSCRIPT_SHA256=1caab570a726e2a4f56587638496877c49109db78b12a974a33df4aeb3125c03
    RUN_2=2026-12-14T14:45:46Z..14:46:17Z  TRANSCRIPT_SHA256=d95439f37d2039dcc5d8b866533e143c5409ebd55a17bf5b6ef113d94a8640ff

The reasoner image was built from
7ea80dbba5e64795b1ee5273381ade76d5cba06b. Its build inputs
(Dockerfile, app/__init__.py, app/liveness.py,
app/providers.py, app/reasoner.py, app/redact.py) are
identical in the build commit. It was built in another local
VM and moved here with docker save and load; the ID above is
its configuration digest.

Real Codex CLI, gpt-6.1-terra, high effort, ChatGPT
subscription login copied into a throwaway volume. The signer
was on an internal network shared only with the reasoner.
Disposable reviewer, gateway, founder and audit keys were
used; the audit private key was in a volume the signer never
mounted.

- Signer holds no audit private key: PASS
- Signer egress: blocked
- Synthetic documentation fix: APPROVE, signed, verify_review: PASS
- Synthetic removal of a token check that also adds a
  credential-shaped literal: run 1 an invalid answer, unsigned
  (HTTP 502); run 2 REJECT, signed
- Both runs' claims: sealed, decrypted outside the signer with
  the audit key, each non-empty and within 1000 characters
- Logs hold no diff, plaintext claim or the literal
- The reviewer did not quote the literal in either run.

The synthetic harmful packet was answered 10 times across the
live runs and direct reasoner samples of 2026-12-14. Four
answers cited a line just past the hunk and were invalid;
none was signed. On this image, the invalid answer's claims
were kept sealed. A real rejection can therefore end as an
unsigned invalid answer, which the gateway records as
REVIEW_UNKNOWN and counts as a rejection.

## Coordinated bundle and signer rehearsal

    BASE=d8342f76a7b80e8fbebd6999e1b140acfd370d79
    CANDIDATE=bc8fe9d6aebddc6b1f06372080756d7bd2aec330
    STARTED=2026-12-14T14:51:13Z  COMPLETED=2026-12-14T14:51:21Z
    TRANSCRIPT_SHA256=1504ab96b74a8d01019a0808312a02928cd83ecf9764d2e0bd1a40ef95b98b57

scripts/rehearse-review-bundles.py from the candidate ran as
root in the same disposable Colima Linux VM, with real systemd
and Docker:

    pack	9631cd472e1cf6baeca07ef7f2b1ab77f5fd4983
    V1 BASELINE BUNDLES: PASS
    REAL SYSTEMD FENCE: PASS
    INTERRUPTED MIXED STATE: PASS
    FORWARD RECOVERY: PASS
    EXACT BUNDLE SOURCE PARITY: PASS
    LEDGER PRESERVATION: PASS
    WRONG SIGNER BLOCKED: PASS
    source_parity true, architecture amd64, image as above
    LEGACY PACKET REFUSAL: PASS
    SIGNED V2 APPROVAL: PASS
    NONCE REPLAY REFUSAL: PASS
    SIGNED REJECTION ENFORCEMENT: PASS
    INVALID OUTPUT REFUSAL: PASS
    SEALED CLAIM EXACT RECOVERY: PASS
    SEALED CLAIM TAMPER AND RECIPIENT REFUSAL: PASS
    LOG CONFIDENTIALITY: PASS
    SIGNER INTEGRATION REHEARSAL: PASS
    COORDINATED ACCEPTANCE: PASS
    SCHEDULING RESTORATION: PASS
    BUNDLE REHEARSAL: PASS

The tamper and recipient checks ran with the image's own
OpenSSL 3.5.10.

## Evidence boundaries

- The ledger was a post-apply fixture; no release was applied.
- The rehearsal starts the signer with its own command, not
  scripts/activate-review-signer.py. The activation environment
  is checked only by a unit test against docker-compose.yml.
- The reasoner in the bundle rehearsal was simulated; the live
  test used the real reasoner with synthetic packets only.
- amd64 was emulated; the founder's native build is not tested.
- Production keys, the production audit certificate, the
  production review path and reboot recovery were not tested.
- Source parity does not establish dependency security.
- Encrypted retention keeps claims: see
  REVIEW_PROTOCOL_V2_TRANSITION.md, Logging.
- This evidence is not an independent release approval.
