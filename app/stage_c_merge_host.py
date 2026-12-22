"""The C6 merge executor's own process (compose service `stage-c-merge`, profile `stage-c-merge`, off by default).

It is the only process that receives the GitHub App key (/run/secrets/stage-c-merge-app.pem, group-read only). It runs
the executor's tick and nothing else: the Stage C worker never calls the executor, so the key is never mounted into the
worker or any container that can run a coder. stage_c_merge_executor.tick merges only under a live founder merge grant,
through the existing merge gate, and does nothing unless enabled.
"""
import logging
import os
import threading
import time

from app.db import SessionLocal
from app import merge_review, providers, stage_c_merge_executor, stage_c_runner

log = logging.getLogger("company.merge_host")
INTERVAL_S = 30
WATCH_INTERVAL_S = 600
REVIEW_INTERVAL_S = 300                            # also the wait before a head without a verdict is asked again


def _reviews() -> None:
    """The host's own reviews, beside the merge loop: a model call takes minutes and must not delay a merge or the heartbeat."""
    url = os.environ.get("REASONER_URL", "")
    reviewers = {p: stage_c_runner.provider_reviewer(providers.RemoteProvider(p, url)) for p in merge_review.PROVIDERS}
    while True:
        with SessionLocal() as db:
            try:
                if done := stage_c_merge_executor.review_pass(db, reviewers):
                    log.info("merge review: %s", done)
            except Exception:  # noqa: BLE001 - retried next pass
                db.rollback()
                log.exception("merge review failed")
        time.sleep(REVIEW_INTERVAL_S)


def _watch() -> None:
    while True:
        unrevoked = []
        try:
            out = stage_c_merge_executor.watch_pass(on_unrevoked=lambda *a: unrevoked.append(a))
            log.info("main watch: %s", out)
        except Exception:  # noqa: BLE001 - the Desk shows a check that stopped (main_watch.attention)
            log.exception("main watch failed")
        try:
            for warning in unrevoked:
                with SessionLocal() as db:
                    stage_c_merge_executor._warn_read_token(db, *warning)
                    db.commit()
        except Exception:  # noqa: BLE001 - the check of main goes on without the database
            log.exception("read token warning not recorded")
        time.sleep(WATCH_INTERVAL_S)


def main() -> int:
    threading.Thread(target=_watch, name="main-watch", daemon=True).start()
    threading.Thread(target=_reviews, name="reviews", daemon=True).start()
    while True:
        with SessionLocal() as db:
            try:
                merged = stage_c_merge_executor.tick(db)
                if merged:
                    log.info("merge executor: %s", merged)
            except Exception:  # noqa: BLE001 - retried next pass; a failed pass never ends the process
                db.rollback()
                log.exception("merge executor tick failed")
        time.sleep(INTERVAL_S)


if __name__ == "__main__":
    raise SystemExit(main())
