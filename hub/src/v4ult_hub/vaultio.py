"""Every write the hub makes to the vault goes through here.

The vault belongs to the human: nothing here may lose or half-write their text.
"""

import ctypes
import errno
import hashlib
import logging
import os
import re
import stat
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from datetime import date, datetime
from itertools import count
from pathlib import Path

import yaml
from frontmatter.default_handlers import SafeLoader

from v4ult_hub.indexer import Indexer, is_ignored
from v4ult_hub.notes import visible
from v4ult_hub.vault_layout import GENERATED, INDEX, PROFILE, SEEDS, build_index

log = logging.getLogger(__name__)

CHANGELOG = "Assistant/Changelog.md"

_UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
_NAME_CHARS = 100
_NAME_BYTES = 240  # Linux allows 255 per filename, ".md" included
# Windows reserves these names, with or without an extension; Syncthing could not
# deliver such a note to the desktop.
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{port}{digit}" for port in ("COM", "LPT") for digit in "0123456789\u00b9\u00b2\u00b3"
}
_REPLACE_LOCK = threading.Lock()  # between hub threads: hash check and replace are one step
_CHANGELOG_LOCK = threading.Lock()

# Filesystems without hard links answer link() with one of these.
_NO_LINK = {errno.EPERM, errno.EOPNOTSUPP, errno.ENOSYS, errno.EXDEV, errno.EINVAL}
_NO_EXCHANGE = {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1
_RENAME_EXCHANGE = 2
_renameat2 = (
    getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if sys.platform == "linux"
    else None
)
if _renameat2:
    _renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]

_SEEDS = {
    **SEEDS,
    PROFILE: "---\ntype: profile\nupdated: {today}\nsources: []\n---\n# Profile\n",
    "Assistant/Lexicon.md": "# Lexicon\n\n| term | respelling | stt_hint |\n| --- | --- | --- |\n",
    CHANGELOG: "# Changelog\n",
}


def sanitize_name(name: str) -> str:
    """A safe filename stem for ``name``; ``ValueError`` if nothing usable is left."""
    name = visible(name)  # an invisible character would make a look-alike of another name
    cleaned = _cap(_UNSAFE.sub("-", name).strip(". "))
    first, dot, rest = cleaned.partition(".")
    if first.rstrip(" ").upper() in _RESERVED:
        cleaned = _cap(f"{first.rstrip(' ')}_{dot}{rest}")
    if not cleaned or is_ignored(f"{cleaned}.md"):
        raise ValueError(f"unusable name: {name!r}")
    return cleaned


def _cap(name: str, limit: int = _NAME_BYTES) -> str:
    name = name[:_NAME_CHARS]
    while len(name.encode()) > limit:
        name = name[:-1]
    return name.strip(". ")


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
    ours = os.fstat(fd).st_ino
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
            # A rename or link keeps this mtime. Statting the target afterwards could
            # pick up a human's newer write and claim it as ours.
            mtime = os.fstat(file.fileno()).st_mtime
        with _REPLACE_LOCK:
            if _content_hash(path) != expected_hash:
                return False
            indexer.mark_own_write(rel, mtime)  # before the watcher can see the change
            if expected_hash is None:
                written = _create(temp, path, data, indexer, rel)
            else:
                written = _overwrite(temp, path, expected_hash, ours)
        if not written:
            return False
    finally:
        _discard(temp, ours)
    # The write has happened: a failure from here on must not report it as undone.
    try:
        sync_dir(path.parent)
        indexer.index_path(rel)
    except Exception:
        log.exception("wrote %s but could not finish up; the watcher will index it", rel)
    return True


def _create(temp: str, path: Path, data: bytes, indexer: Indexer, rel: str) -> bool:
    """Put a new file at ``path``; False if one has appeared there. Never overwrites."""
    try:
        os.link(temp, path)  # unlike a rename, fails if the target exists
        return True
    except FileExistsError:
        return False
    except OSError as error:
        if error.errno not in _NO_LINK:
            raise
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        fd = os.open(path, flags, 0o644)
    except FileExistsError:
        return False
    created = os.fstat(fd).st_ino
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
            indexer.mark_own_write(rel, os.fstat(file.fileno()).st_mtime)
    except BaseException:
        _discard(path, created)  # half a note is worse than none
        raise
    return True


