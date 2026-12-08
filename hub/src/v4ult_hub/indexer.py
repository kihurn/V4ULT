"""Keeps the index in step with the vault and remembers who changed what."""

import logging
import stat
import threading
import time
from collections import deque
from collections.abc import Callable
from fnmatch import fnmatchcase
from pathlib import Path

from v4ult_hub.config import HubSettings
from v4ult_hub.embed import Embedder
from v4ult_hub.notes import CHUNKER_VERSION, parse_note
from v4ult_hub.store import Store
from v4ult_hub.vault_layout import INDEX

log = logging.getLogger(__name__)

_HIDDEN_DIRS = {".obsidian", ".trash", ".stversions"}
_IGNORED = (".syncthing.*", "~syncthing~*", "*.sync-conflict-*", *_HIDDEN_DIRS)
# Appended on every fact, it would repeat them all in search. Exact path: users may
# have their own notes called Changelog, and its sync conflicts are still tracked.
_IGNORED_PATHS = {"Assistant/Changelog.md", INDEX}  # index.md: hub-made, links every page
_OWN_KEPT_S = 60.0  # far past the grace, after which a mark cannot matter


def is_ignored(rel_path: str) -> bool:
    if not rel_path.lower().endswith(".md") or rel_path in _IGNORED_PATHS:
        return True
    return any(fnmatchcase(part, p) for part in rel_path.split("/") for p in _IGNORED)


def is_conflict(rel_path: str) -> bool:
    parts = rel_path.split("/")
    return (
        fnmatchcase(parts[-1], "*.sync-conflict-*")
        and parts[-1].lower().endswith(".md")
        and not parts[-1].startswith(".syncthing.")
        and _HIDDEN_DIRS.isdisjoint(parts)
    )


