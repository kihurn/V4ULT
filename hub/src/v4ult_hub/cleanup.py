"""The Cleanup check: what in the vault looks wrong, and the fix for what can be fixed.

``check_note`` is pure and runs both at night and again on the fresh text when a fix is
applied. A fix splices the original string, so every byte it does not name stays.
"""

import hashlib
import itertools
import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Literal
from urllib.parse import unquote

from fastapi import APIRouter
from fastapi.routing import APIRoute
from pydantic import BaseModel
from va_contracts.hub import NoteType

from v4ult_hub import conflicts, vaultio
from v4ult_hub.autolink import _AFTER, _BEFORE, _LINK_SYNTAX, _LINKS, _MIN_NAME, _PROTECTED
from v4ult_hub.config import HubSettings
from v4ult_hub.dashboard_docs import DashboardDocs, VersionConflict
from v4ult_hub.dashboard_models import DeleteBody
from v4ult_hub.documents import DocumentWriter, checkboxes
from v4ult_hub.indexer import Indexer, is_conflict, is_ignored
from v4ult_hub.notes import extract_links, fold_name, link_stem, strip_links, visible
from v4ult_hub.vault_layout import INBOX, MEMORY_FOLDERS, PROJECTS, is_memory
from v4ult_hub.writer import normalize_fact

if TYPE_CHECKING:  # inbox and autofile import this module
    from v4ult_hub.autofile import Autofile
    from v4ult_hub.inbox import Inbox
    from v4ult_hub.labels import Labeller

log = logging.getLogger(__name__)

_SOURCE = "cleanup"
_NIGHT_HOUR = 3
_TICK_S = 60.0
_WAITING_S = 7 * 86400
_RUNS = 30  # kept in the log
_BULLET = re.compile(r"[-*+][ \t]+(.*)")
_BREAK = re.compile(r"([-*])(?:[ \t]*\1){2,}[ \t]*")  # a thematic break, not a bullet

Kind = Literal[
    "reminder_mismatch",
    "broken_link",
    "link_suggestion",  # no longer reported: ``autofile`` adds these links itself
    "empty_note",
    "sync_conflict",
    "duplicate_fact",
    "inbox_waiting",
    "fact_conflict",
]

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
_CLOSED = re.compile(r"(?s)..+(?:-->|%%|\$\$|</\w+>)")  # a block with its end
# Anything that looks like a checkbox, quoted and numbered ones included.
_BOX = re.compile(r"\s*(?:>\s*)*(?:[-*+]|\d+[.)])\s+\[[ xX]\](?![^\s\0])")
# Frontmatter the hub and the import write: it says nothing the user typed.
_BOOKKEEPING = frozenset({"type", "created", "updated", "sources", "source", "apple_notes_file"})
# Where a Markdown link or reference definition points: in <>, or up to its ")".
_MD_LINK = re.compile(
    r"(?:\]\(|^[ \t]*\[[^\]\n]*\]:)[ \t]*(?:<([^<>\n]*)>|((?:[^()\n]|\([^()\n]*\))*))",
    re.MULTILINE,
)
# The folders whose notes are linked wherever they are named.
_LINK_TARGETS = frozenset(
    {PROJECTS, MEMORY_FOLDERS[NoteType.person], MEMORY_FOLDERS[NoteType.place]}
)
# A capital means nothing at the start of a sentence, so a plain name needs a word before it.
_MID_SENTENCE = re.compile(r"[\w,)] $")
_BLANK_LINES = re.compile(r"\n[ \t\r\0]*(?=\n)")
# Where a suggestion must not go, besides code: autolink's set, math, and what stands
# in brackets, a link destination included.
_NO_LINK = re.compile(
    _PROTECTED.pattern  # first: its code span refers to group 1
    + r"|\\[^\n]|\$[^$\n]+\$"
    + r"|\]\((?:[^()\n]|\([^()\n]*\))*\)?"
    + rf"|{_LINKS.pattern}|\[[^\[\]\n]*\]",
    re.DOTALL,
)
# Whole lines left alone: headings (links point at them), table rows (a "|" would split
# a cell), indented code and reference definitions.
_SKIP_LINE = re.compile(
    r"\s{0,3}#{1,6}(?:\s|$)|.*\||(?: {4}| {0,3}\t)(?!\s*(?:[-*+]|\d+[.)])\s)|\s*\[[^\]]*\]:"
)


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
    # note name -> the notes that link or embed it
    linked: dict[str, set[str]] = field(default_factory=dict)

    def add_links(self, source: str, text: str) -> None:
        for name in _linked(text):
            self.linked.setdefault(name, set()).add(source)

    def remove(self, rel: str) -> None:
        """Forget a deleted note as something to link to."""
        name = fold_name(PurePosixPath(rel).stem)
        left = [path for path in self.stems.pop(name, []) if path != rel]
        if left:
            self.stems[name] = left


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
        if path.suffix.lower() == ".canvas":
            _add_canvas_links(names, rel, path)
        # A symlink's target may be anywhere, and a write would replace the link.
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            continue
        if is_conflict(rel):
            notes.append(rel)
        elif not is_ignored(rel):
            notes.append(rel)
            names.stems.setdefault(fold_name(path.stem), []).append(rel)
    for rel in notes:
        try:
            names.add_links(rel, (vault / rel).read_text("utf-8", errors="replace"))
        except OSError:
            log.warning("could not read the links of %s", rel)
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


