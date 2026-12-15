# Review V2 coordinated cutover rehearsal

> Historical evidence for the earlier Seq16 candidate only.
> This does not certify the combined release containing durable
> nonce storage. That release requires its own integration,
> activation, provenance and cutover evidence.


This file records evidence for one signer source only: build
commit 9e9889a8301a925e4c7bcad23cf7ddbcf26a7920.
Evidence for earlier signer source was removed; it is not
evidence for this candidate. All times are UTC, 2026-12-15,
unless stated.

The code candidate is 9d92b2d73022bc976d836678afb19f5d86b5c8cc.
After the build commit it changes only documentation and
scripts/read-review-findings.py (the offline reader, which no
image contains) with its test. The release SHA is the code
candidate's documentation-only child that adds this text; a
commit cannot name its own SHA. Its signer and reasoner build
inputs are identical to the build commit's.
scripts/verify-signer-provenance.py checks this at activation:
the build commit must be an ancestor of the release SHA with
identical build inputs.

## Build identity

    BUILD_SHA=9e9889a8301a925e4c7bcad23cf7ddbcf26a7920
    BUILD_TREE=8c4f586159bd310cc537d12be721e7cb90adc54d
    IMAGE=sha256:ff971efe64b3d0d58b92c21dbcfc91a4a7e5e46432ac6b4c712d507929243656
    BUILD_STARTED=2026-12-15T15:03:35Z
    BUILD_FINISHED=2026-12-15T15:03:36Z

Signer build inputs (BUILD_INPUTS.sha256, the
scripts/verify-signer-provenance.py INPUTS):

    1f82b42a3b7856a1f59ebb21d04ced12975e02dba4288d1cf6354719beff1aaa  Dockerfile
    e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  app/__init__.py
    55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53  app/redact.py
    6d72766b5024010168addbfcb495934afab5e1fad5bcc6b93d659a6f5e16711c  app/release_gateway.py
    dc3921804159c2b2465ee87d5c7c040e3486288c549015a884ef4506b817790e  app/review_signer.py

The context was `git archive` of the build commit, with
directories 0755 and files 0644, built with
`docker buildx build --platform linux/amd64 --target
review-signer` on Docker 29.5.2 in a disposable Colima aarch64
VM, so amd64 was emulated. The daemon used the classic overlay2
image store, so the image ID is the archive's configuration
digest. The unchanged package layers came from that builder's
cache of an earlier build of the same Dockerfile; the changed
application files did not. The review-signer stage is based on
python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
(Python 3.12.16, Debian 13.8).

This is not the founder's native builder. Activation needs
founder-signed provenance for an image the founder accepts. A
founder rebuild gives a different image ID; this evidence then
does not describe that image.

## Artifact hashes

    PROVENANCE_ARTIFACTS.sha256  8cd98ca02c6b28c52363a2c8a9c6e232181176819b6577b9ce06a97177a0bca3
    SHA256SUMS                   8280c22380e0805a26e93191ef4223e506fa2bfd474bf438d8af4fcf2e65ceee
    review-signer.tar            cac2b8a337664441da782a503529dcf968fefd4b6b4e293670aba44f1eef50e8
    image-inspect.json           2e18f5a905ff463fedb3e3148113c9cd3c93e3f9b56063d0d432a9238360218e
    build.log                    129fe6e86967630ee0a3925b3322e1f9eb84ad5b51b61cea852ad18fb7f272cf
    docker-version.txt           75b6ea7daf9f638b31a2c1a44e3ff360774a17641e2eb1e8911629e74fbebc35
    BUILD_INPUTS.sha256          e9d40c11c17bf70e69205dbff8f4caf32a58738a4c59b7c16e76c79282af68de
    SOURCE_SHA                   7d3803631ac1bd12b36639cb0cad49eac5374ad54da234461f6b3802575cd37e
    SOURCE_TREE                  d15b3832d469fb0021d04e19aeb82cfee435676fd059a7783f14e69c50076749
    IMAGE_ID                     e3c76fda9ae7af2422b6f60c946937fac5b71963c26f2cd94ca7d6a72208173c
    BUILD_STARTED_UTC            16d876a7ae5cef4bd8ad18c27ce606a4beb3e8296ba2f13a9249705c8c5ffb2b
    BUILD_FINISHED_UTC           be771004d58c116d5c45ae28a5bff4da1e374bf973ba0adc6a2c706b995a3846
    scanner-version.txt          94f49f99f7a7f92d00c487e17356fd7869ccf77e537cb45c43b302b2ff8914c7
    vulnerability-report.json    182a3c176f3e2f889aa35efc3809f252ded9550fbfb19be797d2a37369e9b092
    native-smoke.log             9152500378461f1e4019fbdeac101cdf6f961d4340fe53941a3e4ffea4d928a2

