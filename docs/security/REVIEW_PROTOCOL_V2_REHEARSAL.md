# Review V2 coordinated cutover rehearsal

## Status of this evidence (2026-12-14)

Every section below rehearsed earlier signer source. None of
the recorded review_signer.py hashes matches the current one.

The reviewer schema now has no prose field. Each finding
gives an allowlisted reason code and a location that must
resolve in the diff, or the response is invalid and nothing
is signed; see REVIEW_PROTOCOL_V2_TRANSITION.md, Logging.
The signer-local claim redaction recorded below is removed.

The reviewer prompt and schema changed, so the prompt digest
changed. The live reasoner compatibility results below used
the previous schema and do not establish compatibility with
the current one.

Statements below that claims survive logging, or that
pattern-based redaction protects them, describe that earlier
source only. The image built from 3bcd2d25 contains that
source; it is not evidence for, and must not be activated
as, the current signer.

A rebuild from the current source, new founder-signed
provenance, a new rehearsal with
scripts/rehearse-review-signer.py and a live reasoner
compatibility test with the current schema are pending. No result
for the current source is recorded here.

## Historical rehearsals

Historical rehearsal in disposable Colima Linux.

- Completed log mtime: 2026-12-12T22:50:48.859181Z.
- Local time: 2026-12-13T01:50:48.859181+03:00.
- Original review: 2026-12-12T23:48:02.250185Z.

The recorded file timestamp predates the review. This rehearsal covered the original metadata-only signer. It is historical evidence, not acceptance of subsequent logging changes.

## Identity

    BASE=d8342f76a7b80e8fbebd6999e1b140acfd370d79
    SNAPSHOT=992c209bfb9f1de752e91b20dd094a7c76ce7ac6
    TREE=a4aabcc0bb18208f702b09715d0857752094e323
    IMAGE=sha256:d9bcd0f8ddb745d1e735cf0ad991d3ec0d4b02f5279715583202425c423ed818

Transcript SHA-256: 41b2c6daae98aac1dd92711e0dd4c827b5b03a6dc5e011ba11b52d2eb57ae35a

## Observed results

- V1 BASELINE BUNDLES: PASS
- REAL SYSTEMD FENCE: PASS
- INTERRUPTED MIXED STATE: PASS
- FORWARD RECOVERY: PASS
- EXACT BUNDLE SOURCE PARITY: PASS
- LEDGER PRESERVATION: PASS
- WRONG SIGNER BLOCKED: PASS
- LEGACY PACKET REFUSAL: PASS
- SIGNED V2 APPROVAL: PASS
- NONCE REPLAY REFUSAL: PASS
- SIGNED REJECTION ENFORCEMENT: PASS
- INVALID OUTPUT REFUSAL: PASS
- LOG CONFIDENTIALITY: PASS
- SIGNER INTEGRATION REHEARSAL: PASS
- COORDINATED ACCEPTANCE: PASS
- SCHEDULING RESTORATION: PASS
- BUNDLE REHEARSAL: PASS

## Reproduction tools

- scripts/verify-review-signer.py
- scripts/rehearse-review-signer.py
- scripts/rehearse-review-bundles.py

The signer ran from a verified linux/amd64 image.
The filesystem was read-only, external networking was disabled,
capabilities were dropped and disposable keys were used.

Real systemd units and the bundle installer were exercised.
An injected interruption between bundle switches was recovered.
Scheduling remained fenced until acceptance checks passed.

## Evidence boundaries

- The ledger was a post-apply fixture.
- The reasoner was simulated.
- The installed host path was mapped to the fixture.
- Other bundle integrity checks remained active.
- Systemd units were disposable fixtures.
- No production apply or signer replacement occurred.
- Reboot recovery was not tested.
- Source parity does not prove dependency security.
- The signer is outside the four-image manifest binding.
- Natural-language findings are intentionally not persisted.
- Fixed categories and changed-path indices remain.

Production cutover requires live identity, policy, image,
key, socket, reasoner and runtime acceptance checks.

This evidence is not an independent release approval.

## Updated audit-accountability rehearsal

