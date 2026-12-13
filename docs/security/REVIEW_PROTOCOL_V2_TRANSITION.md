# Review protocol V1 to V2 transition

## Authority and baseline

The transition is a normal independently reviewed,
founder-authorized release under the installed V1 verifier.

No rejected candidate may be retried. No review bypass,
policy downgrade, signature substitution or ledger rewrite
is permitted.

Production observation on 2026-12-12:

- Applied sequence: 15
- Applied SHA: d8342f76a7b80e8fbebd6999e1b140acfd370d79
- Signed policy version: 6
- Enrolled reviewer: codex
- Coder: claude
- Installed review protocol: V1
- Pending release: none

These are observations, not replacement policy evidence.
The signed live policy remains authoritative.

The reviewer identity is unchanged on this deployment.
Do not rotate or replace its enrolled key merely to upgrade
the protocol.

## Compatibility contract

| Gateway | Signer | Expected |
|---------|--------|----------|
| V1 | V1 | Existing V1 contract |
| V1 | V2 | Refuse incompatible packet |
| V2 | V1 | Refuse incompatible packet |
| V2 | V2 | Strict V2 contract |

V2 verification never accepts V1 attestations.
The new reasoner retains the legacy request interface.

V2 requires the exact configured model and reasoning effort,
authenticated gateway requests, fresh nonces, packet binding,
independent reviewer enrollment and valid signed attestations.

## Founder-controlled cutover

1. Verify the exact candidate, CI evidence, signed policy,
   current ledger, empty queues and healthy baseline.
2. Build the candidate signer from a clean source export.
   Record its immutable image ID, architecture and source
   hashes. Preserve the currently installed signer image.
3. Obtain a normal independent V1 approval and founder
   authorization for the exact transition candidate.
4. Establish a persistent release scheduling fence.
   Drain release processes. Permit only the explicit
   founder-authorized apply of the transition.
5. Apply through the installed V1 host. Verify the ledger,
   applied SHA and runtime identity.
6. Keep release execution fenced. Verify the new reasoner's
   legacy request compatibility and explicit model/effort
   support using a harmless non-review smoke request.
7. Install the applied host and gateway bundles through
   scripts/install-release-bundle.py install FULL_SHA.
8. Recreate only the signer from the verified image.
   Preserve the enrolled key, requester key, private state,
   socket directory, dedicated user and security isolation.
9. Verify both bundle inventories, signer image identity,
   socket permissions, network isolation and key enrollment.
10. Remove the maintenance fence only after all components
    are verified. Subsequent releases use V2 exclusively.

No release review runs during a mixed-protocol state.

The signer is not part of the existing four-image manifest
binding. Its exact image identity must be verified separately
by the founder. Do not claim otherwise.

## Interrupted transition

Keep the persistent release fence active across restarts.

Before apply, the existing V1 installation remains authoritative.

After apply, the new ledger SHA remains authoritative.
Recovery proceeds forward to the exact applied SHA.

If installation stops between bundle switches, inspect both
bundle inventories and incomplete installer links. Resume the
official installer only when its preconditions hold.

Never delete unexplained temporary links, edit ledger state,
restore an older verifier as a bypass, or restart scheduling
to test whether a partial installation happens to work.

If signer recreation fails, retain the image and state evidence.
Repair the installation and verify the exact approved signer
before permitting another release.

An incompatible packet or attestation must fail closed.

## Logging

Invalid reviewer responses retain fixed diagnostics and
packet metadata only.

Valid findings retain fixed categories, changed-path
indices, line numbers and bounded redacted claims.
Unknown paths are represented by null indices.

The signer scans each complete claim before truncation.
Scanner errors and oversized claims produce fixed
placeholders. The total finding count and truncation
indicator make omitted findings explicit.

The redaction implementation is visible in review_signer.py.
It recognizes supported credential patterns and assignments,
including supported split credentials, key material and JWTs.

Pattern-based redaction cannot identify every arbitrary
secret. The audit log therefore remains private, owner-only,
and must never be exposed through public interfaces.

The raw prompt, diff and response envelope are not retained
in this log. Audit findings remain diagnostic and do not
authorize a release.

The existing signed attestation contract is unchanged.
A valid verdict must be recorded before signing.

## Acceptance boundary

Unit tests establish protocol rejection and signature behavior.
They do not establish successful production installation.

A disposable cutover rehearsal, interrupted-install recovery,
actual reasoner smoke and final runtime identity checks remain
required before declaring the transition complete.

## Persistent maintenance fence

Before the founder-authorized transition apply, install
root-owned persistent systemd drop-ins for all four units:

- release-host.service
- release-host.timer
- release-gateway.service
- release-gateway.timer

Each drop-in uses the following condition:

    [Unit]
    ConditionPathExists=!/var/lib/release-host/review-v2-cutover

The marker is persistent, root-owned and created before
stopping and draining the release units.

Reload systemd and verify that all four units are inactive
and that the condition is loaded. Existing drop-ins must
not be overwritten.

Only the founder may invoke the installed host directly
to apply the already reviewed and signed transition.

Direct invocation remains subject to all normal release
verification and locking requirements.

The fence remains active throughout bundle installation,
signer replacement, reasoner smoke and identity verification.

A reboot or interrupted installation does not authorize
removing the marker.

Remove only the transition marker and its dedicated drop-ins
after successful acceptance. Restore the previously recorded
scheduling state; do not automatically enable new timers.

This fence governs systemd scheduling. It is not a security
boundary against root and does not replace founder-controlled
serialization of manual release commands.
