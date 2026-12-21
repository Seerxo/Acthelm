# Historical V1 audit compatibility

Status: this release adds only the offline tools, `scripts/audit_boundary.py` and
`scripts/read-review-findings.py`, with their tests. Nothing in production runs them: the
release host, the gateway and the installed V1 signer are unchanged. The signer activation
that captures the boundary described below is delivered by a later release; until then
these tools only read copies of logs, off the server.

## Security contract

Historical V1 records are preserved byte-for-byte.
They are not rewritten into V2 records.

The offline reader accepts V1 records only inside a
founder-authenticated historical prefix.

The boundary binds the prefix length, SHA-256 digest,
record count, release SHA, signer image ID and previous
container ID.

Records outside that prefix remain subject to V2
sealed-answer requirements.

## Activation

The old signer must be stopped with restart disabled.
The legacy nonce fence must complete successfully.

Before starting the replacement signer, activation
captures the historical audit prefix and publishes
the transition statement without replacing existing
evidence.

The source log and its parent directory are synced
before boundary publication.

The transition statement is stored at:

    /var/lib/release-host/audit-v1-prefix.json

The cutover script directory must include audit_boundary.py
from the exact approved release.

## Founder authorization

Transfer the transition statement through a trusted
administrative channel.

Independently verify the release SHA, signer image ID,
previous container ID and historical prefix evidence.

Sign the exact canonical statement using the trusted
founder key and the SSH signature namespace:

    acthelm-v1-audit-boundary

Keep the private founder key outside production.

## Offline inspection

Use OpenSSL 3 or later and the reader from the
approved release.

Supply the audit log, audit decryption key, boundary
statement, boundary signature, independently trusted
founder public key, release SHA, image ID and previous
container ID.

The expected transition identity must come from
independently trusted deployment evidence, not solely
from the statement being verified.

Without boundary authentication, the reader accepts
only V2 records.

What the reader authenticates: only founder-signed data (the
V1 boundary and audit recovery records). Every other record
in a copied log is checked for consistency, not origin: a
sealed answer can be produced by anyone holding a recipient
certificate, and nothing in the log authenticates an
approval. Compare approvals with the gateway ledger's signed
attestations, and copy the log over a trusted channel.

Historical records are labelled V1_LEGACY_UNSEALED.
Their findings are shown in plaintext, exactly as the V1
signer wrote them (never redacted; the reader does not limit
their size and reads the whole log copy into memory), so
treat them as possibly sensitive. They have no recoverable
sealed answer.

## Interrupted activation

If capture, publication, fsync or subsequent activation
fails, do not automatically regenerate the boundary.

Keep release scheduling fenced.

Preserve the existing boundary, audit log, container
identities and deployment evidence.

Founder reconciliation must establish the exact
transition state before authorizing forward recovery.

Never delete or overwrite a boundary merely to make
activation succeed.

## Limitations

The boundary authenticates the historical prefix,
not the complete subsequent V2 audit history.

It does not prove the absence of historical deletion
or modification before capture.

The design assumes trusted host administration,
persistent storage and exclusive writer control.

Legacy findings may contain sensitive information.
Keep logs and decrypted output confidential.

Fault-injection tests simulate I/O failures; they do
not constitute physical power-loss testing.