The activation drill below ran scripts/verify-signer-provenance.py
`describe` and `verify` on this evidence, with a disposable
founder signature and the code candidate as the release SHA.

## Vulnerability scan and exposure

Trivy 0.77.0, database updated 2026-12-15T07:15:34Z, Debian
13.8, scanning the saved image archive, no suppression:

- CRITICAL 1, HIGH 52, MEDIUM 79, LOW 94, UNKNOWN 16: 242
  findings, none with a fixed version.
- The 53 CRITICAL and HIGH rows are 17 CVEs, one row per
  affected package, and are identical (CVE, package, installed
  version, severity, fix) to those of the native image scanned
  on 2026-12-14 for the previous candidate.
- Below HIGH, three CVEs differ from that scan. The packages are
  the same pinned versions; the database is newer.
  CVE-2026-148716 in libc6 and libc-bin was UNKNOWN and is now
  MEDIUM (2 rows). CVE-2026-151128 and CVE-2026-151129 in
  perl-base are new and UNKNOWN (2 rows).
- The exposure assessment below covers CRITICAL and HIGH only.
  These three CVEs were not assessed.

The exposure assessment observed the running image (as uid
10002, read-only, all capabilities dropped, no-new-privileges):
the shared libraries the Python process loads, `ldd` of its only
subprocesses (`ssh-keygen -Y sign|verify` and `/usr/bin/openssl`
`x509` and `cms -encrypt`), and which binaries are present. It
was made on the 683efd3 image, whose Debian packages are the same
pinned versions and whose CRITICAL and HIGH set is identical to
this image's; this image differs in its base layer and Python
3.12.16, neither of which adds a CRITICAL or HIGH finding. The
programs the signer runs are unchanged since. Assessment SHA-256
618cbc3a4417c30ae21796129741ca4e85907e32003a2f714c32c91120887429,
runtime probe
7944450cb5b0756e5326ed80631402d67efcacf41609c675bcc8e575c219d13b.

| CVE | Package | Flaw is in | Exposure |
|---|---|---|---|
| CVE-2026-60002 (critical) | openssh-client | `ssh` client host-key re-exchange | not reachable: `ssh`, `scp`, `sftp` never run; no egress |
| CVE-2026-106583 | openssh-client | `ssh` client username handling | not reachable: `ssh` never runs |
| CVE-2026-106553, -106555, -59999, -60000 | openssh (source) | `sshd` | not reachable: `sshd` not installed |
| CVE-2026-76642, -78409, -78410 | util-linux (9 packages) | setuid `mount` / libmount | not reachable: never run, libmount not loaded, no-new-privileges and no capabilities |
| CVE-2026-78408 | util-linux | `nsenter` | not reachable: never run |
| CVE-2026-54369 | libacl1 | libacl path functions, privileged caller | not reachable: not loaded, no privileged caller |
| CVE-2025-69720 | ncurses | `infocmp` | not reachable: never run, libtinfo not loaded |
| CVE-2026-119373, -119374, -119379 | libsqlite3-0 | FTS5 and session extension | not reachable: libsqlite3 not loaded |
| CVE-2026-16742 | libsystemd0, libudev1 | `systemd-homed` | not reachable: not installed |
| CVE-2026-9538 | perl-base | `Archive::Tar` | not reachable: module not in the image |

No CRITICAL or HIGH finding is in a library the signer loads or
a program it runs; the worst findings there are MEDIUM, among
them CVE-2026-148716 in libc6, which every process loads. Input
that reaches the signer before authentication: the socket body
(at most 4,000,000 bytes) is parsed as JSON and validated, and
ssh-keygen parses the request signature, before the gateway
signature is verified. A compromised reasoner controls its HTTP
response and so the answer passed to `openssl cms -encrypt`.

Patched alternatives, checked on 2026-12-14:

