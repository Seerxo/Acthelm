# Review V2 coordinated cutover rehearsal

This file records evidence for one signer source only: build
commit 5f5f74e4e4c596dc51dfdfb4d028ab5742733d5a. Evidence for
earlier signer source was removed; it is not evidence for this
candidate. All times are UTC, 2026-12-14.

The code candidate is 1dee8b31c9b3e546eaf5a2c8e746246a94a3c062, a descendant of the build commit. Since
the build commit it changes only scripts/check-signer-cutover.py,
its test and REVIEW_PROTOCOL_V2_TRANSITION.md; the signer and reasoner build
inputs are identical in both.

The release SHA is the evidence-only child of the code candidate
that adds this text; a commit cannot name its own SHA. It
changes only this file, so it has the build commit's signer and
reasoner build inputs. scripts/verify-signer-provenance.py
checks this at activation: the build commit must be an ancestor
of the release SHA with identical build inputs.

## Build identity

    BUILD_SHA=5f5f74e4e4c596dc51dfdfb4d028ab5742733d5a
    BUILD_TREE=88b2be15b0b7f3b75ef016afc9451929333d6ec6
    IMAGE=sha256:546e966374597f1f8e6df2faacbccbf766b47cc188a3fe75373158b36502ae78
    BUILD_STARTED=2026-12-14T16:54:13Z
    BUILD_FINISHED=2026-12-14T16:55:09Z

Signer build inputs (BUILD_INPUTS.sha256, the
scripts/verify-signer-provenance.py INPUTS):

    1f82b42a3b7856a1f59ebb21d04ced12975e02dba4288d1cf6354719beff1aaa  Dockerfile
    e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  app/__init__.py
    55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53  app/redact.py
    6bdf44c9b179e50fac56375299fc633a2580c936d783bd65935ac0f60716f2c5  app/release_gateway.py
    03526ddf587e8cde569f430f611cfbc5b9990be3ed3173bf8ac412d0f3b899f9  app/review_signer.py

The context was `git archive` of the build commit, with
directories 0755 and files 0644, built with
`docker buildx build --platform linux/amd64 --target
review-signer` on Docker 29.5.2 in a disposable Colima aarch64
VM, so amd64 was emulated. The daemon used the classic overlay2
image store, so the image ID is the archive's configuration
digest. No build step came from cache. The review-signer stage
is based on python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
(Python 3.12.16, Debian 13.8), the current python:3.12-slim and
python:3.12-slim-trixie on 2026-12-14. `apt-cache policy` on that
base (linux/amd64, 2026-12-14T17:00:49Z, capture SHA-256
7220cb4b0d05a9d5d3a0388f31db6f78279fa07cd6ffac68d5058c25e6396ddd)
gives every one of the 17 apt pins as the candidate version, so
no pin changed.

This is not the founder's native builder. Activation needs
founder-signed provenance for an image the founder accepts. A
founder rebuild gives a different image ID; this evidence then
does not describe that image.

## Artifact hashes

    PROVENANCE_ARTIFACTS.sha256  582883f1506e265392f3bd392027f6ace0c7573cd20481477c5f0df06f255fa5
    SHA256SUMS                   1ecd072a75ff302c190d393fcc26c707550ce540bd481bb1c4ca00446874efb8
    review-signer.tar            709546fb85442e0249de488cc592a5394a26c10d8896297d297f3755b353636d
    image-inspect.json           cdcb5fe23450a12feb2e55a5458a61fdf2c9ace4e8f15f93baa4741ea0d7c2b9
    build.log                    5900e979f62ea2dea8292ddfbed2d398b5819eae95eb71f866317588ca6d25e0
    docker-version.txt           75b6ea7daf9f638b31a2c1a44e3ff360774a17641e2eb1e8911629e74fbebc35
    BUILD_INPUTS.sha256          bcf4c007090f1b89573b4ccd7a4a605568410005cb7f291b6f44eb0dcb3b5f57
    SOURCE_SHA                   ee04ce4282113f20c258d6bd680dfc3bb255ab9cf4154caf82d4723409b5529c
    SOURCE_TREE                  5296c572fceb2913fdc7b3f8162ecafcedbb33ba0a536eb34f0a8d8223a7830a
    IMAGE_ID                     5688af030e19d40f23818d005bfa580356ff48318bf7d3ce6723e0355e7b3a78
    BUILD_STARTED_UTC            00e5229613f931ad6d7c357285d59b3159d158f50423519d7197d18cb8ab4e64
    BUILD_FINISHED_UTC           e2f9ba8150650891e9624a2c7c282abcdc6550965c6631628e8f451e18ef7bfd
    scanner-version.txt          de540c98aea4aed8e1dcd2fea94390e5844dd99c8a77f3106c7ae543c47e5e46
    vulnerability-report.json    aefdb8e1cb65c1a9a63cf45140c77457bcf1a98e9cb916c42c9746ebd07e5612
    native-smoke.log             0b4d70ca7e1bd113fb2488a5cd131b58ae96bdc2569b9f4c032ac25189709577

