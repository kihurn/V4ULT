"""Merges facts from agents into one note per entity, without disturbing human edits."""

import errno
import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable
from datetime import date
from pathlib import Path, PurePosixPath

import yaml
from va_contracts.hub import MemoryOp, NoteType, WriteMemoryResponse

from v4ult_hub import vaultio
from v4ult_hub.autolink import link_fact
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer
from v4ult_hub.notes import fold_name, links_shown, strip_links
from v4ult_hub.store import Store
from v4ult_hub.vault_layout import MEMORY_FOLDERS, PROFILE

log = logging.getLogger(__name__)

_BULLET = re.compile(r"(\s*[-*+] )(.*)")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")
# Worth retrying; any other OSError would fail the same way for ever.
_TRANSIENT = {
    errno.ENOSPC,
    errno.EIO,
    errno.EAGAIN,
    errno.EINTR,
    errno.EBUSY,
    errno.EROFS,  # a disk remounted read-only after errors usually comes back
}


class Skip(Exception):
    """The op can never be applied; the message says why."""


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def one_line(text: str) -> str:
    return _nfc(" ".join(text.split()))


def _folder(type: NoteType) -> str:
    if type not in MEMORY_FOLDERS:
        raise ValueError(f"no memory folder for {type.value!r}")
    return MEMORY_FOLDERS[type]


def entity_note_path(type: NoteType, entity: str) -> str:
    if type is NoteType.profile:
        return PROFILE
    return f"{_folder(type)}/{vaultio.sanitize_name(one_line(entity))}.md"


def normalize_fact(fact: str) -> str:
    return _nfc(_nfc(fact).casefold()).strip().rstrip(".").strip()


def _link_targets(fact: str) -> dict[str, set[str]]:
    """Shown text -> the notes it is linked to, headings aside."""
    targets: dict[str, set[str]] = {}
    for target, shown in links_shown(fact):
        note = fold_name(target.split("#")[0].strip()).removesuffix(".md")
        targets.setdefault(normalize_fact(shown), set()).add(note)
    return targets


def _same_note(first: str, second: str) -> bool:
    """A bare name and a path to that name count as one; two different paths do not."""
    if "/" in first and "/" in second:
        return first == second
    return first.rsplit("/", 1)[-1] == second.rsplit("/", 1)[-1]


def _links_conflict(first: str, second: str) -> bool:
    """Whether some text both facts link leads to different notes."""
    ours, theirs = _link_targets(first), _link_targets(second)
    return any(
        not all(any(_same_note(a, b) for b in right) for a in left)
        for shown in ours.keys() & theirs.keys()
        for left, right in ((ours[shown], theirs[shown]), (theirs[shown], ours[shown]))
    )


def matching_facts(facts: dict[int, str], wanted: str) -> list[int]:
    """The keys of the ``facts`` that ``wanted`` names.

    Those equal as typed. Failing that, the one fact that reads the same with links aside
    (the writer adds them), unless more than one does or it links the text elsewhere.
    """
    exact = normalize_fact(wanted)
    if not exact:
        return []
    found = [key for key, fact in facts.items() if normalize_fact(fact) == exact]
    if found:
        return found
    read = normalize_fact(strip_links(wanted))
    near = [key for key, fact in facts.items() if normalize_fact(strip_links(fact)) == read]
    if len(near) != 1 or _links_conflict(facts[near[0]], wanted):
        return []
    return near


def linked_fact(store: Store, vault: Path, fact: str, rel: str) -> str:
    """``fact``, bound for the note ``rel``, with the entity notes it names linked."""

    def usable(path: str) -> bool:
        # Still there, and the only note of that name: with a namesake anywhere in the
        # vault, the hub or Obsidian could send a bare link to the other one.
        stem = PurePosixPath(path).stem
        alone = store.resolve_link(stem) == path and store.count_stem(stem) == 1
        return alone and (vault / path).is_file()

    folders = list(MEMORY_FOLDERS.values())
    return link_fact(fact, store.entity_notes(folders), rel, usable)


