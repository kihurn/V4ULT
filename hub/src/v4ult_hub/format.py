"""Tidies messy notes into point form without changing a word.

The rules in ``layout.py`` propose the layout; the word lock below decides what of it may be
offered. Every change is a run of whole lines that keeps its own words, so applying any subset
keeps the note's words. List numbers are judged with every change made: leaving one out can leave a list
that starts late.
"""

import hashlib
import json
import logging
import re
import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import chain, pairwise
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, HTTPException
from fastapi.routing import APIRoute
from pydantic import BaseModel

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.indexer import Indexer, is_ignored
from v4ult_hub.labels import Labeller, judge
from v4ult_hub.layout import Judged, layout_pass
from v4ult_hub.lexicon import _lines, _scan, replace_file
from v4ult_hub.vault_layout import MEMORY_FOLDERS, PROFILE
from v4ult_hub.writer import list_items

log = logging.getLogger(__name__)

MAX_CHARS = 100_000  # each change is checked against the whole note: cost grows fast
_PASSES = 4  # a change can open the way for another; the rules settle in two or three

# Marks count only where Markdown reads them as marks: "-5", "2.50" and "a_b" are words.
_MARK = re.compile(
    r"[ \t]*(?:(?P<quote>>)(?=[ \t>]|$)"
    r"|(?:(?P<heading>#{1,6})|[-*]|(?P<number>\d{1,3})[.)]|\[(?P<box>[ xX])\])(?=[ \t]|$))"
)
# A non-breaking space is part of its word: "10 000" must not come apart.
_SPACE = re.compile("(?:(?![\u00a0\u2007\u202f])\\s)+")
_CODE = re.compile(r"(?<![`\\])(`+)(?!`)(.+?)(?<!`)\1(?!`)")
_EMPHASIS = re.compile(r"(?<![\w\\*_])(\*{1,3}|_{1,3})(?=[^\s*_])(.*?[^\s\\*_])\1(?![\w*_])")
_HELD = re.compile("\ue000(\\d+)\ue001")
# A line break is a mark, like a heading's #: it is not a word.
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_FENCE = re.compile(r"(?:[ \t>]|[-*+][ \t]|\d+[.)][ \t])*(`{3,}|~{3,})(.*)")
_TABLE_RULE = re.compile(r"[ \t]*\|?[ \t]*:?-+:?[ \t]*(?:\|[ \t]*(?::?-+:?)?[ \t]*)*")
_LIST = re.compile(r"[ \t]*(?:[-*+]|\d+[.)])[ \t]")


# -- the word lock


def _plain(text: str) -> tuple[str, list[str]]:
    """``text`` without paired emphasis and code marks, and what its code spans hold."""
    code: list[str] = []

    def hold(match: re.Match) -> str:
        code.append(match[2])  # what is inside code is literal
        return f"\ue000{len(code) - 1}\ue001"

    def unwrap(match: re.Match) -> str:
        # "__init__" is a name: underscores are emphasis only around several words.
        if match[1].startswith("_") and not any(c.isspace() for c in match[2]):
            return match[0]
        return match[2]

    if "\ue000" not in text:  # the word lock refuses the characters code is held with
        text = _CODE.sub(hold, text)
    previous = None
    while previous != text:
        previous, text = text, _EMPHASIS.sub(unwrap, text)
    held = _HELD.sub(lambda m: code[int(m[1])] if int(m[1]) < len(code) else m[0], text)
    return held, code


def _marks(line: str) -> tuple[list[re.Match], str]:
    """The marks a line starts with, and the rest of it."""
    marks, at = [], 0
    while mark := _MARK.match(line, at):
        marks.append(mark)
        at = mark.end()
    return marks, line[at:]


def _tokens(lines: list[str]) -> tuple[list[list[str]], Counter, Counter, Counter]:
    """Words per line; the numbers and checkboxes, each with the word it stands before; and
    what must survive as it is: headings, quote marks and code spans.
    """
    words: list[list[str]] = []
    numbers: Counter = Counter()
    boxes: Counter = Counter()
    kept: Counter = Counter()
    count = 0
    for line in lines:
        marks, rest = _marks(line)
        plain, code = _plain(rest)
        plain = _BREAK.sub(" ", plain)
        words.append([word for word in _SPACE.split(plain) if word])
        for mark in marks:
            if mark["number"] is not None:
                numbers[count, mark["number"]] += 1
            if mark["box"] is not None:
                boxes[count, mark["box"].lower()] += 1
            if (
                mark["heading"] and words[-1]
            ):  # with its length: it may not be split or take more in
                kept["#", count, len(words[-1])] += 1
        if quotes := sum(bool(mark["quote"]) for mark in marks):
            kept[">", count, quotes] += 1
        kept.update(("`", span) for span in code)
        count += len(words[-1])
    return words, numbers, boxes, kept