class Indexer:
    def __init__(
        self,
        settings: HubSettings,
        store: Store,
        embedder: Embedder,
        on_conflict: Callable[[str], None] = lambda p: None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._vault = settings.vault_path
        self._store = store
        self._embedder = embedder
        self._on_conflict = on_conflict
        self._clock = clock
        self._grace_s = settings.human_edit_grace_s
        self._store_lock = threading.Lock()  # makes "still current?" and the write one step
        self._state_lock = threading.Lock()
        self._own: dict[str, deque[tuple[float, float]]] = {}  # marked at, mtime
        self._seen: dict[str, deque[tuple[float, float | None]]] = {}  # arrived at, mtime then
        self._pruned_at = float("-inf")
        self._conflicts: set[str] = set()
        self._reported: set[str] = set()  # conflicts the sink has accepted
        self._report_lock = threading.Lock()

    # -- indexing

    def index_path(self, rel_path: str) -> None:
        """Parse, embed and upsert one note; drop it from the index if the file is gone."""
        for _ in range(3):
            before = None if is_ignored(rel_path) else self._stat(rel_path)
            if before is None:
                with self._store_lock:
                    if is_ignored(rel_path) or self._stat(rel_path) is None:
                        self._store.delete_note(rel_path)
                        return
                continue
            try:
                text = (self._vault / rel_path).read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                continue
            note = parse_note(rel_path, text)
            # Slow, so no lock is held: the file is re-checked afterwards.
            vectors = self._embedder.embed([c.embed_text for c in note.chunks])
            with self._store_lock:
                after = self._stat(rel_path)
                if after and (after.st_mtime_ns, after.st_size) == (
                    before.st_mtime_ns,
                    before.st_size,
                ):
                    self._store.upsert_note(note, before.st_mtime, vectors)
                    return
        log.warning("%s keeps changing; leaving it for the next change event", rel_path)

    def full_reindex(self) -> int:
        return self._scan(everything=True)

    def sync(self) -> int:
        """Index new or changed notes, drop deleted ones. Returns the number indexed."""
        if (
            self._store.stored_embed_model() != self._embedder.name
            or self._store.stored_chunker() != CHUNKER_VERSION
        ):
            return self.full_reindex()
        return self._scan(everything=False)

    def _scan(self, everything: bool) -> int:
        on_disk = {rel: self._stat(rel) for rel in self._files(self._vault)}
        indexed = self._store.note_mtimes()
        count = 0
        for rel, info in sorted(on_disk.items()):
            if info is None or is_ignored(rel):
                continue
            # "!=", not ">": Syncthing keeps the sender's mtime, which may be older.
            changed = indexed.get(rel) != info.st_mtime
            if changed:  # it may have arrived moments before the hub started
                self._try(self.record_change, rel)
            if everything or changed:
                count += self._try(self.index_path, rel)
        for rel in indexed.keys() - on_disk.keys():
            self._try(self.record_change, rel)
            self._try(self.index_path, rel)
        for rel in indexed.keys() & on_disk.keys():
            if is_ignored(rel):  # indexed before it was ignored
                self._try(self.index_path, rel)
        found = {rel for rel in on_disk if is_conflict(rel)}
        for rel in sorted(found.union(self.conflicts())):
            self._try(self.refresh_conflict, rel)
        self.report_conflicts()
        return count

    def _try(self, action: Callable[[str], None], rel_path: str) -> bool:
        try:
            action(rel_path)
        except Exception:
            log.exception("could not process %s", rel_path)
            return False
        return True

    def _stat(self, rel_path: str):
        try:
            info = (self._vault / rel_path).stat()
        except (FileNotFoundError, NotADirectoryError):
            return None
        return info if stat.S_ISREG(info.st_mode) else None

    def _files(self, root: Path) -> list[str]:
        return [p.relative_to(self._vault).as_posix() for p in root.rglob("*") if p.is_file()]

    def paths_under(self, rel_dir: str) -> list[str]:
        """Every file a change to this directory can affect: on disk now or known before."""
        # shortcut: reads every indexed path per call; query by prefix in the store if
        # vaults grow far past a few thousand notes.
        prefix = rel_dir + "/"
        known = [*self._store.note_mtimes(), *self.conflicts()]
        return sorted(
            {p for p in known if p.startswith(prefix)} | set(self._files(self._vault / rel_dir))
        )

    # -- who changed what

    def now(self) -> float:
        return self._clock()

    def mark_own_write(self, rel_path: str, mtime: float) -> None:
        with self._state_lock:
            now = self._clock()
            self._prune(now)
            self._own.setdefault(rel_path, deque()).append((now, mtime))

    def is_own_write(self, rel_path: str, mtime: float) -> bool:
        with self._state_lock:
            return any(own == mtime for _, own in self._own.get(rel_path, ()))

    def record_change(self, rel_path: str, at: float | None = None, external: bool = False) -> None:
        """``rel_path`` changed; ``at`` is when the event was received, if before now.

        ``external`` means someone else is known to have made it, whatever the mtime says.
        """
        at = self._clock() if at is None else at
        info = self._stat(rel_path)
        mtime = info.st_mtime if info else None
        with self._state_lock:
            self._prune(self._clock())
            if mtime is None:  # deleted or renamed away: only that fact still matters
                self._own.pop(rel_path, None)
                self._seen.pop(rel_path, None)
            seen = self._seen.setdefault(rel_path, deque())
            if external:
                mtime = None  # never matches an own mark, nor is replaced by a later one
            if seen and seen[-1][1] == mtime:  # one write fires several events
                seen.pop()
            seen.append((at, mtime))

    def _prune(self, now: float) -> None:
        """Forget what is too old to matter. The caller holds the state lock."""
        if now - self._pruned_at < self._grace_s:
            return
        self._pruned_at = now
        for history, keep_s in ((self._own, _OWN_KEPT_S), (self._seen, self._grace_s)):
            for rel_path in list(history):
                entries = history[rel_path]
                while entries and now - entries[0][0] > keep_s:
                    entries.popleft()
                if not entries:
                    del history[rel_path]

    def last_external_change(self, rel_path: str) -> float | None:
        """Newest change the hub did not write; may be forgotten once older than the grace."""
        # Judged now, not at event time: the event can beat the writer's mark_own_write.
        with self._state_lock:
            own = {mtime for _, mtime in self._own.get(rel_path, ())}
            return max(
                (at for at, mtime in self._seen.get(rel_path, ()) if mtime not in own),
                default=None,
            )

    # -- sync conflicts

    def refresh_conflict(self, rel_path: str) -> None:
        """Track or forget a sync-conflict file; ``report_conflicts`` tells the sink."""
        exists = self._stat(rel_path) is not None
        with self._state_lock:
            if exists:
                self._conflicts.add(rel_path)
            else:
                self._conflicts.discard(rel_path)
                self._reported.discard(rel_path)

    def report_conflicts(self) -> None:
        """Hand each unreported conflict to the sink; a failed one is retried next call."""
        # Non-blocking: the other caller is already reporting, and the sink may be slow.
        if not self._report_lock.acquire(blocking=False):
            return
        try:
            with self._state_lock:
                pending = sorted(self._conflicts - self._reported)
            for rel_path in pending:
                # No state or store lock here: the sink writes the vault and re-enters.
                try:
                    self._on_conflict(rel_path)
                except Exception:
                    log.exception("could not report conflict %s", rel_path)
                    continue
                with self._state_lock:
                    if rel_path in self._conflicts:
                        self._reported.add(rel_path)
        finally:
            self._report_lock.release()

    def conflicts(self) -> list[str]:
        with self._state_lock:
            return sorted(self._conflicts)
