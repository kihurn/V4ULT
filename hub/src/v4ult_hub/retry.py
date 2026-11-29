"""Periodically retries the writes that were deferred while a human was editing."""

import logging
import threading

from v4ult_hub.core import HubCore

log = logging.getLogger(__name__)


def run_retry_loop(core: HubCore, interval_s: float = 5.0, *, stop: threading.Event) -> None:
    """Retry at once, then every ``interval_s`` until ``stop`` is set."""
    while not stop.is_set():
        # The first covers documents too: they share the memory writer's queue.
        for retry in (core.memory.retry_deferred, core.lexicon_writer.retry_deferred):
            try:
                retry()
            except Exception:  # one failing path must not stop the other, or the loop
                log.exception("could not retry deferred writes")
        stop.wait(interval_s)