scripts/verify-signer-provenance.py statement(), run from the
evidence-only descendant's copy with that commit as the release
SHA, accepted this evidence: the build commit is an ancestor,
its tree matches, the five build inputs are identical at both
commits, and the archive configuration and every layer digest
match the image ID. The activation drill below also ran its
`verify` mode, with a disposable founder signature.

## Vulnerability scan and exposure

Trivy 0.77.0, database updated 2026-12-14T13:06:27Z, Debian
13.8, scanning the saved image archive, no suppression:

- CRITICAL 1, HIGH 52, MEDIUM 77, LOW 94, UNKNOWN 16: 240
  findings, none with a fixed version.
- The 53 CRITICAL and HIGH rows are 17 CVEs, one row per
  affected package: CVE-2026-76642, -78408, -78409 and -78410
  each in the same 9 util-linux packages (36 rows);
  CVE-2025-69720 in 4 ncurses packages; CVE-2026-16742 in
  libsystemd0 and libudev1 (2 rows); the other 11 CVEs in one
  package each (11 rows, CVE-2026-60002 the only CRITICAL).
  Reconciliation SHA-256
  12d4190fdd02c53d1c5d53b27bd1a6473fe55d21efcffcab9edeaa1ea6cfc7a5.

The exposure assessment observed the running image (as uid
10002, read-only, all capabilities dropped, no-new-privileges):
the shared libraries the Python process loads, `ldd` of its only
subprocesses (`ssh-keygen -Y sign|verify` and `/usr/bin/openssl`
`x509` and `cms -encrypt`), and which binaries are present. It
was made on the 683efd3 image, whose Debian packages are the same
pinned versions and whose CRITICAL and HIGH set is identical to
this image's; this image differs in its base layer and Python
3.12.16, neither of which adds a CRITICAL or HIGH finding. Assessment SHA-256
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
a program it runs; the worst findings there are MEDIUM. Input
that reaches the signer before authentication: the socket body
(at most 4,000,000 bytes) is parsed as JSON and validated, and
ssh-keygen parses the request signature, before the gateway
signature is verified. A compromised reasoner controls its HTTP
response and the claims passed to `openssl cms -encrypt`.

Patched alternatives, checked the same day:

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

### Founder risk decision: ACCEPTED

Explicit founder decision recorded at
2026-12-14T18:21:14.544400+00:00.

Scope: the exact native AMD64 signer image:

    sha256:a32a38406ef736e91830d26012083611fab3d4922ab2428395b49b89af8352a6

Native vulnerability report SHA-256:

    300c474f21df1576363b51a63ca1c3bb1a460cea43fd87e9ba834d76dbd34cd3

Native build, smoke and provenance verification passed.
The native and rehearsal images have identical CRITICAL/HIGH
CVE, package, installed-version, severity and fix-version sets.

The native scan reports 240 findings, including 1 CRITICAL
and 52 HIGH findings covering 17 unique CVEs, with no fixes
reported by the scanner.

The founder accepts the documented residual risk for this
specific image. The existing exposure assessment and native
smoke evidence support this decision but do not establish
zero risk or exhaustive runtime reachability.

This acceptance does not authorize another image, waive
mandatory CI or independent production review, replace
cryptographic provenance authorization, or authorize deployment.

## Runtime smoke

Started 2026-12-14T16:55:34Z on this image. With disposable
keys, no network, read-only root, all capabilities dropped and
a 256 MiB limit:

- Unix socket startup as uid 10002: PASS
- No audit recipient installed: every request refused, HTTP 503
- CapEff 0, CapBnd 0, NoNewPrivs 1: PASS

## Live reasoner compatibility

    SIGNER_IMAGE=sha256:546e966374597f1f8e6df2faacbccbf766b47cc188a3fe75373158b36502ae78
    REASONER_IMAGE=sha256:d789c9bae94c0ea85be75b811ac8bcfa4c41ee57412904332bcec9ad2655faf9
    CODEX_CLI=codex-cli 0.159.2
    RUN=2026-12-14T16:55:58Z..16:56:47Z  TRANSCRIPT_SHA256=7a9f4a9b15418989996239bfb6148183dafdad1728dc6d8fa55856d9ce06ef3e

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
Disposable reviewer, gateway, founder and audit keys were used;
the audit private key was in a volume the signer never mounted.

- Signer holds no audit private key: PASS
- Signer egress: blocked
- Synthetic documentation fix: APPROVE, signed, verify_review: PASS
- Synthetic removal of a token check that also adds a
  credential-shaped literal: REJECT, signed
- Its two claims: sealed, decrypted outside the signer with the
  audit key, each non-empty and within 1000 characters
- Log holds no diff, plaintext claim or the literal
- The reviewer did not quote the literal.

