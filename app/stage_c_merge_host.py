"""The merge host (compose service `company-stage-c-merge`, profile `stage-c-merge`, off by default).

It is the only process that receives the GitHub App key (/run/secrets/stage-c-merge-app.pem, group-read only), and it starts no
coder. Three loops: the executor's tick (merges, only under a live founder merge grant and through the existing merge gate), the
check of main (main_watch, also while the executor is disabled) and the merge host's own reviews (merge_review: the diff goes to
the reviewers through company-reasoner; no repository code runs here). The Stage C worker does not call the executor, so the key
is not mounted into the worker or any container that can run a coder.
"""
import logging
import os
import threading
import time

from sqlalchemy import event

from app.db import SessionLocal, engine
from app import merge_review, providers, stage_c_merge_executor, stage_c_merge_reader, stage_c_runner

log = logging.getLogger("company.merge_host")
INTERVAL_S = 30
WATCH_INTERVAL_S = 600
REVIEW_INTERVAL_S = 300                            # between two passes; merge_review._wait says when a head is asked again


def bound_lock_waits(engine) -> None:
    """Every connection this process opens waits a bounded time for a lock another session holds (a compromised worker can
    hold any), then gets an OperationalError, which the loops treat as "try again". A connection option, so that no
    transaction or rollback undoes it."""
    if engine.dialect.name == "postgresql":
        @event.listens_for(engine, "do_connect")
        def options(dialect, record, args, params):
            params["options"] = f"{params.get('options') or ''} -c lock_timeout={stage_c_merge_reader.ROW_LOCK_WAIT}".strip()


def _reviews() -> None:
    """The host's own reviews, beside the merge loop: a model call takes minutes and must not delay a merge or the heartbeat."""
    url = os.environ.get("REASONER_URL", "")
    reviewers = {p: stage_c_runner.provider_reviewer(providers.RemoteProvider(p, url)) for p in merge_review.PROVIDERS}
    reviewers[merge_review.FALLBACK] = stage_c_runner.provider_reviewer(providers.RemoteProvider("claude", url))
    while True:
        try:
            with SessionLocal() as db:                    # closing it rolls back what a failed pass left
                if done := stage_c_merge_reader.review_pass(db, reviewers):
                    log.info("merge review: %s", done)
        except Exception:  # noqa: BLE001 - retried next pass
            log.exception("merge review failed")
        time.sleep(REVIEW_INTERVAL_S)


def _watch() -> None:
    while True:
        unrevoked = []
        try:
            out = stage_c_merge_reader.watch_pass(on_unrevoked=stage_c_merge_reader._collect(unrevoked))
            log.info("main watch: %s", out)
        except Exception:  # noqa: BLE001 - main_watch.attention says when the check stopped
            log.exception("main watch failed")
        try:
            if unrevoked:
                with SessionLocal() as db:
                    stage_c_merge_reader._audit_read_tokens(db, unrevoked)
        except Exception:  # noqa: BLE001 - the check of main goes on without the database; the ledger has the warning
            log.exception("read token audit not recorded")
        time.sleep(WATCH_INTERVAL_S)


def main() -> int:
    bound_lock_waits(engine)                              # before the first connection
    threading.Thread(target=_watch, name="main-watch", daemon=True).start()
    threading.Thread(target=_reviews, name="reviews", daemon=True).start()
    while True:
        try:
            with SessionLocal() as db:
                if merged := stage_c_merge_executor.tick(db):
                    log.info("merge executor: %s", merged)
        except Exception:  # noqa: BLE001 - retried next pass; a failed pass does not end the process
            log.exception("merge host tick failed")
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    raise SystemExit(main())