def _counts_up(context: list[str], after: list[str], old: Counter) -> bool:
    """Whether each number that ``after`` adds is 1, or follows the one before it in its list."""
    last: dict[int | str, int] = {}  # by indent, or by heading level
    left, count = Counter(old), 0
    for i, line in enumerate([*context, *after]):
        if not line.strip():
            continue
        marks, _ = _marks(line)
        number = next((mark["number"] for mark in marks if mark["number"]), None)
        heading = next((mark["heading"] for mark in marks if mark["heading"]), None)
        indent = len(line) - len(line.lstrip(" \t"))
        key = heading or indent
        # A heading ends every list; a line ends the lists indented further than it.
        for deeper in [k for k in last if isinstance(k, int) and (heading or k > indent)]:
            del last[deeper]
        if i >= len(context):
            if number is not None:
                if left[count, number]:
                    left[count, number] -= 1
                elif int(number) not in (1, last.get(key, 0) + 1):
                    return False
            count += len(_tokens([line])[0][0])
        if number is not None:
            last[key] = int(number)
        elif not heading:
            last.pop(key, None)
    return True


# shortcut: this and _counts_up reread all of ``context`` for every hunk; keep a running
# state instead if very long notes get slow.
def _makes_code(context: list[str], after: list[str], rest: Sequence[str]) -> bool:
    """Whether Markdown would read a line of ``after``, or of the ``rest`` that follows it,
    as code. ``rest`` must hold no line that is code already.
    """
    return any(i >= len(context) for i in protected([*context, *after, *rest]))


def _loses_code(head: list[str], rest: list[str], code: set[int]) -> bool:
    """Whether ``rest``, put after ``head``, no longer holds code on its lines ``code``."""
    if not code:
        return False
    found = protected([*head, *rest])
    return any(len(head) + i not in found for i in code)


def word_lock(
    before: list[str], after: list[str], context: Sequence[str] = (), rest: Sequence[str] = ()
) -> bool:
    """Whether ``after``, between ``context`` and ``rest``, is only ``before`` laid out
    differently.

    Stricter than comparing words. A number may be added where a list counts up to it, and a
    checkbox unticked; neither may be removed or changed. Headings, quote marks and code
    spans stay. No code block, by fence or by indent, may appear or go.
    """
    for line in (*before, *after):
        # The last two are what code is held with while the marks come off.
        if _FENCE.match(line) or "<pre" in line.lower() or "\ue000" in line or "\ue001" in line:
            return False
    context = list(context)
    old, old_numbers, old_boxes, old_kept = _tokens(before)
    new, new_numbers, new_boxes, new_kept = _tokens(after)
    return (
        list(chain(*old)) == list(chain(*new))
        and old_numbers <= new_numbers
        and old_boxes <= new_boxes
        and all(state == " " for _, state in new_boxes - old_boxes)
        and old_kept <= new_kept
        and _counts_up(context, after, old_numbers)
        and not _makes_code(context, after, rest)
    )


# -- what is never touched


def split_lines(text: str) -> list[str]:
    """As the editor counts lines."""
    return re.split(r"\r\n|\r|\n", text)


def body_start(lines: list[str]) -> int:
    """The first line after the frontmatter; 0 if there is none."""
    first = next((i for i, line in enumerate(lines) if line.removeprefix("\ufeff").strip()), 0)
    if lines[first].removeprefix("\ufeff").rstrip() == "---":
        for end in range(first + 1, len(lines)):
            if lines[end].rstrip() == "---":
                return end + 1
    return 0


