"""Markdown note parser: frontmatter, heading chunks, wiki links."""

import math
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

import frontmatter
import yaml

_LINK = re.compile(r"(?<!!)\[\[([^\[\]]+)\]\]")
_HEADING = re.compile(r"(#{1,6})\s+(.*?)(?:\s+#+)?\s*$")
_FENCE = re.compile(r"\s*(`{3,}|~{3,})")


@dataclass
class Chunk:
    heading_path: str
    text: str
    links: list[str]


@dataclass
class ParsedNote:
    note_path: str
    frontmatter: dict
    type: str | None
    chunks: list[Chunk]
    links: list[str]
    aliases: list[str] = field(default_factory=list)
    title: str | None = None  # first level-1 heading


def visible(name: str) -> str:
    """``name`` without invisible format characters (zero width, bidi), in NFC."""
    # Dropped before NFC, which they would otherwise block.
    return unicodedata.normalize(
        "NFC", "".join(char for char in name if unicodedata.category(char) != "Cf")
    )


def fold_name(name: str) -> str:
    """The form in which two names count as one: a hand-typed name may differ in these."""
    return visible(name).casefold()


def jsonable(value: object, _within: frozenset[int] = frozenset()) -> object:
    """Frontmatter as JSON can carry it: whatever valid YAML holds, this takes.

    Dates become ISO strings, keys become strings, and a list or mapping that holds
    itself is cut off with ``"..."``.
    """
    if isinstance(value, (dict, list, tuple, set)):
        if id(value) in _within:
            return "..."
        within = _within | {id(value)}
        if isinstance(value, dict):
            return {str(jsonable(k, within)): jsonable(v, within) for k, v in value.items()}
        return [jsonable(v, within) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if value is None or isinstance(value, (int, float)):
        return value
    if isinstance(value, date):  # includes datetime
        return value.isoformat()
    # A lone surrogate, which YAML can escape, cannot be encoded.
    return str(value).encode("utf-8", "replace").decode("utf-8")


def extract_links(text: str) -> list[str]:
    """Wiki-link targets, ordered and unique. ``![[...]]`` embeds are skipped."""
    targets = (
        # rstrip: inside Markdown tables the alias pipe is written as "\|".
        raw.split("|")[0].split("#")[0].rstrip("\\").strip()
        for raw in _LINK.findall(text)
    )
    return list(dict.fromkeys(t for t in targets if t))


def _split_chunks(body: str) -> tuple[list[Chunk], str | None]:
    chunks: list[Chunk] = []
    heading_only: list[Chunk] = []
    title: str | None = None
    headings: list[tuple[int, str]] = []
    lines: list[str] = []
    fence = ""

    def chunk(text: str) -> Chunk:
        path = " > ".join(name for _, name in headings)
        return Chunk(path, text, extract_links(text))

    def flush() -> None:
        text = "\n".join(lines).strip()
        if text:
            chunks.append(chunk(text))
        lines.clear()

    for line in body.splitlines():
        marker = _FENCE.match(line)
        if marker:
            if not fence:
                fence = marker[1]
            elif marker[1].startswith(fence):
                fence = ""
        heading = None if fence else _HEADING.match(line)
        if not heading:
            lines.append(line)
            continue
        flush()
        level = len(heading[1])
        while headings and headings[-1][0] >= level:
            headings.pop()
        headings.append((level, heading[2]))
        if heading[2]:
            heading_only.append(chunk(heading[2]))
            if level == 1 and title is None:
                title = heading[2]
    flush()
    # A note that is only headings (an empty list) must still be searchable.
    return chunks or heading_only, title


def _aliases(value: object) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(jsonable(item)) for item in value if item is not None]


def parse_note(note_path: str, text: str) -> ParsedNote:
    text = text.removeprefix("﻿")
    try:
        # parse(), not loads(): loads() crashes on a frontmatter key named "content" or "handler".
        meta, body = frontmatter.parse(text)
    except (yaml.YAMLError, ValueError):
        # Notes are hand-written: bad YAML must not make a note unsearchable.
        meta, body = {}, text
    note_type = meta.get("type")
    chunks, title = _split_chunks(body)
    return ParsedNote(
        note_path=note_path,
        frontmatter=meta,
        type=note_type if isinstance(note_type, str) else None,
        chunks=chunks,
        links=extract_links(body),
        aliases=_aliases(meta.get("aliases")),
        title=title,
    )
