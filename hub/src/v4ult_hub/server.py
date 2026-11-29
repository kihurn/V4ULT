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

_WATCHER_READY_S = 10.0
_WATCHER_JOIN_S = 10.0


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
    # No proxy headers: the allowlist must see the real peer, loopback included.
    config = uvicorn.Config(app, host=settings.host, port=settings.rest_port, proxy_headers=False)
    http = uvicorn.Server(config)
    stop, watching, failed = threading.Event(), threading.Event(), threading.Event()

    def watch() -> None:
        try:
            run_watcher(settings, core.indexer, stop, watching)
        except Exception:
            log.exception("the watcher crashed")
        finally:
            if not stop.is_set():  # without it the index goes stale: let systemd restart us
                log.error("the watcher stopped; shutting down")
                failed.set()
                http.should_exit = True

    # Daemon: a watcher stuck while starting must not keep the process alive.
    watcher = threading.Thread(target=watch, name="watcher", daemon=True)
    retry = threading.Thread(
        target=run_retry_loop, args=(core,), kwargs={"stop": stop}, name="retry"
    )
    core.watcher_alive = watcher.is_alive
    # uvicorn shuts down on SIGTERM, then raises it again: without this handler that
    # would kill the process before the threads are joined.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        watcher.start()
        retry.start()
        if not watching.wait(_WATCHER_READY_S):
            log.error("the watcher was not ready within %g s", _WATCHER_READY_S)
            sys.exit(1)
        core.indexer.sync()  # whatever changed between the first sync and the watcher
        http.run()
    finally:
        stop.set()
        if watcher.ident:
            watcher.join(_WATCHER_JOIN_S)
        if retry.ident:
            retry.join()
        log.info("stopped")
    if failed.is_set():
        sys.exit(1)