def _overwrite(temp: str, path: Path, expected_hash: str, ours: int) -> bool:
    """Move ``temp`` over ``path`` without destroying a version nobody has read."""
    try:
        swapped = _exchange(temp, path)
    except FileNotFoundError:
        return False
    if not swapped:
        # shortcut: without renameat2 a change between the hash check and here is lost;
        # only Linux closes that window.
        os.replace(temp, path)
        return True
    # ``temp`` now holds whatever was at ``path``: check it before throwing it away.
    try:
        unchanged = _content_hash(Path(temp)) == expected_hash
    except BaseException:
        _swap_back(temp, path, ours)
        raise
    if not unchanged:
        _swap_back(temp, path, ours)
        return False
    try:
        os.unlink(temp)
    except OSError:
        log.exception("wrote %s but could not remove %s", path, temp)
    return True


def _exchange(first: str, second: Path) -> bool:
    """Atomically swap two files. False if this system cannot."""
    return _rename_flagged(first, second, _RENAME_EXCHANGE)


def _rename_flagged(first: str | Path, second: Path, flag: int) -> bool:
    """``renameat2`` with ``flag``. False if this system cannot; raises on other errors."""
    if _renameat2 is None:
        return False
    if not _renameat2(_AT_FDCWD, os.fsencode(first), _AT_FDCWD, os.fsencode(second), flag):
        return True
    code = ctypes.get_errno()
    if code in _NO_EXCHANGE:
        return False
    raise OSError(code, os.strerror(code), str(second))


def _rename_new(source: Path, target: Path) -> bool:
    """Move ``source`` to ``target`` unless something is there. False if something is."""
    try:
        if _rename_flagged(source, target, _RENAME_NOREPLACE):
            return True
    except FileExistsError:
        return False
    try:
        inode = os.lstat(source).st_ino
        os.link(source, target)  # fails if the target exists
    except FileExistsError:
        return False
    except OSError as error:
        if error.errno not in _NO_LINK:
            raise
        # shortcut: without hard links another process could create the target between
        # the test and the rename; neither Linux nor NTFS takes this path.
        if os.path.lexists(target):
            return False
        os.rename(source, target)
        return True
    _discard(source, inode)  # not a newer file that has since taken the name
    return True


def create_bytes(path: Path, data: bytes) -> bool:
    """A new file at ``path``, whole or not at all. False if something is there."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".v4ult-", suffix=".tmp")
    ours = os.fstat(fd).st_ino
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.chmod(temp, 0o644)
            os.fsync(file.fileno())
        return move_new(Path(temp), path)
    finally:
        _discard(temp, ours)


def move_new(source: Path, target: Path) -> bool:
    """Move ``source`` to ``target``, making its folders. False if something is there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    if not _rename_new(source, target):
        return False
    try:
        sync_dir(target.parent)
        sync_dir(source.parent)
    except OSError:
        log.exception("moved %s but could not sync the folders", target)
    return True


def file_hash(path: Path) -> str | None:
    return _content_hash(path)


def _trash_names(path: Path, vault: Path, clock: Callable[[], float]) -> Iterator[Path]:
    """Where ``path`` may go under ``.trash/``: its own name first, then stamped ones."""
    rel = path.relative_to(vault)
    folder = safe_join(vault, ".", (Path(".trash") / rel).as_posix()).parent
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(clock()).strftime("%Y%m%d-%H%M%S")
    stem = _cap(path.stem, 180)

    def names() -> Iterator[Path]:
        yield folder / path.name
        yield folder / f"{stem} {stamp}.md"
        for attempt in count(2):
            yield folder / f"{stem} {stamp}-{attempt}.md"

    return names()


