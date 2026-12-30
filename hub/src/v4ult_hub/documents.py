"""Creates and edits documents (notes, lists, tasks) in the vault's category folders.

Everything under ``Assistant/`` is the memory writer's; this module refuses to write there.
"""

import hashlib
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from pathlib import Path, PurePosixPath

import yaml

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer, is_ignored
from v4ult_hub.notes import fold_name, jsonable
from v4ult_hub.store import Store
from v4ult_hub.vault_layout import is_memory
from v4ult_hub.vault_models import (
    ChecklistItem,
    DocumentAppend,
    DocumentCheck,
    DocumentCreate,
    DocumentList,
    DocumentMeta,
    DocumentOp,
    DocumentResponse,
    ReplaceResult,
    WriteResult,
)
from v4ult_hub.writer import DeferredQueue, Skip, list_items, normalize_fact, one_line, outcome

log = logging.getLogger(__name__)

_RESERVED_TYPES = {"person", "place", "preference", "event", "session", "profile"}
_CHECKBOX = re.compile(r"\[([ xX])\](\s+.*|)$")
_MAX_LISTED = 500
_NOT_REPLACED = {"type", "created", "updated", "source"}  # kept, or set by the hub


def _entries_named(directory: Path, name: str) -> list[str]:
    """Existing entries matching ``name`` in any case: the exact one first, then sorted."""
    if not directory.is_dir():
        return []
    wanted = fold_name(name)
    found = [p.name for p in directory.iterdir() if fold_name(p.name) == wanted]
    return sorted(found, key=lambda entry: (entry != name, entry))


def entry_named(directory: Path, name: str) -> str | None:
    """The entry ``name`` stands for. Windows cannot hold two cases of one name; Linux can."""
    return next(iter(_entries_named(directory, name)), None)


def checkboxes(lines: list[str]) -> list[tuple[int, str, bool, str]]:
    """``(line number, list marker, done, rest of line)`` for each checklist item."""
    found = []
    for number, (marker, content) in list_items(lines).items():
        box = _CHECKBOX.match(content)
        if box:
            found.append((number, marker, box[1] != " ", box[2]))
    return found


def relative_path(path: str) -> str:
    """``path`` tidied up, refusing any form that could point outside the vault."""
    parts = path.split("/")
    if path.startswith("/") or "\\" in path or ".." in parts or ":" in parts[0]:
        raise PermissionError(f"path outside the vault: {path!r}")
    return PurePosixPath(path).as_posix()


def _type_for(requested: str | None, folder: str) -> str:
    if requested is None:
        kind = re.sub(r"[^\w]+", "-", folder.split("/")[0].casefold()).strip("-")
    elif requested == requested.casefold() and re.fullmatch(r"[\w-]+", requested):
        kind = requested
    else:
        raise ValueError(f"type must be a lowercase slug: {requested!r}")
    if not kind or kind in _RESERVED_TYPES:
        raise ValueError(f"type not allowed for a document: {kind!r}")
    return kind


def _yaml_entry(key: str, value: object) -> str:
    try:
        return yaml.safe_dump({key: value}, allow_unicode=True, width=10**9).rstrip("\n")
    except yaml.YAMLError as error:
        raise ValueError(f"frontmatter cannot be written: {error}") from None


