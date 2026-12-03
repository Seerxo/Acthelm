#!/usr/bin/env bash
# Read-only: reproduces the signer-identity facts in docs/security/evidence/signer-identity-2026-12-03.txt on the
# release host (run as a user that may read the policy and use docker). Prints no key material and changes nothing:
#   1. the enrolled reviewer identities and coders in the signed policy the host config points at
#   2. the running review signer container's image tag, image id and state
#   3. the reviewer identity and provider the running signer image signs with
set -euo pipefail
CONFIG="${RELEASE_HOST_CONFIG:-/etc/release-host/config.json}"
CONTAINER="${REVIEW_SIGNER_CONTAINER:-company-review-signer}"

python3 - "$CONFIG" <<'PY'
import json, sys
from pathlib import Path
config = json.loads(Path(sys.argv[1]).read_text())
policy_path = Path(config["policy"])
policy = json.loads(policy_path.read_text())
print("policy file       :", policy_path)
print("policy version    :", policy.get("version"))
print("reviewer identities:", sorted(policy.get("reviewer_keys", {})))   # names only, never the keys
print("coders            :", policy.get("coders"))
print("repository/branch :", config.get("repository"), config.get("branch"))
PY

docker inspect --type container --format 'image tag  : {{.Config.Image}}
image id   : {{.Image}}
state      : {{.State.Status}}, StartedAt {{.State.StartedAt}}' "$CONTAINER"
docker exec "$CONTAINER" python -c 'import app.review_signer as s; print("REVIEWER_ID", s.REVIEWER_ID, "PROVIDER", s.REVIEW_PROVIDER)'
