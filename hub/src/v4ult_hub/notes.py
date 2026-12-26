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


CHUNK_CHARS = 600  # a chunk this long still fits the embedder's 512-token window
CHUNKER_VERSION = "3"  # bump when chunks change, so the index is rebuilt
_BULLET = re.compile(r"[-*] \S")


@dataclass
class Chunk:
    heading_path: str
    text: str
    links: list[str]
    embed_text: str = ""  # what is embedded; empty means ``text``

    def __post_init__(self) -> None:
        self.embed_text = self.embed_text or self.text


def is_memory_path(note_path: str) -> bool:
    """The profile and every note in a memory folder: one fact per bullet."""
    from v4ult_hub.vault_layout import MEMORY_FOLDERS, PROFILE

    folder = note_path.split("/", 1)[0] if "/" in note_path else ""
    return note_path == PROFILE or folder in MEMORY_FOLDERS.values()


def _cut_line(line: str, cap: int) -> list[str]:
    """``line`` in pieces of at most ``cap`` characters, at spaces; a longer word stays whole."""
    pieces: list[str] = []
    while len(line) > cap:
        at = line.rfind(" ", 0, cap + 1)
        if at <= 0:
            at = line.find(" ", cap)
            if at < 0:
                break
        pieces.append(line[:at])
        line = line[at + 1 :]
    return [*pieces, line]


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


def _split_chunks(body: str, note_path: str = "") -> tuple[list[Chunk], str | None]:
    """Chunks by heading, each at most ``CHUNK_CHARS`` (a fenced block is never split).

    In a memory note each top-level bullet, with its continuation lines, is its own chunk,
    headed by the note's title and embedded as ``<title>: <bullet>``. In other notes a chunk's
    heading path starts with the filename and is embedded too, so a note is found by its name.
    """
    memory = is_memory_path(note_path)
    stem = note_path.rsplit("/", 1)[-1].removesuffix(".md")
    chunks: list[Chunk] = []
    heading_only: list[Chunk] = []
    title: str | None = None
    headings: list[tuple[int, str]] = []
    lines: list[str] = []
    size = 0
    fence = ""
    in_bullet = False

    def chunk(text: str) -> Chunk:
        names = [name for _, name in headings]
        if memory or not stem:
            return Chunk(" > ".join(names), text, extract_links(text))
        if not names or fold_name(names[0]) != fold_name(stem):
            names = [stem, *names]
        path = " > ".join(names)
        return Chunk(path, text, extract_links(text), f"{path}: {text}")

    def fact(text: str) -> Chunk:
        names = [name for _, name in headings]
        if not headings or headings[0][0] != 1:
            names = [stem, *names]
        return Chunk(" > ".join(names), text, extract_links(text), f"{title or stem}: {text}")

    def flush() -> None:
        nonlocal size
        text = "\n".join(lines).strip()
        if text:
            chunks.append(fact(text) if in_bullet else chunk(text))
        lines.clear()
        size = 0

    def add(line: str) -> None:
        nonlocal size
        if fence:  # inside a code block: never split
            lines.append(line)
            size += len(line) + 1
            return
        for piece in _cut_line(line, CHUNK_CHARS):
            if lines and size + len(piece) > CHUNK_CHARS:
                flush()
            lines.append(piece)
            size += len(piece) + 1

    for line in body.splitlines():
        marker = _FENCE.match(line)
        opening = bool(marker) and not fence
        heading = None if fence or marker else _HEADING.match(line)
        if heading:
            flush()
            in_bullet = False
            level = len(heading[1])
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, heading[2]))
            if heading[2]:
                heading_only.append(chunk(heading[2]))
                if level == 1 and title is None:
                    title = heading[2]
            continue
        if memory and not fence:
            if _BULLET.match(line):
                flush()
                in_bullet = True
            elif in_bullet and not line.strip():
                flush()
                in_bullet = False
        if opening:
            fence = marker[1]
            lines.append(line)
            size += len(line) + 1
            continue
        if marker and fence and marker[1].startswith(fence):
            lines.append(line)
            size += len(line) + 1
            fence = ""
            continue
        add(line)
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
    chunks, title = _split_chunks(body, note_path)
    return ParsedNote(
        note_path=note_path,
        frontmatter=meta,
        type=note_type if isinstance(note_type, str) else None,
        chunks=chunks,
        links=extract_links(body),
        aliases=_aliases(meta.get("aliases")),
        title=title,
    )