- Debian: all 17 CVEs have the installed version in trixie,
  trixie-security and trixie-proposed-updates. The security
  tracker marks 16 no-dsa and CVE-2026-9538 postponed; fixes
  exist only in unstable.
- python:3.12-slim: this image now uses the current digest, with
  Python 3.12.16. That fixes CVE 2026-12345 (gh-157579), a cleanup
  race in tempfile.TemporaryDirectory, which rg.sign and rg.verify
  use on every request; the previous base had 3.12.15. It does not
  change the CRITICAL and HIGH set: the openssh findings come from
  the signer's own openssh-client.
- trixie-backports openssh 10.6p2 is fixed upstream for the six
  openssh CVEs but scans worse (2 critical, 59 high), adds
  systemd and has no Debian security support. Not used.

No available alternative reduces the reachable CRITICAL or HIGH
findings, which are none.

### Founder risk decision: required for the native image

No vulnerability risk is accepted for any image built from this
source. The founder's decisions of 2026-12-14 cover an earlier
image only. The image to be activated is the founder's native
build of this source; its own scan and the founder's decision on
it are bound by the founder's provenance signature, without
which scripts/activate-review-signer.py refuses. This file does
not authorize an image or a deployment.

## Runtime smoke

Started 2026-12-15T15:03:41Z on this image. With disposable
keys, no network, read-only root, all capabilities dropped and
a 256 MiB limit:

- Unix socket startup as uid 10002: PASS
- No audit recipients installed: every request refused, HTTP 503
- CapEff 0, CapBnd 0, NoNewPrivs 1: PASS

## Live reasoner compatibility

    SIGNER_IMAGE=sha256:ff971efe64b3d0d58b92c21dbcfc91a4a7e5e46432ac6b4c712d507929243656
    REASONER_IMAGE=sha256:d789c9bae94c0ea85be75b811ac8bcfa4c41ee57412904332bcec9ad2655faf9
    CODEX_CLI=codex-cli 0.159.2
    STARTED=2026-12-15T15:04:02Z  COMPLETED=2026-12-15T15:05:27Z
    TRANSCRIPT_SHA256=0595d113be88cba481a09a532af2f7b8093aa8b1e773997374c114004352355d

The reasoner image was built from
7ea80dbba5e64795b1ee5273381ade76d5cba06b. Its build inputs
(Dockerfile, app/__init__.py, app/liveness.py,
app/providers.py, app/reasoner.py, app/redact.py) are identical
in the build commit except the Dockerfile, which differs only in
the review-signer stage's FROM line and its comment; the reasoner
stage is unchanged. The ID above is its configuration digest.

Real Codex CLI, gpt-6.1-terra, high effort, ChatGPT
subscription login copied into a throwaway volume. The signer
was on an internal network shared only with the reasoner.
Disposable reviewer, gateway, founder, founder-audit and
operator-audit keys; both audit private keys were in a volume
the signer never mounted.

- Signer holds no audit private key: PASS
- Signer egress: blocked
- Synthetic documentation fix: APPROVE, signed, verify_review: PASS
- Synthetic removal of a token check that also adds a
  credential-shaped literal: REJECT, signed
- The whole answer was sealed; the founder key and the operator
  key each recovered the same answer, with its claim
- Log holds no diff, plaintext claim or the literal
- The reviewer did not quote the literal.

In the live runs of 2026-12-14, on earlier images, 4 of 11
answers to the harmful packet cited a line just past the hunk
and were invalid and unsigned. A real rejection can therefore
end as an unsigned invalid answer, which the gateway records as
REVIEW_UNKNOWN and counts as a rejection; its reasons stay
readable, sealed.

## Coordinated bundle and signer rehearsal

    BASE=d8342f76a7b80e8fbebd6999e1b140acfd370d79
    BUILD_SHA=9e9889a8301a925e4c7bcad23cf7ddbcf26a7920
    STARTED=2026-12-15T15:03:46Z  COMPLETED=2026-12-15T15:04:00Z
    TRANSCRIPT_SHA256=d17b588e36f6a8977202b89062602dd6a802da1d917f1212451503b2eaf755ea