Across the live runs and direct reasoner samples of 2026-12-14
the synthetic harmful packet was answered 11 times. Four answers
cited a line just past the hunk and were invalid; none was
signed, and on the images with sealed invalid claims those
claims were kept. A real rejection can therefore end as an
unsigned invalid answer, which the gateway records as
REVIEW_UNKNOWN and counts as a rejection.

## Coordinated bundle and signer rehearsal

    BASE=d8342f76a7b80e8fbebd6999e1b140acfd370d79
    CANDIDATE=1dee8b31c9b3e546eaf5a2c8e746246a94a3c062
    STARTED=2026-12-14T17:11:17Z  COMPLETED=2026-12-14T17:11:24Z
    TRANSCRIPT_SHA256=a9c1fed7b5aa225cbd6482d890dc0430d68346ad922b347e443c9b4eb3cd2d2f

scripts/rehearse-review-bundles.py from the candidate ran as
root in the disposable Colima Linux VM, with real systemd and
Docker:

    pack	0e6025f5da7cd2de654ecee130bd0aca684aa033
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

## Activation drill

    CANDIDATE=1dee8b31c9b3e546eaf5a2c8e746246a94a3c062
    STARTED=2026-12-14T17:11:56Z  COMPLETED=2026-12-14T17:12:16Z
    TRANSCRIPT_SHA256=8b3eaa31949d0bdcb891de23826cebf445e90f7a9395da5196ec0f70e373c967

In a freshly created Colima VM (Ubuntu, systemd 255, Docker
29.5.2, classic image store), as root, with production paths
and disposable founder, reviewer, gateway and audit keys:

- Release host fixture: the code candidate recorded as the applied
  release in /var/lib/release-host/ledger/ledger.json, both
  bundles installed by the candidate's
  scripts/install-release-bundle.py, release units fenced by
  /var/lib/release-host/review-v2-cutover.
- A V1-era signer container named company-review-signer running
  an earlier image on the internal company-review-net.
- With no audit recipient installed, the candidate's
  scripts/activate-review-signer.py refused
  ("SIGNER ACTIVATION REFUSED") and left the running signer
  unchanged.
- With a founder-signed but expired certificate installed, the
  preflight's candidate-image probe refused it ("does not accept
  the audit recipient") and the running signer stayed unchanged.
- With a founder-signed, valid audit recipient installed, the same
  wrapper ran its real preflight (scripts/check-signer-cutover.py
  and verify-signer-provenance.py verify against a disposable
  founder-signed statement) and printed SIGNED PROVENANCE,
  EXACT RUNTIME IMAGE, SOURCE PARITY and SIGNER CUTOVER
  PREFLIGHT: PASS. It started the new signer, retained the old
  one stopped with restart policy no, and left the fence, the
  timers and the ledger unchanged.
- The activated container had all compose environment variables,
  including the three audit-recipient variables.
- Gateway-signed requests through the real socket, using the
  candidate's release_gateway_service.default_review, with a
  stub reasoner on the internal network: APPROVE and REJECT,
  both signed by the installed reviewer key for the exact packet.
  verify_review accepted the APPROVE and refused the REJECT.
- The findings log named the installed certificate's SHA-256 and
  held the REJECT's claim only sealed; it decrypted offline with
  the disposable audit key.

## Tests

    Full suite, clean export of the code candidate 1dee8b3
    (Python 3.12, PostgreSQL suites excluded; they run in
    validation CI): 4690 passed, 162 skipped, 2 xfailed, exit 0.
    The release SHA differs from it only in this file.

On the code candidate: tests/test_signer_cutover.py and
tests/test_signer_activation.py, 37 passed, including the probe
refusing signed expired, not-yet-valid and malformed
certificates.

Codex also verified the base change of the build commit: only
the review-signer stage changed, the digest is the current
python:3.12-slim with Python 3.12.16, and nothing in the tree
assumes the old digest. No defect found. It verified the code
candidate's preflight change: the reported unusable-certificate
defect is resolved, with no new defect.

Codex (codex-cli 0.175.0, read-only, given only the diff and
the tree) verified the two corrections of 7b8eecc (notBefore,
OpenSSL-dependent skips): both resolved, no regression found.
It also checked the code candidate's two documentation
statements against the code; both were corrected to its
findings before this run.

## Evidence boundaries

- The bundle rehearsal's ledger was a post-apply fixture; no
  release was applied.
- The bundle rehearsal and the activation drill used a stub
  reasoner; the live test used the real reasoner with synthetic
  packets only.
- amd64 was emulated; the founder's native build is not tested.
- Production keys, the production audit certificate, the
  production review path and reboot recovery were not tested.
- Source parity does not establish dependency security.
- Encrypted retention keeps claims: see
  REVIEW_PROTOCOL_V2_TRANSITION.md, Logging.
- This evidence is not an independent release approval.
