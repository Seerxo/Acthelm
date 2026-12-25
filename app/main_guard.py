"""B5 interim detective control: every commit on Seerxo/Acthelm `main` must be a pull request merged by the founder.

It DETECTS, it does not prevent: what GitHub refuses on `main` is a repository setting that an administrator can change.
Production is protected by the release gateway, never by this alarm. A GitHub login is not
a person either; this only tells the founder that `main` moved in a way he did not make through a reviewed PR.

Walks `main`'s first-parent chain from the last checked head. Each commit must be the merge (or squash) commit of a
merged PR whose `merged_by` is the founder; anything else is MAIN_UNEXPECTED_CHANGE (critical, Telegram). A merge by the merge
App is reported too: nothing the worker can read proves the founder authorized it, so it is to be compared
with the authorization given in the Desk. app/main_watch.py checks it against the merge authority ledger, in the merge host. When the
check cannot run (no token, GitHub error, history rewritten or too long) it reports MAIN_GUARD_DEGRADED instead of
staying silent. Read-only on GitHub. Runs in company-worker from host cron:
    docker exec company-worker python -m app.main_guard
"""
import os
import sys
import time

from app import enums, models
from app.notify import fingerprint, notifier

REPOSITORY = "Seerxo/Acthelm"
BRANCH = "main"
FOUNDERS = frozenset({"semihbugrasezer"})
CHECKPOINT = "main-guard"
PR_SHOWN_AFTER = 30                             # seconds: GitHub shows a PR as merged shortly after its merge is on main
APP_MERGE = "A merge by the merge App is expected only if you just authorized it in the Desk. "     # first: a long message is cut
MAX_DETAIL = 1500                               # characters of a message; a longer one says how much was cut
MAX_WALK, MAX_PAGES = 50, 10                    # commits per page, pages: branch commits of a merge count too


AGAIN = "on main again after it was taken off main"


class Degraded(Exception):
    pass


class Unlinked(Degraded):
    """main's history does not lead back to the last checked head. `head` is main now."""

    def __init__(self, head: str, message: str):
        super().__init__(message)
        self.head = head


def check(fetch, last_head: str | None, app_merge=None, judged: list | None = None) -> tuple[str, list[str]]:
    """(current head, problems: each starts with the full commit). fetch(path) -> parsed JSON, raising on any HTTP or network error.
    app_merge(login, number, head): whether a merge by that login is a recorded one (app/main_watch.py); without it, founder only.
    judged: the commits earlier checks found on main; the new ones are added. One of them found again was taken off main and
    put back, which no merge excuses a second time."""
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
            raise Unlinked(head, f"previous head {last_head} not within the last {len(by_sha)} commits "
                           "(history rewritten or too many commits): main must be checked by hand")
        chain.append(sha)
        sha = (commit.get("parents") or [{}])[0].get("sha")
    def merged_prs(sha):
        return [p for p in fetch(f"/repos/{REPOSITORY}/commits/{sha}/pulls") if p.get("merge_commit_sha") == sha and p.get("merged_at")
                and (p.get("base") or {}).get("ref") == BRANCH]      # merged into another branch, then pushed here: a push
    problems, waited = [], False
    for sha in reversed(chain):
        if sha in (judged or ()):
            problems.append(f"{sha}: {AGAIN}")
            continue
        merged = merged_prs(sha)
        if not merged and not waited:                                # once per check
            time.sleep(PR_SHOWN_AFTER)
            waited, merged = True, merged_prs(sha)
        if not merged:
            problems.append(f"{sha}: on main without a pull request merged into it (direct push)")
            continue
        pr = fetch(f"/repos/{REPOSITORY}/pulls/{merged[0]['number']}")
        who = ((pr.get("merged_by") or {}).get("login")) or "unknown"
        if who not in FOUNDERS and not (app_merge and app_merge(who, pr.get("number"), (pr.get("head") or {}).get("sha"))):
            problems.append(f"{sha}: PR #{pr.get('number')} merged by {who}, not the founder")
    if judged is not None:
        judged += [sha for sha in reversed(chain) if sha not in judged]
    return head, problems


def _record(db, event_type: str, severity: enums.Severity, title: str, detail: str, condition: str | None = None) -> None:
    """condition: what this alert is about. The notifier sends one alert per condition, so each new head of main is its own."""
    if len(detail) > MAX_DETAIL:
        shown = detail[:MAX_DETAIL - 60]
        detail = f"{shown} ... ({len(detail) - len(shown)} more characters not shown)"
    ev = models.Event(event_type=event_type, source="main-guard", severity=severity,
                      payload={"title": title, "message": detail, **({"condition_key": condition} if condition else {})},
                      dedupe_key=fingerprint(event_type, "main-guard", title + detail[:200]))
    db.add(ev)
    db.commit()
    db.refresh(ev)
    notifier.dispatch(db, ev)


def run(db, fetch) -> dict:
    row = db.get(models.ControlState, CHECKPOINT)
    last = (row.value or {}).get("head") if row else None
    try:
        head, problems = check(fetch, last)
    except Exception as error:            # any failure is reported, never a silent pass
        name = "Degraded" if isinstance(error, Degraded) else type(error).__name__      # one name: the alert is known by its text
        _record(db, "MAIN_GUARD_DEGRADED", enums.Severity.MEDIUM, "main guard could not check Seerxo/Acthelm main",
                f"{name}: {error}")
        return {"status": "DEGRADED", "error": name}
    if problems:
        _record(db, "MAIN_UNEXPECTED_CHANGE", enums.Severity.HIGH,
                f"Seerxo/Acthelm main changed outside a founder-merged PR ({len(problems)})",
                APP_MERGE + "; ".join(problems),
                condition=f"main:{head}")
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
