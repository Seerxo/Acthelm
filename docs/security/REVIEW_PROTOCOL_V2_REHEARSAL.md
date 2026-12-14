# Review V2 coordinated cutover rehearsal

This file records evidence for one signer source only: the
build commit named below. Evidence for earlier signer source
was removed; it is not evidence for this candidate.

## Status

No evidence is recorded in this commit. The build commit is
this file's own commit. Its build, scan, signer rehearsal,
bundle rehearsal and live reasoner compatibility results are
recorded by an evidence-only descendant that changes only
this file. scripts/verify-signer-provenance.py accepts a
build commit that is an ancestor of the release commit with
identical signer build inputs (Dockerfile, app/__init__.py,
app/redact.py, app/release_gateway.py, app/review_signer.py).
