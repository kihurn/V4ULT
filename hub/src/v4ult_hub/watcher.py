"""Watches the vault and re-indexes a note once it has been quiet for a moment."""

import logging
import threading
import time
from collections.abc import Callable
from pathlib import Path

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer, is_conflict, is_ignored

__all__ = ["Debouncer", "VaultEventHandler", "is_ignored", "run_watcher"]

log = logging.getLogger(__name__)

# Not "opened"/"closed": the indexer's own reads raise those on Linux.
_CHANGES = {"created", "modified", "moved", "deleted"}
_TICK_S = 0.5
# Syncthing renames these into place; the hub never writes through such a name.
_SYNCTHING_TEMPS = (".syncthing.", "~syncthing~")


class Debouncer:
    def __init__(self, debounce_s: float, clock: Callable[[], float]) -> None:
        self._debounce_s = debounce_s
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict[str, float] = {}

    def notify(self, rel_path: str) -> None:
        with self._lock:
            self._pending[rel_path] = self._clock()

    def due(self) -> list[str]:
        with self._lock:
            now = self._clock()
            ready = [p for p, at in self._pending.items() if now - at >= self._debounce_s]
            for path in ready:
                del self._pending[path]
        return ready


class VaultEventHandler(FileSystemEventHandler):
    def __init__(self, vault: Path, indexer: Indexer, debouncer: Debouncer) -> None:
        self._vault = vault
        self._indexer = indexer
        self._debouncer = debouncer

    def dispatch(self, event: FileSystemEvent) -> None:
        if event.event_type not in _CHANGES:
            return
        # A directory's "modified" only echoes events its files raise themselves.
        if event.is_directory and event.event_type == "modified":
            return
        received = self._indexer.now()  # before any slow work: the arrival time
        delivery = event.event_type == "moved" and Path(event.src_path).name.startswith(
            _SYNCTHING_TEMPS
        )
        # A move is both ends: Syncthing delivers every file by renaming a temp file.
        for path in filter(None, (event.src_path, event.dest_path)):
            try:
                rel = Path(path).relative_to(self._vault).as_posix()
                self._changed(rel, received, delivery and path == event.dest_path)
                # A folder can leave or enter the vault without any per-file events, and
                # Windows reports its removal as a file event, so any non-.md path may be one.
                if event.event_type != "modified" and (
                    event.is_directory or not rel.lower().endswith(".md")
                ):
                    for child in self._indexer.paths_under(rel):
                        self._changed(child, received)
            except Exception:  # raising here would kill the observer thread
                log.exception("could not handle a change to %s", path)

    def _changed(self, rel_path: str, received: float, external: bool = False) -> None:
        if is_conflict(rel_path):  # before is_ignored, which also matches conflicts
            self._indexer.refresh_conflict(rel_path)
        elif not is_ignored(rel_path):
            self._indexer.record_change(rel_path, received, external)
            self._debouncer.notify(rel_path)


def run_watcher(
    settings: HubSettings,
    indexer: Indexer,
    stop: threading.Event,
    ready: threading.Event | None = None,
) -> None:
    """Block until ``stop`` is set. ``ready`` is set once changes are being seen."""
    debouncer = Debouncer(settings.debounce_s, time.monotonic)
    observer = Observer()
    handler = VaultEventHandler(settings.vault_path, indexer, debouncer)
    observer.schedule(handler, str(settings.vault_path), recursive=True)
    observer.start()
    try:
        if ready:
            ready.set()
        while not stop.wait(min(_TICK_S, settings.debounce_s)):
            for rel_path in debouncer.due():
                try:
                    indexer.index_path(rel_path)
                except Exception:  # one bad note must not stop the watcher
                    log.exception("could not index %s", rel_path)
            indexer.report_conflicts()  # here, so the observer never waits on the sink
    finally:
        observer.stop()
        observer.join()
