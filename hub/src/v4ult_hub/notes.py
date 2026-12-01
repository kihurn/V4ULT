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
# Limits of ``jsonable``.
_MAX_NODES = 10_000
_MAX_DEPTH = 50  # a response model refuses to serialise about 100
_TEXT_PER_NODE = 100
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


def jsonable(value: object) -> object:
    """Frontmatter as JSON can carry it: whatever YAML loads, this takes.

    Dates become ISO strings and keys become strings. YAML aliases let a short note
    hold billions of values, or itself, so what is past ``_MAX_NODES`` values (long
    text counts as several) or ``_MAX_DEPTH`` levels is cut off with ``"..."``.
    """
    left = _MAX_NODES

    def convert(value: object, within: frozenset[int]) -> object:
        nonlocal left
        left -= 1
        if left < 0:
            return "..."
        if isinstance(value, (dict, list, tuple, set)):
            if id(value) in within or len(within) >= _MAX_DEPTH:
                return "..."
            within = within | {id(value)}
            if isinstance(value, dict):
                mapping = {}
                for key, item in value.items():
                    if left <= 0:
                        mapping["..."] = "..."
                        break
                    mapping[str(convert(key, within))] = convert(item, within)
                return mapping
            items = []
            for item in value:
                if left <= 0:
                    items.append("...")
                    break
                items.append(convert(item, within))
            return items
        if isinstance(value, float) and not math.isfinite(value):
            return str(value)
        if isinstance(value, int) and value.bit_length() > 10_000:
            return "..."  # too long for Python to write in decimal
        if value is None or isinstance(value, (int, float)):
            return value
        if isinstance(value, date):  # includes datetime
            return value.isoformat()
        # A lone surrogate cannot be encoded.
        text = str(value).encode("utf-8", "replace").decode("utf-8")
        left -= len(text) // _TEXT_PER_NODE
        return text if left >= 0 else "..."

    return convert(value, frozenset())


def extract_links(text: str) -> list[str]:
    """Wiki-link targets, ordered and unique. ``![[...]]`` embeds are skipped."""
    targets = (
        # rstrip: inside Markdown tables the alias pipe is written as "\|".
        raw.split("|")[0].split("#")[0].rstrip("\\").strip()
        for raw in _LINK.findall(text)
    )
    return list(dict.fromkeys(t for t in targets if t))


def link_stem(target: str) -> str:
    """The casefolded filename a link target names."""
    return target.rsplit("/", 1)[-1].casefold().removesuffix(".md")


def _link_parts(raw: str) -> tuple[str, str]:
    """``(target, shown text)`` of what stands between the brackets."""
    target, _, alias = raw.partition("|")
    target = target.rstrip("\\")
    return target, alias if alias.strip() else target


def strip_links(text: str) -> str:
    """``text`` as it reads: ``[[target|alias]]`` is the alias, ``[[target]]`` the target."""
    return _LINK.sub(lambda match: _link_parts(match[1])[1], text)


def links_shown(text: str) -> list[tuple[str, str]]:
    """``(target, shown text)`` of every link."""
    return [_link_parts(raw) for raw in _LINK.findall(text)]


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
    # One call for the whole list, so its limit covers all of it.
    return [str(item) for item in jsonable(value) if item is not None]


def parse_note(note_path: str, text: str) -> ParsedNote:
    text = text.removeprefix("﻿")
    try:
        # parse(), not loads(): loads() crashes on a frontmatter key named "content" or "handler".
        meta, body = frontmatter.parse(text)
    except (yaml.YAMLError, ValueError, RecursionError):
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
