# Review V2 coordinated cutover rehearsal

This file records evidence for one signer source only: build
commit f749888cc858e14a5e977d169be494c35e6bc09c.
Evidence for earlier signer source was removed; it is not
evidence for this candidate. All times are UTC, 2026-12-15,
unless stated.

The build commit is also the code candidate. The release SHA is
its documentation-only child that adds this text; a commit
cannot name its own SHA. It changes only this file and one
passage of REVIEW_PROTOCOL_V2_TRANSITION.md, so its signer and
reasoner build inputs are identical.
scripts/verify-signer-provenance.py checks this at activation:
the build commit must be an ancestor of the release SHA with
identical build inputs.

## Build identity

    BUILD_SHA=f749888cc858e14a5e977d169be494c35e6bc09c
    BUILD_TREE=f15e5bc7d0aa51788aad76dbad386e44602489f6
    IMAGE=sha256:b5b77dd6bd5c417dfb70a0d3322e7670706c67d6402887050a941d509b5915e7
    BUILD_STARTED=2026-12-15T14:12:36Z
    BUILD_FINISHED=2026-12-15T14:12:37Z

Signer build inputs (BUILD_INPUTS.sha256, the
scripts/verify-signer-provenance.py INPUTS):

    1f82b42a3b7856a1f59ebb21d04ced12975e02dba4288d1cf6354719beff1aaa  Dockerfile
    e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  app/__init__.py
    55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53  app/redact.py
    7ec59f22ad9b458abadb12aed93fc1f5ea0fe8156b57826aa3805faf8ba10b4c  app/release_gateway.py
    563f9c0d088732eca02e1dff0cf4b7e6b2048fa49e8797a1467b4d43a0774e72  app/review_signer.py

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

    PROVENANCE_ARTIFACTS.sha256  262cb8841d74989e1bb8903265749235ab6cb28a9e69d8b6abc6bc3d0ee501f5
    SHA256SUMS                   f5624900958b0d5fdc342610f85ae04e4e7c3306ca07536705e518df450925a9
    review-signer.tar            7de75cebdf64bea3bfd948d3b5d1aad3670ec2a23569533cd343e38c4f02161d
    image-inspect.json           4ec4fdcc768cb26b5d75eaf6e655e90081bbbb3c9c4aa2cd503654e7bc37b462
    build.log                    c0007cfc5eca3d7ea1428cbe4bd90bbd99e021d0450d7b4a577caa5247579766
    docker-version.txt           75b6ea7daf9f638b31a2c1a44e3ff360774a17641e2eb1e8911629e74fbebc35
    BUILD_INPUTS.sha256          e092222bb628be592ab2d5a64de9707c87ea1291ec02ba32ac2c0b8de20ca636
    SOURCE_SHA                   c12fbb3b751d41a4729c027942dc4c214fb28f1d490b83d62aec116a02bda107
    SOURCE_TREE                  3f993dcc2662eb59f29196e5eede5aebaf68e71b2603e241860502ef8577bb2d
    IMAGE_ID                     dbf04ec12dc8f74f58a9c24543ae347dee9421f1fe1ee05f6addba8567f19bda
    BUILD_STARTED_UTC            e0e6b93cfb6211243c43c22821e9a4d4d018596229ecf5f3ffefbd02896b7ab2
    BUILD_FINISHED_UTC           b79fecf37637265b370d78d94465b55f2178341e614a16f0e03a13ee14f5ccb5
    scanner-version.txt          94f49f99f7a7f92d00c487e17356fd7869ccf77e537cb45c43b302b2ff8914c7
    vulnerability-report.json    7ed376b55601bd2eefe7a2308c0a2ccc89960147229d12de8afb3ba6c3bca264
    native-smoke.log             4e34cba208c232e8d8de5807c6dda51bc7da9595f2d73890c9b640847f9f776a

The activation drill below ran scripts/verify-signer-provenance.py
`describe` and `verify` on this evidence, with a disposable
founder signature and the build commit as the release SHA.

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

