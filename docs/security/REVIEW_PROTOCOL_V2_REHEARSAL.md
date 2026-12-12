# Review V2 coordinated cutover rehearsal

Executed on 2026-12-13 in disposable Colima Linux.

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
