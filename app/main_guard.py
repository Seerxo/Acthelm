"""B5 interim detective control: every commit on Seerxo/Acthelm `main` must be a pull request merged by the founder, or by
the merge host under the founder's Desk authorization.

It DETECTS, it does not prevent: what GitHub refuses on `main` is a repository setting that an administrator can change.
Production is protected by the release gateway, never by this alarm. A GitHub login is not
a person either; this only tells the founder that `main` moved in a way he did not make through a reviewed PR.

Walks `main`'s first-parent chain from the last checked head. Each commit must be the merge (or squash) commit of a
merged PR whose `merged_by` is the founder, or the merge App with a merge attempt in the database for exactly that PR and head
(desk_merge); anything else is MAIN_UNEXPECTED_CHANGE (critical, Telegram). When the
check cannot run (no token, GitHub error, history rewritten or too long) it reports MAIN_GUARD_DEGRADED instead of
staying silent. It always runs, whatever the merge host does. Trust: the checkpoint and the attempt are database rows, so a
compromised worker can silence this check by moving the checkpoint. A forged attempt excuses only a merge by the App, whose key
the worker does not have, never one by another account; app/main_watch.py, which accepts the App's
merge only on the merge authority ledger's record of the call, covers that case. Read-only on GitHub. Runs in company-worker from host cron:
    docker exec company-worker python -m app.main_guard
"""
import os
import sys

from app import enums, models
from app.notify import fingerprint, notifier

REPOSITORY = "Seerxo/Acthelm"
BRANCH = "main"
FOUNDERS = frozenset({"semihbugrasezer"})
MERGE_APP = "acthelm-stagec-merge[bot]"           # GitHub's login of the merge App; fixed here, never taken from the database
CHECKPOINT = "main-guard"
GRANTS = "stage-c-merge-grant:"                   # stage_c_merge_executor.KEY_PREFIX (which imports this module)
MAX_WALK, MAX_PAGES = 50, 10                    # commits per page, pages: branch commits of a merge count too


class Degraded(Exception):
    pass


class Unlinked(Degraded):
    """main's history does not lead back to the last checked head. `head` is main now."""

    def __init__(self, head: str, message: str):
        super().__init__(message)
        self.head = head


def check(fetch, last_head: str | None, app_merge=None) -> tuple[str, list[str]]:
    """(current head, problems). fetch(path) -> parsed JSON, raising on any HTTP or network error.
    app_merge(login, number, head): whether the merge host made that merge (desk_merge here, the ledger in app/main_watch.py); without it, founder only."""
    commits = fetch(f"/repos/{REPOSITORY}/commits?sha={BRANCH}&per_page={MAX_WALK}")
    if not isinstance(commits, list) or not commits:
        raise Degraded("no commits returned for main")
    by_sha = {c["sha"]: c for c in commits}
    head, page = commits[0]["sha"], 1
    if last_head is None or head == last_head:
        return head, []                       # first run records a baseline; no movement, nothing to judge
    chain, sha = [], head
    while sha != last_head:
        while sha is not None and sha not in by_sha and page < MAX_PAGES:   # older pages of the same head
            page += 1
            more = fetch(f"/repos/{REPOSITORY}/commits?sha={head}&per_page={MAX_WALK}&page={page}")
            if not isinstance(more, list) or not more:
                break
            by_sha.update({c["sha"]: c for c in more})
        commit = by_sha.get(sha)
        if commit is None:
            raise Unlinked(head, f"previous head {last_head[:12]} not within the last {len(by_sha)} commits "
                           "(history rewritten or too many commits): main must be checked by hand")
        chain.append(sha)
        sha = (commit.get("parents") or [{}])[0].get("sha")
    problems = []
    for sha in reversed(chain):
        pulls = fetch(f"/repos/{REPOSITORY}/commits/{sha}/pulls")
        merged = [p for p in pulls if p.get("merge_commit_sha") == sha and p.get("merged_at")]
        if not merged:
            problems.append(f"{sha[:12]}: on main without a merged pull request (direct push)")
            continue
        pr = fetch(f"/repos/{REPOSITORY}/pulls/{merged[0]['number']}")
        who = ((pr.get("merged_by") or {}).get("login")) or "unknown"
        if who not in FOUNDERS and not (app_merge and app_merge(who, pr.get("number"), (pr.get("head") or {}).get("sha"))):
            problems.append(f"{sha[:12]}: PR #{pr.get('number')} merged by {who}, not the founder")
    return head, problems


def desk_merge(db, login, number, head) -> bool:
    """The database holds the merge host's attempt for this PR and head under this login. It is committed before the call, so
    it precedes the merge. No other login than the App's counts, whatever a row says. One settled as "no call was made" is none. A malformed row is not one either."""
    from sqlalchemy import select
    if login != MERGE_APP:
        return False
    for v in db.scalars(select(models.ControlState.value).where(models.ControlState.key.startswith(GRANTS))):
        a = v.get("attempt") if isinstance(v, dict) and v.get("consumed_at") else None
        if (isinstance(a, dict) and head and a.get("merger_login") == login and a.get("head") == head
                and v.get("pr_number") == number and a.get("no_call") is not True):
            return True
    return False


def _record(db, event_type: str, severity: enums.Severity, title: str, detail: str) -> None:
    ev = models.Event(event_type=event_type, source="main-guard", severity=severity,
                      payload={"title": title, "message": detail[:400]},
                      dedupe_key=fingerprint(event_type, "main-guard", title + detail[:200]))
    db.add(ev)
    db.commit()
    db.refresh(ev)
    notifier.dispatch(db, ev)


def run(db, fetch) -> dict:
    row = db.get(models.ControlState, CHECKPOINT)
    last = (row.value or {}).get("head") if row else None
    try:
        head, problems = check(fetch, last, lambda *merge: desk_merge(db, *merge))
    except Exception as error:            # any failure is reported, never a silent pass
        _record(db, "MAIN_GUARD_DEGRADED", enums.Severity.MEDIUM, "main guard could not check Seerxo/Acthelm main",
                f"{type(error).__name__}: {error}")
        return {"status": "DEGRADED", "error": type(error).__name__}
    if problems:
        _record(db, "MAIN_UNEXPECTED_CHANGE", enums.Severity.HIGH,
                f"Seerxo/Acthelm main changed outside an authorized merge ({len(problems)})", "; ".join(problems))
    if row is None:
        db.add(models.ControlState(key=CHECKPOINT, value={"head": head}, updated_by="main-guard"))
    else:
        row.value, row.updated_by = {"head": head}, "main-guard"
    db.commit()
    return {"status": "ALERT" if problems else "OK", "head": head, "problems": problems}


def _github_fetch(token: str):
    import httpx
    client = httpx.Client(base_url="https://api.github.com", timeout=30, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"})

    def fetch(path: str):
        r = client.get(path)
        r.raise_for_status()
        return r.json()
    return fetch


def main() -> int:
    from app.db import SessionLocal
    token = os.environ.get("GH_TOKEN", "")
    with SessionLocal() as db:
        if not token:
            _record(db, "MAIN_GUARD_DEGRADED", enums.Severity.MEDIUM, "main guard could not check Seerxo/Acthelm main",
                    "GH_TOKEN is not set in company-worker")
            print("main-guard: DEGRADED (no GH_TOKEN)")
            return 2
        out = run(db, _github_fetch(token))
    print(f"main-guard: {out['status']}")
    return 0 if out["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())