Started 2026-12-15T14:12:44Z on this image. With disposable
keys, no network, read-only root, all capabilities dropped and
a 256 MiB limit:

- Unix socket startup as uid 10002: PASS
- No audit recipients installed: every request refused, HTTP 503
- CapEff 0, CapBnd 0, NoNewPrivs 1: PASS

## Live reasoner compatibility

    SIGNER_IMAGE=sha256:b5b77dd6bd5c417dfb70a0d3322e7670706c67d6402887050a941d509b5915e7
    REASONER_IMAGE=sha256:d789c9bae94c0ea85be75b811ac8bcfa4c41ee57412904332bcec9ad2655faf9
    CODEX_CLI=codex-cli 0.159.2
    RUN=2026-12-15T14:12:59Z..14:13:32Z
    TRANSCRIPT_SHA256=9ce499691e0bf6eaa33b1ad077dee05c49ef89422f5a508d301807391d40aa91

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
    CANDIDATE=f749888cc858e14a5e977d169be494c35e6bc09c
    STARTED=2026-12-15T14:12:47Z  COMPLETED=2026-12-15T14:12:58Z
    TRANSCRIPT_SHA256=c8da231f34059fccaf9d7330ece35ad7bda653b5bdaaf3c554d8ca9aeb97494c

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

    CANDIDATE=f749888cc858e14a5e977d169be494c35e6bc09c
    STARTED=2026-12-15T14:15:31Z  COMPLETED=2026-12-15T14:16:20Z
    TRANSCRIPT_SHA256=6490129d2423b1cc29d3153005aa0e70fd6e55a9629035a63ff5920ff39615f0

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

## Tests

The python-tests CI job's commands on a real clone of the build
commit, on macOS arm64 with Python 3.12 and a disposable
PostgreSQL 17:

- compileall and single Alembic head: PASS
- Main suite: 4868 passed, 14 skipped, 2 xfailed
- PostgreSQL suites: 30 passed
- PostgreSQL crash-recovery suites: 23 passed

Of the 14 skips, 11 need Linux (GNU coreutils, GNU date, /proc),
2 are the hosted-CI Docker jobs (Desk image build, recovery
rehearsal) and 1 is an opt-in model canary. The Linux and Docker
ones were not run here; GitHub CI runs them. The 2 expected
failures are known gaps in docs/security/THREAT_MODEL.md.

## Reviews before submission

Codex (codex-cli 0.175.0, read-only, separate from the author)
reviewed the diff d8342f76 to f749888 and the tree. Verdict: no
blocker. It ran no tests and contacted no server.

- Its blocker on an earlier candidate (1881205: an answer from a
  run the signer does not accept was lost) is fixed.
- Two earlier suggestions were declined; it judged the stated
  reasons not wrong. The cutover script cannot prove its own
  integrity, so the procedure verifies every script against the
  approved commit first. The preflight does not exercise the
  reasoner; the procedure smokes it before activation.
- Should-fix, not changed: the review prompt says the trusted
  checks are the repository's pytest suite run offline, and the
  code does not enforce that. It describes the production host's
  configured check script, checked earlier, which matches.
  The prompt is a signer build input.
- Note, corrected in the release commit:
  REVIEW_PROTOCOL_V2_TRANSITION.md said a failed encryption
  records nothing. For an answer that was already invalid, its
  metadata is recorded. The SealFailed docstring in
  app/review_signer.py has the same imprecision and is
  unchanged, because it is a signer build input.

## Evidence boundaries

- The bundle rehearsal's ledger was a post-apply fixture; no
  release was applied.
- The bundle rehearsal and the activation drill used a stub
  reasoner; the live test used the real reasoner with synthetic
  packets only.
- amd64 was emulated; the founder's native build is not tested.
- Production keys, the production audit certificates, the live
  production policy, the production review path and reboot
  recovery were not tested.
- Source parity does not establish dependency security.
- Encrypted retention keeps claims: see
  REVIEW_PROTOCOL_V2_TRANSITION.md, Logging.
- This evidence is not an independent release approval.
