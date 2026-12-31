"""The ``v4ult-hub`` service: index the vault, watch it, and serve the API."""

import argparse
import asyncio
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path, PurePosixPath

import uvicorn

from v4ult_hub import vaultio
from v4ult_hub.api import create_app
from v4ult_hub.cleanup import Change, run_nightly
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.format import tidy_assistant
from v4ult_hub.indexer import Indexer
from v4ult_hub.mcp_server import create_mcp_app
from v4ult_hub.planner import ring_by
from v4ult_hub.push import Push
from v4ult_hub.retry import run_retry_loop
from v4ult_hub.watcher import run_watcher

log = logging.getLogger(__name__)

_WATCHER_READY_S = 10.0
_JOIN_S = 10.0
_DRAIN_S = 5  # for requests in flight at shutdown


_POLLED = ("/vault/v1/timers", "/app/v1/timers", "/app/v1/map")


def tidy_memory_notes(
    settings: HubSettings, indexer: Indexer, clock: Callable[[], float] = time.time
) -> list[Change]:
    """The nightly run's last step: tidy the hub's own notes and ``index.md``, by rules alone.
    One that fails is logged, and the other still runs."""
    changes = []
    try:
        result = tidy_assistant(
            settings.vault_path,
            settings.data_dir,
            indexer,
            grace_s=settings.human_edit_grace_s,
            clock=clock,
        )
        changes += [
            Change(kind="tidy", path=rel, title=PurePosixPath(rel).stem, detail="Spacing and lists")
            for rel in result.changed
        ]
    except Exception:
        log.exception("the memory notes' tidy-up failed")
    try:
        if vaultio.rebuild_index(settings.vault_path, indexer):
            detail = "List of notes updated"
            changes.append(Change(kind="index", path=vaultio.INDEX, title="index", detail=detail))
    except Exception:
        log.exception("could not rebuild index.md")
    return changes


def _quiet_polling(record: logging.LogRecord) -> bool:
    """False for a timer poll that succeeded: it would fill the journal."""
    try:
        _, method, path, _, status = record.args
    except (TypeError, ValueError):
        return True
    return not (method == "GET" and path.partition("?")[0] in _POLLED and status < 300)


def _settings(argv: list[str] | None) -> HubSettings:
    """The environment's settings, overridden by whatever the command line gives."""
    parser = argparse.ArgumentParser(prog="v4ult-hub")
    parser.add_argument("--vault", dest="vault_path", type=Path)
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--rest-port", type=int)
    parser.add_argument("--mcp-port", type=int)
    given = vars(parser.parse_args(argv))
    return HubSettings(**{key: value for key, value in given.items() if value is not None})


def _dashboard_server(
    settings: HubSettings, core: HubCore, push: Push | None = None
) -> uvicorn.Server | None:
    """The dashboard's listener, or None while no owner is set."""
    if not settings.dashboard_owner:
        return None
    app = create_dashboard_app(core, settings.dashboard_owner, settings.dashboard_static, push)
    config = uvicorn.Config(
        app,
        host=settings.dashboard_host,
        port=settings.dashboard_port,
        proxy_headers=False,  # the owner check must see the real peer
        timeout_graceful_shutdown=_DRAIN_S,
    )
    return uvicorn.Server(config)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    settings = _settings(argv)
    core = HubCore.build(settings)
    log.info("indexed %d note(s)", core.indexer.sync())
    app = create_app(core, settings.token)
    # No proxy headers: the allowlist must see the real peer, loopback included.
    config = uvicorn.Config(app, host=settings.host, port=settings.rest_port, proxy_headers=False)
    http = uvicorn.Server(config)
    mcp = uvicorn.Server(
        uvicorn.Config(
            create_mcp_app(core, settings.token),
            host=settings.host,
            port=settings.mcp_port,
            proxy_headers=False,
            lifespan="on",  # the MCP app cannot serve without it
            timeout_graceful_shutdown=_DRAIN_S,
        )
    )
    push = Push.from_settings(settings)  # one for the routes and the scheduler
    push.sources.append(core.calendar.due)
    dashboard = _dashboard_server(settings, core, push)
    # After every Config, which sets uvicorn's logging up.
    logging.getLogger("uvicorn.access").addFilter(_quiet_polling)
    core.planner.closing = lambda: http.should_exit
    stop, watching, failed = threading.Event(), threading.Event(), threading.Event()

    def essential(name: str, work: Callable[[], None]) -> threading.Thread:
        """A thread the service cannot do without: if it ends early, so does the process."""

        def run() -> None:
            try:
                work()
            except Exception:
                log.exception("%s crashed", name)
            except SystemExit:  # uvicorn's answer to a port in use, already logged
                pass
            finally:
                if not stop.is_set():
                    log.error("%s stopped; shutting down", name)
                    failed.set()
                    http.should_exit = True
                    watching.set()  # nothing left to wait for at start-up

        # Daemon: a thread stuck while starting or stopping must not keep the process alive.
        return threading.Thread(target=run, name=name, daemon=True)

    watcher = essential("watcher", lambda: run_watcher(settings, core.indexer, stop, watching))
    # In its own thread uvicorn leaves signals alone: REST's shutdown stops these too.
    others = {"mcp": mcp} | ({"dashboard": dashboard} if dashboard else {})
    listeners = [
        essential(name, lambda server=server: asyncio.run(server.serve()))
        for name, server in others.items()
    ]
    retry = threading.Thread(
        target=run_retry_loop, args=(core,), kwargs={"stop": stop}, name="retry"
    )
    # Daemon, like the listeners: a send stuck on the network must not block the exit.
    scheduler = threading.Thread(target=push.run, args=(stop,), name="push", daemon=True)
    nightly = threading.Thread(
        target=run_nightly,
        args=(core.cleanup, stop),
        kwargs={"then": lambda: tidy_memory_notes(settings, core.indexer)},
        name="cleanup",
        daemon=True,
    )
    # Daemon for the same reason: iCloud may be slow to answer.
    syncer = threading.Thread(target=core.calendar.run, args=(stop,), name="calendar", daemon=True)
    # Runs with push off too: the app and the helper read what it marks.
    timers = threading.Thread(
        target=core.planner.run,
        args=(stop, ring_by(push, core.planner)),
        name="timers",
        daemon=True,
    )
    core.watcher_alive = watcher.is_alive
    # uvicorn shuts down on SIGTERM, then raises it again: without this handler that
    # would kill the process before the threads are joined.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        watcher.start()
        retry.start()
        nightly.start()
        if not watching.wait(_WATCHER_READY_S):
            log.error("the watcher was not ready within %g s", _WATCHER_READY_S)
            sys.exit(1)
        if failed.is_set():
            sys.exit(1)
        core.indexer.sync()  # whatever changed between the first sync and the watcher
        for thread in listeners:
            thread.start()
        timers.start()
        if push.enabled:
            scheduler.start()
        if core.calendar.enabled:
            syncer.start()
        http.run()
    finally:
        stop.set()
        core.calendar.wake(force=True)
        core.planner.wake()
        for server in others.values():
            server.should_exit = True
        for thread in (*listeners, watcher, scheduler, nightly, syncer, timers):
            if thread.ident:
                thread.join(_JOIN_S)
        if retry.ident:
            retry.join()
        log.info("stopped")
    if failed.is_set():
        sys.exit(1)