def protected(lines: list[str]) -> set[int]:
    """Lines whose layout is their meaning: code, math, comments and tables."""
    found: set[int] = set()
    closes: Callable[[str], bool] | None = None  # set while inside a block
    in_list = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if closes:
            found.add(i)
            if closes(line):
                closes = None
        elif fence := _FENCE.match(line):
            found.add(i)
            marker = fence[1]
            if not (marker[0] == "`" and "`" in fence[2]):  # else inline: this line only

                def closes(later: str, marker: str = marker) -> bool:
                    end = _FENCE.match(later)
                    return bool(end and end[1].startswith(marker) and not end[2].strip())

        elif stripped.startswith("$$"):
            found.add(i)
            if stripped.count("$$") % 2:
                closes = lambda later: "$$" in later
        elif "<pre" in line.lower():
            found.add(i)
            if "</pre>" not in line.lower():
                closes = lambda later: "</pre>" in later.lower()
        elif "<!--" in line:
            found.add(i)
            if "-->" not in line.rsplit("<!--", 1)[1]:
                closes = lambda later: "-->" in later
        elif stripped.startswith("|"):
            found.add(i)
        elif stripped and line.startswith(("    ", "\t")):
            after_gap = i == 0 or not lines[i - 1].strip() or i - 1 in found
            if after_gap and not in_list and not _LIST.match(line):
                found.add(i)
        elif stripped:
            in_list = bool(_LIST.match(line))
    for i, line in enumerate(lines):  # tables written without outer pipes
        if "|" in line and _TABLE_RULE.fullmatch(line):
            for step in (-1, 1):
                j = i
                while 0 <= j < len(lines) and "|" in lines[j]:
                    found.add(j)
                    j += step
    return found


# -- hunks


class Change(BaseModel):
    id: str
    start_line: int
    end_line: int  # exclusive
    before: str
    after: str
    kind: str = "other"  # what the change is mostly about; see ``kind_of``


@dataclass
class Result:
    changes: list[Change] = field(default_factory=list)
    rejected: int = 0  # hunks the word lock or the guard dropped


_BULLET = re.compile(r"[ \t]*[-*+][ \t]+(?!\[[ xX]\](?:[ \t]|$))")
_BOXED = re.compile(r"[ \t]*(?:(?:[-*+]|\d+[.)])[ \t]+)?\[[ xX]\](?:[ \t]|$)")
_BREAKS = re.compile(r"(?:<br\s*/?>\s*)+", re.IGNORECASE)
_EMPTY = re.compile(r"\s*(?:(?:<br\s*/?>\s*)+|#{1,6}\s*)?", re.IGNORECASE)


def kind_of(before: list[str], after: list[str]) -> str:
    """``bullets``, ``headings``, ``bold``, ``checklist``, ``indent``, ``spacing`` or
    ``other``: the first that a change does something of, in that order.
    """

    def count(pattern: re.Pattern, lines: list[str]) -> int:
        return sum(bool(pattern.match(line)) for line in lines)

    def heading(line: str) -> bool:
        mark = _MARK.match(line)
        return bool(mark and mark["heading"])

    if count(_BULLET, after) > count(_BULLET, before):
        return "bullets"
    if sum(map(heading, after)) > sum(map(heading, before)):
        return "headings"
    if "".join(after).count("**") > "".join(before).count("**"):
        return "bold"
    if count(_BOXED, after) > count(_BOXED, before):
        return "checklist"
    full = [line for line in after if not _EMPTY.fullmatch(line)]
    kept = [line for line in before if not _EMPTY.fullmatch(line)]
    if len(full) == len(kept) and any(
        len(a) - len(a.lstrip()) != len(b) - len(b.lstrip())
        for a, b in zip(full, kept, strict=True)
    ):
        return "indent"
    if [_BREAKS.sub("<br>", line.strip()) for line in full] == [
        _BREAKS.sub("<br>", line.strip()) for line in kept
    ]:
        return "spacing"
    return "other"


def _hunks(old: list[str], new: list[str]) -> list[tuple[int, int, int, int]]:
    """``(old start, old end, new start, new end)`` of each differing run of lines.

    Aligned on words, so a model that restyles every line still gives a hunk per line.
    """
    if not new:
        return []
    sides = []
    for lines in (old, new):
        words, first, last = [], {}, {}
        for i, found in enumerate(_tokens(lines)[0]):
            if found:
                first[len(words)] = i
                words += found
                last[len(words) - 1] = i
        sides.append((words, first, last))
    (old_words, old_first, old_last), (new_words, new_first, new_last) = sides
    cuts = [(0, 0)]

    def cut(i: int, j: int) -> None:
        if cuts[-1][0] < i < len(old) and cuts[-1][1] < j < len(new):
            cuts.append((i, j))

    matcher = SequenceMatcher(None, old_words, new_words, autojunk=False)
    for a, b, size in matcher.get_matching_blocks():
        for k in range(size):
            if a + k in old_first and b + k in new_first:
                cut(old_first[a + k], new_first[b + k])
            if a + k in old_last and b + k in new_last:
                cut(old_last[a + k] + 1, new_last[b + k] + 1)
    cuts.append((len(old), len(new)))

    hunks = []
    for (a, c), (b, d) in pairwise(cuts):
        # Neither side may become empty: "" would not say whether a blank line is meant.
        while b - a > 1 and d - c > 1 and old[a] == new[c]:
            a, c = a + 1, c + 1
        while b - a > 1 and d - c > 1 and old[b - 1] == new[d - 1]:
            b, d = b - 1, d - 1
        if [line.rstrip() for line in old[a:b]] != [line.rstrip() for line in new[c:d]]:
            hunks.append((a, b, c, d))
    return hunks


