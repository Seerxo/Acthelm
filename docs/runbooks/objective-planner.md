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
Release subtask 1 in the panel (Release calls `POST /tasks/{subtask}/handoff`, the same founder-only route as Send to
Stage C). It sends the subtask to the Stage C host; then authorize it there (the per-task Stage C grant, Start Pilot)
so the coder may run. Subtask 2 is refused (`DEPENDENCIES_OPEN`) until subtask 1 is DONE, which is your close after
the merge.

## When something is refused
| Message | Meaning / action |
| --- | --- |
| `scope_invalid: ...` (422) | The scope has a secret, infra directory, glob, absolute or parent path. Fix the list. |
| `plan_refused: ...` state RETRY | The model's plan broke a rule (cycle, forward dependency, path outside scope, ...). It retries after 15 min, then 1 h. |
| state FAILED | 3 refused or failed attempts. Nothing more is tried; rewrite the objective or split it yourself. |
| `DEPENDENCIES_OPEN` (409) | Close the earlier subtask DONE first. |
| `NOT_ELIGIBLE` / `SCOPE_REFUSED` (handoff) | The subtask is not a LOW-risk developer code task, or a path is outside the Stage C allow-list. |
| `only the verified founder` (403) | Operators and the admin credential cannot release planned subtasks. |

## Stop everything
Pause agents (`/control/agents`): planning and the tick stop immediately; existing BACKLOG subtasks stay as they are.
