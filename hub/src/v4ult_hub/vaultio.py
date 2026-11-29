"""Every write the hub makes to the vault goes through here.

The vault belongs to the human: nothing here may lose or half-write their text.
"""

import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from v4ult_hub.indexer import Indexer, is_ignored

log = logging.getLogger(__name__)

CHANGELOG = "Assistant/Changelog.md"

_UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
_NAME_CHARS = 100
_NAME_BYTES = 240  # Linux allows 255 per filename, ".md" included
_REPLACE_LOCK = threading.Lock()  # between hub threads: hash check and replace are one step
_CHANGELOG_LOCK = threading.Lock()

_SEEDS = {
    "Assistant/Profile.md": "---\ntype: profile\nupdated: {today}\nsources: []\n---\n# Profile\n",
    "Assistant/Lexicon.md": "# Lexicon\n\n| term | respelling | stt_hint |\n| --- | --- | --- |\n",
    CHANGELOG: "# Changelog\n",
}


def sanitize_name(name: str) -> str:
    """A safe filename stem for ``name``; ``ValueError`` if nothing usable is left."""
    cleaned = _UNSAFE.sub("-", name).strip(". ")[:_NAME_CHARS]
    while len(cleaned.encode()) > _NAME_BYTES:
        cleaned = cleaned[:-1]
    cleaned = cleaned.strip(". ")
    if not cleaned or is_ignored(f"{cleaned}.md"):
        raise ValueError(f"unusable name: {name!r}")
    return cleaned


def safe_join(vault: Path, folder: str, name: str) -> Path:
    """``vault/folder/name``, or ``ValueError`` if it resolves outside ``vault/folder``."""
    path = vault / folder / name
    base = (vault / folder).resolve()
    resolved = path.resolve()
    if (
        not base.is_relative_to(vault.resolve())
        or resolved == base
        or not resolved.is_relative_to(base)
    ):
        raise ValueError(f"path escapes its folder: {folder!r} / {name!r}")
    return path


def read_file(path: Path) -> tuple[str | None, str | None]:
    """Text and content hash from one read; ``(None, None)`` if there is no file.

    Strict UTF-8: rewriting a file decoded with replacements would corrupt it.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return None, None
    return data.decode("utf-8"), hashlib.sha256(data).hexdigest()


def _content_hash(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def is_human_recent(
    path: Path, indexer: Indexer, now: float, grace_s: float, *, vault: Path
) -> bool:
    """Did someone other than the hub change ``path`` within the grace period?"""
    rel = path.relative_to(vault).as_posix()
    # Syncthing keeps the sender's mtime, so the arrival time counts as well.
    arrived = indexer.last_external_change(rel)
    if arrived is not None and now - arrived < grace_s:
        return True
    try:
        mtime = path.stat().st_mtime
    except FileNotFoundError:
        return False
    # abs: a bad clock on the desktop must not defer a file until that time comes.
    return abs(now - mtime) < grace_s and not indexer.is_own_write(rel, mtime)


def atomic_write(
    path: Path, text: str, expected_hash: str | None, indexer: Indexer, *, vault: Path
) -> bool:
    """Replace ``path`` with ``text`` if it still hashes to ``expected_hash``.

    ``None`` expects no file. Returns False, writing nothing, if the file differs.
    """
    rel = path.relative_to(vault).as_posix()
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not ".md", so the watcher ignores it; not a Syncthing prefix, which means "not ours".
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".v4ult-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            try:
                mode = stat.S_IMODE(path.stat().st_mode)
            except FileNotFoundError:
                mode = 0o644
            os.chmod(temp, mode)  # mkstemp makes files private
            os.fsync(file.fileno())
            # The replace keeps this mtime. Statting the target afterwards could pick up
            # a human's newer write and claim it as ours.
            mtime = os.fstat(file.fileno()).st_mtime
        with _REPLACE_LOCK:
            if _content_hash(path) != expected_hash:
                os.unlink(temp)
                return False
            indexer.mark_own_write(rel, mtime)  # before the watcher can see the change
            os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    # The write has happened: a failure from here on must not report it as undone.
    try:
        _sync_dir(path.parent)
        indexer.index_path(rel)
    except Exception:
        log.exception("wrote %s but could not finish up; the watcher will index it", rel)
    return True


def _sync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def append_changelog(
    vault: Path,
    op: str,
    target: str,
    text: str,
    source: str,
    clock: Callable[[], float],
    *,
    indexer: Indexer | None = None,
) -> None:
    op, target, text, source = (" ".join(value.split()) for value in (op, target, text, source))
    _append(vault, f"{op} {target}: {text} (source: {source})", clock, indexer)


def append_conflict_line(
    vault: Path, path: str, clock: Callable[[], float], *, indexer: Indexer | None = None
) -> None:
    """Raises on failure, so the conflict is reported again."""
    _append(vault, f"conflict {' '.join(path.splitlines())}", clock, indexer)


def _append(vault: Path, entry: str, clock: Callable[[], float], indexer: Indexer | None) -> None:
    """Append-only, and never deferred: a log line cannot overwrite anyone's text."""
    path = vault / CHANGELOG
    stamp = datetime.fromtimestamp(clock()).astimezone().isoformat(timespec="seconds")
    path.parent.mkdir(parents=True, exist_ok=True)
    with _CHANGELOG_LOCK, open(path, "a+b") as file:
        if file.seek(0, os.SEEK_END) == 0:
            file.write(_SEEDS[CHANGELOG].encode())
        else:
            file.seek(-1, os.SEEK_END)
            if file.read(1) != b"\n":
                file.write(b"\n")
        file.write(f"- {stamp} {entry}\n".encode(errors="replace"))
        file.flush()
        os.fsync(file.fileno())
        if indexer:
            indexer.mark_own_write(CHANGELOG, os.fstat(file.fileno()).st_mtime)


def seed_vault(vault: Path) -> None:
    """Create the files the hub expects, leaving existing ones untouched."""
    for rel, template in _SEEDS.items():
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(path, "xb") as file:
                file.write(template.format(today=date.today().isoformat()).encode())
        except FileExistsError:
            pass