This superseded the first rehearsal; it is itself superseded (see the status above).
All timestamps below are UTC.

    BASE=d8342f76a7b80e8fbebd6999e1b140acfd370d79
    SNAPSHOT=6079afb3778b728ad80b16c50fe2d4c29cf51310
    TREE=fd9acb2366e2024cf6d89baddd06d66cef3d19d0
    IMAGE=sha256:f54d81783304f7cb847cd5ee17916e22737c090e24adf953fed131c908c73f65
    STARTED_UTC=2026-12-13T00:39:46Z
    COMPLETED_UTC=2026-12-13T00:39:52Z

Transcript SHA-256: 51a6ecf89e4d0fd17a71d0d80a40d7265ede39de78cbf1b92504675de7f4beb9

### Observed acceptance checks

- V1 BASELINE BUNDLES: PASS
- REAL SYSTEMD FENCE: PASS
- INTERRUPTED MIXED STATE: PASS
- FORWARD RECOVERY: PASS
- EXACT BUNDLE SOURCE PARITY: PASS
- LEDGER PRESERVATION: PASS
- WRONG SIGNER BLOCKED: PASS
- LEGACY PACKET REFUSAL: PASS
- SIGNED V2 APPROVAL: PASS
- NONCE REPLAY REFUSAL: PASS
- SIGNED REJECTION ENFORCEMENT: PASS
- INVALID OUTPUT REFUSAL: PASS
- LOG CONFIDENTIALITY: PASS
- SIGNER INTEGRATION REHEARSAL: PASS
- COORDINATED ACCEPTANCE: PASS
- SCHEDULING RESTORATION: PASS
- BUNDLE REHEARSAL: PASS

### Verified image source hashes

- app/__init__.py: e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
- app/redact.py: 55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53
- app/release_gateway.py: 4aaed6cc0d9bc586a643358e52db4e5eba5b94b46a9370ea8edbf5762642ac50
- app/review_signer.py: a01e8987e4d60680a9fb9704e6c796a7933ba57a6acb9f7e47d7418ea04e2ed9

The updated integration rehearsal verifies that an ordinary
diagnostic claim and its line number survive logging while
the synthetic credential value does not.

Invalid responses remain metadata-only.
The signed attestation and release authorization contract
remain unchanged.

### Limits

- The reasoner was simulated.
- The ledger was a disposable post-apply fixture.
- Real systemd fixture units and bundle installation were exercised.
- No production deployment or signer replacement occurred.
- Reboot recovery was not tested.
- Pattern-based redaction cannot identify all arbitrary secrets.
- Private log isolation remains mandatory.
- Source parity does not establish dependency security.
- Production acceptance and independent approval remain mandatory.

### Rehearsal transcript

    pack	4b9dbe71dc9b58c6639409d037ffe7063e3b35c5
    V1 BASELINE BUNDLES: PASS
    REAL SYSTEMD FENCE: PASS
    INTERRUPTED MIXED STATE: PASS
    FORWARD RECOVERY: PASS
    EXACT BUNDLE SOURCE PARITY: PASS
    LEDGER PRESERVATION: PASS
    WRONG SIGNER BLOCKED: PASS
    {
      "architecture": "amd64",
      "container_executed": false,
      "files": {
        "app/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "app/redact.py": "55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53",
        "app/release_gateway.py": "4aaed6cc0d9bc586a643358e52db4e5eba5b94b46a9370ea8edbf5762642ac50",
        "app/review_signer.py": "a01e8987e4d60680a9fb9704e6c796a7933ba57a6acb9f7e47d7418ea04e2ed9"
      },
      "image_id": "sha256:f54d81783304f7cb847cd5ee17916e22737c090e24adf953fed131c908c73f65",
      "source_parity": true,
      "source_sha": "6079afb3778b728ad80b16c50fe2d4c29cf51310"
    }
    review-signer POST /review 400
    LEGACY PACKET REFUSAL: PASS
    review-signer POST /review 200
    SIGNED V2 APPROVAL: PASS
    review-signer POST /review 409
    NONCE REPLAY REFUSAL: PASS
    review-signer POST /review 200
    SIGNED REJECTION ENFORCEMENT: PASS
    review-signer POST /review 502
    INVALID OUTPUT REFUSAL: PASS
    LOG CONFIDENTIALITY: PASS
    SIGNER INTEGRATION REHEARSAL: PASS
    COORDINATED ACCEPTANCE: PASS
    SCHEDULING RESTORATION: PASS
    BUNDLE REHEARSAL: PASS

## Hardened signer image rehearsal

