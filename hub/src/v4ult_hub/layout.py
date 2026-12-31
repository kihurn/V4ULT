"""The rules "Clean up" lays a note out by. Only marks, indentation and blank lines change;
``format.word_lock`` checks every change all the same.

A note with no ``##`` heading is raw: its short standalone lines become headings, the lines
under them bullets, and so on. A note that has one is Markdown already and gets only the
light fixes: sub-points indented under their number, a blank line before each heading.

For a raw note a local model may add to the rules (``Judged``): headings they miss, and the
term to bold in a bullet. It picks among what ``candidates`` offers; it writes nothing.
"""

import itertools
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

_ITEM = re.compile(r"([ \t]*)([-*+]|\d{1,3}[.)])(?:[ \t]+|$)")
_HEADING = re.compile(r" {0,3}#{1,6}(?:[ \t]|$)")
_SUBHEADING = re.compile(r" {0,3}#{2,6}[ \t]")
_BOX = re.compile(r"[ \t]*(?:[-*+][ \t]+|\d{1,3}[.)][ \t]+)?\[[ xX]\](?:[ \t]|$)")
_UNDERLINE = re.compile(r" {0,3}(?:=+|-+)[ \t]*")
_RULE = re.compile(r"[ \t]*([-*_])(?:[ \t]*\1){2,}[ \t]*")
# Lines that open with these are links, embeds, quotes, HTML, emphasis or other people's marks.
_LEFT_ALONE = re.compile(r"[\[!<>|*_`~•+%^$\\{]|#|[A-Za-z][\w+.-]*://")
_CODE_LIKE = re.compile(
    r"(?:from [\w.]+ import\b|import [\w.]+(?: as \w+)?$|(?:def|class) \w+ *[(:]"
    r"|[A-Za-z_]\w*(?:\.\w+)*\(.*\)(?:[ \t]*#.*)?$"
    r"|[A-Za-z_][\w.]*(?:\[[^\]]*\])?(?:, *[A-Za-z_]\w*)* *= *(?:[A-Za-z_][\w.]*[(\[]|[\[{\"'])"
    r"|.*[{};]$)"
)
_SECTION = re.compile(
    r"(?:lecture|topic|chapter|week|unit|module|part|section|tutorial) *\d+", re.IGNORECASE
)
# Also words in sentences ("mod 26 arithmetic"): a section only alone, under a gap or heading.
_SHORT_SECTION = re.compile(r"(?:mod|tut)\.? *\d+", re.IGNORECASE)
# A note is a checklist by its name or title only when that is little but the list word.
_LIST_NAME = re.compile(
    r"(?:to[ -]?dos?|checklist|groceries|(?:grocery|shopping|packing) list)", re.IGNORECASE
)
# A heading starts one when it is a short label opening with the list word.
_LIST_LABEL = re.compile(
    r"(?:to[ -]?dos?|checklist|grocery|groceries|shopping list|packing)\b", re.IGNORECASE
)
_LABEL_WORDS = 4
_NOT_A_HEADING = re.compile(r"(?:q|a|note)\s*:", re.IGNORECASE)
_TERM_END = re.compile(r" is | are |: |, ")
_CHOSEN_END = re.compile(r"[,:]| \(| (?:is|are|which|-) ")  # what may follow the model's term
# A value, an address, a command with identifiers or a step in an example: no heading, whatever stands around it.
_NOT_A_LABEL = re.compile(r"->|=|_|:\s*\S|\d+\.\d+\.\d+|^e\.?g\.?$", re.IGNORECASE)
_CHECKBOX = re.compile(r"^(?:- )?\[[ xX]\] ")
_UNDER = 4  # lines below a possible heading that the model is shown
_EMPTY_HEADING = re.compile(r" {0,3}#{1,6}[ \t]*")
_BREAK = r"<br\s*/?>"
_BREAKS = re.compile(rf"({_BREAK})(?:\s*{_BREAK})+", re.IGNORECASE)
_BREAK_LINE = re.compile(rf"\s*(?:{_BREAK}\s*)+", re.IGNORECASE)
_CODE_SPAN = re.compile(r"(?<![`\\])(`+)(?!`).+?(?<!`)\1(?!`)")  # as format.py reads code
_NOT_A_TERM = frozenset(
    """a after all also although an and any are as at basically because before but by can could
    during e.g each eg either every example examples finally first firstly for from hence here
    how however i if in instead is it its just lastly less many more most my no not note of on
    once one or otherwise our result results second since so some such than that the their then
    theres there therefore these they this those though thus to two unlike we what when where
    whereas which while who why with without yes you your he she q great has have learns used
    uses""".split()  # noqa: SIM905
)
_END = (".", ",", ";", ":", "!", "?")
_HEADING_WORDS = 10
_TITLE_WORDS = 12
_TODO_WORDS = 12