class DocumentWriter:
    def __init__(
        self,
        settings: HubSettings,
        store: Store,
        indexer: Indexer,
        clock: Callable[[], float] = time.time,
        *,
        queue: DeferredQueue,  # the memory writer's: two queues on one file erase each other
    ) -> None:
        self._vault = settings.vault_path
        self._grace_s = settings.human_edit_grace_s
        self._store = store
        self._indexer = indexer
        self._clock = clock
        self._queue = queue
        queue.register("doc", self._replay)

    @property
    def queue(self) -> DeferredQueue:
        return self._queue

    # -- operations

    def create(self, req: DocumentCreate) -> WriteResult:
        folder = self._folder(req.folder)
        title = one_line(req.title)
        rel = f"{folder}/{vaultio.sanitize_name(title)}.md"
        self.check_writable(rel)
        request = req.model_copy(update={"type": _type_for(req.type, folder), "title": title})
        op = DocumentOp(action="create", path=rel, source=req.source, create=request)
        self._compose(request).encode("utf-8")  # unusable text is refused now, not later
        with self._queue.lock:
            key = fold_name(rel)
            queued = {
                r.get("doc", {}).get("action") for r in self._queue.entries if r["key"] == key
            }
            path = self._vault / rel
            # A queued delete is the one thing that makes an existing title free.
            if "create" in queued or (
                "delete" not in queued and entry_named(path.parent, path.name)
            ):
                raise FileExistsError(f"title already exists: {rel}")
            return self._run(op)

    def append(self, path: str, req: DocumentAppend) -> WriteResult:
        if not (req.text or "").strip() and not any(item.strip() for item in req.items):
            raise ValueError("nothing to append")
        return self._change(DocumentOp(action="append", path=path, source=req.source, append=req))

    def check(self, path: str, req: DocumentCheck) -> WriteResult:
        return self._change(DocumentOp(action="check", path=path, source=req.source, check=req))

    def delete(self, path: str, source: str) -> WriteResult:
        return self._change(DocumentOp(action="delete", path=path, source=source))

    def replace(
        self,
        path: str,
        body: str,
        version: str,
        source: str,
        frontmatter: dict | None = None,
    ) -> ReplaceResult:
        """Write a new body over the version the caller read; the old one goes to the trash.

        Never queued: a change that waited would land on a page the caller has not seen.
        """
        asked = relative_path(path)
        self.check_writable(asked)
        rel = self._as_on_disk(asked, unique=True)
        self.check_writable(rel)
        with self._queue.lock:
            if fold_name(rel) in self._queue.waiting():
                return ReplaceResult(path=rel, status="busy")
            file = self._vault / rel
            text, digest = vaultio.read_file(file) if file.is_file() else (None, None)
            if text is None:
                raise FileNotFoundError(f"no such note: {rel}")
            if digest != version:
                return self._conflict(rel)
            new = self._replaced(text, body, source, frontmatter or {})
            if new is None:  # already as asked
                return ReplaceResult(path=rel, status="applied", version=digest)
            data = new.encode("utf-8")  # unusable text is refused before anything is touched
            if self._recent(file):
                return ReplaceResult(path=rel, status="busy")
            # The old bytes are safe in the trash before the new ones are written.
            copy = vaultio.copy_to_trash(
                file, text.encode("utf-8"), vault=self._vault, clock=self._clock
            )
            try:
                written = vaultio.atomic_write(file, new, digest, self._indexer, vault=self._vault)
            except BaseException:
                self._drop_copy(copy, file, digest)  # kept unless the note is as it was
                raise
            if not written:
                self._drop_copy(copy)
                return self._conflict(rel)
            moved = copy.relative_to(self._vault).as_posix()
            self._log("replace", rel, f"old text in {moved}", source)
        return ReplaceResult(path=rel, status="applied", version=hashlib.sha256(data).hexdigest())

    def _conflict(self, rel: str) -> ReplaceResult:
        current = self.read(rel)
        return ReplaceResult(path=rel, status="conflict", version=current.version, current=current)

    def _drop_copy(self, copy: Path, note: Path | None = None, digest: str | None = None) -> None:
        """Remove a trash copy that was not needed; with ``note``, only if it is unchanged."""
        try:
            if note is None or vaultio.file_hash(note) == digest:
                copy.unlink()
        except OSError:
            log.exception("could not remove %s", copy)

    def read(self, path: str) -> DocumentResponse:
        """Any note in the vault, hidden folders excepted."""
        rel = self._as_on_disk(relative_path(path))
        resolved = self.resolve_readable(rel)
        # Never written back, so a badly encoded note can still be shown.
        data = resolved.read_bytes()  # one read for the text and its version
        text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
        _, _, head, body = vaultio.split_note(text)
        try:
            meta = vaultio.load_frontmatter(head or "")
        except vaultio.FrontmatterError:
            meta, body = {}, text
        items = [
            ChecklistItem(text=rest.strip(), done=done)
            for _, _, done, rest in checkboxes(body.split("\n"))
        ]
        return DocumentResponse(
            path=rel,
            frontmatter=jsonable(meta),
            body=body,
            items=items,
            version=hashlib.sha256(data).hexdigest(),
        )

    def resolve_readable(self, rel: str) -> Path:
        """The file of the note ``rel``, if it may be shown: inside the vault, not hidden."""
        resolved = (self._vault / rel).resolve()
        root = self._vault.resolve()
        if not resolved.is_relative_to(root):
            raise PermissionError(f"path outside the vault: {rel!r}")
        parts = [*rel.split("/"), *resolved.relative_to(root).parts]
        if any(part.startswith(".") for part in parts if part != "."):
            raise PermissionError(f"hidden path: {rel!r}")
        if not rel.lower().endswith(".md") or not resolved.is_file():
            raise FileNotFoundError(f"no such note: {rel!r}")
        return resolved

    # -- how an operation runs

    def _change(self, op: DocumentOp) -> WriteResult:
        asked = relative_path(op.path)
        self.check_writable(asked)  # first: a protected name is refused, twins or not
        rel = self._as_on_disk(asked, unique=True)
        self.check_writable(rel)
        op = op.model_copy(update={"path": rel})
        with self._queue.lock:
            # A queued create may be about to make the note.
            if fold_name(rel) not in self._queue.waiting() and not (self._vault / rel).is_file():
                raise FileNotFoundError(f"no such note: {rel}")
            if op.action == "delete":
                # What was asked to be deleted: a deferred retry must not take a later version.
                path = self._vault / rel
                digest = vaultio.file_hash(path) if path.is_file() else None
                op = op.model_copy(update={"expected_hash": digest})
            return self._run(op)

    def _run(self, op: DocumentOp) -> WriteResult:
        status, key, reason = self._attempt(op, self._queue.waiting())
        if status == "deferred":
            self._queue.add("doc", key, op.model_dump())
        return WriteResult(path=op.path, status=status, reason=reason or None)

    def _replay(self, payload: dict, waiting: set[str]) -> tuple[str, str, str]:
        try:
            op = DocumentOp.model_validate(payload)
        except ValueError:
            return "skipped", "", "unreadable queue entry"
        return self._attempt(op, waiting)

    def _attempt(self, op: DocumentOp, waiting: set[str]) -> tuple[str, str, str]:
        key = fold_name(op.path)
        status, reason = outcome(lambda: key not in waiting and self._write(op), key)
        return status, key, reason

    def _write(self, op: DocumentOp) -> bool:
        """False means try again later."""
        if op.action in ("append", "check"):
            # A queued create may have made the note, in another case, since the request.
            # Not for a delete: it takes only the very file that was asked for.
            try:
                rel = self._as_on_disk(op.path, unique=True)
            except FileExistsError:
                raise Skip("name matches more than one note") from None
            op = op.model_copy(update={"path": rel})
        self.check_writable(op.path)  # again: the queue file and the vault may have changed
        path = self._vault / op.path
        if op.action == "delete":
            return self._delete(op, path)
        if op.action == "create":
            if entry_named(path.parent, path.name):
                raise Skip("title already exists")
            new, digest, entry = self._compose(op.create), None, op.create.title
            name = "create"
        else:
            text, digest = vaultio.read_file(path)
            if text is None:
                raise Skip("note not found")
            edit = self._append(op.append, text) if op.action == "append" else None
            edit = self._check(op.check, text) if op.action == "check" else edit
            if edit is None:  # already as asked
                return True
            name, new, entry = edit
        if self._recent(path):
            return False
        if not vaultio.atomic_write(path, new, digest, self._indexer, vault=self._vault):
            return False
        self._log(name, op.path, entry, op.source)
        return True

    def _delete(self, op: DocumentOp, path: Path) -> bool:
        digest = vaultio.file_hash(path)
        if digest is None:
            raise Skip("note not found")
        if digest != op.expected_hash:
            raise Skip("note changed since the delete was requested")
        if self._recent(path):
            return False
        trashed = vaultio.move_to_trash(path, digest, vault=self._vault, clock=self._clock)
        if trashed is None:
            return False
        try:
            self._indexer.index_path(op.path)  # gone from disk, so gone from the index
        except Exception:
            log.exception("deleted %s but could not unindex it; the watcher will", op.path)
        moved = trashed.relative_to(self._vault).as_posix()
        self._log("delete", op.path, f"moved to {moved}", op.source)
        return True

    def _recent(self, path: Path) -> bool:
        # Checked after the read: an edit before it shows up here, one after it in the hash.
        return vaultio.is_human_recent(
            path, self._indexer, self._clock(), self._grace_s, vault=self._vault
        )

    def _log(self, name: str, rel: str, entry: str, source: str) -> None:
        try:
            vaultio.append_changelog(
                self._vault, name, rel, entry, source, self._clock, indexer=self._indexer
            )
        except OSError:  # the change is made; reporting failure would be wrong
            log.exception("changed %s but could not log it", rel)

    # -- text

    def _today(self) -> date:
        return date.fromtimestamp(self._clock())

    def _compose(self, req: DocumentCreate) -> str:
        today = self._today()
        # Two date objects: YAML writes a shared one as an alias.
        meta = {"type": req.type, "created": today, "updated": self._today()}
        meta["source"] = one_line(req.source)
        meta.update({k: v for k, v in req.frontmatter.items() if k not in meta})
        try:
            head = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=10**9)
        except yaml.YAMLError as error:
            raise ValueError(f"frontmatter cannot be written: {error}") from None
        body = req.body.replace("\r\n", "\n").rstrip("\n")
        return f"---\n{head}---\n# {req.title}\n" + (f"{body}\n" if body.strip() else "")

    def _replaced(self, text: str, body: str, source: str, frontmatter: dict) -> str | None:
        """``text`` with its body replaced, or None if nothing would change.

        ``ValueError`` if the frontmatter cannot be read or safely edited.
        """
        bom, newline, head, old = vaultio.split_note(text)
        shown = jsonable(vaultio.load_frontmatter(head or ""))
        body = body.replace("\r\n", "\n")

        def first_line(of: str) -> str:
            return next((line for line in of.split("\n") if line.strip()), "")

        heading = first_line(old)
        if heading.startswith("# ") and not first_line(body).startswith("# "):
            body = f"{heading}\n{body}"
        updates = {
            key: _yaml_entry(key, value)
            for key, value in frontmatter.items()
            # Only real changes: the rest stays as typed.
            if key not in _NOT_REPLACED and (key not in shown or shown[key] != jsonable(value))
        }
        if not updates and body.rstrip("\n") == old.rstrip("\n"):
            return None
        updates["updated"] = f"updated: {self._today().isoformat()}"
        updates["source"] = _yaml_entry("source", one_line(source))
        head = vaultio.set_frontmatter(head, updates)
        body = body.rstrip("\n") + "\n" if body.strip() else ""
        return vaultio.join_note(bom, newline, head, body)

    def _append(self, req: DocumentAppend, text: str) -> tuple[str, str, str] | None:
        bom, newline, head, body = vaultio.split_note(text)
        lines = body.split("\n")
        present = {normalize_fact(rest) for _, _, _, rest in checkboxes(lines)}
        items = []
        for item in map(one_line, req.items):
            if normalize_fact(item) and normalize_fact(item) not in present:
                present.add(normalize_fact(item))
                items.append(item)
        block = (req.text or "").replace("\r\n", "\n").strip("\n")
        if not block.strip() and not items:
            return None
        while lines and not lines[-1].strip():
            lines.pop()
        added = []
        if block.strip():
            lines += [""] if lines else []
            lines += block.split("\n")
            added.append(block)
        lines += [f"- [ ] {item}" for item in items] + [""]
        entry = "; ".join([*added, *items])
        return "append", self._stamped(bom, newline, head, lines), entry

    def _check(self, req: DocumentCheck, text: str) -> tuple[str, str, str] | None:
        bom, newline, head, body = vaultio.split_note(text)
        lines = body.split("\n")
        wanted = normalize_fact(one_line(req.item))
        matches = [box for box in checkboxes(lines) if wanted and normalize_fact(box[3]) == wanted]
        if not matches:
            raise Skip("item not found")
        changing = [box for box in matches if box[2] != req.done]
        if not changing:
            return None
        for number, marker, _, rest in changing:
            lines[number] = f"{marker}[{'x' if req.done else ' '}]{rest}"
        name = "check" if req.done else "uncheck"
        return name, self._stamped(bom, newline, head, lines), req.item

    def _stamped(self, bom: str, newline: str, head: str | None, lines: list[str]) -> str:
        head = vaultio.set_frontmatter(head, {"updated": f"updated: {self._today().isoformat()}"})
        return vaultio.join_note(bom, newline, head, "\n".join(lines))

    # -- where a document may be

    def _folder(self, folder: str) -> str:
        """The folder to create in, reusing existing ones whatever their case."""
        parts = folder.rstrip("/").split("/")
        if folder.startswith("/") or "\\" in folder or ":" in parts[0] and len(parts) > 1:
            raise PermissionError(f"folder outside the vault: {folder!r}")
        if any(part in (".", "..") for part in parts):
            raise PermissionError(f"folder outside the vault: {folder!r}")
        real: list[str] = []
        for part in parts:
            name = vaultio.sanitize_name(part)
            real.append(entry_named(self._vault.joinpath(*real), name) or name)
        return "/".join(real)

    def _as_on_disk(self, rel: str, *, unique: bool = False) -> str:
        """``rel`` if it is a file, else with each part matched in any case, as ``create`` does.

        With ``unique``, ``FileExistsError`` where a part matches several entries and none
        exactly: a change must not pick one.
        """
        if (self._vault / rel).is_file():
            return rel
        real: list[str] = []
        for part in rel.split("/"):
            found = _entries_named(self._vault.joinpath(*real), part)
            if unique and len(found) > 1 and found[0] != part:
                raise FileExistsError(f"name matches more than one note: {rel}")
            real.append(found[0] if found else part)
        return "/".join(real)

    def check_writable(self, rel: str) -> None:
        resolved = (self._vault / rel).resolve()
        root = self._vault.resolve()
        if not resolved.is_relative_to(root):
            raise PermissionError(f"path outside the vault: {rel!r}")
        # Both as asked and as resolved: a symlink must not lead into a protected folder.
        for candidate in (rel, resolved.relative_to(root).as_posix()):
            parts = [fold_name(part) for part in candidate.split("/")]
            if (
                parts[0].strip(". ") == "assistant"
                or is_memory("/".join(parts))
                or any(part.startswith(".") for part in parts)
                or is_ignored(candidate)
            ):
                raise PermissionError(f"documents cannot be written there: {rel!r}")

    # Last: the name would shadow ``list`` in the annotations of methods after it.
    def list(
        self,
        folder: str | None,
        type: str | None,
        since: str | None,
        until: str | None,
        limit: int,
    ) -> DocumentList:
        limit = max(0, min(limit, _MAX_LISTED))
        notes = self._store.list_notes(folder, type, since, until, limit)
        return DocumentList(documents=[DocumentMeta(**asdict(note)) for note in notes])
