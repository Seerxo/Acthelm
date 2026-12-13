# Review V2 coordinated cutover rehearsal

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

This supersedes the historical metadata-only signer rehearsal.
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
