"""The pronunciation and speech-to-text hint table in ``Assistant/Lexicon.md``.

The file is the human's: rows are only ever inserted, never rewritten.
"""

import json
import logging
import os
import re
import tempfile
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path

from va_contracts.hub import LexiconEntry

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer

log = logging.getLogger(__name__)

LEXICON = "Assistant/Lexicon.md"
_HEADER = ["| term | respelling | stt_hint |", "| --- | --- | --- |"]
_PIPE = re.compile(r"(?<!\\)\|")
_RULE = re.compile(r":?-+:?")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")
_FALSE = {"false", "no", "n", "0", "off"}


def _cells(line: str) -> list[str]:
    line = line.strip().removeprefix("|")
    if line.endswith("|") and not line.endswith("\\|"):
        line = line[:-1]
    return [cell.strip().replace("\\|", "|") for cell in _PIPE.split(line)]


def _is_rule(line: str) -> bool:
    return "|" in line and all(_RULE.fullmatch(cell) for cell in _cells(line))


def _key(term: str) -> str:
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", term).casefold())


def _scan(lines: list[str]) -> tuple[list[LexiconEntry], int | None]:
    """The entries, and the line after the lexicon table's last row (None if there is none).

    The lexicon table is the one headed ``term``, else the first. Other tables are ignored;
    a row outside any table, typed after a blank line say, still counts.
    """
    fenced, fence = set(), ""
    for i, line in enumerate(lines):
        marker = _FENCE.match(line)
        if fence or marker:
            fenced.add(i)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
    tables = []  # (header line, end, headed "term")
    for i in range(1, len(lines)):
        if i in fenced or "|" not in lines[i - 1] or not _is_rule(lines[i]):
            continue
        end = i + 1
        while end < len(lines) and end not in fenced and "|" in lines[end]:
            end += 1
        tables.append((i - 1, end, _key(_cells(lines[i - 1])[0]) == "term"))
    main = next((t for t in tables if t[2]), tables[0] if tables else None)
    in_main = set(range(main[0] + 2, main[1])) if main else set()
    in_any = {i for start, end, _ in tables for i in range(start, end)}

    entries = []
    for i, line in enumerate(lines):
        loose = i not in in_any and line.strip().startswith("|")
        if i in fenced or not (i in in_main or loose) or _is_rule(line):
            continue
        term, respelling, hint = (_cells(line) + ["", ""])[:3]
        if term:
            entries.append(
                LexiconEntry(
                    term=term,
                    respelling=respelling or None,
                    stt_hint=hint.casefold() not in _FALSE,
                )
            )
    return entries, main[1] if main else None


def _lines(text: str) -> list[str]:
    return [line.removesuffix("\r") for line in text.removeprefix("﻿").split("\n")]


def read_lexicon(vault: Path) -> list[LexiconEntry]:
    try:
        text = (vault / LEXICON).read_bytes().decode("utf-8", errors="replace")
    except FileNotFoundError:
        return []
    return _scan(_lines(text))[0]


def _insert(text: str, entries: list[LexiconEntry]) -> str:
    """``text`` with a row for each entry added; every existing byte is kept."""
    newline = "\r\n" if "\r\n" in text else "\n"
    rows = []
    for entry in entries:
        cells = (entry.term, entry.respelling or "", "true" if entry.stt_hint else "false")
        rows.append("| " + " | ".join(cell.replace("|", "\\|") for cell in cells) + " |")
    lines = _lines(text)
    end = _scan(lines)[1]
    raw = text.split("\n")
    if end is None:  # no table left: start one at the bottom
        while lines and not lines[-1].strip():
            lines.pop()
        gap = [""] if lines else []
        separator = "" if not text or text.endswith("\n") else newline
        return text + separator + newline.join([*gap, *_HEADER, *rows, ""])
    if end < len(raw):
        cr = "\r" if newline == "\r\n" else ""
        raw[end:end] = [row + cr for row in rows]
        return "\n".join(raw)
    return text + newline + newline.join(rows)  # the table ends the file, with no newline


