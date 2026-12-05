"""Repository- and task-scoped write paths (app/stage_c_scope.py) replace the fixed SAFE_FILES gate. Every check below has
a mutation that breaks one of these tests (see the mutation run in the commit message)."""
import pytest

from app import project_profiles, stage_c_scope as sc, stage_c_worker

FILES = ["app/goals.py", "app/metrics_store.py", "app/packaging.py", "tests/test_goals.py", "tests/test_metrics.py",
         "tests/test_packaging.py"]


@pytest.fixture
def profile(tmp_path, monkeypatch):
    def write(paths, write_ok=True):
        yaml = ("version: 1\nprojects:\n  company-os:\n    business_unit: null\n    repositories:\n      seerxo/acthelm:\n"
                "        target_branch: main\n        write_authorized: true\n        allowed_paths:\n"
                + "".join(f"          - {p}\n" for p in paths) + "        execution_profile: sez-company\n")
        f = tmp_path / "profiles.yaml"
        f.write_text(yaml)
        monkeypatch.setattr(project_profiles, "PROFILE_PATH", f)
    return write


# ------------------------------------------------------------------ defaults: nothing changes until the profile does
def test_the_default_profile_still_allows_exactly_the_old_six_files():
    assert sc.allow_patterns() == sorted(FILES) and stage_c_worker.task_paths() == sorted(FILES)
    assert not stage_c_worker.scope_refused({"paths": ["app/goals.py", "tests/test_goals.py"]}, set(sc.allow_patterns()))
    assert stage_c_worker.scope_refused({"paths": ["app/notebook.py"]}, set(sc.allow_patterns()))


# ------------------------------------------------------------------ repo scope comes from the profile
def test_a_directory_profile_scopes_a_repository(profile):
    profile(["app/", "tests/"])
    allow = sc.allow_patterns()
    assert allow == ["app/", "tests/"]
    assert sc.path_allowed("app/notebook.py", allow) and sc.path_allowed("tests/test_notebook.py", allow)
    assert not sc.task_scope_refused({"paths": ["app/notebook.py", "tests/test_notebook.py"]}, allow)
    assert not sc.path_allowed("docs/x.py", allow) and not sc.path_allowed("app", allow)


def test_a_profile_that_names_a_hard_denied_file_or_bad_entry_grants_nothing(profile):
    for bad in (["app/control.py"], ["app/release_host.py"], ["app/api_auth.py"], [".github/workflows/ci.yml"]):
        profile(["app/goals.py", *bad]) if bad[0].endswith(".py") else None
    assert sc.profile_refused(["app/control.py"]) and sc.profile_refused(["app/goals.py", "app/api_auth.py"])
    for entry in ("/etc/", "../app/", "app/*.py", "app\\x.py", "App/goals.py", "app/goals.txt", "docs/", ".github/", "", "app//"):
        assert sc.profile_refused([entry]), entry
    assert sc.profile_refused([]) and sc.profile_refused(None) and sc.profile_refused(["app/"] * 201)


# ------------------------------------------------------------------ task scope: exact files, bounded, never hard-denied
@pytest.mark.parametrize("path", [
    "/etc/passwd", "../app/x.py", "app/../x.py", "app\\x.py", "app/*.py", "app/x.py ", "app//x.py", "./app/x.py", "app/x", "app/X.py",
    "app/.env.py", "docs/a.py", "scripts/a.py", "app/é.py", "app/a b.py", "app/x.pyc", "", "app/"])
def test_malformed_task_paths_are_refused(profile, path):
    profile(["app/", "tests/"])
    assert not sc.path_allowed(path, sc.allow_patterns()), path


HARD = ["app/control.py", "app/main.py", "app/worker.py", "app/api_auth.py", "app/approval_identity.py", "app/cloudflare_access.py",
        "app/merge_authorization.py", "app/review_signer.py", "app/release_gateway.py", "app/release_host.py",
        "app/release_gateway_service.py", "app/stage_c.py", "app/stage_c_worker.py", "app/stage_c_runner.py", "app/stage_c_handoff.py",
        "app/stage_c_merge_gate.py", "app/repo_guardian.py", "app/repo_guardian_github.py", "app/providers.py", "app/reasoner.py",
        "app/redact.py", "app/coder_diff.py", "app/coder_source.py", "app/project_profiles.py", "app/models.py", "app/audit.py",
        "tests/conftest.py", "tests/test_stage_c_worker.py", "tests/test_release_gateway.py", "tests/test_api_auth.py",
        "tests/test_founder_authorization.py", "tests/test_b5.py", "tests/test_trust_boundary.py"]


@pytest.mark.parametrize("path", HARD)
def test_authority_bearing_files_are_never_in_scope_even_under_a_directory_profile(profile, path):
    profile(["app/", "tests/"])
    assert sc.denied(path) and not sc.path_allowed(path, sc.allow_patterns())
    assert sc.task_scope_refused({"paths": [path]}, sc.allow_patterns())


def test_the_hard_deny_set_covers_the_non_python_authority_files_too():
    for p in (".github/workflows/ci.yml", ".github/CODEOWNERS", "scripts/merge-pr", "scripts/release-gateway-desk-build",
              "ops/company-coder-pause.compose.yml", "agents/stage_c_profiles.yaml", "agents/repository_guardian.yaml",
              "migrations/versions/x.py", "docker-compose.yml", "docker-compose.override.yml", "Dockerfile", "Dockerfile.x",
              "requirements.txt", "requirements.in", "alembic.ini", "conftest.py", "desk/src/app.tsx", "docs/security/x.md"):
        assert sc.denied(p), p