The signer Dockerfile now pins the selected Debian
package updates and removes installed pip.

All timestamps are UTC.

    SNAPSHOT=5551c3d63e5c721663eefb311e39fc83723432f4
    TREE=ca8fa0df814b1186a7db440e0b32bca2dd8a498d
    IMAGE=sha256:d046353b8a636e8c3ec9eea0025a6df30db504c663ffc2b7133bf46e03037da2
    STARTED=2026-12-13T10:47:43Z
    COMPLETED=2026-12-13T10:47:48Z

### Evidence hashes

- Image archive: ac705522930216bb9a6ce58c9011efeb64dfb16a70c167a8070dc85f1f18340b
- Vulnerability report: 8b880f554eca00bd607c7c6b4f7fe08a337737eaf07fa318d93a6528419c3a8d
- Package inventory: 570101219ef28e02a456326378b88a5ebb44dc7dafbcc6d1db761192bd50386e
- Rehearsal transcript: 275d8d983e93ce9c0d151399a184db98accc4eaf36eb34ca8d9b49eef2f325b6

### Vulnerability scan

Trivy 0.77.0, Debian 13.8, cached vulnerability database.

- CRITICAL: 1
- HIGH: 52
- MEDIUM: 77
- LOW: 94
- UNKNOWN: 16

- Total findings: 240.
- Findings with a reported fixed version: 0.
- No vulnerability suppression was applied.

These counts are scanner findings, not unique CVEs.
Remaining vulnerabilities are not declared resolved.
Production risk acceptance remains outstanding.

### Remaining critical and high findings

- HIGH | CVE-2026-76642 | bsdutils | 1:2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | bsdutils | 1:2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | bsdutils | 1:2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | bsdutils | 1:2.41.5-0+deb13u1
- HIGH | CVE-2026-54369 | libacl1 | 2.3.2-2+b1
- HIGH | CVE-2026-76642 | libblkid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | libblkid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | libblkid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | libblkid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-76642 | liblastlog2-2 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | liblastlog2-2 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | liblastlog2-2 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | liblastlog2-2 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-76642 | libmount1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | libmount1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | libmount1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | libmount1 | 2.41.5-0+deb13u1
- HIGH | CVE-2025-69720 | libncursesw6 | 6.5+20250216-2
- HIGH | CVE-2026-76642 | libsmartcols1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | libsmartcols1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | libsmartcols1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | libsmartcols1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-119373 | libsqlite3-0 | 3.46.1-7+deb13u2
- HIGH | CVE-2026-119374 | libsqlite3-0 | 3.46.1-7+deb13u2
- HIGH | CVE-2026-119379 | libsqlite3-0 | 3.46.1-7+deb13u2
- HIGH | CVE-2026-16742 | libsystemd0 | 257.13-1~deb13u1
- HIGH | CVE-2025-69720 | libtinfo6 | 6.5+20250216-2
- HIGH | CVE-2026-16742 | libudev1 | 257.13-1~deb13u1
- HIGH | CVE-2026-76642 | libuuid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | libuuid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | libuuid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | libuuid1 | 2.41.5-0+deb13u1
- HIGH | CVE-2026-76642 | login | 1:4.16.0-2+really2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | login | 1:4.16.0-2+really2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | login | 1:4.16.0-2+really2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | login | 1:4.16.0-2+really2.41.5-0+deb13u1
- HIGH | CVE-2026-76642 | mount | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | mount | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | mount | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | mount | 2.41.5-0+deb13u1
- HIGH | CVE-2025-69720 | ncurses-base | 6.5+20250216-2
- HIGH | CVE-2025-69720 | ncurses-bin | 6.5+20250216-2
- CRITICAL | CVE-2026-60002 | openssh-client | 1:10.0p1-7+deb13u4
- HIGH | CVE-2026-106553 | openssh-client | 1:10.0p1-7+deb13u4
- HIGH | CVE-2026-106555 | openssh-client | 1:10.0p1-7+deb13u4
- HIGH | CVE-2026-106583 | openssh-client | 1:10.0p1-7+deb13u4
- HIGH | CVE-2026-59999 | openssh-client | 1:10.0p1-7+deb13u4
- HIGH | CVE-2026-60000 | openssh-client | 1:10.0p1-7+deb13u4
- HIGH | CVE-2026-9538 | perl-base | 5.40.1-6+deb13u1
- HIGH | CVE-2026-76642 | util-linux | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78408 | util-linux | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78409 | util-linux | 2.41.5-0+deb13u1
- HIGH | CVE-2026-78410 | util-linux | 2.41.5-0+deb13u1