def _clean(text: str) -> str:
    """One line of valid Unicode: a newline in a cell would inject rows."""
    text = text.encode("utf-8", errors="replace").decode("utf-8")
    return unicodedata.normalize("NFC", " ".join(text.split()))


def replace_file(path: Path, data: bytes) -> None:
    """Atomic write for the hub's own files outside the vault."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=".v4ult-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
        vaultio.sync_dir(path.parent)
    finally:
        Path(temp).unlink(missing_ok=True)


class LexiconWriter:
    """Adds terms to the lexicon, queueing them while a human is editing it.

    Build one per ``data_dir`` and call ``retry_deferred`` periodically.
    """

    def __init__(
        self, settings: HubSettings, indexer: Indexer, clock: Callable[[], float] = time.time
    ) -> None:
        self._vault = settings.vault_path
        self._grace_s = settings.human_edit_grace_s
        self._indexer = indexer
        self._clock = clock
        self._lock = threading.Lock()
        self._path = settings.data_dir / "lexicon_pending.jsonl"
        self._queue = self._load()  # entry, source; oldest first

    def add_terms(self, entries: list[LexiconEntry], source: str) -> tuple[int, int]:
        """Queue the new terms, then write the queue.

        Returns ``(rows written, terms still queued)``; both can count earlier calls' terms.
        """
        with self._lock:
            queued = {_key(entry.term) for entry, _ in self._queue}
            added = []
            for entry in entries:
                term = _clean(entry.term)
                if not term or _RULE.fullmatch(term) or _key(term) in queued:
                    continue
                queued.add(_key(term))
                respelling = _clean(entry.respelling or "") or None
                clean = LexiconEntry(term=term, respelling=respelling, stt_hint=entry.stt_hint)
                added.append((clean, source))
            if added:
                self._queue += added
                self._save()  # before the write, so a crash loses nothing
            written = self._flush()
            return written, len(self._queue)

    def retry_deferred(self) -> int:
        with self._lock:
            return self._flush()

    def _flush(self) -> int:
        if not self._queue:
            return 0
        path = self._vault / LEXICON
        try:
            text, digest = vaultio.read_file(path)
            if text is None:
                text = "\n".join(["# Lexicon", "", *_HEADER, ""])
            known = {_key(entry.term) for entry in _scan(_lines(text))[0]}
            fresh = [item for item in self._queue if _key(item[0].term) not in known]
            if fresh:
                if vaultio.is_human_recent(
                    path, self._indexer, self._clock(), self._grace_s, vault=self._vault
                ):
                    return 0
                new = _insert(text, [entry for entry, _ in fresh])
                if not vaultio.atomic_write(path, new, digest, self._indexer, vault=self._vault):
                    return 0
        except UnicodeDecodeError:
            log.warning("%s is not valid UTF-8; keeping the new terms queued", LEXICON)
            return 0
        except OSError:
            log.exception("could not write %s; will retry", LEXICON)
            return 0
        self._queue = []
        self._save()
        for entry, source in fresh:
            try:
                vaultio.append_changelog(
                    self._vault,
                    "upsert",
                    f"lexicon/{entry.term}",
                    entry.respelling or entry.term,
                    source,
                    self._clock,
                    indexer=self._indexer,
                )
            except OSError:  # the row is written; reporting failure would be wrong
                log.exception("added %r to the lexicon but could not log it", entry.term)
        return len(fresh)

    def _load(self) -> list[tuple[LexiconEntry, str]]:
        try:
            lines = self._path.read_bytes().split(b"\n")
        except FileNotFoundError:
            return []
        queue = []
        for line in filter(None, lines):
            try:
                record = json.loads(line)
                entry = LexiconEntry.model_validate(record["entry"])
                queue.append((entry, str(record["source"])))
            except (ValueError, KeyError, TypeError):
                log.warning("ignoring an unreadable line in %s", self._path)
        return queue

    def _save(self) -> None:
        lines = (
            json.dumps({"entry": entry.model_dump(), "source": source}) + "\n"
            for entry, source in self._queue
        )
        try:
            replace_file(self._path, "".join(lines).encode("ascii"))
        except OSError:  # a full disk is why we defer: the queue stays in memory
            log.exception("could not save %s", self._path)
