"""Stage C write scope: repository- and task-scoped paths instead of one fixed file list.

Three layers, each fail-closed, none of them a model's decision:
  1. the repository's PROFILE (agents/stage_c_profiles.yaml, `allowed_paths` per repository): exact files or directory
     prefixes ending in "/". The profile is what a founder reviews and signs in a release; the default profile still lists
     only the six files the old fixed list named, so shipping this module changes nothing until the profile is edited;
  2. the task's own write paths (`context.stage_c.paths`, carried in the founder-released packet whose digest the Stage C
     grant binds): exact files, each covered by the profile and none hard-denied;
  3. the HARD-DENY set below: authority-bearing files that no profile entry, task or grant can ever put in scope.
Paths are plain identifier paths a secret scanner leaves unchanged (app|tests, lowercase words, .py), bounded in count;
there is no glob, absolute, parent, backslash or dot-segment form, and no unlimited filesystem access: the coder sandbox is
handed exactly the task's files (coder_source.export_source) and the diff and the delivery commit are checked against them.
"""
import fnmatch

from app import coder_source
from app.redact import redact

IDENTIFIER_CHARS = frozenset(
    "abcdefghijklmnopqrstuvwxyz0123456789_"
)


def _identifier_path(path, *, directory=False):
    """Validate the existing path grammar without regex backtracking."""
    if not isinstance(path, str):
        return False

    suffix = "/" if directory else ".py"
    if not path.endswith(suffix):
        return False

    parts = path[:-len(suffix)].split("/")

    if parts[0] not in ("app", "tests"):
        return False

    if not directory and len(parts) < 2:
        return False

    return all(
        part and all(c in IDENTIFIER_CHARS for c in part)
        for part in parts[1:]
    )


MAX_TASK_PATHS = 20
MAX_PROFILE_ENTRIES = 200

# FOUNDER REVIEW: authority-bearing code that no profile, task or grant can put in write scope (fnmatch on the path).
# A change to any of these is the founder's own release, never an unattended coder's.
HARD_DENY = (
    ".github/*", "scripts/*", "ops/*", "agents/*", "migrations/*", "desk/*", "docs/*",   # CI, release/merge/arm scripts, host ops, policy, schema, Desk build
    "docker-compose*", "Dockerfile*", "requirements*", "alembic.ini", "conftest.py", "*/conftest.py",
    "app/release_*", "app/review_signer.py", "app/api_auth.py", "app/approval_identity.py", "app/cloudflare_access.py",
    "app/merge_authorization.py", "app/control.py", "app/stage_c.py", "app/stage_c_*", "app/repo_guardian*",
    "app/providers.py", "app/reasoner.py", "app/redact.py", "app/coder_*", "app/project_profiles.py", "app/main.py",
    "app/worker.py", "app/audit.py", "app/db.py", "app/models.py", "app/config.py", "app/planner*", "app/watchdog.py",
    "app/notify.py", "app/task_policy.py", "app/dispatch.py", "app/registry.py",
    "tests/test_stage_c*", "tests/test_release*", "tests/test_api_auth.py", "tests/test_trust_boundary.py",
    "tests/test_founder*", "tests/test_b5*", "tests/test_acceptance*", "tests/test_merge*", "tests/test_review_signer.py",
)


def denied(path: str) -> bool:
    """A path no scope may ever include."""
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in HARD_DENY)


def path_valid(path) -> bool:
    """A repository path as a plain identifier path that a secret scanner leaves unchanged."""
    return _identifier_path(path) and coder_source._safe_path(path) \
        and redact(path) == path


def covers(path: str, patterns) -> bool:
    return path in patterns or any(p.endswith("/") and path.startswith(p) for p in patterns)


def path_allowed(path, patterns) -> bool:
    """`path` may be a task write path under the repository profile `patterns` (files or directory prefixes)."""
    return path_valid(path) and not denied(path) and covers(path, patterns or ())


def profile_refused(patterns) -> bool:
    """The profile's `allowed_paths` themselves: non-empty, bounded, each a valid file or directory prefix, and no file
    entry inside the hard-deny set (a directory prefix is allowed: each path under it is still hard-deny checked)."""
    if not isinstance(patterns, (list, set, tuple)) or not 1 <= len(patterns) <= MAX_PROFILE_ENTRIES:
        return True
    for p in patterns:
        if not isinstance(p, str) or not _identifier_path(p, directory=p.endswith('/')) or not coder_source._safe_path(p.rstrip("/")):
            return True
        if not p.endswith("/") and denied(p):   # a directory prefix is fine: every path under it is still checked
            return True
    return False


def allow_patterns() -> list[str]:
    """The current Stage C executor profile's allowed paths ([] when unreadable: nothing may be written)."""
    from app import project_profiles, stage_c_worker   # late: stage_c_worker imports this module
    try:
        executor = project_profiles.current_executor(project_profiles.load(), stage_c_worker.REPOSITORY, "sez-company")
    except Exception:
        return []
    patterns = list(executor["allowed_paths"]) if executor else []
    return [] if profile_refused(patterns) else sorted(patterns)


def outside(changed, granted) -> list[str]:
    """Changed paths that are not exactly the granted write paths, or are hard-denied (the diff import and the delivery tree
    check both use it)."""
    granted = set(granted)
    return sorted(p for p in set(changed) if p not in granted or denied(p))


def task_scope_refused(scope, patterns) -> bool:
    """A task's `context.stage_c` is refused: write paths outside the profile or hard-denied, or read-only context that
    is not a plain identifier path. At most MAX_TASK_PATHS exact files, distinct."""
    paths = scope.get("paths") if isinstance(scope, dict) else None
    if (not isinstance(paths, list) or not 1 <= len(paths) <= MAX_TASK_PATHS
            or not all(path_allowed(p, patterns) for p in paths) or len(set(paths)) != len(paths)
            or not {"paths"} <= set(scope) <= {"paths", "context"}):
        return True
    return False