@dataclass(frozen=True)
class Judged:
    """What the local model added to the rules; both are keyed by a line's stripped text."""

    headings: frozenset[str] = frozenset()  # lines it calls headings
    terms: Mapping[str, str] = field(default_factory=dict)  # a bullet's words: the term in it
    complete: bool = True  # whether every question was answered


def _blank(line: str) -> bool:
    return not line.strip()


def _kinds(lines: list[str], skip: set[int]) -> list[str]:
    """``blank``, ``kept`` (never touched), ``code``, ``heading``, ``item`` or ``plain``."""
    kinds: list[str] = []
    quoted = commented = False
    for i, line in enumerate(lines):
        stripped = line.strip()
        marks = stripped.count("%%")
        if i in skip or commented or marks:
            kinds.append("kept")
            commented ^= marks % 2 == 1 and i not in skip
            quoted = False
        elif not stripped:
            kinds.append("blank")
            quoted = False
        elif stripped.startswith(">") or quoted:  # a line right under a quote belongs to it
            kinds.append("kept")
            quoted = True
        elif _RULE.fullmatch(line) or _UNDERLINE.fullmatch(line):
            kinds.append("kept")
        elif i + 1 < len(lines) and _UNDERLINE.fullmatch(lines[i + 1]):
            kinds.append("kept")  # a heading, underlined
        elif _HEADING.match(line):
            kinds.append("heading")
        elif _ITEM.match(line) or _BOX.match(line) and line.lstrip().startswith("["):
            kinds.append("item")
        elif line[0] in " \t" or _LEFT_ALONE.match(line):
            kinds.append("kept")
        else:
            kinds.append("plain")
    # Unfenced code: leave the whole run of lines it is in, its "# comment" headings too.
    start = 0
    for i in range(len(lines) + 1):
        if i == len(lines) or kinds[i] == "blank":
            run = range(start, i)
            if any(kinds[j] == "plain" and _CODE_LIKE.match(lines[j].strip()) for j in run):
                for j in run:
                    if kinds[j] in ("plain", "heading"):
                        kinds[j] = "code"
            start = i + 1
    return kinds


def _short(text: str, words: int) -> bool:
    return len(text.split()) <= words and not text.endswith(_END) and any(map(str.isalpha, text))


def _label(line: str) -> str:
    """``line`` without its heading marks."""
    return line.strip().lstrip("#").strip()


def _starts_list(line: str) -> bool:
    text = _label(line)
    return len(text.split()) <= _LABEL_WORDS and bool(_LIST_LABEL.match(text))


def _alone(lines: list[str], kinds: list[str], i: int) -> bool:
    """Whether line ``i`` is a short line with a blank on each side: a label, not a point."""
    return (
        (i == 0 or kinds[i - 1] == "blank")
        and (i + 1 == len(lines) or kinds[i + 1] == "blank")
        and _short(lines[i].strip(), _HEADING_WORDS)
    )


def _headings(lines: list[str], kinds: list[str]) -> dict[int, str]:
    """``line: marks`` for the plain lines of a raw note that introduce a block."""
    found: dict[int, str] = {}
    content = [i for i, kind in enumerate(kinds) if kind != "blank"]
    if len(content) < 2:
        return found
    first = content[0]
    title = lines[first].strip()
    titled = kinds[first] == "plain" and _short(title, _TITLE_WORDS)
    if titled and not _NOT_A_HEADING.match(title):
        found[first] = "# "
    sections = False
    for i, after in zip(content, [*content[1:], None], strict=True):
        text = lines[i].strip()
        if kinds[i] != "plain" or i in found or after is None:
            continue
        if not _short(text, _HEADING_WORDS) or _NOT_A_HEADING.match(text):
            continue
        if _SECTION.match(text):
            found[i], sections = "## ", True
            continue
        if i and not (kinds[i - 1] in ("blank", "heading") or i - 1 in found):
            continue
        if _SHORT_SECTION.fullmatch(text):
            found[i], sections = "## ", True
            continue
        below = lines[after].strip()
        sentence = len(below.split()) > _HEADING_WORDS or below.endswith(_END)
        if (
            kinds[after] == "item"
            or (kinds[after] == "plain" and after == i + 1 and sentence)
            or _starts_list(text)
        ):
            found[i] = "### " if sections else "## "
    return found


