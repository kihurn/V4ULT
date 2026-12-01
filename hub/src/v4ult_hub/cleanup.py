"""The Cleanup check: what in the vault looks wrong, and the fix for what can be fixed.

``check_note`` is pure and runs both at night and again on the fresh text when a fix is
applied. A fix splices the original string, so every byte it does not name stays.
"""

import hashlib
import itertools
import json
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Literal

from pydantic import BaseModel

from v4ult_hub import vaultio
from v4ult_hub.documents import checkboxes
from v4ult_hub.indexer import is_conflict, is_ignored
from v4ult_hub.notes import extract_links, fold_name, link_stem, visible

Kind = Literal["reminder_mismatch", "broken_link", "link_suggestion", "empty_note", "sync_conflict"]

# The name ``web/src/sync/names.ts`` gives a dashboard conflict copy.
_COPY = re.compile(r" \(conflict, [^()]* \d{4}-\d\d-\d\d \d{4}\)(?: \d+)?(?=\.md$)", re.IGNORECASE)
_SYNCTHING = re.compile(r"\.sync-conflict-.*(?=\.md$)", re.IGNORECASE)
# A code fence, also inside a quote or a list item.
_FENCE = re.compile(r"\s*(?:(?:>|[-*+]|\d+[.)])\s*)*(`{3,}|~{3,})(.*)")
_BLOCKS = re.compile(  # may span paragraphs; unclosed, it runs to the end
    r"<!--.*?(?:-->|$)|%%.*?(?:%%|$)|\$\$.*?(?:\$\$|$)"
    r"|<(?:pre|code|script|style)\b.*?(?:</(?:pre|code|script|style)>|$)",
    re.DOTALL | re.IGNORECASE,
)
# An escaped character, or a code span.
_CODE = re.compile(r"\\[^\n]|(`+).*?(?:(?<!`)\1(?!`)|$)", re.DOTALL)
_BLANK_LINES = re.compile(r"\n[ \t\r\0]*(?=\n)")


class Item(BaseModel):
    id: str
    kind: Kind
    path: str
    title: str
    detail: str  # part of the id: no line numbers, or an unrelated edit would change it
    fixable: bool


@dataclass
class Found:
    item: Item
    fixed: str | None = None  # the whole note as the fix leaves it; None for a delete


@dataclass
class Names:
    """What a link can lead to. Folded names throughout."""

    stems: dict[str, list[str]]  # note name -> the notes called so
    files: set[str]  # every file name, hidden folders aside


def scan(vault: Path) -> tuple[list[str], Names]:
    """``(notes to check, names)``."""
    notes: list[str] = []
    names = Names({}, set())
    root = vault.resolve()
    for path in sorted(vault.rglob("*")):
        rel = path.relative_to(vault).as_posix()
        if any(part.startswith(".") for part in rel.split("/")) or not path.is_file():
            continue
        names.files.add(fold_name(path.name))
        # A symlink's target may be anywhere, and a write would replace the link.
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        if is_conflict(rel):
            notes.append(rel)
        elif not is_ignored(rel):
            notes.append(rel)
            names.stems.setdefault(fold_name(path.stem), []).append(rel)
    return notes, names


# -- where the text is


def _lines(text: str) -> list[tuple[int, str]]:
    """``(offset, line without its ending)``, split on ``\\n`` only."""
    found, start = [], 0
    for line in text.split("\n"):
        found.append((start, line.removesuffix("\r")))
        start += len(line) + 1
    return found


def _body_line(lines: list[tuple[int, str]]) -> int:
    """The first line after the frontmatter, found as ``vaultio.split_note`` finds it."""
    plain = [line.removeprefix("\ufeff") if i == 0 else line for i, (_, line) in enumerate(lines)]
    start = next((i for i, line in enumerate(plain) if line.strip()), 0)
    if plain[start].rstrip() == "---":
        for end in range(start + 1, len(plain)):
            if plain[end].rstrip() == "---":
                return end + 1
    return 0


def _fenced(lines: list[tuple[int, str]], first: int) -> set[int]:
    """Numbers of the lines in code blocks from ``first`` on; an unclosed one runs on."""
    inside: set[int] = set()
    fence = ""
    for number in range(first, len(lines)):
        marker = _FENCE.match(lines[number][1])
        if fence:
            inside.add(number)
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker and not (marker[1][0] == "`" and "`" in marker[2]):
            inside.add(number)
            fence = marker[1]
    return inside


