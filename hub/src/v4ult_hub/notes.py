"""Markdown note parser: frontmatter, heading chunks, wiki links."""

import re
from dataclasses import dataclass, field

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


def extract_links(text: str) -> list[str]:
    """Wiki-link targets, ordered and unique. ``![[...]]`` embeds are skipped."""
    targets = (
        # rstrip: inside Markdown tables the alias pipe is written as "\|".
        raw.split("|")[0].split("#")[0].rstrip("\\").strip()
        for raw in _LINK.findall(text)
    )
    return list(dict.fromkeys(t for t in targets if t))


def _split_chunks(body: str) -> list[Chunk]:
    chunks: list[Chunk] = []
    headings: list[tuple[int, str]] = []
    lines: list[str] = []
    fence = ""

    def flush() -> None:
        text = "\n".join(lines).strip()
        if text:
            path = " > ".join(title for _, title in headings)
            chunks.append(Chunk(path, text, extract_links(text)))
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
    flush()
    return chunks


def _aliases(value: object) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if item is not None]


def parse_note(note_path: str, text: str) -> ParsedNote:
    text = text.removeprefix("﻿")
    try:
        # parse(), not loads(): loads() crashes on a frontmatter key named "content" or "handler".
        meta, body = frontmatter.parse(text)
    except (yaml.YAMLError, ValueError):
        # Notes are hand-written: bad YAML must not make a note unsearchable.
        meta, body = {}, text
    note_type = meta.get("type")
    return ParsedNote(
        note_path=note_path,
        frontmatter=meta,
        type=note_type if isinstance(note_type, str) else None,
        chunks=_split_chunks(body),
        links=extract_links(body),
        aliases=_aliases(meta.get("aliases")),
    )