def make_item(kind: Kind, rel: str, detail: str, fixable: bool) -> Item:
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
        return [Found(make_item("sync_conflict", rel, f"conflict copy of {original}", False))]
    found = _broken_links(rel, text, names)
    if is_memory(rel):
        return found + _duplicate_facts(rel, text)
    if _is_assistant(rel):
        return found
    _, _, head, body = vaultio.split_note(text)
    try:
        meta = vaultio.load_frontmatter(head or "")
    except vaultio.FrontmatterError:
        return found
    if rel.startswith("Tasks/") or meta.get("type") == "task":
        found += _reminder_mismatch(rel, text, meta)
    elif _is_empty(rel, head, meta, body) and not _linked_elsewhere(rel, names):
        found.append(Found(make_item("empty_note", rel, "no text", True)))
    return found


def _bullets(text: str):
    """``(start, end, fact as written, fact normalised)`` for each column-0 bullet, in order."""
    lines = _lines(text)
    first = _body_line(lines)
    fenced = _fenced(lines, first)
    for number in range(first, len(lines)):
        start, line = lines[number]
        match = None if number in fenced or _BREAK.fullmatch(line) else _BULLET.fullmatch(line)
        fact = " ".join(normalize_fact(match[1]).split()) if match else ""
        if fact:
            end = text.find("\n", start)
            yield start, len(text) if end < 0 else end + 1, match[1].strip(), fact


def _duplicate_facts(rel: str, text: str) -> list[Found]:
    """One item per fact a note repeats; the fix removes every repeat, line endings too."""
    seen: set[str] = set()
    repeats: dict[str, list[tuple[int, int]]] = {}
    shown: dict[str, str] = {}
    for start, end, written, fact in _bullets(text):
        if fact not in seen:
            seen.add(fact)
            continue
        repeats.setdefault(fact, []).append((start, end))
        shown.setdefault(fact, written)
    found = []
    for fact, spans in repeats.items():
        fixed = text
        for start, end in reversed(spans):
            fixed = fixed[:start] + fixed[end:]
        item = make_item("duplicate_fact", rel, fact, True)
        found.append(Found(item.model_copy(update={"detail": shown[fact]}), fixed))
    return found


def _is_assistant(rel: str) -> bool:
    return fold_name(rel.split("/")[0]) == "assistant"


