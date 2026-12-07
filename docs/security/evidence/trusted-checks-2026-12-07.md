# Trusted checks image remediation

## Cause

The previous trusted checks image lacked OpenSSH client tools.
Release candidate 31a33e7 failed with 48 fixture setup errors.

## Founder-approved image transition

Previous image:
sha256:c6aac59c3512c0d1cd25e2844f770120b0d440e39f3fb52cb36d8268531c26c9

New image:
sha256:496da80fc151c5ff75fac7f0c79499a302703a84a1603a4761ac15291eed8d31

Added openssh-client 1:10.0p1-7+deb13u4
and three supporting packages.

Build recipe used:

    FROM acthelm-trusted-checks-base:c6aac59c3512
    USER root
    RUN apt-get update \
        && apt-get install -y --no-install-recommends openssh-client \
        && rm -rf /var/lib/apt/lists/*
    USER 10001:10001

The base tag was bound to the previous image ID before building.

## Rehearsal results

Source commit:
31a33e7e3ddb63762873f946402c79c9c69f9197

- Preflight: 58 passed.
- Full trusted checks: 4477 passed, 427 skipped, 2 xfailed.
- Full rehearsal duration: 1037.38 seconds.
- No failed tests or setup errors.

## Security invariants

Runtime isolation and test arguments remain unchanged.
The previous image and runner backup are preserved.
No release decision or ledger entry was removed.
No production application was deployed.

These are founder-observed infrastructure rehearsal results,
not a signed independent release review.

The new candidate must pass the normal release gates.
