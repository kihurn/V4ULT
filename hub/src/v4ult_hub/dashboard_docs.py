"""The dashboard's view of the vault: the user's own reads and writes, byte for byte.

The dashboard user is the human, so there is no human-edit grace and nothing is queued.
``base_version`` is the guard: a note that changed since it was read is never overwritten.
"""

import hashlib
import logging
import os
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from v4ult_hub import vaultio
from v4ult_hub.dashboard_models import DeleteBody, DocBody, DocMeta, MoveBody, PutBody, TickBody
from v4ult_hub.documents import DocumentWriter, checkboxes, entry_named, relative_path
from v4ult_hub.indexer import Indexer, is_ignored

log = logging.getLogger(__name__)

_SOURCE = "dashboard"
_LOG_EVERY_S = 600.0  # autosave must not flood the Changelog


class VersionConflict(Exception):
    """``current`` is the note as it is now; None if it is gone or the new name is taken."""

    def __init__(self, current: DocBody | None) -> None:
        super().__init__("changed")
        self.current = current


class DashboardDocs:
    def __init__(
        self, vault: Path, indexer: Indexer, writer: DocumentWriter, clock: Callable[[], float]
    ) -> None:
        self._vault = vault
        self._indexer = indexer
        self._writer = writer
        self._clock = clock
        self._logged: dict[str, float] = {}  # when each note last got a Changelog line

    def read(self, path: str) -> DocBody:
        rel = relative_path(path)
        self._writer.resolve_readable(rel)
        current = self._current(rel)
        if current is None:
            raise FileNotFoundError(f"no such note: {path!r}")
        return current

    def put(self, path: str, body: PutBody) -> DocBody:
        return self.save(path, body)[0]

    def save(self, path: str, body: PutBody) -> tuple[DocBody, bool]:
        """``put``, and whether it made a new note."""
        rel = self._writable(path)
        current = self._current(rel)
        # Already as sent: the retry of a write whose answer was lost.
        if current and current.text == body.text:
            return current, False
        if (current.version if current else None) != body.base_version:
            raise VersionConflict(current)
        if current is None:
            self._check_new_name(rel)
        file = self._vault / rel
        if not vaultio.atomic_write(
            file, body.text, body.base_version, self._indexer, vault=self._vault
        ):
            raise VersionConflict(self._current(rel))
        self._written_by_user(rel)
        title = PurePosixPath(rel).stem
        if current is None:
            self._log("create", rel, title)
        elif self._clock() - self._logged.get(rel, float("-inf")) >= _LOG_EVERY_S:
            self._log("edit", rel, title)
        return self._body(rel, body.text), current is None

    def move(self, path: str, body: MoveBody) -> DocBody:
        rel, to = self._writable(path), self._writable(body.to)
        current = self._unchanged(rel, body.base_version)
        if to == rel:
            return current
        source, target = self._vault / rel, self._vault / to
        self._check_new_name(to, moving=source)
        if not vaultio.move_if_unchanged(source, target, current.version):
            raise VersionConflict(None if os.path.lexists(target) else self._current(rel))
        self._reindex(rel, to)
        self._written_by_user(to)
        self._log("move", rel, f"to {to}")
        return self._body(to, current.text)

    def delete(self, path: str, body: DeleteBody) -> None:
        rel = self._writable(path)
        self._unchanged(rel, body.base_version)
        trashed = vaultio.move_to_trash(
            self._vault / rel, body.base_version, vault=self._vault, clock=self._clock
        )
        if trashed is None:
            raise VersionConflict(self._current(rel))
        self._reindex(rel)
        self._log("delete", rel, f"moved to {trashed.relative_to(self._vault).as_posix()}")

    def tick(self, path: str, body: TickBody) -> DocBody:
        """Tick the first open checkbox, or untick the first done one.

        A note with frontmatter gets its ``status`` set too; one without gets none added.
        ``ValueError`` if it has neither.
        """
        rel = self._writable(path)
        current = self._unchanged(rel, body.base_version)
        bom, newline, head, content = vaultio.split_note(current.text)
        lines = content.split("\n")
        boxes = checkboxes(lines)
        if head is None and not boxes:
            raise ValueError("nothing to tick")
        flipping = [box for box in boxes if box[2] != body.done][:1]
        for number, marker, _, rest in flipping:
            lines[number] = f"{marker}[{'x' if body.done else ' '}]{rest}"
        if head is None:
            # ``bom`` is all that preceded the body. Unchanged stays byte for byte.
            text = bom + "\n".join(lines).replace("\n", newline) if flipping else current.text
        else:
            status = "done" if body.done else "todo"
            head = vaultio.set_frontmatter(head, {"status": f"status: {status}"})
            text = vaultio.join_note(bom, newline, head, "\n".join(lines))
        if text == current.text:
            return current
        if not vaultio.atomic_write(
            self._vault / rel, text, current.version, self._indexer, vault=self._vault
        ):
            raise VersionConflict(self._current(rel))
        self._written_by_user(rel)
        self._log("tick" if body.done else "untick", rel, PurePosixPath(rel).stem)
        return self._body(rel, text)

    def attachment_folder(self, folder: str) -> str:
        """Where the images of the notes in ``folder`` go, if the user may write there."""
        base = PurePosixPath(relative_path(folder))
        name = entry_named(self._vault / base, "Attachments") or "Attachments"
        rel = (base / name).as_posix()
        # Judged as a note would be: only notes have rules.
        self._check_new_name(self._writable(f"{rel}/_.md"))
        return rel

    def restored(self, rel: str, source: str) -> None:
        """A note is back from the trash."""
        self._reindex(rel)
        self._written_by_user(rel)
        self._log("restore", rel, f"from {source}")

    # -- where and what

    def _writable(self, path: str) -> str:
        rel = relative_path(path)
        self._writer.check_writable(rel)
        return rel

    def _read_only(self, rel: str) -> bool:
        try:
            self._writer.check_writable(rel)
        except PermissionError:
            return True
        return False

    def _check_new_name(self, rel: str, moving: Path | None = None) -> None:
        """Every part of a name about to be made must be one the desktop can hold too.

        Parts that already exist stay as they are: imported notes must remain editable.
        """
        directory = self._vault
        parts = rel.split("/")
        for number, part in enumerate(parts, 1):
            leaf = number == len(parts)
            found = entry_named(directory, part)
            if found == part:
                if not leaf and not (directory / part).is_dir():
                    raise PermissionError(f"not a folder in: {rel!r}")
            else:
                # A look-alike (case, invisible characters) cannot sync to Windows.
                if found is not None and directory / found != moving:
                    if leaf:
                        raise VersionConflict(None)
                    raise PermissionError(f"folder name differs only in form: {rel!r}")
                name = part[: -len(".md")] if leaf else part
                try:
                    clean = vaultio.sanitize_name(name)
                except ValueError:
                    clean = None
                if clean != name:
                    raise PermissionError(f"unusable name in: {rel!r}")
            directory /= part

    def _current(self, rel: str) -> DocBody | None:
        path = self._vault / rel
        if path.is_dir():
            raise PermissionError(f"not a note: {rel!r}")
        # Strict UTF-8 (``ValueError``): text decoded with replacements would be saved so.
        try:
            text, _ = vaultio.read_file(path)
        except NotADirectoryError:  # Linux's answer where a parent is a file
            return None
        return None if text is None else self._body(rel, text)

    def _unchanged(self, rel: str, base_version: str) -> DocBody:
        current = self._current(rel)
        if current is None:
            raise FileNotFoundError(f"no such note: {rel!r}")
        if current.version != base_version:
            raise VersionConflict(current)
        return current

    def _body(self, rel: str, text: str) -> DocBody:
        version = hashlib.sha256(text.encode()).hexdigest()
        return DocBody(path=rel, text=text, version=version, read_only=self._read_only(rel))

    # -- after a change

    def _reindex(self, *paths: str) -> None:
        try:
            for rel in paths:
                self._indexer.index_path(rel)
        except Exception:
            log.exception("changed %s but could not index it; the watcher will", paths)

    def _written_by_user(self, rel: str) -> None:
        """Count the write as the human's, so agents wait out the grace before theirs."""
        self._indexer.record_change(rel, external=True)

    def _log(self, name: str, rel: str, entry: str) -> None:
        self._logged[rel] = self._clock()
        try:
            vaultio.append_changelog(
                self._vault, name, rel, entry, _SOURCE, self._clock, indexer=self._indexer
            )
        except OSError:  # the change is made; reporting failure would be wrong
            log.exception("changed %s but could not log it", rel)

    # Last: the name would shadow ``list`` in the annotations of methods after it.
    def list(self) -> list[DocMeta]:
        # shortcut: re-hashes every note per list; cache by (mtime, size) if the vault
        # grows past a few thousand notes.
        found = []
        for path in sorted(self._vault.rglob("*.[mM][dD]")):
            rel = path.relative_to(self._vault).as_posix()
            if any(part.startswith(".") for part in rel.split("/")) or is_ignored(rel):
                continue
            try:
                self._writer.resolve_readable(rel)
                data = path.read_bytes()
                data.decode()  # one that cannot be opened is not listed
                modified = path.stat().st_mtime
            except (OSError, UnicodeDecodeError):
                continue  # gone since the walk, a link leading outside, or not UTF-8
            where = PurePosixPath(rel)
            folder = "" if str(where.parent) == "." else str(where.parent)
            found.append(
                DocMeta(
                    path=rel,
                    title=where.stem,
                    folder=folder,
                    modified=modified,
                    version=hashlib.sha256(data).hexdigest(),
                    read_only=self._read_only(rel),
                )
            )
        return found