def _qualifies(stem: str) -> bool:
    """Two words or more, a digit, or a capital after the first letter."""
    return (
        len(stem) >= _MIN_NAME
        and visible(stem) == stem
        and not _LINK_SYNTAX.search(stem)
        and not stem.lower().endswith(".md")
        and (
            len(stem.split()) > 1
            or any(char.isdigit() for char in stem)
            or any(char.isupper() for char in stem[1:])
        )
    )


def _linkable(path: str) -> bool:
    """A page about one named thing. A name like README or MCP never says which note is meant."""
    return path.split("/")[0] in _LINK_TARGETS and not _COPY.search(path)


def _is_plain_name(stem: str) -> bool:
    """One capitalised word, such as a first name: it can also be an ordinary word."""
    return len(stem) >= _MIN_NAME and stem.isalpha() and stem[0].isupper() and stem[1:].islower()


def _linked(text: str) -> set[str]:
    """The names every link or embed in ``text`` points at."""
    targets = (
        link.lstrip("!").strip("[]").split("|")[0].split("#")[0].rstrip("\\").strip()
        for link in _LINKS.findall(text)
    )
    found = {fold_name(link_stem(target)) for target in targets}
    for angled, plain in _MD_LINK.findall(text):
        target = unquote((angled or plain).split("#")[0])
        target = re.sub(r"\s+[\"'].*", "", target).strip()  # a link title
        if target.lower().endswith(".md"):
            found.add(fold_name(link_stem(target)))
    return found


def _add_canvas_links(names: Names, rel: str, path: Path) -> None:
    """An Obsidian canvas shows notes as file cards and links them in text cards."""
    try:
        for node in json.loads(path.read_bytes())["nodes"]:
            names.add_links(rel, node.get("text", ""))
            if file := node.get("file"):
                names.linked.setdefault(fold_name(link_stem(file)), set()).add(rel)
    except (OSError, ValueError, LookupError, TypeError, AttributeError):
        log.warning("could not read the links of %s", rel)


def link_candidates(rel: str, text: str, names: Names) -> list[Found]:
    """Each project, person or place ``text`` names without linking it, with the link added."""
    chars = list(_prose(text, _NO_LINK))
    for start, line in _lines(text):
        rest = _LINKS.sub("", line)
        if _SKIP_LINE.match(rest) or "[[" in rest or "]]" in rest:  # or a half-typed link
            _blank(chars, start, start + len(line))
    prose = "".join(chars)
    folded, linked = text.casefold(), _linked(text)
    taken: list[tuple[int, int]] = []
    found = []
    # Longest first: a longer title claims its text even if it cannot be suggested.
    for paths in sorted(names.stems.values(), key=lambda p: -len(PurePosixPath(p[0]).stem)):
        stem = PurePosixPath(paths[0]).stem
        plain = _is_plain_name(stem) and len(paths) == 1 and _linkable(paths[0])
        if not (plain or _qualifies(stem)) or stem.casefold() not in folded:
            continue
        # "Melt the butter" and "the melt": the word is in use as a word here.
        if plain and re.search(_BEFORE + re.escape(stem.lower()) + _AFTER, prose):
            continue
        # A name two notes share would not say which is meant.
        wanted = (
            len(paths) == 1
            and paths[0] != rel
            and _linkable(paths[0])
            and fold_name(stem) not in linked
        )
        # One word that qualifies by a capital or digit is also an ordinary word
        # in another case (NEW, TODO): only two words or more ignore case.
        case = re.IGNORECASE if len(stem.split()) > 1 else 0
        for match in re.finditer(_BEFORE + re.escape(stem) + _AFTER, prose, case):
            start, end = match.span()
            if any(start < stop and begin < end for begin, stop in taken):
                continue
            if plain and not _MID_SENTENCE.search(prose, 0, start):
                continue
            taken.append((start, end))
            if not wanted:
                continue
            shown = text[start:end]
            link = f"[[{stem}]]" if shown == stem else f"[[{stem}|{shown}]]"
            fixed = text[:start] + link + text[end:]
            # The text must read as before: only brackets were added.
            if strip_links(fixed) == strip_links(text):
                detail = f"{stem} -> {paths[0]}"
                found.append(Found(make_item("link_suggestion", rel, detail, True), fixed))
                wanted = False
    return found


