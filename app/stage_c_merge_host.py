"""The C6 merge executor's own process (compose service `stage-c-merge`, profile `stage-c-merge`, off by default).

It is the only process that receives the GitHub App key (/run/secrets/stage-c-merge-app.pem, group-read only). It runs
the executor's tick and nothing else: the Stage C worker no longer calls the executor, so the key is never mounted
into the worker or any container that can run a coder. The executor itself is unchanged (stage_c_merge_executor.tick):
it merges only under a live founder merge grant, through the existing merge gate, and does nothing unless enabled.
"""
import logging
import time

from app.db import SessionLocal
from app import stage_c_merge_executor

log = logging.getLogger("company.merge_host")
INTERVAL_S = 30


def main() -> int:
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
