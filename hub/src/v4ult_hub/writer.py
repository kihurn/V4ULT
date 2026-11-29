"""Merges facts from agents into one note per entity, without disturbing human edits."""

import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import date
from pathlib import PurePosixPath

import yaml
from va_contracts.hub import MemoryOp, NoteType, WriteMemoryResponse

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer
from v4ult_hub.store import Store

log = logging.getLogger(__name__)

_PROFILE = "Assistant/Profile.md"
_FOLDERS = {
    NoteType.person: "People",
    NoteType.place: "Places",
    NoteType.preference: "Preferences",
    NoteType.event: "Events",
}
_BULLET = re.compile(r"(\s*[-*+] )(.*)")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")


class _Skip(Exception):
    """The op can never be applied; the message says why."""


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _folder(type: NoteType) -> str:
    if type not in _FOLDERS:
        raise ValueError(f"no memory folder for {type.value!r}")
    return f"Assistant/Memory/{_FOLDERS[type]}"


def entity_note_path(type: NoteType, entity: str) -> str:
    if type is NoteType.profile:
        return _PROFILE
    return f"{_folder(type)}/{vaultio.sanitize_name(_one_line(entity))}.md"


def normalize_fact(fact: str) -> str:
    return fact.casefold().strip().rstrip(".").strip()