def _reminder_mismatch(rel: str, text: str, meta: dict) -> list[Found]:
    status = meta.get("status")
    if not isinstance(status, str):
        return []
    lines = _lines(text)
    first = _body_line(lines)
    code = _fenced(lines, first)
    plain = ["" if i < first or i in code else line for i, (_, line) in enumerate(lines)]
    joined = "\n".join(plain)
    chars = list(joined)
    for block in _BLOCKS.finditer(joined):
        # Unclosed, it may be a stray marker hiding real boxes: leave the task.
        if not _CLOSED.fullmatch(block[0].rstrip()):
            return []
        _blank(chars, *block.span())
    shown = "".join(chars).split("\n")
    boxes = checkboxes(shown)
    done = status.lower() == "done"
    # Only a task with one box: among several, the user may have ticked sub-steps.
    if len(boxes) != 1 or sum(bool(_BOX.match(line)) for line in shown) != 1:
        return []
    if boxes[0][2] == done:
        return []
    number, marker, ticked, _ = boxes[0]
    at = lines[number][0] + len(marker) + 1  # the character between the brackets
    detail = f"status is {status}, first checkbox is {'ticked' if ticked else 'open'}"
    fixed = text[:at] + ("x" if done else " ") + text[at + 1 :]
    return [Found(make_item("reminder_mismatch", rel, detail, True), fixed)]


def _linked_elsewhere(rel: str, names: Names) -> bool:
    """Deleting it would break another note's link."""
    return bool(names.linked.get(fold_name(PurePosixPath(rel).stem), set()) - {rel})


def _is_empty(rel: str, head: str | None, meta: dict, body: str) -> bool:
    """No text, or only the ``# Title`` heading that repeats the file name.

    Frontmatter may hold bookkeeping only: no reminder, tag, comment or other field.
    """
    if not set(meta) <= _BOOKKEEPING or any(
        line.lstrip().startswith("#") for line in (head or "").split("\n")
    ):
        return False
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
        Found(make_item("broken_link", rel, f"[[{target}]]", False))
        for target in extract_links(_prose(text, _CODE))
        if leads_nowhere(target)
    ]


class Done(BaseModel):
    """A change ``autofile`` made by itself."""

    id: str
    at: str  # ISO 8601 with offset
    kind: Literal["link", "subject", "move"]
    path: str
    title: str
    detail: str


class Change(BaseModel):
    """One note a run changed by itself."""

    kind: Literal["link", "subject", "move", "list", "tidy", "index"]
    path: str
    title: str
    detail: str


class Step(BaseModel):
    n: int
    of: int
    label: str


class Run(BaseModel):
    """One finished run, for the log."""

    at: str  # when it began, ISO 8601 with offset
    seconds: int
    by: Literal["night", "you"]
    ok: bool
    found: int  # items left for the user
    changes: list[Change] = []


class Report(BaseModel):
    generated_at: str | None = None  # ISO 8601 with offset; None before the first run
    running: bool = False
    items: list[Item] = []
    done: list[Done] = []  # newest first
    next_at: str = ""  # the next nightly run, ISO 8601 with offset
    step: Step | None = None  # while running
    runs: list[Run] = []  # newest first


class Result(BaseModel):
    id: str
    status: Literal["applied", "stale", "failed"]
    detail: str


class Ids(BaseModel):
    ids: list[str]


class Results(BaseModel):
    results: list[Result]