def outcome(write: Callable[[], bool], label: str) -> tuple[str, str]:
    """Run a write and say what became of it: ``(applied|deferred|skipped, reason)``.

    ``write`` returns False to be tried again later.
    """
    try:
        done = write()
    except Skip as skip:
        return "skipped", str(skip)
    except vaultio.FrontmatterError as error:
        return "skipped", str(error)
    except RecursionError:  # it loaded, but is too deep to compare or write again
        return "skipped", "frontmatter is nested too deeply"
    except UnicodeDecodeError:
        return "skipped", "note is not valid UTF-8"
    except UnicodeEncodeError:
        return "skipped", "text is not valid Unicode"
    except ValueError:
        log.exception("cannot apply a change to %s", label)
        return "skipped", "invalid request"
    except OSError as error:
        if error.errno in _TRANSIENT:
            log.exception("could not write %s; will retry", label)
            return "deferred", ""
        log.exception("cannot write %s", label)
        return "skipped", "cannot write note"
    return ("applied" if done else "deferred"), ""


class DeferredQueue:
    """Changes waiting for a note to settle, oldest first, kept on disk across restarts.

    One object per file, shared by every writer. A record is
    ``{"key": note, "<kind>": payload}``; records of a kind nobody has registered are
    kept as they are.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self.lock = threading.RLock()  # held by writers for the whole of a write
        self._handlers: dict[str, Callable[[dict, set[str]], tuple[str, str, str]]] = {}
        self.entries = self._load()

    def register(self, kind: str, handler: Callable[[dict, set[str]], tuple]) -> None:
        """``handler(payload, waiting)`` returns ``(status, note key, reason)``."""
        self._handlers[kind] = handler

    def waiting(self) -> set[str]:
        return {record["key"] for record in self.entries}

    def add(self, kind: str, key: str, payload: dict) -> None:
        with self.lock:
            record = {"key": key, kind: payload}
            self.entries.append(record)
            try:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                with open(self._path, "a+b") as file:
                    if file.seek(0, os.SEEK_END):
                        file.seek(-1, os.SEEK_END)
                        if file.read(1) != b"\n":  # do not glue this line to a torn one
                            file.write(b"\n")
                    file.write(self._line(record))
                    file.flush()
                    os.fsync(file.fileno())
            except OSError:  # a full disk is why we defer: keep the change in memory
                log.exception("could not save a deferred change to %s", self._path)

    def retry(self) -> int:
        """Try every change again. Returns how many were applied. Does not raise."""
        applied = 0
        with self.lock:
            waiting: set[str] = set()
            for record in list(self.entries):
                kind = next((k for k in self._handlers if k in record), None)
                status, key, reason = "deferred", record["key"], ""
                if kind:
                    try:
                        status, key, reason = self._handlers[kind](record[kind], waiting)
                    except Exception:  # a bug must not lose the change or stop the rest
                        log.exception("could not retry a change to %s", key)
                if status == "deferred":
                    waiting.add(key)
                    continue
                self.entries.remove(record)
                self._rewrite()  # at once: a crash must not replay what is already done
                if status == "applied":
                    applied += 1
                else:
                    log.warning("dropping a deferred change to %s: %s", record["key"], reason)
        return applied

    def _load(self) -> list[dict]:
        try:
            lines = self._path.read_bytes().split(b"\n")
        except FileNotFoundError:
            return []
        except OSError:
            log.exception("could not read %s", self._path)
            return []
        records = []
        for line in filter(None, lines):
            try:
                record = json.loads(line)
                if not isinstance(record["key"], str):
                    raise TypeError("key is not text")
                records.append(record)
            except (ValueError, KeyError, TypeError):  # a crash can tear the last line
                log.warning("ignoring an unreadable line in %s", self._path)
        return records

    def _rewrite(self) -> None:
        temp = None
        try:
            fd, temp = tempfile.mkstemp(dir=self._path.parent, prefix=".deferred-")
            with os.fdopen(fd, "wb") as file:
                file.writelines(self._line(record) for record in self.entries)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temp, self._path)
            vaultio.sync_dir(self._path.parent)
        except OSError:
            log.exception("could not rewrite %s", self._path)
        finally:
            if temp:
                Path(temp).unlink(missing_ok=True)

    @staticmethod
    def _line(record: dict) -> bytes:
        return (json.dumps(record, default=str) + "\n").encode("ascii")


class MemoryWriter:
    def __init__(
        self,
        settings: HubSettings,
        store: Store,
        indexer: Indexer,
        clock: Callable[[], float] = time.time,
        *,
        queue: DeferredQueue | None = None,
    ) -> None:
        self._vault = settings.vault_path
        self._grace_s = settings.human_edit_grace_s
        self._store = store
        self._indexer = indexer
        self._clock = clock
        self.queue = queue or DeferredQueue(settings.data_dir / "deferred.jsonl")
        self.queue.register("op", self._replay)

    def apply(self, ops: list[MemoryOp]) -> WriteMemoryResponse:
        applied, deferred, skipped = 0, [], []
        with self.queue.lock:
            waiting = self.queue.waiting()
            for op in ops:
                status, key, reason = self._attempt(op, waiting)
                label = f"{op.type.value}/{one_line(op.entity)}"
                if status == "applied":
                    applied += 1
                elif status == "skipped":
                    skipped.append(f"{label}: {reason}")
                else:
                    self.queue.add("op", key, op.model_dump())
                    waiting.add(key)
                    fact = op.old_fact if op.op == "delete" else op.fact
                    deferred.append(f"{label}: {one_line(fact or '')}")
        return WriteMemoryResponse(applied=applied, deferred=deferred, skipped=skipped)

    def retry_deferred(self) -> int:
        """Try every queued change again, documents included. Returns how many applied."""
        return self.queue.retry()

    def _replay(self, payload: dict, waiting: set[str]) -> tuple[str, str, str]:
        try:
            op = MemoryOp.model_validate(payload)
        except ValueError:
            return "skipped", "", "unreadable queue entry"
        return self._attempt(op, waiting)

    def _attempt(self, op: MemoryOp, waiting: set[str]) -> tuple[str, str, str]:
        """``(applied|deferred|skipped, note key, skip reason)``."""
        key = f"{op.type.value}/{op.entity}".casefold()

        def write() -> bool:
            nonlocal key
            rel = self._resolve(op)
            key = rel.casefold()
            # Ops on one note apply in order: none may overtake a deferred one.
            return key not in waiting and self._write(op, rel)

        status, reason = outcome(write, f"{op.type.value}/{op.entity}")
        return status, key, reason

    def note_of(self, op: MemoryOp) -> str | None:
        """The existing note this op is about."""
        try:
            rel = self._resolve(op)
        except Skip:
            return None
        return rel if (self._vault / rel).is_file() else None

    def _resolve(self, op: MemoryOp) -> str:
        """The note for this entity: an existing one under any case or alias, else a new path."""
        if op.type is NoteType.session:
            raise Skip("session ops not allowed")
        if op.type is NoteType.profile:
            folder, rel = PurePosixPath(PROFILE).parent.as_posix(), PROFILE
        else:
            folder = _folder(op.type)
            name = one_line(op.entity)
            try:
                stem = vaultio.sanitize_name(name)
            except ValueError:
                raise Skip("invalid entity name") from None
            rel = (
                self._indexed(folder, name)
                or self._indexed(folder, stem)
                or self._on_disk(folder, stem)
                or f"{folder}/{stem}.md"
            )
        try:
            vaultio.safe_join(self._vault, folder, PurePosixPath(rel).name)
        except ValueError:
            raise Skip("note path leaves the vault") from None
        return rel

    def _indexed(self, folder: str, name: str) -> str | None:
        rel = self._store.resolve_entity(folder, name)
        return rel if rel and (self._vault / rel).is_file() else None

    def _on_disk(self, folder: str, stem: str) -> str | None:
        # The index lags by the debounce; a second note differing only in case must not appear.
        directory = self._vault / folder
        if not directory.is_dir():
            return None
        matches = [
            path
            for path in sorted(directory.iterdir())
            if path.suffix.lower() == ".md" and fold_name(path.stem) == fold_name(stem)
        ]
        for path in matches:
            if path.is_file():
                return f"{folder}/{path.name}"
        if matches:  # something else holds the name; a twin in another case would collide
            raise Skip("cannot write note")
        return None

    def _write(self, op: MemoryOp, rel: str) -> bool:
        """False means try again later."""
        path = self._vault / rel
        text, digest = vaultio.read_file(path)
        new = self._merge(op, text, rel)
        if new is None:  # already as asked
            return True
        # Checked after the read: an edit before it shows up here, one after it in the hash.
        if vaultio.is_human_recent(
            path, self._indexer, self._clock(), self._grace_s, vault=self._vault
        ):
            return False
        if not vaultio.atomic_write(path, new, digest, self._indexer, vault=self._vault):
            return False
        fact = op.old_fact if op.op == "delete" else op.fact
        try:
            vaultio.append_changelog(
                self._vault,
                op.op,
                f"{op.type.value}/{PurePosixPath(rel).stem}",
                fact or "",
                op.source,
                self._clock,
                indexer=self._indexer,
            )
        except OSError:  # the fact is written; reporting failure would be wrong
            log.exception("changed %s but could not log it", rel)
        return True

    def _link(self, fact: str, rel: str) -> str:
        try:
            return linked_fact(self._store, self._vault, fact, rel)
        except Exception:  # a link is a nicety: it must never cost the fact
            log.exception("could not link a fact for %s", rel)
            return fact

    def _merge(self, op: MemoryOp, text: str | None, rel: str) -> str | None:
        """The note's new text, or None if it needs no change."""
        fact = one_line(op.fact)
        if op.op != "delete":
            if not normalize_fact(fact):
                raise Skip("empty fact")
            fact = self._link(fact, rel)
        if text is None:
            if op.op != "upsert":
                raise Skip("old_fact not found")
            title = "Profile" if op.type is NoteType.profile else one_line(op.entity)
            text = f"---\ntype: {op.type.value}\n---\n# {title}\n"
        bom, newline, head, body = vaultio.split_note(text)
        lines = _edit_facts(body.split("\n"), op, fact)
        if lines is None:
            return None
        today = date.fromtimestamp(self._clock()).isoformat()
        head = _stamp_frontmatter(head, op.type.value, today, one_line(op.source))
        return vaultio.join_note(bom, newline, head, "\n".join(lines))