def lay_out(lines: list[str], name: str = "", judged: Judged | None = None) -> list[str]:
    """``lines`` laid out by the rules until they change no more."""
    for _ in range(_PASSES):
        new = layout_pass(lines, protected(lines), name, judged)
        if new == lines:
            break
        lines = new
    return lines


def format_text(
    text: str,
    guard: Callable[[list[str], list[str]], bool] = lambda before, after: True,
    *,
    name: str = "",
    layout: Callable[[list[str], str], list[str]] = lay_out,
) -> Result:
    """The changes ``layout`` proposes for ``text`` that keep its words.

    ``layout`` is given the lines of the body and ``name``, the note's file name without
    its ending.
    """
    lines = split_lines(text)
    bom = "\ufeff" if lines[0].startswith("\ufeff") else ""
    lines[0] = lines[0].removeprefix("\ufeff")
    start = body_start(lines)
    body = lines[start:]
    new = layout(list(body), name)
    result = Result()
    built: list[str] = []  # the body as it reads with every change so far made
    done = 0  # how many lines of the body ``built`` stands for
    skip = protected(body)
    for a, b, c, d in _hunks(body, new):
        before, after = body[a:b], new[c:d]
        built += body[done:a]
        done = b
        stop = min((i for i in skip if i >= done), default=len(body))
        rest = body[done:stop]  # a change above can turn these into code
        code = {i - done for i in skip if i >= done}  # and these out of it
        # Not every change gets ticked: indented code is judged on the note as it is too.
        if not (
            word_lock(before, after, built, rest)
            and not _makes_code(body[:a], after, rest)
            and not _loses_code([*built, *after], body[done:], code)
            and not _loses_code([*body[:a], *after], body[done:], code)
            and guard(before, after)
        ):
            result.rejected += 1
            built += before
            continue
        built += after
        at = start + a
        mark = bom if at == 0 else ""
        result.changes.append(
            Change(
                id=f"c{len(result.changes) + 1}",
                start_line=at,
                end_line=start + b,
                before=mark + "\n".join(before),
                after=mark + "\n".join(after),
                kind=kind_of(before, after),
            )
        )
    return result


def apply_changes(text: str, changes: list[Change]) -> str:
    """``text`` with ``changes`` made; every other byte stays."""
    parts = re.split(r"(\r\n|\r|\n)", text)  # lines at even places, their endings between
    newline = parts[1] if len(parts) > 1 else "\n"
    for change in sorted(changes, key=lambda c: c.start_line, reverse=True):
        new = newline.join(change.after.split("\n"))
        parts[2 * change.start_line : 2 * change.end_line - 1] = [new]
    return "".join(parts)


# -- the rules, helped by the local model


def model_layout(labeller: Labeller) -> Callable[[list[str], str], list[str]]:
    """``lay_out`` with the model's judgment calls; the rules alone where it gives none."""

    def layout(lines: list[str], name: str) -> list[str]:
        deadline = labeller.deadline()
        # Laying out can raise a new question. It is asked now, not at the next "Clean up",
        # which therefore changes nothing.
        for _ in range(_PASSES):
            try:
                judged = judge(labeller, lines, protected(lines), deadline)
            except Exception:  # Clean up must work without the model
                log.exception("asking the format model failed")
                return lay_out(lines, name)
            new = lay_out(lines, name, judged)
            settled = new == lines or not judged.complete
            lines = new
            if settled:
                break
        return lines

    return layout


# -- the route


class FormatBody(BaseModel):
    path: str
    text: str


class Changes(BaseModel):
    changes: list[Change]


def make_labeller(settings: HubSettings) -> Labeller | None:
    """The one local-model client Clean up and Organise share, so they take turns."""
    if not settings.format_model:
        return None
    return Labeller(
        settings.format_url, settings.format_model, settings.format_num_gpu, settings.data_dir
    )


def format_router(route_class: type[APIRoute], labeller: Labeller | None) -> APIRouter:
    """``POST /format``, for the dashboard's router. Reads and writes no note."""
    api = APIRouter(route_class=route_class)
    layout = model_layout(labeller) if labeller else lay_out

    @api.post("/format")
    def format_note(body: FormatBody) -> Changes:
        if len(body.text) > MAX_CHARS:
            raise HTTPException(413, "note too long to clean up")
        name = PurePosixPath(body.path).stem
        result = format_text(body.text, name=name, layout=layout)
        log.info("format: %d change(s), %d refused", len(result.changes), result.rejected)
        return Changes(changes=result.changes)

    return api