class Cleanup:
    """Runs the check, keeps the report and the dismissed ids, and applies ticked fixes."""

    def __init__(
        self,
        settings: HubSettings,
        indexer: Indexer,
        writer: DocumentWriter,
        clock: Callable[[], float] = time.time,
        inbox: "Inbox | None" = None,
        labeller: "Labeller | None" = None,
        autofile: "Autofile | None" = None,
    ) -> None:
        self._vault = settings.vault_path
        self._data = settings.data_dir / "cleanup"  # not in the vault: nothing to sync
        self._grace_s = settings.human_edit_grace_s
        self._indexer = indexer
        self._writer = writer
        self._inbox = inbox
        self._labeller = labeller
        self._autofile = autofile
        self._docs = DashboardDocs(self._vault, indexer, writer, clock)
        self._clock = clock
        self._running = threading.Lock()
        self._applying = threading.Lock()
        self._files = threading.Lock()  # the two JSON files and ``_applied``
        self._applied: set[str] = set()  # since the running check began
        self._step: Step | None = None

    # -- the check

    def start(self) -> bool:
        """Check in the background. False if a check is running already."""
        if not self._running.acquire(blocking=False):
            return False
        try:
            threading.Thread(target=self._check_all, name="cleanup-run", daemon=True).start()
        except BaseException:
            self._running.release()
            raise
        return True

    def run(self, then: Callable[[], list[Change]] | None = None) -> bool:
        """The nightly run: check now, then do ``then``, whose changes go in the log too. False
        if a check is running already."""
        if not self._running.acquire(blocking=False):
            return False
        self._check_all(then or list)
        return True

    def _check_all(self, then: Callable[[], list[Change]] | None = None) -> None:
        """The caller holds ``_running``. ``then`` is given on the nightly run only."""
        began = self._clock()
        run = Run(
            at=datetime.fromtimestamp(began).astimezone().isoformat(timespec="seconds"),
            seconds=0,
            by="you" if then is None else "night",
            ok=False,
            found=0,
        )

        def step(n: int, label: str) -> None:
            self._step = Step(n=n, of=3 if then is None else 4, label=label)

        try:
            step(1, "Linking and filing notes")
            with self._files:
                self._applied.clear()
            started = datetime.fromtimestamp(self._clock()).astimezone()
            if self._autofile:  # first, so that the report is about the notes as it leaves them
                try:
                    run.changes += self._autofile.run(self._dismissed())
                except Exception:
                    log.exception("could not file and link the notes")
            step(2, "Checking notes")
            notes, names = scan(self._vault)
            items: list[Item] = []
            facts: dict[str, list[str]] = {}
            for rel in notes:
                try:
                    text, _ = vaultio.read_file(self._vault / rel)
                    if text is not None:
                        items += [found.item for found in check_note(rel, text, names)]
                        if is_memory(rel) and not is_conflict(rel):
                            facts[rel] = [written for _, _, written, _ in _bullets(text)]
                except Exception:  # one odd note must not lose the report
                    log.exception("could not check %s", rel)
            items += self._waiting()
            step(3, "Checking facts")
            if self._labeller:  # the model is asked on Sundays only; other nights reuse its answers
                items += self._conflicts(facts, ask=started.weekday() == 6)
            with self._files:
                self._save(
                    "report.json",
                    {
                        "generated_at": started.isoformat(timespec="seconds"),
                        "items": [i.model_dump() for i in items if i.id not in self._applied],
                    },
                )
            log.info("cleanup check: %d item(s)", len(items))
            run.ok, run.found = True, len({i.id for i in items} - self._dismissed())
        except Exception:
            log.exception("the cleanup check failed")
        try:
            if then is not None:
                step(4, "Tidying memory notes")
                run.changes += then()
        except Exception:  # whatever follows must not end the nightly checks
            log.exception("what follows the cleanup check failed")
            run.ok = False
        finally:
            run.seconds = max(0, round(self._clock() - began))
            try:
                with self._files:
                    runs = [run.model_dump(), *self._load("runs.json", [])]
                    self._save("runs.json", runs[:_RUNS])
            except Exception:
                log.exception("could not log the cleanup run")
            self._step = None
            self._running.release()

    def _conflicts(self, facts: dict[str, list[str]], ask: bool) -> list[Item]:
        try:
            pairs = conflicts.find(
                self._labeller, facts, self._data / "conflicts.json", ask=ask, clock=self._clock
            )
        except Exception:  # the model pass must not lose the report
            log.exception("the conflict pass failed")
            return []
        norm = lambda fact: " ".join(normalize_fact(fact).split())
        found = []
        for rel, a, b in pairs:
            item = make_item("fact_conflict", rel, json.dumps(sorted([norm(a), norm(b)])), False)
            found.append(item.model_copy(update={"detail": f"{a} / {b}"}))
        return found

    def _waiting(self) -> list[Item]:
        """One item if a staged op or an ``inbox/`` note has waited over a week."""
        cutoff = self._clock() - _WAITING_S
        old = 0
        for staged in self._inbox.pending() if self._inbox else []:
            try:
                old += datetime.fromisoformat(staged.received_at).timestamp() < cutoff
            except ValueError:
                log.warning("staged op %s has no usable date", staged.id)
        for path in (self._vault / INBOX).glob("*.md"):
            try:
                old += path.is_file() and path.stat().st_mtime < cutoff
            except OSError:
                pass
        if not old:
            return []
        # The id leaves the count out: a dismissed item stays dismissed.
        return [
            make_item("inbox_waiting", INBOX, "", False).model_copy(update={"detail": str(old)})
        ]

    # -- what the user sees and ticks

    def report(self) -> Report:
        running = self._running.locked()  # first: a check that ends now has saved
        with self._files:
            report = Report.model_validate(self._load("report.json", {}))
            report.runs = [Run.model_validate(run) for run in self._load("runs.json", [])]
        dismissed = self._dismissed()
        report.running = running
        report.step = self._step if running else None
        due = datetime.fromtimestamp(next_run(self._clock())).astimezone()
        report.next_at = due.isoformat(timespec="seconds")
        report.items = [
            item
            for item in report.items
            if item.id not in dismissed and item.kind != "link_suggestion"  # an older report's
        ]
        report.done = self._autofile.done() if self._autofile else []
        return report

    def _dismissed(self) -> set[str]:
        with self._files:
            return set(self._load("dismissed.json", []))

    def undo(self, ids: list[str]) -> list[Result]:
        if not self._autofile:
            return [Result(id=id, status="failed", detail="nothing to undo") for id in ids]
        return self._autofile.undo(ids)

    def dismiss(self, ids: list[str]) -> None:
        with self._files:
            dismissed = set(self._load("dismissed.json", []))
            self._save("dismissed.json", sorted(dismissed.union(ids)))

    def apply(self, ids: list[str]) -> list[Result]:
        """One at a time, each on the note as it is by then."""
        with self._applying:
            notes, names = scan(self._vault)  # once: it reads every note
            return [self._apply_one(id, notes, names) for id in dict.fromkeys(ids)]

    def _apply_one(self, id: str, notes: list[str], names: Names) -> Result:
        def result(status: str, detail: str) -> Result:
            return Result(id=id, status=status, detail=detail)

        try:
            item = next((item for item in self.report().items if item.id == id), None)
            if item is None:
                return result("stale", "no longer in the report")
            if not item.fixable:
                return result("failed", "nothing to apply")
            status, detail = self._fix(item, notes, names)
            if status == "applied":
                self._forget(item, deleted=item.kind == "empty_note")
            return result(status, detail)
        except Exception:
            log.exception("could not apply cleanup item %r", id)
            return result("failed", "the hub could not apply this")

    def _fix(self, item: Item, notes: list[str], names: Names) -> tuple[str, str]:
        """Read, check again, and change only if the very same item comes out.

        ``names`` is kept up to date with what is changed here.
        """
        if item.kind != "duplicate_fact":
            self._writer.check_writable(item.path)
            return self._fix_locked(item, notes, names)
        # A memory note: the memory writer's lock keeps this off its appends.
        with self._writer.queue.lock:
            return self._fix_locked(item, notes, names)

    def _fix_locked(self, item: Item, notes: list[str], names: Names) -> tuple[str, str]:
        changed = "stale", "changed since the check"
        rel = item.path
        path = self._vault / rel
        if rel not in notes or path.is_symlink():
            return changed
        text, digest = vaultio.read_file(path)
        if text is None:
            return changed
        hits = check_note(rel, text, names)
        found = next((hit for hit in hits if hit.item.id == item.id), None)
        if found is None:
            return changed
        # After the read: an edit before this shows up here, one after it in the hash.
        if vaultio.is_human_recent(
            path, self._indexer, self._clock(), self._grace_s, vault=self._vault
        ):
            return "stale", "edited just now"
        if found.fixed is None:  # an empty note: the dashboard's own delete, to .trash/
            try:
                self._docs.delete(rel, DeleteBody(base_version=digest))
            except (VersionConflict, FileNotFoundError):
                return changed
            names.remove(rel)
            return "applied", "moved to the trash"
        if not vaultio.atomic_write(path, found.fixed, digest, self._indexer, vault=self._vault):
            return changed
        names.add_links(rel, found.fixed)
        try:
            vaultio.append_changelog(
                self._vault,
                item.kind,
                rel,
                item.detail,
                _SOURCE,
                self._clock,
                indexer=self._indexer,
            )
        except OSError:  # the change is made; reporting failure would be wrong
            log.exception("changed %s but could not log it", rel)
        return "applied", "note updated"

    def _forget(self, applied: Item, *, deleted: bool) -> None:
        """Drop the applied item, and with a deleted note every item about it."""
        with self._files:
            stored = self._load("report.json", {})
            kept = []
            for item in stored.get("items", []):
                if item["id"] == applied.id or deleted and item["path"] == applied.path:
                    self._applied.add(item["id"])
                else:
                    kept.append(item)
            self._applied.add(applied.id)
            stored["items"] = kept
            self._save("report.json", stored)

    # -- the data directory

    def _load(self, name: str, default):
        try:
            return json.loads((self._data / name).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return default
        except ValueError:
            log.exception("ignoring unreadable %s", name)
            return default

    def _save(self, name: str, value: object) -> None:
        self._data.mkdir(parents=True, exist_ok=True)
        temp = self._data / f"{name}.tmp"
        with open(temp, "w", encoding="utf-8") as file:
            json.dump(value, file)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, self._data / name)