def test_task_paths_are_bounded_and_distinct(profile):
    profile(["app/", "tests/"])
    allow = sc.allow_patterns()
    many = [f"app/m{i}.py" for i in range(21)]
    assert sc.task_scope_refused({"paths": many}, allow) and not sc.task_scope_refused({"paths": many[:20]}, allow)
    assert sc.task_scope_refused({"paths": []}, allow) and sc.task_scope_refused({"paths": ["app/a.py", "app/a.py"]}, allow)
    assert sc.task_scope_refused({"paths": ["app/a.py"], "extra": 1}, allow) and sc.task_scope_refused({"paths": "app/a.py"}, allow)
    assert sc.task_scope_refused(None, allow) and sc.task_scope_refused({"paths": [5]}, allow)


def test_a_secret_shaped_path_is_refused_even_inside_a_profile_directory(profile):
    profile(["app/", "tests/"])
    for secret in ("app/ghp_" + "a" * 36 + ".py", "app/token_" + "a1" * 20 + ".py"):         # shapes the redactor masks
        assert sc._identifier_path(secret) and not sc.path_allowed(secret, sc.allow_patterns())


# ------------------------------------------------------------------ the real call sites
def test_admission_uses_the_profile_not_the_fixed_list(profile):
    profile(["app/", "tests/"])
    assert not stage_c_worker.scope_refused({"paths": ["app/notebook.py"]}, set(sc.allow_patterns()))
    assert stage_c_worker.scope_refused({"paths": ["app/control.py"]}, set(sc.allow_patterns()))
    profile(["app/control.py"])                                                      # a profile naming a denied file grants nothing
    assert sc.allow_patterns() == [] and stage_c_worker.task_paths() == []


def test_standing_authorization_paths_follow_the_profile_and_the_hard_deny(profile):
    from app import control
    FID = "founder:access:f@example.invalid"
    profile(["app/", "tests/"])

    class Db:   # issue_standing validates before touching the database
        pass
    for bad in (["app/control.py"], ["docs/x.py"], ["app/a.py", "app/a.py"], []):
        with pytest.raises(ValueError):
            control.issue_standing(Db(), bad, "a" * 40, founder=FID)


# ------------------------------------------------------------------ Stage C admission and host readiness use the profile
def _admit(monkeypatch, path):
    from app import worker
    from tests.test_stage_c_worker import SPECS, runtime_report, write_task
    from tests.test_stage_c_worker import _db
    monkeypatch.setattr(worker, "ENABLE_AUTONOMOUS_CODE_WRITE", True)
    db = _db()
    task = write_task(db)
    task.context = {**task.context, "stage_c": {"paths": [path]}}
    db.commit()
    runtime_report(db, "a" * 40)
    monkeypatch.setenv("COMPANY_OS_GIT_SHA", "a" * 40)
    return worker._admission_gate(db, task, SPECS)[0]


def test_admission_admits_a_task_path_the_profile_covers_and_refuses_the_rest(profile, monkeypatch):
    profile(["app/", "tests/"])
    assert _admit(monkeypatch, "app/notebook.py") is None
    for bad in ("app/control.py", "app/api_auth.py", "docs/x.py", "tests/conftest.py"):
        assert _admit(monkeypatch, bad) == "stage_c_scope_refused", bad


def test_admission_refuses_a_profile_that_names_an_authority_file(profile, monkeypatch):
    profile(["app/goals.py", "app/control.py"])
    assert _admit(monkeypatch, "app/goals.py") == "stage_c_profile_unknown"


def test_host_readiness_refuses_an_unsupported_profile(profile, monkeypatch):
    from app import control
    from tests.test_stage_c_worker import _db
    monkeypatch.setattr(control, "acceptance_valid", lambda db, sha: True)
    db = _db()
    profile(["app/goals.py", "app/control.py"])
    assert stage_c_worker.host_ready(db) == "stage_c_profile_not_supported"
    profile(["app/", "tests/"])
    assert stage_c_worker.host_ready(db) != "stage_c_profile_not_supported"


@pytest.mark.parametrize("path", [
    "app/" + "app/" * 10000 + "invalid!",
    "tests/" + "a" * 100000 + "!",
    "app//x.py",
    "app/x.py/",
    "app/x.PY",
 ], ids=[
    "long_nested_path",
    "long_identifier",
    "empty_segment",
    "directory_suffix",
    "uppercase_extension",
])
def test_invalid_paths_without_regex_backtracking(path):
    assert not sc.path_valid(path)
    assert not stage_c_worker._scope_path(path)


@pytest.mark.parametrize("path", [
    "app/x.py",
    "app/nested/x_1.py",
    "tests/test_x.py",
])
def test_identifier_path_grammar_preserved(path):
    assert sc.path_valid(path)
    assert stage_c_worker._scope_path(path)


def test_profile_directory_grammar_preserved():
    assert not sc.profile_refused(["app/", "tests/nested/"])
    assert sc.profile_refused(["app//"])
    assert sc.profile_refused(["app/../"])