def _blank(chars: list[str], start: int, end: int) -> None:
    for i in range(start, end):
        if chars[i] != "\n":
            chars[i] = "\0"


def _prose(text: str, inline: re.Pattern) -> str:
    """``text`` with frontmatter, code and what ``inline`` matches turned into NULs.

    Offsets stay. ``inline`` runs on each line and on each paragraph, and either may
    protect: a stray backtick must never leave real code looking like prose.
    """
    lines = _lines(text)
    first = _body_line(lines)
    chars = list(text)
    fenced = _fenced(lines, first)
    for number, (start, line) in enumerate(lines):
        if number < first or number in fenced:
            _blank(chars, start, start + len(line))
    plain = "".join(chars)
    spans = [match.span() for match in _BLOCKS.finditer(plain)]
    breaks = [0, *(match.end() for match in _BLANK_LINES.finditer(plain)), len(plain)]
    pieces = list(itertools.pairwise(breaks))
    pieces += [(start, start + len(line)) for start, line in lines]
    for start, end in pieces:
        spans += [(start + m.start(), start + m.end()) for m in inline.finditer(plain[start:end])]
    for start, end in spans:
        _blank(chars, start, end)
    return "".join(chars)


# -- the checks


def _item(kind: Kind, rel: str, detail: str, fixable: bool) -> Item:
    key = json.dumps([kind, rel, detail]).encode()
    return Item(
        id=hashlib.sha256(key).hexdigest()[:16],
        kind=kind,
        path=rel,
        title=PurePosixPath(rel).stem,
        detail=detail,
        fixable=fixable,
    )


def check_note(rel: str, text: str, names: Names) -> list[Found]:
    original = (_SYNCTHING if is_conflict(rel) else _COPY).sub("", rel)
    if original != rel:
        return [Found(_item("sync_conflict", rel, f"conflict copy of {original}", False))]
    found = _broken_links(rel, text, names)
    if fold_name(rel.split("/")[0]) == "assistant":
        return found
    _, _, head, body = vaultio.split_note(text)
    try:
        meta = vaultio.load_frontmatter(head or "")
    except vaultio.FrontmatterError:
        return found
    if rel.startswith("Tasks/") or meta.get("type") == "task":
        found += _reminder_mismatch(rel, text, meta)
    elif "status" not in meta and _is_empty(rel, body):
        found.append(Found(_item("empty_note", rel, "no text", True)))
    return found


def _reminder_mismatch(rel: str, text: str, meta: dict) -> list[Found]:
    status = meta.get("status")
    if not isinstance(status, str):
        return []
    lines = _lines(text)
    first = _body_line(lines)
    code = _fenced(lines, first)
    shown = ["" if i < first or i in code else line for i, (_, line) in enumerate(lines)]
    boxes = checkboxes(shown)
    done = status.lower() == "done"
    if not boxes or boxes[0][2] == done:
        return []
    number, marker, ticked, _ = boxes[0]
    at = lines[number][0] + len(marker) + 1  # the character between the brackets
    detail = f"status is {status}, first checkbox is {'ticked' if ticked else 'open'}"
    fixed = text[:at] + ("x" if done else " ") + text[at + 1 :]
    return [Found(_item("reminder_mismatch", rel, detail, True), fixed)]


def _is_empty(rel: str, body: str) -> bool:
    """No text, or only the ``# Title`` heading that repeats the file name."""
    lines = [line.strip() for line in visible(body).split("\n") if line.strip()]
    if not lines:
        return True
    if len(lines) > 1 or not lines[0].startswith("# "):
        return False
    try:
        title = vaultio.sanitize_name(lines[0][2:].strip())
    except ValueError:
        return False
    return fold_name(title) == fold_name(PurePosixPath(rel).stem)


def _broken_links(rel: str, text: str, names: Names) -> list[Found]:
    def leads_nowhere(target: str) -> bool:
        name = fold_name(target.rsplit("/", 1)[-1])  # also a file the index leaves out
        return fold_name(link_stem(target)) not in names.stems and not (
            {name, f"{name}.md"} & names.files
        )

    return [
        Found(_item("broken_link", rel, f"[[{target}]]", False))
        for target in extract_links(_prose(text, _CODE))
        if leads_nowhere(target)
    ]