def _is_term(term: str, most: int) -> bool:
    words = term.split()
    return bool(
        words
        and len(words) <= most
        and not any(mark in term for mark in '=|<>"\\~#$*_`[]')
        and ". " not in term
        and term[0].isalnum()
        and (term[-1].isalnum() or term[-1] == ")")
        and term.count("(") == term.count(")")
        and any(map(str.isalpha, term))
        and not {words[0].lower().strip(".'’"), words[-1].lower()} & _NOT_A_TERM
    )


def _fits(rest: str, term: str) -> bool:
    """Whether ``term`` opens the bullet ``rest`` as something the bullet goes on to explain."""
    return _is_term(term, 5) and rest.startswith(term) and bool(_CHOSEN_END.match(rest, len(term)))


def _bold(line: str, judged: Judged) -> str:
    """``line``, a ``-`` bullet, with the term it opens by defining in bold: the model's, if it
    chose one that fits, else the rules'. A model that finds no term also drops the rules' term
    before "is" or "are", where they err most ("AI is the broad field").
    """
    bullet = re.match(r"[ \t]*- +", line)
    if not bullet or any(mark in line for mark in "*_`["):
        return line
    rest = line[bullet.end() :]
    chosen = judged.terms.get(rest.strip())
    if chosen and not chosen.split()[0].isdigit() and _fits(rest, chosen):
        return f"{bullet[0]}**{chosen}**{rest[len(chosen) :]}"
    end = _TERM_END.search(rest)
    if not end:
        return line
    term = rest[: end.start()]
    # A comma more often ends a clause.
    if any(mark in term for mark in "()") or not _is_term(term, 2 if end[0] == ", " else 5):
        return line
    if chosen == "" and end[0] in (" is ", " are "):
        return line
    return f"{bullet[0]}**{term}**{rest[len(term) :]}"


def _possible(lines: list[str], kinds: list[str], found: dict[int, str]) -> list[int]:
    """The plain lines the rules passed over that could still be headings: followed by a list,
    or standing alone.
    """
    content = [i for i, kind in enumerate(kinds) if kind != "blank"]
    possible = []
    for i, after in itertools.pairwise(content[1:]):  # not the first line, nor the last
        text = lines[i].strip()
        if (
            kinds[i] == "plain"
            and i not in found
            and len(text.split()) <= _HEADING_WORDS
            and not text.endswith((".", ";", "!", "?"))
            and any(map(str.isalpha, text))
            and not _NOT_A_HEADING.match(text)
            and not _NOT_A_LABEL.search(text)
            and (
                kinds[after] == "item"
                # a heading below counts as a gap: laying out puts a blank line before it
                or (
                    (kinds[i - 1] in ("blank", "heading") or i - 1 in found)  # found: the title
                    and (after > i + 1 or kinds[after] == "heading")
                )
            )
        ):
            possible.append(i)
    return possible


def is_raw(lines: list[str], kinds: list[str]) -> bool:
    """Whether the note has no ``##`` heading yet: only then is it laid out anew."""
    return not any(
        kind in ("heading", "code") and _SUBHEADING.match(line)
        for line, kind in zip(lines, kinds, strict=True)
    )


def candidates(
    lines: list[str], skip: set[int], hide: Callable[[str], str] = str
) -> tuple[dict[str, list[str]], list[str]]:
    """What the model may be asked about a raw note (nothing for any other): each possible
    heading with the lines under it, and each bullet-to-be that could open with a term.
    """
    kinds = _kinds(lines, skip)
    if not is_raw(lines, kinds):
        return {}, []

    def clean(line: str) -> str:  # reads the same before and after the note is laid out
        return hide(_CHECKBOX.sub("", line.strip().replace("**", "")))[:80]

    headings: dict[str, list[str]] = {}
    for i in _possible(lines, kinds, _headings(lines, kinds)):
        under = [clean(line) for line in lines[i + 1 :] if line.strip()][:_UNDER]
        headings.setdefault(lines[i].strip(), under)
    bullets: dict[str, None] = {}  # in order, once each
    for line, kind in zip(lines, kinds, strict=True):
        if kind not in ("plain", "item") or any(mark in line for mark in "*_`["):
            continue
        bullet = re.match(r"[ \t]*- +", line)
        if kind == "item" and not bullet:
            continue
        rest = line[bullet.end() if bullet else 0 :].strip()
        if any(_fits(rest, rest[: end.start()]) for end in _CHOSEN_END.finditer(rest)):
            bullets[rest] = None
    return headings, list(bullets)


