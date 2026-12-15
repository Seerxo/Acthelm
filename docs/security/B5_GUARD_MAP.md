# B5 preventive guard map

One line per guard: location, killing test. Mutations V1-V3, V6-V17 and G1/G2 were run locally; tests marked (name)
are matched by name and were not individually mutation-run. V5 (handler `require_founder`) survives by design: it is
layered under the api_auth scope (V17) and the function check (V16), both killed.

| Guard | Where | Killing test |
|---|---|---|
| First-publication parent == [commit, base] | app/stage_c_runner.py:_privacy_unchanged line 837 | tests/test_stage_c_privacy_gate.py::test_privacy_unchanged_binds_parent_and_tree_at_first_publication (G1) |
| First-publication `{sha}^{tree}` == expected tree | app/stage_c_runner.py:_privacy_unchanged line 836 | same test (G2) |
| HEAD, branch ref and clean-worktree binding | app/stage_c_runner.py:_privacy_unchanged lines 833-835, 838 | tests/test_stage_c_privacy_gate.py (privacy binding tests) |
| Reviewer-approved diff binding | app/stage_c_runner.py:approved_review | tests/test_stage_c_worker.py (publish needs approval) (name) |
| Merge denial bound to head, lease margin | app/stage_c_handoff.py:merge_denial | tests/test_b5.py::test_run_lease, tests/test_merge_pr.py::test_merge_call_bound_matches_the_gate_margin |
| Merge only after authority, strict `is True` | app/stage_c_handoff.py:merge_after_authority; scripts/merge-pr | tests/test_merge_pr.py, tests/test_stage_c_merge_gate.py |
| Publication names the audited issue record | app/stage_c_handoff.py:publish_grant, publication_denial, _audited_issue | tests/test_b5.py::test_publish_commit_bound, test_publish_commit_audited |
| Publication lease margin | app/stage_c_handoff.py:publication_denial | tests/test_b5.py::test_publish_lease_margin |
| Run grant consumed by this run, lease current | app/stage_c_handoff.py:run_denial, grant_denial | tests/test_b5.py::test_lease_epoch_grant, test_run_lease |
| Founder-only identity (signed Access JWT) | app/cloudflare_access.py; app/api_auth.py scope | tests/test_cloudflare_access.py::test_signed_founder_identity_and_fail_closed_boundaries, tests/test_api_auth.py |
| Standing/pilot revocation route is founder-only | app/main.py:stage_c_standing_revoke, stage_c_revoke | tests/test_api_auth.py, tests/test_cloudflare_access.py::test_handoff_service_and_founder_use_separate_access_applications |
| Per-task revocation (route, schema, task_revoked) | app/main.py:stage_c_revoke_task; app/stage_c_handoff.py:task_revoked, revoke_task_authority | tests/test_b5.py::test_task_revocation, test_task_revocation_in_flight, test_task_revocation_blocks_claim, test_revoke_in_flight |
| Revoked task investigated by reconcile | app/stage_c_handoff.py:investigate_revoked | tests/test_b5.py::test_task_revocation_in_flight (name) |
| Unknown standing is never standing | app/stage_c_state.py:_standing | tests/test_b5.py::test_unknown_standing_never_standing, test_no_standing |
| AUD isolation: release needs its audit row, equality guard | app/stage_c_handoff.py:_release_entry, _release_denial | tests/test_b5.py::test_released_needs_audit, test_close_audit |
| Released/import tasks never dispatched | app/worker.py:release_external_waits | tests/test_b5.py::test_released_never_dispatched |
| Imports refused in run-report | app/stage_c_handoff.py:run_denial | tests/test_b5.py::test_reports (name) |
| pr_state accepts only OPEN or MERGED | scripts/merge-pr | tests/test_merge_pr.py::test_an_unexpected_pr_state_is_unreadable, test_an_unreadable_pr_state_is_unknown |
| Audited publish_commit | app/stage_c_handoff.py:publication_denial | tests/test_b5.py::test_publish_commit_audited |
