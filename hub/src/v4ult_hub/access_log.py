"""What agents read and wrote through the hub: which tool, who, which notes. Never the words.

Its own file in the data directory, so it is never synced with the vault.
"""

import json
import logging
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)

_KEEP_S = 90 * 86400
_PRUNE_EVERY = 500
_MAX_PATHS = 20


class AccessLog:
    """Never raises: a log that cannot be kept must not cost a tool its answer."""

    def __init__(self, path: Path, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._records = 0
        self._warned = False
        self._db = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            db = sqlite3.connect(path, check_same_thread=False, timeout=0.1, isolation_level=None)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=OFF")  # a row lost in a power cut is no harm
            db.execute(
                "CREATE TABLE IF NOT EXISTS access(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "at REAL, kind TEXT, tool TEXT, client TEXT, project TEXT, paths TEXT)"
            )
            self._db = db
            self._prune()
        except (OSError, sqlite3.Error):
            log.warning("the access log is off: %s cannot be opened", path, exc_info=True)

    def record(self, kind: str, tool: str, client: str, project: str, paths: list[str]) -> None:
        if self._db is None:
            return
        try:
            row = (self._clock(), kind, tool, client, project, json.dumps(paths[:_MAX_PATHS]))
            with self._lock:
                self._db.execute(
                    "INSERT INTO access(at, kind, tool, client, project, paths) "
                    "VALUES (?,?,?,?,?,?)",
                    row,
                )
                self._records += 1
                if self._records % _PRUNE_EVERY == 0:
                    self._prune()
        except Exception:
            if not self._warned:
                self._warned = True
                log.warning("could not record in the access log", exc_info=True)

    def since(self, after: int = 0, limit: int = 100) -> list[dict]:
        """Oldest first: the rows after the id ``after``, or without one the newest."""
        if self._db is None:
            return []
        order = "ASC" if after else "DESC"
        try:
            with self._lock:
                found = self._db.execute(
                    "SELECT id, at, kind, tool, client, project, paths FROM access "
                    f"WHERE id > ? ORDER BY id {order} LIMIT ?",
                    (after, limit),
                ).fetchall()
        except sqlite3.Error:
            log.warning("could not read the access log", exc_info=True)
            return []
        names = ("id", "at", "kind", "tool", "client", "project")
        return [
            dict(zip(names, row, strict=False)) | {"paths": json.loads(row[-1])}
            for row in (found if after else reversed(found))
        ]

    def _prune(self) -> None:
        self._db.execute("DELETE FROM access WHERE at < ?", (self._clock() - _KEEP_S,))