# -- the Assistant/ batch


@dataclass
class Tidied:
    changed: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # tried again next time


def _kept(lines: list[str]) -> Counter:
    """What the memory writer finds a note's facts and title by."""
    headings = Counter(line for line in lines if line.startswith("# "))
    return headings + Counter(list_items(lines).values())


def _keeps_facts(before: list[str], after: list[str]) -> bool:
    return _kept(before) <= _kept(after)


def tidy_assistant(
    vault: Path,
    data_dir: Path,
    indexer: Indexer,
    *,
    grace_s: float,
    clock: Callable[[], float] = time.time,
) -> Tidied:
    """Format the memory writer's notes that changed since they were last done."""
    store = data_dir / "format" / "hashes.json"
    try:
        done: dict[str, str] = json.loads(store.read_bytes())
    except FileNotFoundError:
        done = {}
    except ValueError:
        log.exception("ignoring unreadable %s", store)
        done = {}
    result = Tidied()
    # The memory writer's notes: Assistant/ and, since the Pi Brain layout, the fact folders.
    owned = ["Assistant", *MEMORY_FOLDERS.values()]
    paths = [p for top in owned for p in (vault / top).rglob("*.md")] + [vault / PROFILE]
    for path in sorted(paths):
        rel = path.relative_to(vault).as_posix()
        if rel == vaultio.CHANGELOG or is_ignored(rel) or not path.is_file():
            continue
        try:
            if not path.resolve().is_relative_to(vault.resolve() / rel.split("/")[0]):
                continue  # a link out of the folder
            text, digest = vaultio.read_file(path)
            if text is None or done.get(rel) == digest:
                continue
            changes = format_text(text, _keeps_facts, name=path.stem).changes
            if changes:
                new = apply_changes(text, changes)
                # The hunks each passed; these hold only for the note as a whole.
                if not _keeps_facts(split_lines(text), split_lines(new)) or (
                    _scan(_lines(text))[0] != _scan(_lines(new))[0]
                ):
                    log.warning("not tidying %s: its facts or terms would change", rel)
                    result.unchanged.append(rel)
                else:
                    if vaultio.is_human_recent(
                        path, indexer, clock(), grace_s, vault=vault
                    ) or not vaultio.atomic_write(path, new, digest, indexer, vault=vault):
                        result.skipped.append(rel)
                        continue
                    digest = hashlib.sha256(new.encode()).hexdigest()
                    result.changed.append(rel)
                    try:
                        vaultio.append_changelog(
                            vault,
                            "format",
                            rel,
                            f"tidied {len(changes)} change(s)",
                            "cleanup",
                            clock,
                            indexer=indexer,
                        )
                    except OSError:  # the note is written; it must still be remembered
                        log.exception("changed %s but could not log it", rel)
            else:
                result.unchanged.append(rel)
            done[rel] = digest
            replace_file(store, json.dumps(done).encode())
        except Exception:  # one odd note must not stop the rest
            log.exception("could not tidy %s", rel)
            result.skipped.append(rel)
    return result


class AssistantBatch:
    """``tidy_assistant`` on its own thread, with the hub's indexer, one run at a time."""

    def __init__(
        self, settings: HubSettings, indexer: Indexer, clock: Callable[[], float] = time.time
    ) -> None:
        self._settings, self._indexer, self._clock = settings, indexer, clock
        self._running = threading.Lock()

    def start(self) -> threading.Thread | None:
        """Tidy in the background; None if a run is still going."""
        if not self._running.acquire(blocking=False):
            return None
        try:
            # Daemon: a long run must not hold up the hub's exit; each write is atomic.
            thread = threading.Thread(target=self._run, name="assistant-tidy", daemon=True)
            thread.start()
        except BaseException:
            self._running.release()
            raise
        return thread

    def _run(self) -> None:
        try:
            s = self._settings
            result = tidy_assistant(
                s.vault_path,
                s.data_dir,
                self._indexer,
                grace_s=s.human_edit_grace_s,
                clock=self._clock,
            )
            log.info(
                "Assistant/ tidy-up: %d changed, %d unchanged, %d skipped",
                len(result.changed),
                len(result.unchanged),
                len(result.skipped),
            )
        except Exception:
            log.exception("the Assistant/ tidy-up failed")
        finally:
            self._running.release()