scripts/rehearse-review-bundles.py from the candidate, which
runs scripts/rehearse-review-signer.py in this image, ran as
root in the disposable Colima Linux VM, with real systemd and
Docker:

    V1 BASELINE BUNDLES: PASS
    REAL SYSTEMD FENCE: PASS
    INTERRUPTED MIXED STATE: PASS
    FORWARD RECOVERY: PASS
    EXACT BUNDLE SOURCE PARITY: PASS
    LEDGER PRESERVATION: PASS
    WRONG SIGNER BLOCKED: PASS
    LEGACY PACKET REFUSAL: PASS
    SIGNED V2 APPROVAL: PASS
    NONCE REPLAY REFUSAL: PASS
    SIGNED REJECTION ENFORCEMENT: PASS
    INVALID OUTPUT REFUSAL: PASS
    FOUNDER AND OPERATOR EXACT RECOVERY: PASS
    TAMPER AND UNAUTHORIZED RECIPIENT REFUSAL: PASS
    UNKNOWN-FORMAT SECRET ABSENT FROM LOG: PASS
    LOG CONFIDENTIALITY: PASS
    SIGNER INTEGRATION REHEARSAL: PASS
    COORDINATED ACCEPTANCE: PASS
    SCHEDULING RESTORATION: PASS
    BUNDLE REHEARSAL: PASS

## Activation drill

    CANDIDATE=9d92b2d73022bc976d836678afb19f5d86b5c8cc
    STARTED=2026-12-15T17:59:31Z  COMPLETED=2026-12-15T18:00:30Z
    TRANSCRIPT_SHA256=a7d0d3681beeb88b1e5718e1b3451636a7359e215924ae9a88e46d1b5597de90

In a freshly created Colima VM (Ubuntu, systemd, Docker, classic
image store), as root, with production paths, a disposable
founder-signed policy and disposable keys. The candidate was
recorded as the applied release, both bundles were installed by
its scripts/install-release-bundle.py, the release units were
fenced, and a V1-era signer was running. The candidate's
scripts/activate-review-signer.py then ran with its real
preflight:

    RELEASE HOST FIXTURE (APPLIED, BUNDLES INSTALLED, FENCED): PASS
    ACTIVATION WITHOUT AUDIT RECIPIENT REFUSED, OLD SIGNER UNTOUCHED: PASS
    ACTIVATION WITH AN EXPIRED OPERATOR CERTIFICATE REFUSED, OLD SIGNER UNTOUCHED: PASS
    ACTIVATION WITH ONLY THE FOUNDER ENROLLED REFUSED, OLD SIGNER UNTOUCHED: PASS
    ACTIVATION WITH NO SIGNING KEY REFUSED, OLD SIGNER UNTOUCHED: PASS
    ACTIVATION WITH A KEY THE POLICY DOES NOT ENROLL REFUSED, OLD SIGNER UNTOUCHED: PASS
    ACTIVATION WITH ANOTHER ENROLLED IDENTITY REFUSED, OLD SIGNER UNTOUCHED: PASS
    SIGNED PROVENANCE: PASS
    EXACT RUNTIME IMAGE: PASS
    SOURCE PARITY: PASS
    SIGNER CUTOVER PREFLIGHT: PASS
    REAL ACTIVATION WRAPPER WITH REAL PREFLIGHT: PASS
    NEW SIGNER RUNNING, OLD RETAINED STOPPED, FENCE AND LEDGER UNCHANGED: PASS
    ACTIVATED SIGNER SIGNS GATEWAY REQUESTS (APPROVE AND REJECT), VERIFIED: PASS
    OFFLINE READER: FOUNDER AND OPERATOR READ THE CLAIM, STRANGER REFUSED: PASS
    FINDINGS LOG SEALED TO THE INSTALLED RECIPIENTS ONLY: PASS
    ACTIVATION DRILL: PASS

In every refused case the running signer was left unchanged.
The signed requests went through the real socket with the
candidate's release_gateway_service.default_review and a stub
reasoner; verify_review accepted the APPROVE and refused the
REJECT.

## Founder procedure rehearsal and reboot

    CANDIDATE=9d92b2d73022bc976d836678afb19f5d86b5c8cc
    STARTED=2026-12-15T18:04:19Z  COMPLETED=2026-12-15T18:05:07Z
    TRANSCRIPT_SHA256=010a4c5049b8fe7c369fa8b0f805fb1027699f160ed3bed0226ade930774a735

