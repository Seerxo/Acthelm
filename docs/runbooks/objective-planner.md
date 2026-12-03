# Runbook: planning a code change with the objective planner (C3)

For the founder. Nothing here runs a coder by itself; every subtask needs your release.

Policy (founder, 2026-12-03, relayed): only the founder releases planned subtasks, through the Desk, with a per-task
grant, dependencies DONE and scoped paths; operator and admin credential are refused. API-side planning (`REASONER_URL`)
is OFF by default: a deployment choice.

## Plan an objective
1. Open the founder task that holds the objective (its `objective` text is what gets split). It must be a normal task, not
   one an agent proposed.
2. Desk: Plan panel, list the files or directories (`app/`) the change may touch, Request plan. API:
   `POST /tasks/{key}/plan {"paths": ["app/", "tests/"]}` with your Access identity.
3. Read the state line. REQUESTED with "unattended planning is off" means nothing will plan it: set
   `RECONCILER_AUTONOMOUS_PLANNING=true` on the worker, or plan from an API process that has `REASONER_URL`.
4. PLANNED: up to 8 BACKLOG subtasks, in order, each with its own file list and `depends_on`.

## Release subtasks, in order
Release subtask 1 in the panel (or `POST /tasks/{subtask}/release-plan-subtask`). It issues a one-task Stage C
authorization for that subtask and makes it READY; the worker then codes it. Subtask 2 is refused until subtask 1 is
DONE and the previous authorization was consumed. DONE is still your decision after review.

## When something is refused
| Message | Meaning / action |
| --- | --- |
| `scope_invalid: ...` (422) | The scope has a secret, infra directory, glob, absolute or parent path. Fix the list. |
| `plan_refused: ...` state RETRY | The model's plan broke a rule (cycle, forward dependency, path outside scope, ...). It retries after 15 min, then 1 h. |
| state FAILED | 3 refused or failed attempts. Nothing more is tried; rewrite the objective or split it yourself. |
| `earlier planned subtasks are not DONE` | Finish the earlier subtask first. |
| `another Stage C authorization (...) is still pending` | Wait for it to be consumed or revoke it (`/stage-c/authorization/revoke`). |
| `cannot be made READY: stage_c_...` | A Stage C condition (host acceptance, flag, profile, file allow-list) is not met. The grant was rolled back. |
| `only the verified founder` (403) | Operators and the admin credential cannot release planned subtasks. |

## Stop everything
Pause agents (`/control/agents`): planning and the tick stop immediately; existing BACKLOG subtasks stay as they are.
