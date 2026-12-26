"""What is in ``.trash/``, and the way back. Nothing here deletes."""

import hashlib
import re
from collections.abc import Callable
from datetime import datetime
from itertools import count
from pathlib import Path, PurePosixPath

from fastapi import APIRouter

from v4ult_hub import vaultio
from v4ult_hub.dashboard_docs import DashboardDocs
from v4ult_hub.dashboard_models import RestoreBody, Restored, TrashEntry
from v4ult_hub.documents import entry_named, relative_path
from v4ult_hub.indexer import is_ignored

_TRASH = ".trash"
_STAMP = re.compile(r" (\d{8}-\d{6})(?:-\d+)?$")  # what ``move_to_trash`` adds on a clash


def _origin(file: Path) -> tuple[str, float]:
    """The name the note had, and when it was deleted, as far as the file tells."""
    info = file.stat()
    match = _STAMP.search(file.stem)
    if match:
        try:
            stamp = datetime.strptime(match[1], "%Y%m%d-%H%M%S").timestamp()
        except ValueError:
            stamp = None
        # A note is deleted after its last edit: an earlier stamp is part of its own name.
        if stamp is not None and stamp >= info.st_mtime - 1:
            return file.stem[: match.start()] + file.suffix, stamp
    # A rename keeps mtime; on Linux it sets ctime.
    return file.name, max(info.st_mtime, info.st_ctime)


def scan(vault: Path) -> list[tuple[float, Path, TrashEntry]]:
    """The notes in the trash, newest first. No link is followed, so none leads elsewhere."""
    trash = vault / _TRASH
    real = vault.resolve() / _TRASH
    if trash.resolve() != real:
        return []
    found = []
    for file in trash.rglob("*.[mM][dD]"):
        inside = file.relative_to(trash)
        try:
            if file.resolve() != real / inside or not file.is_file():
                continue
            name, deleted = _origin(file)
            path = (PurePosixPath(inside.as_posix()).parent / name).as_posix()
            key = hashlib.sha256(inside.as_posix().encode()).hexdigest()
        except (OSError, UnicodeEncodeError):
            continue  # gone since the walk, or a name that is not UTF-8
        if any(part.startswith(".") for part in path.split("/")) or is_ignored(path):
            continue
        entry = TrashEntry(
            id=key,
            path=path,
            title=PurePosixPath(path).stem,
            deleted_at=datetime.fromtimestamp(deleted).astimezone().isoformat(timespec="seconds"),
        )
        found.append((deleted, file, entry))
    return sorted(found, key=lambda item: item[0], reverse=True)


def restore(vault: Path, entry_id: str, check_writable: Callable[[str], None]) -> tuple[str, str]:
    """Move a trashed note back, overwriting nothing. ``(where it was, where it is)``."""
    match = next(((file, entry) for _, file, entry in scan(vault) if entry.id == entry_id), None)
    if match is None:
        raise FileNotFoundError("no such trash entry")
    file, entry = match
    *parents, leaf = entry.path.split("/")
    folders: list[str] = []
    for part in parents:  # a folder since renamed in case only is the same folder
        folders.append(entry_named(vault.joinpath(*folders), part) or part)
    check_writable(relative_path("/".join([*folders, leaf])))
    directory = vault.joinpath(*folders)
    title, suffix = vaultio._cap(entry.title, 180), PurePosixPath(leaf).suffix
    for number in count():
        if number:
            tag = "restored" if number == 1 else f"restored {number}"
            leaf = f"{title} ({tag}){suffix}"
        if entry_named(directory, leaf) is None and vaultio.move_new(file, directory / leaf):
            return file.relative_to(vault).as_posix(), "/".join([*folders, leaf])


def router(
    route_class: type, vault: Path, docs: DashboardDocs, check_writable: Callable[[str], None]
) -> APIRouter:
    api = APIRouter(route_class=route_class)

    @api.get("/trash")
    def listed() -> list[TrashEntry]:
        return [entry for _, _, entry in scan(vault)]

    @api.post("/trash/restore")
    def back(body: RestoreBody) -> Restored:
        source, rel = restore(vault, body.id, check_writable)
        docs.restored(rel, source)
        return Restored(path=rel)

    return api