_PROSE_WORDS = 20  # a line longer than this, or ended like a sentence, is prose


def _points_under_headings(lines: list[str], kinds: list[str]) -> set[int]:
    """The plain lines written right under a heading the user wrote, with no gap, up to the
    next heading (gaps inside are fine), when none of them reads as prose (a sentence, a letter, a
    poem): those are the heading's points.
    """
    found: set[int] = set()
    for i, kind in enumerate(kinds):
        if kind != "heading" or i + 1 >= len(lines):
            continue
        run = []
        for j in range(i + 1, len(lines)):
            if kinds[j] == "blank":
                continue
            if kinds[j] not in ("plain", "item"):
                break
            run.append(j)
        gap = any(kinds[j] == "blank" for j in range(i + 1, (run[-1] + 1) if run else i + 1))
        # After a gap the lines must keep the list's style (capitalised labels), not a poem's.
        loose = gap and any(not lines[j][:1].isupper() and not lines[j][:1].isdigit() for j in run)
        prose = loose or any(
            lines[j].rstrip().endswith((".", ",", ";", "!", "?", ":"))
            or len(lines[j].split()) > _PROSE_WORDS
            for j in run
        )
        if run and not prose and run[0] == i + 1:
            found.update(j for j in run if kinds[j] == "plain")
    return found


def _relayout(lines: list[str], kinds: list[str], name: str, judged: Judged) -> list[str]:
    """A raw note's lines with headings, checkboxes, bullets and bold added."""
    headings = _headings(lines, kinds)
    for i in _possible(lines, kinds, headings):
        if lines[i].strip() in judged.headings:
            under_section = any(
                j < i
                and marks != "# "  # the title starts no section
                and (_SECTION.match(text := lines[j].strip()) or _SHORT_SECTION.fullmatch(text))
                for j, marks in headings.items()
            )
            headings[i] = "### " if under_section else "## "
    out = list(lines)
    title = next((lines[i] for i, kind in enumerate(kinds) if kind != "blank"), "")
    all_todo = any(_LIST_NAME.fullmatch(_label(each)) for each in (name, title))
    # Runs of lines that already hold a checkbox.
    boxed: set[int] = set()
    start = 0
    for i in range(len(lines) + 1):
        if i == len(lines) or kinds[i] in ("blank", "heading") or i in headings:
            if any(kinds[j] == "item" and _BOX.match(lines[j]) for j in range(start, i)):
                boxed.update(range(start, i))
            start = i + 1
    todo, under = all_todo, False
    direct = _points_under_headings(lines, kinds)
    for i, line in enumerate(lines):
        kind = kinds[i]
        if i in headings:
            out[i] = headings[i] + line
            under = under or headings[i] != "# "
            todo = all_todo or _starts_list(line)
            continue
        if kind == "heading":
            todo = all_todo or _starts_list(line)
        if kind not in ("plain", "item"):
            continue
        short = len(line.split()) <= _TODO_WORDS and not line.rstrip().endswith((".", ":"))
        if kind == "plain":
            if (todo or i in boxed) and short and not (i == 0 and all_todo):
                out[i] = f"- [ ] {line}"
            elif (under or i in direct) and not _alone(lines, kinds, i):
                out[i] = _bold(f"- {line}", judged)
        elif line.lstrip().startswith("["):
            indent = line[: len(line) - len(line.lstrip())]
            out[i] = f"{indent}- {line.lstrip()}"
        elif todo and not _BOX.match(line) and (bullet := re.match(r"[ \t]*- +", line)):
            if short:
                out[i] = f"{bullet[0]}[ ] {line[bullet.end() :]}"
        else:
            out[i] = _bold(line, judged)
    return out


