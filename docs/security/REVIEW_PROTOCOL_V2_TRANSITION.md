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

The reviewer identity is unchanged on this deployment: the
policy enrolls codex. The source at d8342f76 still names
claude and claude-reviewer; this release makes it match. The
activation preflight proves, before the old signer is
stopped, that the new signer's key is the one the signed
policy enrolls for the identity it signs as.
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
   Install the founder-signed audit recipients first (see
   Founder audit key procedure); without it the V2 signer
   answers 503 and signs nothing.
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

Invalid reviewer responses are never signed. Their records
keep fixed diagnostics and packet metadata in plaintext and
the reviewer's exact structured answer sealed as below.
In the live test of 2026-12-14 the reviewer sometimes cited
the line just past a hunk; such an answer is invalid and
unsigned, and its reasons, with the path, line and reason
code it cited, are kept this way.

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

### Who can read what

V1 wrote a valid verdict's findings in plaintext to a 0600
log owned by uid 10002, so whoever has root on the host could
read them. V1 recorded invalid answers nowhere.

Two requirements conflict in plaintext. Operators must be able
to read why a release was rejected; and a claim can quote a
secret in a format no pattern recognizes, so no plaintext
form of a claim, redacted or not, is safe at rest.

Founder decision, 2026-12-15: the reviewer's answers, except
an approval, which has no finding, are encrypted to the
founder and at least one operator, each with a separate key
the founder enrolls. This changes V1's access:

| Reader | Before (V1) | Now |
|---|---|---|
| Root on the host, no enrolled key | valid verdicts' findings | verdict, kinds, reason codes, locations, lines, counts |
| Enrolled operator | the same, through root | every exact answer, invalid ones too, offline |
| Founder | the same, through root | every exact answer, invalid ones too, offline |

An operator still needs a copy of the log, which only root can
give. The signer refuses to run with fewer than two different
public keys enrolled. It checks keys, not people or roles: a
list with two operators and no founder key would pass. That
the founder and an operator each hold one of the keys rests
on the founder signing the exact list. Where one person is
both, the second key is held separately and is also the
backup for the first.

### Encrypted answer retention

Plaintext in the findings log: verdict, finding kinds,
reason codes, changed-path indices, lines, counts, base,
sha, nonce, fingerprint, packet digest and model.

An approval's whole answer is its verdict, the fingerprint
and an empty findings list (release_gateway.valid_review_output
accepts nothing else), so the plaintext metadata already holds
all of it and nothing is sealed.

Any other structured answer is kept exactly as given, but
only as finding_claims_cms: one OpenSSL CMS
AuthEnvelopedData (AES-256-GCM, RFC 5083) that each enrolled
key opens alone. app/review_signer.seal_answer runs the
image's pinned /usr/bin/openssl; there is no local
cryptography. Each entry names audit_recipient_sha256, the
SHA-256 of the exact recipients file used.

Plaintext metadata lists at most the first 50 findings
(MAX_FINDINGS); finding_count and findings_truncated record
any excess. The sealed answer is never cut: a signed
rejection keeps every reason. A reasoner response over
1,000,000 bytes (MAX_ANSWER) is no answer: nothing is signed
or recorded, as when the reasoner cannot be reached.

A finding must name a path diff_paths resolves. A file whose
name Git had to quote in the diff header (unusual characters)
resolves to no path, so a finding citing it makes the answer
invalid: it is not signed, and the gateway records
REVIEW_UNKNOWN and counts it as a rejection. Its claim,
location and reason code are sealed into the log like any
invalid answer's. If sealing an invalid answer fails, its
content is lost but its metadata is still recorded, marked
answer_not_sealed; if the write itself fails, the signer's
502 answer says so. Such a release is never approved by that
answer.

The signer uses the recipients file only if the founder SSH
key signed its exact bytes in the namespace
acthelm-review-audit-recipient-v1, it holds nothing but
certificates, for at least two different keys, and OpenSSL
parses every one and each is valid now. Every certificate is
checked and passed to OpenSSL on its own: given a whole file,
OpenSSL silently uses only the first. Anything missing,
unsigned, wrongly signed, added, substituted, expired,
not-yet-valid or unparseable answers 503 before the model is
asked. The file is checked again when the record is written.
A failed encryption, including one unusable certificate,
signs nothing and records no accepted review. An answer that
was already invalid still leaves its metadata, marked
answer_not_sealed. Plaintext claims and raw responses are
never written.

The signer holds no decryption key. Each audit private key
stays with its holder, off the server.

### What encryption does and does not do

Encrypted retention is still retention. Every sealed answer
(any but an approval), and anything sensitive it quotes, is
kept for as long as the log is, and is readable by whoever
holds any one recipient's private key, now or later. Each enrolled key is one more key
whose compromise exposes everything sealed to it; the other
keys still read everything if one is lost. Removing a
recipient stops future answers only: what was sealed to that
key stays readable with it.

