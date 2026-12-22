"""main as the merge host sees it (activation blockers B, C and D).

app/main_guard.py runs in the worker with its checkpoint in the shared database, so a compromised worker can silence it, and
it knows no merger but the founder. Here the same check runs in the merge host. Its checkpoint, its findings and the outcome
of every merge call are kept in the merge authority ledger, which the worker cannot write, and the API reads them from there.

The merge App's login is accepted only for a PR and head the ledger holds a call record for. The merge history is GitHub's
answer for each of those calls; the database's own merge rows are never evidence here."""
from datetime import datetime, timedelta, timezone

from app import main_guard, merge_authority, merge_review

STALE = timedelta(minutes=45)
KEEP = 500                                      # unacknowledged changes; more stop the check instead of dropping one


def run(fetch, app_login: str, now: datetime) -> dict:
    """One check. GitHub errors are recorded, and the checkpoint does not move past what was not checked."""
    old = merge_authority.read_state() or {}

    def ours(who, number, sha) -> bool:                  # the ledger is read after GitHub: a call precedes its merge
        return who == app_login and (number, sha) in merge_authority.calls()
    try:
        head, problems = _check(fetch, old.get("head"), ours)
        made = merge_authority.calls()
        merges = dict(old.get("merges") or {})
        for number, sha in sorted(made):
            key = f"{number}.{sha}"
            if (merges.get(key) or {}).get("state") != "MERGED":
                merges[key] = _outcome(fetch, number, sha)
        seen = merge_authority.acknowledged()
        kept = [p for p in old.get("problems") or [] if p.get("commit") not in seen]
        kept += [{"at": now.isoformat(), "commit": p[:12], "what": p} for p in problems]
        if len(kept) > KEEP:
            raise main_guard.Degraded("too many unacknowledged changes of main")
    except main_guard.Unlinked as exc:
        return failed(exc, now, unlinked=exc.head)
    except Exception as exc:  # noqa: BLE001 - any failure is recorded, never a silent pass
        return failed(exc, now)
    state = {"head": head, "checked_at": now.isoformat(), "error": None, "merges": merges,
             "problems": kept}
    merge_authority.write_state(state)
    return {"head": head, "problems": len(problems)}


def _check(fetch, checked: str | None, ours) -> tuple[str, list[str]]:
    """main_guard.check from the last checked head, or, when main no longer leads back to it, from a head the founder
    accepted in its place (merge_authority.accept_baseline). What came after that head is judged as always."""
    try:
        return main_guard.check(fetch, checked, ours)
    except main_guard.Unlinked:
        for accepted in sorted(merge_authority.baselines(checked)):
            try:
                return main_guard.check(fetch, accepted, ours)
            except main_guard.Unlinked:
                continue
        raise


def _outcome(fetch, number: int, sha: str) -> dict:
    pr = fetch(f"/repos/{main_guard.REPOSITORY}/pulls/{number}")
    now_at = (pr.get("head") or {}).get("sha")
    if pr.get("merged"):
        into = (pr.get("base") or {}).get("ref")
        return {"state": "MERGED_OTHER_BASE" if into != main_guard.BRANCH else "MERGED" if now_at == sha else "MERGED_OTHER_HEAD",
                "commit": pr.get("merge_commit_sha"),
                "by": (pr.get("merged_by") or {}).get("login"), "at": pr.get("merged_at")}
    return {"state": "OPEN" if pr.get("state") == "open" else "CLOSED"}


def failed(exc: Exception, now: datetime, unlinked: str | None = None) -> dict:
    """The check did not complete: checked_at stays, so the Desk shows it once it is stale. `unlinked`: main now, when its
    history does not lead back to the last checked head; only the founder can accept it as the new start."""
    old = merge_authority.read_state() or {}
    merge_authority.write_state({**old, "error": type(exc).__name__, "failed_at": now.isoformat(),
                                 "unlinked": unlinked or old.get("unlinked")})
    return {"error": type(exc).__name__}


def accept(checked: str, head: str) -> None:
    """The founder accepts `head` in place of a history that leads back to `checked`: exactly the pair the last check
    reported, or ValueError."""
    state = merge_authority.read_state() or {}
    if (state.get("head"), state.get("unlinked")) != (checked, head):
        raise ValueError("main's last check did not report that head; reload and review it again")
    merge_authority.accept_baseline(checked, head)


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
        accepted = merge_authority.baselines(str(state.get("head")))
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
    if state.get("unlinked") and state["unlinked"] not in accepted:
        out.append(item("main's history does not lead back to the last checked commit",
                        f"last checked {str(state.get('head'))[:12]}, now {state['unlinked'][:12]}: rewritten, or too many commits "
                        "to follow. Nothing on main is checked until you accept that head", state.get("failed_at"),
                        "Review every commit on main since the last checked one on GitHub, then accept the head here",
                        f"main_baseline {state.get('head')} {state['unlinked']}"))
    for number, sha in sorted(made):
        merge = (state.get("merges") or {}).get(f"{number}.{sha}") or {}
        outcome = merge.get("state")
        if outcome == "MERGED_OTHER_BASE":
            if (commit := str(merge.get("commit"))[:12]) not in seen:
                out.append(item(f"PR #{number} was merged into another branch than main", f"head {sha[:12]}, merge {commit}",
                                merge.get("at"), "Review that merge on GitHub, then acknowledge it here", f"main_change {commit}"))
        # Merged at another head: that PR is final, so this call can no longer land; main_guard judged the merge itself.
        elif outcome not in ("MERGED", "MERGED_OTHER_HEAD", "CLOSED"):
            out.append(item(f"PR #{number}: a merge was requested and GitHub does not show it",
                            f"head {sha[:12]}: {outcome or 'not read yet'}", None, "Check the PR on GitHub"))
    return out


def merge_view(task, number: int | None, head: str | None) -> dict:
    """What the founder sees beside the merge button, from the ledger: the host's reviews of this head, the text they
    judged, and GitHub's answer for the merge calls of this PR. Raises merge_authority.Unavailable."""
    reviews = []
    tried = ((merge_authority.read_try(task.key, head) or {}) if head else {}).get("out") or {}
    for provider in merge_review.PROVIDERS if head else ():
        r = merge_authority.read_review(task.key, head, provider)
        reviews.append({"provider": provider, **({k: r.get(k) for k in ("verdict", "findings", "base", "at", "contract")}
                                                 if r else {"verdict": None, "why": tried.get(provider)})})
    merges = (merge_authority.read_state() or {}).get("merges") or {}
    return {"pr": number, "head": head, "reviews": reviews, "denial": merge_review.denial(task, number, head) if head else None,
            "calls": [{"head": sha, **(merges.get(f"{n}.{sha}") or {"state": "NOT_READ_YET"})}
                      for n, sha in sorted(merge_authority.calls()) if n == number]}