def copy_to_trash(path: Path, data: bytes, *, vault: Path, clock: Callable[[], float]) -> Path:
    """Keep ``data``, the text ``path`` holds now, under ``.trash/``; the note stays put."""
    mtime = path.stat().st_mtime
    target = next(t for t in _trash_names(path, vault, clock) if create_bytes(t, data))
    try:
        os.utime(target, (mtime, mtime))  # a restore reads a stamp older than this as a name
    except OSError:
        log.exception("could not date %s", target)
    return target


def move_to_trash(
    path: Path, expected_hash: str, *, vault: Path, clock: Callable[[], float]
) -> Path | None:
    """Soft delete: move ``path`` under ``.trash/``, overwriting nothing.

    None, with the file left in place, if it no longer hashes to ``expected_hash``.
    """
    names = _trash_names(path, vault, clock)
    try:
        target = next(t for t in names if _rename_new(path, t))
    except FileNotFoundError:
        return None
    return target if _confirm_move(path, target, expected_hash) else None


def move_if_unchanged(path: Path, target: Path, expected_hash: str) -> bool:
    """Rename ``path`` to ``target``, overwriting nothing.

    False, with the file left in place, if ``target`` is taken or ``path`` no longer
    hashes to ``expected_hash``. ``FileNotFoundError`` if ``path`` is gone.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    return _rename_new(path, target) and _confirm_move(path, target, expected_hash)


def _confirm_move(path: Path, target: Path, expected_hash: str) -> bool:
    """Whatever was moved must be what the caller saw; anything else is put back."""
    try:
        unchanged = _content_hash(target) == expected_hash
    except BaseException:
        _restore(target, path)
        raise
    if not unchanged:
        _restore(target, path)
        return False
    try:
        sync_dir(target.parent)
        sync_dir(path.parent)
    except OSError:
        log.exception("moved %s but could not sync the folders", path)
    return True


def _restore(moved: Path, path: Path) -> None:
    """Put a wrongly moved version back; beside a newer file if one has appeared."""
    if _rename_new(moved, path):
        return
    # Nobody has seen this text: left where it went, it would stay hidden.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    kept = _conflict_path(path, stamp)
    attempt = 1
    while not _rename_new(moved, kept):
        attempt += 1
        kept = _conflict_path(path, f"{stamp}-{attempt}")
    log.error("a new %s appeared; the version being moved is kept in %s", path, kept)


def _swap_back(temp: str, path: Path, ours: int) -> None:
    """Undo an exchange. ``ours`` is the inode of the hub's file."""
    try:
        if _exchange(temp, path):
            if os.lstat(temp).st_ino != ours:  # a second write landed in the gap
                _show_as_conflict(temp, path)
            return
    except OSError:
        log.exception("could not swap %s back", path)
    _show_as_conflict(temp, path)


def _conflict_path(path: Path, tag: str) -> Path:
    return path.with_name(f"{_cap(path.stem, 180)}.sync-conflict-v4ult-{tag}.md")


def _show_as_conflict(temp: str, path: Path) -> None:
    """Someone's text is stuck under a hidden name: show it to them as a sync conflict."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    unique = Path(temp).stem.removeprefix(".v4ult-")  # a rename would overwrite
    kept = _conflict_path(path, f"{stamp}-{unique}")
    log.error("a newer version of %s is kept in %s", path, kept)
    os.rename(temp, kept)


def _discard(path: str | Path, inode: int) -> None:
    """Remove ``path`` only if it is still the file we made."""
    try:
        if os.lstat(path).st_ino == inode:
            os.unlink(path)
    except FileNotFoundError:
        pass
    except OSError:
        log.exception("could not remove %s", path)


def sync_dir(directory: Path) -> None:
    if os.name != "posix":
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class FrontmatterError(ValueError):
    """The note's frontmatter cannot be read or safely changed."""


