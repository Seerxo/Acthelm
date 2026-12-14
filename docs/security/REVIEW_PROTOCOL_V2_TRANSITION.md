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
2. Build the candidate signer on the trusted founder-controlled
   builder using a clean Git-derived context with normalized
   source permissions. Verify native non-root startup and
   retain exact build, image, scan and runtime evidence.
   Preserve the currently installed signer image.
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
8. Activate only through the founder-controlled
   scripts/activate-review-signer.py procedure described
   below. Unsigned provenance or failed preflight forbids
   activation. Preserve the enrolled keys, private state,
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

Each finding has exactly kind, reason_code, path, line and
claim (RELEASE_REVIEW_SCHEMA). release_gateway.
valid_review_output requires a reason code allowlisted for
the kind, a location that resolves in the reviewed diff
(a changed path, line 0 or a line inside one of its hunks;
only INSUFFICIENT_CONTEXT may give "" with line 0) and a
non-empty claim of at most MAX_CLAIM_CHARS (1000).
Otherwise the response is invalid, logged as
invalid_review_output, and nothing is signed.

The prompt asks the reviewer to state the concrete problem
and its evidence, to name code by the diff's own identifiers
and paths and lines by number, and never to copy a value,
string literal, credential or secret from the packet.

### What a claim may persist

The signer logs each claim as release_gateway.
persistable_claim leaves it. The rule is provenance, not
secret recognition:

1. Characters outside printable ASCII become "?".
2. app/redact masks credential shapes (keys, tokens, JWTs,
   credential assignments), so a secret carried by the diff
   is not rebuilt from its own surviving words.
3. Every remaining alphanumeric token survives only if it is
   a word of CLAIM_VOCABULARY (fixed in
   release_gateway.py), a number of at most six digits, or
   a name-shaped token of the reviewed diff: letters only,
   or at most 8 characters if it holds a digit; at most 40
   characters and three camelCase humps. Anything else
   becomes "[?]".

Invariant: every persisted word is in reviewed code (the
vocabulary) or already in the reviewed commits, which the
entry names by base and sha. The log adds no plaintext that
the reviewed commits do not already hold.

### Against the three earlier rejections

- Regex redaction alone (rejected): an unrecognised secret
  shape is masked by default, because survival requires
  membership; the redact pass is a second layer only.
- Blanket withholding (rejected): ordinary reasoning,
  identifiers, paths and line numbers persist verbatim.
- Broad reason codes only (rejected): the code and resolved
  location remain, and the claim gives the concrete why.

### Residual risk

- An all-letter, name-shaped value that the reviewed diff
  itself contains can survive (tested). It is already in
  the reviewed commits.
- Meaning encoded through word choice is not plaintext and
  is not prevented.
- A vocabulary word outside the diff is the only new text;
  masking can drop a word the reviewer needed.

The audit log remains private, owner-only (0600) and
diagnostic. It never authorizes a release. Finding counts
and truncation indicators remain. The raw prompt, diff and
response envelope are not retained.

Compared with V1, V2 adds the model and effort fields
to the signed attestation. The verifier requires version 2,
the exact V2 field set, and the configured model and effort.
V1 attestations are refused by the V2 verifier.

The claim correction does not change the V2 attestation
fields or verify_review. The reviewer prompt changed, so
REVIEW_PROMPT_SHA256 changed: an attestation made under an
earlier prompt is refused as "review used other
instructions". A valid verdict must be recorded before
signing.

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


## Mandatory signed signer provenance

After independent V1 approval, and before signer activation,
the founder must authorize the exact final release SHA,
immutable signer image and evidence using the separate
acthelm-signer-provenance-v1 signature namespace.

The provenance signature is not a release approval and
does not replace the normal founder release manifest.

Use a root-owned, private evidence directory and scripts
exported directly from the approved Git commit into a
trusted root-controlled directory. Verify script contents
against that commit before executing them as root.

The trusted public key is the founder key configured by
the installed release host, not a key supplied by the
candidate or evidence producer.

Invoke the activation wrapper only after the approved
release is applied, both bundles are installed and the
persistent release fence is active:

    /usr/bin/python3 -I -B activate-review-signer.py \\
        --sha FULL_APPLIED_SHA \\
        --image IMMUTABLE_IMAGE_ID \\
        --evidence TRUSTED_EVIDENCE_DIRECTORY \\
        --statement FOUNDER_SIGNED_STATEMENT \\
        --signature FOUNDER_SIGNATURE

A verification failure forbids signer activation.
Do not substitute a manual Docker or Compose recreation.

The wrapper retains the previous signer container stopped
and disables automatic restart during transition.
Do not restart the old V1 signer after the V2 ledger apply.

This is a founder-controlled operational gate, not a
security boundary against a malicious root or Docker
administrator.

On any interruption retain the fence and inspect the
actual containers, ledger and evidence. Do not remove
the previous container, regenerate enrolled keys or
automatically roll back the ledger.

After activation verify socket access, enrolled public
keys, actual image identity, runtime isolation, bundle
integrity and live reasoner compatibility.

Only after complete acceptance may the founder restore
the intended signer restart policy and release scheduling.

Future maintenance must preserve the separately authorized
signer image. Unverified Compose replacement is forbidden.