Encryption protects sealed answers at rest: on the host, in
backups and from root without the private key. Root still
reads the plaintext metadata, so every approval. It does not
protect plaintext from a compromised signer or reasoner
runtime: claims exist in memory, in the reasoner's run and
in the signer process before they are sealed.

Encryption does not stop the reviewer quoting a secret. The
prompt asks it not to copy values; that is an instruction,
not a guarantee.

The signer checks the founder signature against the
founder.pub installed beside the certificate. The cutover
preflight (scripts/check-signer-cutover.py) anchors it:
before activation, founder.pub must equal the release
host's own founder key, and the recipients file's signature
must verify against that key. Root, who installs both,
remains trusted, as for every other signer key. After the
image is verified, the preflight also runs the candidate
signer image, offline and isolated, on the installed files:
its own audit_recipient must accept the file and its
seal_answer must encrypt to it. A signed file with fewer than
two keys, or with any certificate that is expired, not yet
valid, unparseable or unusable for encryption, stops
activation before the working signer is replaced.

CMS gives confidentiality and tamper detection, not origin
authentication: anyone with the public certificates can make
a valid envelope. The log's integrity still rests on its
owner-only permissions. CMS recipient identifiers are not
covered by the GCM tag; changing them can only prevent
decryption.

Deleting retained claims is an operational decision: a
retention period, log rotation or destroying the audit key.
None is automated here.

### Founder audit key procedure

The founder and each operator, on their own machine, never on
the server, make their own key and keep it there. This needs
OpenSSL 3 or later (check with openssl version; the openssl
macOS ships is LibreSSL and cannot open the records). NAME is
the role and date, for example operator-2026-12, and must be
new each time: openssl overwrites an existing key file.

    umask 077
    openssl genpkey -algorithm EC \
        -pkeyopt ec_paramgen_curve:P-256 -out NAME.key
    openssl req -new -x509 -key NAME.key -days 730 \
        -subj "/CN=acthelm-review-audit-NAME" -out NAME.pem

Operators give the founder only their NAME.pem. The founder
confirms each one's fingerprint with its holder over another
channel (openssl x509 -noout -fingerprint -sha256 -in
NAME.pem), joins the certificates and signs the exact file:

    cat FOUNDER_NAME.pem OPERATOR_NAME.pem \
        > audit-recipient.pem
    ssh-keygen -Y sign -f FOUNDER_SSH_KEY \
        -n acthelm-review-audit-recipient-v1 audit-recipient.pem

Install audit-recipient.pem, audit-recipient.pem.sig and the
founder SSH public key (founder.pub) in /etc/review-signer,
readable by uid 10002. Never copy a NAME.key to the server.

To add or remove a recipient, or before a certificate expires,
join and sign a new file the same way. Earlier records open
only with the earlier key: keep it for as long as the records
are kept. If a new file is unusable the signer answers 503 and reviews nothing.

### Operator inspection

Copy the log off the server, then on the operator's machine:

    python3 scripts/read-review-findings.py \
        findings.jsonl NAME.key

It prints each record with the reviewer's exact answer, for
rejections and invalid answers alike, and exits 1 if a record
cannot be opened with this key or was altered.

The script passes openssl the key alone. With -recip, openssl
picks one entry by the certificate's issuer and serial number,
and reports a failure if two enrolled certificates share both.

If another tool is used, never consume decrypted bytes before
OpenSSL exits successfully: some versions emit unauthenticated
plaintext before reporting a failed authentication tag.

No production audit key is enrolled by this change.

### Against the earlier rejections

- Regex redaction, and the redacted operator copy of b576668
  (rejected): no plaintext form of a claim is written, so
  nothing depends on recognising a secret.
- Blanket withholding (rejected): answers are kept exactly.
- Broad reason codes (rejected): codes and locations remain,
  and the exact answer gives the concrete reason.
- Plaintext provenance filtering (7ea80db, withdrawn): it let
  values copied from the diff persist in plaintext.
- Founder-only encryption (b7905ed, rejected): enrolled
  operators read every answer, invalid ones included.

Compared with V1, an APPROVE with findings and a REJECT
without any are now invalid. V2 adds the model and effort fields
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

A new signer's nonce store refuses every review for
`rg.SIGNER_NOT_READY_MAX_S` after it is created (503, reason
`rg.SIGNER_NOT_READY`). When scheduling resumes inside that
window, the gateway waits on that exact refusal without
counting an attempt, for at most that window per commit
(RELEASE_GATEWAY.md, "Signer readiness"); any other refusal
still counts toward `MAX_ATTEMPTS`. So resuming scheduling
early cannot exhaust a candidate's attempts.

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

    /usr/bin/python3 -I -B activate-review-signer.py \
        --sha FULL_APPLIED_SHA \
        --image IMMUTABLE_IMAGE_ID \
        --evidence TRUSTED_EVIDENCE_DIRECTORY \
        --statement FOUNDER_SIGNED_STATEMENT \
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
