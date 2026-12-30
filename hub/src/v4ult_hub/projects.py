"""The active projects, one line each, and the page of the project a folder belongs to."""

import re
from dataclasses import dataclass
from datetime import date

from v4ult_hub.core import HubCore
from v4ult_hub.indexer import is_conflict, is_ignored
from v4ult_hub.notes import strip_links
from v4ult_hub.vault_layout import INBOX, LOG, PROJECTS

MAX_CHARS = 2400  # about 600 tokens: it goes into every new chat
_ACTIVE = ("active", "in progress")
_SENTENCE_CHARS = 70
_NEWER = 3
_HEADING = re.compile(r"\s*#{1,6}\s")


@dataclass
class _Page:
    path: str
    name: str
    status: str
    checked: str | None
    folders: list[str]
    body: str


def _day(value: object) -> str | None:
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def _folder(path: str) -> str:
    """One spelling for a folder, from either system."""
    return re.sub("/+", "/", path.replace("\\", "/")).rstrip("/").casefold()


def _pages(core: HubCore) -> list[_Page]:
    files = (core.settings.vault_path / PROJECTS).glob("*.md")
    pages = []
    for file in sorted(files, key=lambda file: file.stem.casefold()):
        rel = f"{PROJECTS}/{file.name}"
        if file.name.startswith(".") or is_ignored(rel) or is_conflict(rel):
            continue
        try:
            note = core.documents.read(rel)  # unreadable frontmatter comes back as none
        except (OSError, ValueError):
            continue
        meta = note.frontmatter
        folders = meta.get("folders")
        folders = folders if isinstance(folders, list) else [folders]
        pages.append(
            _Page(
                path=note.path,
                name=file.stem,
                status=str(meta.get("status")).strip().casefold(),
                checked=_day(meta.get("checked")),
                folders=[f for f in (_folder(f) for f in folders if isinstance(f, str)) if f],
                body=note.body,
            )
        )
    return pages


def _summary(body: str) -> str:
    """The first sentence of the first paragraph that says what the project is."""
    kept = "\n".join("" if _HEADING.match(line) else line for line in body.split("\n"))
    for paragraph in re.split(r"\n\s*\n", kept):
        text = " ".join(strip_links(paragraph).split())
        if text and not text.startswith("Status:"):
            sentence = re.split(r"(?<=[.!?]) ", text, maxsplit=1)[0]
            if len(sentence) <= _SENTENCE_CHARS:
                return sentence
            return sentence[: _SENTENCE_CHARS - 1].rstrip() + "…"
    return ""


def _line(page: _Page) -> str:
    about = page.status + (f", checked {page.checked}" if page.checked else "")
    summary = _summary(page.body)
    return f"- {page.name} ({about})" + (f": {summary}" if summary else "")


def _listing(lines: list[str], room: int) -> str:
    """All of ``lines``, or as many as fit above ``(N more)``."""
    text = "\n".join(lines)
    shown = len(lines)
    while len(text) > room and shown:
        shown -= 1
        text = "\n".join([*lines[:shown], f"({len(lines) - shown} more)"])
    return text


def _newer(core: HubCore, page: _Page) -> str:
    """Notes linking to the page that changed after it was last checked."""
    if not page.checked:
        return ""
    found = []
    for path in core.store.backlinks(page.path):
        if path.split("/", 1)[0] in (PROJECTS, LOG, INBOX):
            continue
        meta = core.store.note_meta(path)
        day = _day(meta.updated) if meta else None
        if day and day > page.checked:
            found.append((day, path))
    paths = [path for _, path in sorted(found, reverse=True)[:_NEWER]]
    return f"Newer than this page: {', '.join(paths)}" if paths else ""


def _body(page: _Page, room: int) -> str:
    """The page without its title, cut on a line end to ``room`` characters."""
    lines = page.body.strip("\n").split("\n")
    if lines[0].startswith("# "):
        lines = lines[1:]
    text = "\n".join(lines).strip("\n")
    if len(text) <= room:
        return text
    cut = f"(cut: read {page.path} for the rest)"
    head = text[: max(room - len(cut), 0)]
    end = head.rfind("\n")
    return f"{head[:end]}\n{cut}" if end > 0 else cut


def project_context(core: HubCore, folder: str = "") -> str:
    """Empty when there is no project to tell of; never more than ``MAX_CHARS``."""
    pages = _pages(core)
    asked = _folder(folder)
    matches = [
        (len(known), page)
        for page in pages
        for known in page.folders
        if asked == known or asked.startswith(f"{known}/")
    ]
    page = max(matches, key=lambda match: match[0])[1] if matches else None
    lines = [_line(other) for other in pages if other.status in _ACTIVE]
    header, newer = "", ""
    if page:
        header = f"## Current project: {page.name}"
        newer = _newer(core, page)
    # Room is kept for the page's heading and cut mark, however long the list is.
    reserved = len(header) + len(page.path if page else "") + 50 if page else 0
    listing = _listing(lines, MAX_CHARS - reserved - len(newer) - 2)
    parts = [part for part in (listing, newer) if part]
    if page:
        room = MAX_CHARS - len("\n\n".join(parts)) - len(header) - 3
        parts.append(f"{header}\n{_body(page, room)}".rstrip("\n"))
    return "\n\n".join(parts)