The selected signer uses local ssh-keygen signing
and verification, not remote SSH sessions.
CVE-2026-60002 concerns remote SSH client key re-exchange.
Reference: https://security-tracker.debian.org/tracker/CVE-2026-60002

This distinction does not establish blanket
non-exploitability of the remaining findings.

### Acceptance results

- V1 BASELINE BUNDLES: PASS
- REAL SYSTEMD FENCE: PASS
- INTERRUPTED MIXED STATE: PASS
- FORWARD RECOVERY: PASS
- EXACT BUNDLE SOURCE PARITY: PASS
- LEDGER PRESERVATION: PASS
- WRONG SIGNER BLOCKED: PASS
- LEGACY PACKET REFUSAL: PASS
- SIGNED V2 APPROVAL: PASS
- NONCE REPLAY REFUSAL: PASS
- SIGNED REJECTION ENFORCEMENT: PASS
- INVALID OUTPUT REFUSAL: PASS
- LOG CONFIDENTIALITY: PASS
- SIGNER INTEGRATION REHEARSAL: PASS
- COORDINATED ACCEPTANCE: PASS
- SCHEDULING RESTORATION: PASS
- BUNDLE REHEARSAL: PASS

The reasoner was simulated and the ledger was a fixture.
Production acceptance, live reasoner compatibility,
independent approval and residual risk authorization
are not established by this rehearsal.

### Transcript

    pack	2a45d297b70cd07200346aba06401b569d85860b
    V1 BASELINE BUNDLES: PASS
    REAL SYSTEMD FENCE: PASS
    INTERRUPTED MIXED STATE: PASS
    FORWARD RECOVERY: PASS
    EXACT BUNDLE SOURCE PARITY: PASS
    LEDGER PRESERVATION: PASS
    WRONG SIGNER BLOCKED: PASS
    {
      "architecture": "amd64",
      "container_executed": false,
      "files": {
        "app/__init__.py": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        "app/redact.py": "55982df58de65d2d7a203f40b4b6445f55204fb7f160bd1964ac825c63239a53",
        "app/release_gateway.py": "4aaed6cc0d9bc586a643358e52db4e5eba5b94b46a9370ea8edbf5762642ac50",
        "app/review_signer.py": "a01e8987e4d60680a9fb9704e6c796a7933ba57a6acb9f7e47d7418ea04e2ed9"
      },
      "image_id": "sha256:d046353b8a636e8c3ec9eea0025a6df30db504c663ffc2b7133bf46e03037da2",
      "source_parity": true,
      "source_sha": "5551c3d63e5c721663eefb311e39fc83723432f4"
    }
    review-signer POST /review 400
    LEGACY PACKET REFUSAL: PASS
    review-signer POST /review 200
    SIGNED V2 APPROVAL: PASS
    review-signer POST /review 409
    NONCE REPLAY REFUSAL: PASS
    review-signer POST /review 200
    SIGNED REJECTION ENFORCEMENT: PASS
    review-signer POST /review 502
    INVALID OUTPUT REFUSAL: PASS
    LOG CONFIDENTIALITY: PASS
    SIGNER INTEGRATION REHEARSAL: PASS
    COORDINATED ACCEPTANCE: PASS
    SCHEDULING RESTORATION: PASS
    BUNDLE REHEARSAL: PASS


## Trusted signer build and live reasoner evidence

This section records evidence collected on 2026-12-13
after the rejection of candidate 3bcd2d25.

### Final signer identity

    BUILD_SHA=3bcd2d25f868411619ea85baec57f9788fcd21da
    BUILD_TREE=19811cbf2470b66116c454d8e543bd848e3610ab
    IMAGE=sha256:7cccc72c168fb855552444faf72f4f0440154284d47e0835bfd85c5fddeb18bc

The founder-controlled native Linux AMD64 builder used
an isolated Git-derived build context, with directories
normalized to 0755 and source files to 0644.

An earlier build was rejected during runtime rehearsal
because restrictive source permissions prevented the
non-root signer from importing its Python modules.

The corrected build retains identical source contents.

### Artifact hashes

