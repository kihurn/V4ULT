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
        self._path = path
        self._clock = clock
        self._lock = threading.Lock()
        self._records = 0
        self._warned = False
        self._db: sqlite3.Connection | None = None  # opened by the first use
        self._off = False

    def _open(self) -> sqlite3.Connection | None:
        """The connection, or None if the file cannot be opened. Call with the lock held."""
        if self._db is None and not self._off:
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                db = sqlite3.connect(
                    self._path, check_same_thread=False, timeout=0.1, isolation_level=None
                )
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=OFF")  # a row lost in a power cut is no harm
                db.execute(
                    "CREATE TABLE IF NOT EXISTS access(id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "at REAL, kind TEXT, tool TEXT, client TEXT, project TEXT, paths TEXT)"
                )
                self._prune(db)
                self._db = db
            except (OSError, sqlite3.Error):
                self._off = True
                log.warning("the access log is off: %s cannot be opened", self._path, exc_info=True)
        return self._db

    def record(self, kind: str, tool: str, client: str, project: str, paths: list[str]) -> None:
        try:
            row = (self._clock(), kind, tool, client, project, json.dumps(paths[:_MAX_PATHS]))
            with self._lock:
                db = self._open()
                if db is None:
                    return
                db.execute(
                    "INSERT INTO access(at, kind, tool, client, project, paths) "
                    "VALUES (?,?,?,?,?,?)",
                    row,
                )
                self._records += 1
                if self._records % _PRUNE_EVERY == 0:
                    self._prune(db)
        except Exception:
            if not self._warned:
                self._warned = True
                log.warning("could not record in the access log", exc_info=True)

    def since(self, after: int = 0, limit: int = 100) -> list[dict]:
        """Oldest first: the rows after the id ``after``, or without one the newest."""
        order = "ASC" if after else "DESC"
        try:
            with self._lock:
                db = self._open()
                if db is None:
                    return []
                found = db.execute(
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

    def last(self) -> int:
        """The newest row's id, 0 with none."""
        try:
            with self._lock:
                db = self._open()
                return (db.execute("SELECT max(id) FROM access").fetchone()[0] or 0) if db else 0
        except sqlite3.Error:
            return 0

    def _prune(self, db: sqlite3.Connection) -> None:
        db.execute("DELETE FROM access WHERE at < ?", (self._clock() - _KEEP_S,))
