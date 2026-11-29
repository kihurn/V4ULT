"""The ``v4ult-hub`` service: index the vault, watch it, and serve the API."""

import argparse
import logging
import signal
import sys
import threading
from pathlib import Path

import uvicorn

from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.retry import run_retry_loop
from v4ult_hub.watcher import run_watcher

log = logging.getLogger(__name__)


def _settings(argv: list[str] | None) -> HubSettings:
    """The environment's settings, overridden by whatever the command line gives."""
    parser = argparse.ArgumentParser(prog="v4ult-hub")
    parser.add_argument("--vault", dest="vault_path", type=Path)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--rest-port", type=int)
    parser.add_argument("--mcp-port", type=int)
    given = vars(parser.parse_args(argv))
    return HubSettings(**{key: value for key, value in given.items() if value is not None})


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = _settings(argv)
    core = HubCore.build(settings)
    log.info("indexed %d note(s)", core.indexer.sync())
    app = create_app(core, settings.token)
    config = uvicorn.Config(
        app,
        host=settings.host,
        port=settings.rest_port,
        # The allowlist trusts the client address: only loopback may forward another.
        forwarded_allow_ips="127.0.0.1",
    )
    stop, watching = threading.Event(), threading.Event()
    threads = [
        threading.Thread(
            target=run_watcher, args=(settings, core.indexer, stop, watching), name="watcher"
        ),
        threading.Thread(target=run_retry_loop, args=(core,), kwargs={"stop": stop}, name="retry"),
    ]
    # uvicorn shuts down on SIGTERM, then raises it again: without this handler that
    # would kill the process before the threads are joined.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        for thread in threads:
            thread.start()
        if watching.wait(10):
            core.indexer.sync()  # whatever changed between the first sync and the watcher
        uvicorn.Server(config).run()
    finally:
        stop.set()
        for thread in threads:
            if thread.ident:
                thread.join()
        log.info("stopped")