def _indent_subpoints(lines: list[str], kinds: list[str]) -> list[str]:
    """Bullets written right under a numbered item, moved in under its words.

    A run of them moves only as a whole and only if flat: with a continuation line or deeper
    bullets in it, moving would split siblings or go past two levels.
    """
    out = list(lines)
    width = None  # of the numbered item at the margin that the lines are under
    i = 0
    while i < len(lines):
        item = _ITEM.match(lines[i])
        if kinds[i] != "item" or not item:
            if kinds[i] not in ("item", "plain") or not lines[i].startswith(" "):
                width = None
            i += 1
        elif item[2][0].isdigit():
            if not item[1]:
                width = len(item[0]) if item[0][-1] == " " else len(item[0]) + 1
            i += 1
        elif width and not item[1].strip(" ") and len(item[1]) < width:
            end = i + 1
            while end < len(lines) and kinds[end] not in ("blank", "heading"):
                other = _ITEM.match(lines[end])
                if other and not other[1] and other[2][0].isdigit():
                    break
                end += 1
            after = next((line for line in lines[end:] if line.strip()), "")
            if len(after) - len(after.lstrip()) <= len(item[1]) and all(
                (each := _ITEM.match(line)) and each[1] == item[1] and not each[2][0].isdigit()
                for line in lines[i:end]
            ):
                for j in range(i, end):
                    out[j] = " " * (width - len(item[1])) + lines[j]
            i = end
        else:
            i += 1
    return out


def _space(lines: list[str], kinds: list[str], raw: bool) -> list[str]:
    """A blank line before every heading; in a raw note, none between sibling bullets."""
    out: list[str] = []
    last = None  # the line before this one that is not blank
    gap: list[str] = []
    for i, line in enumerate(lines):
        if kinds[i] == "blank":
            gap.append(line)
            continue
        if raw and gap and last is not None and kinds[i] == kinds[last] == "item":
            a, b = _ITEM.match(lines[last]), _ITEM.match(line)
            if a and b and a[1] == b[1] and a[2] == b[2] and a[2] in "-*":
                gap = []
        if kinds[i] == "heading" and not gap and i:
            gap = [""]
        out += [*gap, line]
        gap, last = [], i
    return out + gap


def _one_break(line: str) -> str:
    """``line`` with each run of ``<br>`` made one, outside code spans."""
    out, at = [], 0
    for span in _CODE_SPAN.finditer(line):
        out += [_BREAKS.sub(r"\1", line[at : span.start()]), span[0]]
        at = span.end()
    return "".join([*out, _BREAKS.sub(r"\1", line[at:])])


def _tidy(lines: list[str], skip: set[int]) -> tuple[list[str], set[int]]:
    """``lines`` without empty heading marks and with no two ``<br>`` in a row: a run of
    lines that are blank or only ``<br>`` becomes one blank line, or one ``<br>`` if it
    holds no blank. ``skip`` is returned for the new line numbers.
    """
    out: list[str] = []
    new_skip: set[int] = set()
    run: list[str] = []

    def flush() -> None:
        if len(run) > 1 and any(_BREAK_LINE.fullmatch(line) for line in run):
            blank = next((line for line in run if not line.strip()), None)
            out.append(run[0] if blank is None else blank)
        else:
            out.extend(run)
        run.clear()

    for i, line in enumerate(lines):
        if i in skip:
            flush()
            new_skip.add(len(out))
            out.append(line)
        elif _EMPTY_HEADING.fullmatch(line):
            continue
        elif _BREAK_LINE.fullmatch(line) or not line.strip():
            run.append(_one_break(line))
        else:
            flush()
            out.append(_one_break(line))
    flush()
    return out, new_skip


def layout_pass(
    lines: list[str], skip: set[int], name: str = "", judged: Judged | None = None
) -> list[str]:
    """``lines`` laid out by the rules, once. ``skip`` is what must not change; ``name`` the
    note's file name without its ending.
    """
    lines, skip = _tidy(lines, skip)
    kinds = _kinds(lines, skip)
    raw = is_raw(lines, kinds)
    if raw:
        lines = _relayout(lines, kinds, name, judged or Judged())
        # A line given marks is a heading or an item now; what was kept or code still is.
        kinds = [
            kind if kind in ("kept", "code", "blank") else _kinds([line], set())[0]
            for line, kind in zip(lines, kinds, strict=True)
        ]
    lines = _indent_subpoints(lines, kinds)
    return _space(lines, kinds, raw)