In another freshly created VM, the founder's host script was run
step by step as the founder will run it: fence, install both
bundles, install the audit recipients, activate the signer,
accept it, remove the fence. After acceptance and still fenced,
the VM was rebooted:

- Refused: activation without the fence, a second fence, a
  bundle that is not the applied release, activation without
  audit recipients, a private key among the files to install, a
  second recipient installation: PASS
- After the reboot the fence still held and no release unit
  started: PASS
- The accepted signer came back by itself on the same image and
  opened its socket: PASS
- The previous signer stayed stopped: PASS
- Removing the fence restored the timers to their recorded
  state: PASS

Activation starts the signer with no automatic restart. Until
the founder accepts it, a reboot leaves it stopped: reviews are
then unavailable, so no release is approved. The release build,
review and apply steps were not part of this rehearsal.

## Tests

The python-tests CI job's commands on a real clone of the code
candidate, on macOS arm64 with Python 3.12 and a disposable
PostgreSQL 17:

- compileall and single Alembic head: PASS
- Main suite: 4869 passed, 14 skipped, 2 xfailed
- PostgreSQL suites: 30 passed
- PostgreSQL crash-recovery suites: 23 passed

Of the 14 skips, 11 need Linux (GNU coreutils, GNU date, /proc),
2 are the hosted-CI Docker jobs (Desk image build, recovery
rehearsal) and 1 is an opt-in model canary. The Linux and Docker
ones were not run here; GitHub CI runs them. The 2 expected
failures are known gaps in docs/security/THREAT_MODEL.md.

## Reviews before submission

Codex (codex-cli 0.175.0, read-only, separate from the author)
reviewed the diff from d8342f76 to f749888, then each change up
to the code candidate, then the whole diff again. It ran no
tests and contacted no server.

- Its blocker on an earlier candidate (1881205: an answer from a
  run the signer does not accept was lost) is fixed.
- Two earlier suggestions were declined; it judged the stated
  reasons not wrong. The cutover script cannot prove its own
  integrity, so the procedure verifies every script against the
  approved commit first. The preflight does not exercise the
  reasoner; the procedure smokes it before activation.
- On the build commit it blocked on transition text that still
  implied approvals are sealed. Corrected.
- Its last whole-diff pass reported three signer problems that
  production d8342f76 already has, in lines this release does
  not change: nonces kept only in memory (replayable after a
  restart within the freshness window), a request-size limit
  that a heavily escaped maximum diff exceeds (refused with 413,
  never approved), and an ignored failure to make a new log's
  directory entry durable. Sequence 17, which replaces the
  signer, persists nonces, checks the escaped request size
  before asking, and refuses such a log. It also noted that the
  log has no automatic rotation, which the transition document
  states.

The installed V1 review, run locally, answered REJECT on two
earlier release commits:

- ad004c1: the prompt said what the trusted checks are meant to
  be, which no code enforces (the clause is gone); approvals
  have nothing sealed (their whole answer is in the plaintext
  record, now stated everywhere and tested); native image,
  production path and reboot untested (a VM reboot is now
  tested; the rest is listed under Evidence boundaries with the
  gate that covers it).
- 4d1b948: two recipient certificates with the same issuer and
  serial number. The offline reader then passed openssl a
  certificate that picks the wrong entry, and one key holder
  could not read. It now uses the private key alone; a test
  seals to two such certificates and both read.

## Evidence boundaries

- The rehearsals' ledger was a post-apply fixture; no release
  was applied.
- The bundle, activation and founder-procedure rehearsals used a
  stub reasoner; the live test used the real reasoner with
  synthetic packets only.
- amd64 was emulated; the founder's native build is not tested.
- Production keys, the production audit certificates, the live
  production policy, the production review path and a reboot of
  the production host were not tested. They cannot be before this
  release is approved. Each has a later gate that stops on
  failure: the founder scans and signs the native image; the
  activation preflight, under the fence, checks the installed
  key, policy, recipients and image and leaves the running signer
  in place if it refuses; the reasoner smoke precedes activation.
- Until the new signer works no release can be approved. The
  company's other services do not depend on it.
- Source parity does not establish dependency security.
- Encrypted retention keeps claims: see
  REVIEW_PROTOCOL_V2_TRANSITION.md, Logging.
- This evidence is not an independent release approval.