def next_run(now: float) -> float:
    """The next 03:00, local time."""
    today = datetime.fromtimestamp(now)
    at = today.replace(hour=_NIGHT_HOUR, minute=0, second=0, microsecond=0)
    return (at if at > today else at + timedelta(days=1)).timestamp()


def run_nightly(
    cleanup: Cleanup,
    stop: threading.Event,
    clock: Callable[[], float] = time.time,
    *,
    then: Callable[[], list[Change]] = list,
) -> None:
    """Check every night until ``stop`` is set, with ``then`` as the last step."""
    due = next_run(clock())
    # Short waits against the wall clock: one long wait would not count time spent asleep.
    while not stop.wait(_TICK_S):
        if clock() >= due:
            while not cleanup.run(then):  # one the user started is still going
                if stop.wait(_TICK_S):
                    return
            due = next_run(clock())


def cleanup_router(cleanup: Cleanup, route_class: type[APIRoute]) -> APIRouter:
    """``/cleanup`` routes, for the dashboard's router."""
    api = APIRouter(prefix="/cleanup", route_class=route_class)

    @api.get("")
    def report() -> Report:
        return cleanup.report()

    @api.post("/run", status_code=202)
    def run() -> None:
        cleanup.start()

    @api.post("/apply")
    def apply(body: Ids) -> Results:
        return Results(results=cleanup.apply(body.ids))

    @api.post("/undo")
    def undo(body: Ids) -> Results:
        return Results(results=cleanup.undo(body.ids))

    @api.post("/dismiss", status_code=204)
    def dismiss(body: Ids) -> None:
        cleanup.dismiss(body.ids)

    return api
