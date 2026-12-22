"""main as the merge host sees it (activation blockers B, C and D).

app/main_guard.py runs in the worker with its checkpoint in the shared database, so a compromised worker can silence it, and
it knows no merger but the founder. Here the same check runs in the merge host. Its checkpoint, its findings and the outcome
of every merge call are kept in the merge authority ledger, which the worker cannot write, and the API reads them from there.

The merge App's login is accepted only for a PR and head the ledger holds a call record for. The merge history is GitHub's
answer for each of those calls; the database's own merge rows are never evidence here."""
from datetime import datetime, timedelta, timezone

from app import main_guard, merge_authority, merge_review

STALE = timedelta(minutes=45)
KEEP = 50


def run(fetch, app_login: str, now: datetime) -> dict:
    """One check. GitHub errors are recorded, and the checkpoint does not move past what was not checked."""
    old = merge_authority.read_state() or {}
    try:
        made = merge_authority.calls()
        head, problems = main_guard.check(fetch, old.get("head"),
                                          lambda who, number, sha: who == app_login and (number, sha) in made)
        merges = dict(old.get("merges") or {})
        for number, sha in sorted(made):
            key = f"{number}.{sha}"
            if (merges.get(key) or {}).get("state") != "MERGED":
                merges[key] = _outcome(fetch, number, sha)
    except Exception as exc:  # noqa: BLE001 - any failure is recorded, never a silent pass
        return failed(exc, now)
    state = {"head": head, "checked_at": now.isoformat(), "error": None, "merges": merges,
             "problems": (list(old.get("problems") or []) + [{"at": now.isoformat(), "commit": p[:12], "what": p} for p in problems])[-KEEP:]}
    merge_authority.write_state(state)
    return {"head": head, "problems": len(problems)}


def _outcome(fetch, number: int, sha: str) -> dict:
    pr = fetch(f"/repos/{main_guard.REPOSITORY}/pulls/{number}")
    now_at = (pr.get("head") or {}).get("sha")
    if pr.get("merged"):
        return {"state": "MERGED" if now_at == sha else "MERGED_OTHER_HEAD", "commit": pr.get("merge_commit_sha"),
                "by": (pr.get("merged_by") or {}).get("login"), "at": pr.get("merged_at")}
    return {"state": "OPEN" if pr.get("state") == "open" else "CLOSED"}


def failed(exc: Exception, now: datetime) -> dict:
    """The check did not complete: checked_at stays, so the Desk shows it once it is stale."""
    merge_authority.write_state({**(merge_authority.read_state() or {}), "error": type(exc).__name__,
                                 "failed_at": now.isoformat()})
    return {"error": type(exc).__name__}


def attention(now: datetime | None = None) -> list[dict]:
    """What the Desk must show, from the ledger alone. Nothing while the ledger is not provisioned (no merge is possible)."""
    if not merge_authority.provisioned():
        return []
    now = now or datetime.now(timezone.utc)

    def item(title, why, since, action, kind="main_watch"):
        return {"task": None, "kind": kind, "title": title, "why": why, "since": since, "action": action}
    look = "Check main on GitHub and the merge host (company-stage-c-merge)"
    try:
        state, made = merge_authority.read_state() or {}, merge_authority.calls()
        seen = merge_authority.acknowledged()
    except merge_authority.Unavailable as exc:
        return [item("The merge authority records cannot be read", str(exc), None, look)]
    out = [item("main changed outside an authorized merge", p.get("what"), p.get("at"),
                "Review that commit on GitHub; revert it there if it is not yours, then acknowledge it here",
                f"main_change {p['commit']}") for p in state.get("problems") or [] if p.get("commit") not in seen]
    try:
        fresh = now - datetime.fromisoformat(state["checked_at"]) <= STALE
    except (KeyError, TypeError, ValueError):
        fresh = False
    if not fresh:
        out.append(item("main is not being checked", f"no completed check in {int(STALE.total_seconds() // 60)} minutes"
                        + (f" ({state['error']})" if state.get("error") else ""), state.get("checked_at"), look))
    for number, sha in sorted(made):
        outcome = ((state.get("merges") or {}).get(f"{number}.{sha}") or {}).get("state")
        if outcome not in ("MERGED", "CLOSED"):
            out.append(item(f"PR #{number}: a merge was requested and GitHub does not show it",
                            f"head {sha[:12]}: {outcome or 'not read yet'}", None, "Check the PR on GitHub"))
    return out


def merge_view(task, number: int | None, head: str | None) -> dict:
    """What the founder sees beside the merge button, from the ledger: the host's reviews of this head, the text they
    judged, and GitHub's answer for the merge calls of this PR. Raises merge_authority.Unavailable."""
    reviews = []
    for provider in merge_review.PROVIDERS if head else ():
        r = merge_authority.read_review(task.key, head, provider)
        reviews.append({"provider": provider, **({k: r.get(k) for k in ("verdict", "findings", "base", "at", "contract")}
                                                 if r else {"verdict": None})})
    merges = (merge_authority.read_state() or {}).get("merges") or {}
    return {"pr": number, "head": head, "reviews": reviews, "denial": merge_review.denial(task, number, head) if head else None,
            "calls": [{"head": sha, **(merges.get(f"{n}.{sha}") or {"state": "NOT_READ_YET"})}
                      for n, sha in sorted(merge_authority.calls()) if n == number]}