- BUILD_FINISHED_UTC: 973e861e6953d507f6e1d8696826fbf59d657af188244a5c2f8de42b624c4c9c
- BUILD_INPUTS.sha256: 24a48d63dc72003882c37464d6c3b491150ed2f5e9f8b0b08334c9448fb5ece3
- BUILD_STARTED_UTC: e6986e10fd811d893bb1b51d4a0255d5f3a59a25e6c86db9906d319b1a0198c3
- IMAGE_ID: 2ea76c187cf76d8d1862bbeb81790a3743d2eaec22a969c06e43302f41bea490
- PROVENANCE_ARTIFACTS.sha256: ac3f4e693aac5b6b2a3b4a35dc01960aeb303fa1b75e157f7d4d75cbcfd80acc
- SHA256SUMS: a57a4c87943060f5726735e637afb161a2f1a4ca36cdb3c0feb92d1e7a851c2f
- SOURCE_SHA: bacce8fa738982cf2936a94632ea300ca19e5e3bddcd00e63af0f470f333d9f9
- SOURCE_TREE: e521a50324521637117770af73aca93818589be5a3d4cad9fec9318031043ab0
- build.log: e61eca782d46bb812fb67085851401a42d5d8d17db75e8cfa0ca96b00a199e53
- docker-version.txt: 18880d11862dc8d7456fe797ee9259f829d38fb88ac90b665045d85ad7370427
- image-inspect.json: ac38552718bb990a0b4e4e2cb24c3555e35b6f02629be6b9e753642e13e76cc2
- native-smoke.log: b5d01872fd4a755f9cb0db761f7f6975d7e54fb563651a30a3433d49e4127ced
- review-signer.tar: 2d79915a5a246380802b5af238536144439ba76c28e28d3c3d994136c906e863
- scanner-version.txt: 64caed6718743218f50047f88bfcef86e1d8d489db7735b4962116830054a91f
- vulnerability-report.json: e9ea1fec575a5d03e93d9151adbd1a4f016fc461418afa02ea2f2178596ca246


### Native signer runtime

Observed at 2026-12-13T19:09:08Z:

- Non-root module import: PASS.
- Native Unix socket startup: PASS.
- Invalid request refusal: PASS (HTTP 400).
- Effective and bounding capabilities: zero.
- NoNewPrivs: 1.
- Memory limit: 256 MiB.
- Disposable test keys only.
- No production deployment or signer replacement.

The native test establishes startup, isolation and
invalid-request behavior. It is not a full live signed
release review or production cutover.

### Live reasoner compatibility

Observed synthetic transport tests against the transferred
candidate reasoner and egress image contents in isolated
Colima Linux on 2026-12-13:

- V1, 13:39:46 UTC: Codex AVAILABLE, exit 0,
  expected output matched.
- V2, 13:39:58 UTC: Codex AVAILABLE, exit 0,
  explicit gpt-6.1-terra and high effort,
  expected structured output matched.

The observations establish live transport and schema
compatibility for these synthetic requests.

Model and effort metadata reflect the requested CLI
configuration; they are not independent model attestation.
Production credentials and the production review path
were not tested.

The earlier simulated coordinated rehearsal remains
separate evidence.

### Provenance and activation enforcement

The new verifier binds the signer image, source inputs,
release commit and evidence artifacts to a founder
signature in a dedicated SSH signature namespace.

The verifier checks the archive configuration digest and
every uncompressed filesystem layer digest.

The cutover preflight checks the applied ledger SHA,
persistent systemd fence, exact bundle inventory,
trusted files and enrolled founder public key.

The activation wrapper runs verification before Docker
activation operations and checks the created container
before starting it.

42 focused regression tests passed, including negative
signature, layer, fence and activation cases.

These tests are not a real production activation of
the wrapper. Trusted host, builder and Docker daemon
integrity remain explicit assumptions.

### Final image vulnerability scan

- CRITICAL: 1
- HIGH: 52
- MEDIUM: 77
- LOW: 94
- UNKNOWN: 16
- Total findings: 240
- Findings with a reported fixed version: 0

No blanket non-exploitability claim is made.
The previous residual-risk analysis remains relevant,
but founder risk authorization must bind the final image
and its exact scan report.

Independent V1 approval, founder authorization,
production acceptance and the post-apply live reasoner
smoke remain mandatory.