class MemoryWriter:
    def __init__(
        self,
        settings: HubSettings,
        store: Store,
        indexer: Indexer,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._vault = settings.vault_path
        self._grace_s = settings.human_edit_grace_s
        self._store = store
        self._indexer = indexer
        self._clock = clock
        self._lock = threading.Lock()
        # In memory only: a restart forgets deferred ops.
        self._queue: list[tuple[str, MemoryOp]] = []  # note key, op; oldest first

    def apply(self, ops: list[MemoryOp]) -> WriteMemoryResponse:
        applied, deferred, skipped = 0, [], []
        with self._lock:
            waiting = {key for key, _ in self._queue}
            for op in ops:
                status, key, reason = self._attempt(op, waiting)
                label = f"{op.type.value}/{_one_line(op.entity)}"
                if status == "applied":
                    applied += 1
                elif status == "skipped":
                    skipped.append(f"{label}: {reason}")
                else:
                    self._queue.append((key, op))
                    waiting.add(key)
                    fact = op.old_fact if op.op == "delete" else op.fact
                    deferred.append(f"{label}: {_one_line(fact or '')}")
        return WriteMemoryResponse(applied=applied, deferred=deferred, skipped=skipped)

    def retry_deferred(self) -> int:
        """Try queued ops again, oldest first. Returns how many were applied."""
        applied = 0
        with self._lock:
            waiting: set[str] = set()
            for entry in list(self._queue):
                status, key, reason = self._attempt(entry[1], waiting)
                if status == "deferred":
                    waiting.add(key)
                    continue
                self._queue.remove(entry)
                if status == "applied":
                    applied += 1
                else:
                    log.warning("dropping deferred op on %s: %s", key, reason)
        return applied

    def _attempt(self, op: MemoryOp, waiting: set[str]) -> tuple[str, str, str]:
        """``(applied|deferred|skipped, note key, skip reason)``."""
        key = f"{op.type.value}/{op.entity}".casefold()
        try:
            rel = self._resolve(op)
            key = rel.casefold()
            # Ops on one note apply in order: none may overtake a deferred one.
            if key in waiting or not self._write(op, rel):
                return "deferred", key, ""
        except _Skip as skip:
            return "skipped", key, str(skip)
        except UnicodeDecodeError:
            return "skipped", key, "note is not valid UTF-8"
        except UnicodeEncodeError:
            return "skipped", key, "text is not valid Unicode"
        except OSError:  # possibly passing (disk full, permissions): keep the fact
            log.exception("could not write %s; will retry", key)
            return "deferred", key, ""
        return "applied", key, ""

    def _resolve(self, op: MemoryOp) -> str:
        """The note for this entity: an existing one under any case or alias, else a new path."""
        if op.type is NoteType.session:
            raise _Skip("session ops not allowed")
        if op.type is NoteType.profile:
            folder, rel = "Assistant", _PROFILE
        else:
            folder = _folder(op.type)
            name = _one_line(op.entity)
            try:
                stem = vaultio.sanitize_name(name)
            except ValueError:
                raise _Skip("invalid entity name") from None
            rel = (
                self._indexed(folder, name)
                or self._indexed(folder, stem)
                or self._on_disk(folder, stem)
                or f"{folder}/{stem}.md"
            )
        try:
            vaultio.safe_join(self._vault, folder, PurePosixPath(rel).name)
        except ValueError:
            raise _Skip("note path leaves the vault") from None
        return rel

    def _indexed(self, folder: str, name: str) -> str | None:
        rel = self._store.resolve_entity(folder, name)
        return rel if rel and (self._vault / rel).is_file() else None

    def _on_disk(self, folder: str, stem: str) -> str | None:
        # The index lags by the debounce; a second note differing only in case must not appear.
        directory = self._vault / folder
        if not directory.is_dir():
            return None
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() == ".md" and path.stem.casefold() == stem.casefold():
                return f"{folder}/{path.name}"
        return None

    def _write(self, op: MemoryOp, rel: str) -> bool:
        """False means try again later."""
        path = self._vault / rel
        text, digest = vaultio.read_file(path)
        new = self._merge(op, text)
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

    def _merge(self, op: MemoryOp, text: str | None) -> str | None:
        """The note's new text, or None if it needs no change."""
        fact = _one_line(op.fact)
        if op.op != "delete" and not normalize_fact(fact):
            raise _Skip("empty fact")
        if text is None:
            if op.op != "upsert":
                raise _Skip("old_fact not found")
            title = "Profile" if op.type is NoteType.profile else _one_line(op.entity)
            text = f"---\ntype: {op.type.value}\n---\n# {title}\n"
        bom = "﻿" if text.startswith("﻿") else ""
        newline = "\r\n" if "\r\n" in text else "\n"
        head, body = _split_frontmatter(text.removeprefix("﻿").replace("\r\n", "\n"))
        lines = _edit_facts(body.split("\n"), op, fact)
        if lines is None:
            return None
        today = date.fromtimestamp(self._clock()).isoformat()
        head = _stamp_frontmatter(head, op.type.value, today, _one_line(op.source))
        return bom + f"---\n{head}\n---\n{chr(10).join(lines)}".replace("\n", newline)


def _edit_facts(lines: list[str], op: MemoryOp, fact: str) -> list[str] | None:
    bullets = _bullets(lines)
    wanted = normalize_fact(fact)
    if op.op == "upsert":
        if any(normalize_fact(content) == wanted for _, content in bullets.values()):
            return None
        while lines and not lines[-1].strip():
            lines.pop()
        return [*lines, f"- {fact}", ""]

    old = normalize_fact(_one_line(op.old_fact or ""))
    matches = [i for i, (_, content) in bullets.items() if old and normalize_fact(content) == old]
    if not matches:
        raise _Skip("old_fact not found")
    new_lines = dict(enumerate(lines))
    for i in matches:
        del new_lines[i]
    elsewhere = any(
        i not in matches and normalize_fact(content) == wanted
        for i, (_, content) in bullets.items()
    )
    if op.op == "replace" and not elsewhere:  # never the same fact twice
        new_lines[matches[0]] = bullets[matches[0]][0] + fact
    result = [new_lines[i] for i in sorted(new_lines)]
    return None if result == lines else result


def _bullets(lines: list[str]) -> dict[int, tuple[str, str]]:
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


def _split_frontmatter(text: str) -> tuple[str | None, str]:
    lines = text.split("\n")
    if lines[0].rstrip() == "---":
        for end in range(1, len(lines)):
            if lines[end].rstrip() == "---":
                return "\n".join(lines[1:end]), "\n".join(lines[end + 1 :])
    return None, text


def _load_frontmatter(head: str) -> dict:
    try:
        meta = yaml.safe_load(head)
    except (yaml.YAMLError, ValueError):
        meta = head  # not a mapping, so rejected below
    if meta is None:
        return {}
    if not isinstance(meta, dict):
        raise _Skip("frontmatter is not valid YAML")
    return meta


def _stamp_frontmatter(head: str | None, type: str, today: str, source: str) -> str:
    """Set ``updated`` and ``sources`` by editing their lines, so all else stays as typed."""
    meta = _load_frontmatter(head or "")
    sources = meta.get("sources")
    if not isinstance(sources, list):
        sources = [] if sources is None else [sources]
    if source not in sources:
        sources = [*sources, source]
    rendered = yaml.safe_dump(
        {"sources": sources}, default_flow_style=None, allow_unicode=True, width=10**9
    )
    lines = head.split("\n") if head else []
    _set_key(lines, "updated", f"updated: {today}")
    _set_key(lines, "sources", rendered.rstrip("\n"))
    if "type" not in meta:
        lines.append(f"type: {type}")
    result = "\n".join(lines)

    def others(mapping: dict) -> str:
        return repr({k: v for k, v in mapping.items() if k not in ("updated", "sources", "type")})

    # Line editing cannot handle every YAML shape; refuse rather than damage one.
    try:
        changed = others(_load_frontmatter(result)) != others(meta)
    except _Skip:
        changed = True
    if changed:
        raise _Skip("frontmatter cannot be updated safely")
    return result


def _set_key(lines: list[str], key: str, rendered: str) -> None:
    """Replace a top-level key and its continuation lines, or append it."""
    pattern = re.compile(rf"""(['"]?){key}\1\s*:""")
    for start, line in enumerate(lines):
        if pattern.match(line):
            end = start + 1
            while end < len(lines) and lines[end].startswith((" ", "\t", "-")):
                end += 1
            lines[start:end] = rendered.split("\n")
            return
    lines.extend(rendered.split("\n"))