def split_note(text: str) -> tuple[str, str, str | None, str]:
    """``(prefix, line ending, frontmatter or None, body)``, the last two with ``\\n`` endings.

    The prefix is what stands before the frontmatter: a BOM, blank lines, or nothing.
    """
    bom = "\ufeff" if text.startswith("\ufeff") else ""
    newline = "\r\n" if "\r\n" in text else "\n"
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    lines = text.split("\n")
    # Blank lines may come first, as the search parser allows.
    start = next((i for i, line in enumerate(lines) if line.strip()), 0)
    if lines[start].rstrip() == "---":
        for end in range(start + 1, len(lines)):
            if lines[end].rstrip() == "---":
                prefix = bom + "".join(line + newline for line in lines[:start])
                head = "\n".join(lines[start + 1 : end])
                return prefix, newline, head, "\n".join(lines[end + 1 :])
    return bom, newline, None, text


def join_note(prefix: str, newline: str, head: str, body: str) -> str:
    return prefix + f"---\n{head}\n---\n{body}".replace("\n", newline)


def load_frontmatter(head: str) -> dict:
    try:
        # The search parser's loader, so that reading and search agree.
        meta = yaml.load(head, Loader=SafeLoader)
    except (yaml.YAMLError, ValueError, RecursionError):
        meta = head  # not a mapping, so rejected below
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise FrontmatterError("frontmatter is not valid YAML")
    return meta


def set_frontmatter(
    head: str | None, updates: dict[str, str], defaults: dict[str, str] | None = None
) -> str:
    """Set keys by editing their lines, so everything else stays as typed.

    ``updates`` and ``defaults`` map a key to its rendered YAML; a default is only added
    when the key is missing.
    """
    defaults = defaults or {}
    meta = load_frontmatter(head or "")
    lines = head.split("\n") if head else []
    for key, rendered in updates.items():
        _set_key(lines, key, rendered)
    lines += [rendered for key, rendered in defaults.items() if key not in meta]
    result = "\n".join(lines)

    def others(mapping: dict) -> str:
        kept = {k: v for k, v in mapping.items() if k not in {*updates, *defaults}}
        return _digest(kept, {})

    # Line editing cannot handle every YAML shape; refuse rather than damage one.
    try:
        changed = others(load_frontmatter(result)) != others(meta)
    except FrontmatterError:
        changed = True
    if changed:
        raise FrontmatterError("frontmatter cannot be updated safely")
    return result


def _digest(value: object, seen: dict[int, str]) -> str:
    """Equal for equal YAML values. Each object is visited once: aliases cannot explode it."""
    if id(value) not in seen:
        seen[id(value)] = "..."  # met again inside itself
        if isinstance(value, dict):
            parts = [_digest(part, seen) for pair in value.items() for part in pair]
        elif isinstance(value, (list, tuple, set)):
            parts = [_digest(part, seen) for part in value]
        else:
            parts = [repr(value)]
        text = f"{type(value).__name__}:{','.join(parts)}"
        seen[id(value)] = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    return seen[id(value)]


def _set_key(lines: list[str], key: str, rendered: str) -> None:
    """Replace a top-level key and its continuation lines, or append it."""
    pattern = re.compile(rf"""(['"]?){re.escape(key)}\1\s*:""")
    for start, line in enumerate(lines):
        if pattern.match(line):
            end = start + 1
            while end < len(lines) and lines[end].startswith((" ", "\t", "-")):
                end += 1
            lines[start:end] = rendered.split("\n")
            return
    lines.extend(rendered.split("\n"))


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


def rebuild_index(vault: Path, indexer: Indexer) -> bool:
    """Write ``index.md`` if it differs. Only the hub's own: a file of yours is left alone."""
    path = vault / INDEX
    text, digest = read_file(path)
    if text is not None and not text.startswith(GENERATED):
        log.warning("%s is not generated by the hub; not rewriting it", INDEX)
        return False
    new = build_index(vault)
    if new == text:
        return False
    return atomic_write(path, new, digest, indexer, vault=vault)