def _edit_facts(lines: list[str], op: MemoryOp, fact: str) -> list[str] | None:
    bullets = list_items(lines)
    facts = {i: content for i, (_, content) in bullets.items()}
    # As sent and as it would be written: neither may end up in the note twice.
    new = (one_line(op.fact), fact)
    if op.op == "upsert":
        if any(matching_facts(facts, form) for form in new):
            return None
        while lines and not lines[-1].strip():
            lines.pop()
        return [*lines, f"- {fact}", ""]

    matches = matching_facts(facts, one_line(op.old_fact or ""))
    if not matches:
        raise Skip("old_fact not found")
    new_lines = dict(enumerate(lines))
    for i in matches:
        del new_lines[i]
    others = {i: content for i, content in facts.items() if i not in matches}
    elsewhere = any(matching_facts(others, form) for form in new)
    if op.op == "replace" and not elsewhere:  # never the same fact twice
        new_lines[matches[0]] = bullets[matches[0]][0] + fact
    result = [new_lines[i] for i in sorted(new_lines)]
    return None if result == lines else result


def list_items(lines: list[str]) -> dict[int, tuple[str, str]]:
    """``line number: (marker, content)`` of list items outside code blocks."""
    code: set[int] = set()
    start, fence = None, ""
    for i, line in enumerate(lines):
        marker = _FENCE.match(line)
        if not marker:
            continue
        if start is None:
            start, fence = i, marker[1]
        elif marker[1].startswith(fence):
            code.update(range(start, i + 1))
            start = None
    found = ((i, _BULLET.match(line)) for i, line in enumerate(lines) if i not in code)
    return {i: (match[1], match[2]) for i, match in found if match}


def _stamp_frontmatter(head: str | None, type: str, today: str, source: str) -> str:
    """Set ``updated`` and ``sources``; add ``type`` if the note has none."""
    sources = vaultio.load_frontmatter(head or "").get("sources")
    if not isinstance(sources, list):
        sources = [] if sources is None else [sources]
    if source not in sources:
        sources = [*sources, source]
    rendered = yaml.safe_dump(
        {"sources": sources}, default_flow_style=None, allow_unicode=True, width=10**9
    )
    return vaultio.set_frontmatter(
        head,
        {"updated": f"updated: {today}", "sources": rendered.rstrip("\n")},
        {"type": f"type: {type}"},
    )
