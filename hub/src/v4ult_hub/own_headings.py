"""Organise for a note that has sections already, written as whole bold lines.

``**++Topic++**`` and ``**Sub-topic**`` alone on a line are how some notes write headings. They
become ``##`` and ``###``, and the points under them bullets. No line moves, none is added or
dropped, so no model is asked: the order the user wrote is the structure.
"""

import re

from v4ult_hub.format import _marks, protected
from v4ult_hub.layout import _ITEM, _RULE, _UNDERLINE

_HEAD = re.compile(r"\*\*(?P<under>\+\+)?(?P<text>[^*]+?)(?(under)\+\+)\*\*")
_HEAD_WORDS = 25
_POINT_WORDS = 30  # a longer line is prose and stays a paragraph
_LONG_POINT = 60  # unless most of the lines beside it are points
# Quotes, tables, links, HTML, math and the like are left as they are.
_LEFT = re.compile(r"[>|!\[<$%`~#]")


def _head(line: str) -> re.Match | None:
    found = _HEAD.fullmatch(line.rstrip())
    if not found or not any(map(str.isalnum, found["text"])):
        return None
    return found if len(found["text"].split()) <= _HEAD_WORDS else None


def _is_point(line: str, words: int) -> bool:
    return (
        not line[:1].isspace()
        and not _LEFT.match(line)
        and any(map(str.isalnum, line))
        and len(line.split()) <= words
        and not _RULE.fullmatch(line)
        and not _UNDERLINE.fullmatch(line)
    )


def _block(lines: list[str]) -> tuple[list[str], bool]:
    """A run of lines without a gap, laid out, and whether it now ends as a list."""
    items = [bool(_ITEM.match(line)) for line in lines]
    plain = [line for line, item in zip(lines, items, strict=True) if not item]
    short = sum(_is_point(line, _POINT_WORDS) for line in plain)
    words = _LONG_POINT if short * 2 > len(plain) else _POINT_WORDS
    points = [not item and _is_point(line, words) for line, item in zip(lines, items, strict=True)]
    if not any(items) and sum(points) < 2:
        return lines, False
    out: list[str] = []
    levels: list[tuple[int, int]] = []  # (indent as written, where its text starts now)
    under = 0  # where items go: below the plain point above them, if there is one
    listed = False
    for line, point, item in zip(lines, points, items, strict=True):
        if point:
            out += [""] if out and not listed else []
            out.append(f"- {line.strip()}")
            levels, under, listed = [], 2, True
        elif item:
            found = _ITEM.match(line)
            assert found
            indent = len(found[1].expandtabs(4))
            while levels and levels[-1][0] >= indent:
                levels.pop()
            at = levels[-1][1] if levels else under
            levels.append((indent, at + len(found[2]) + 1))
            out += [""] if out and not listed else []
            out.append(f"{' ' * at}{found[2]} {line[found.end() :].strip()}".rstrip())
            listed = True
        else:  # prose or something left alone: apart from the list, or it would join its last point
            out += [""] if out and listed else []
            out.append(line)
            levels, under, listed = [], 0, False
    return out, listed


def _said(lines: list[str]) -> list[str]:
    """What each line says, in order, without the marks this module changes."""
    said = []
    for line in lines:
        head = _head(line)
        made = re.match(r"#{2,3} (.*)", line)
        text = head["text"] if head else made[1] if made else _marks(line)[1]
        if line.strip():
            said.append(" ".join(text.split()))
    return said


def lay_out(lines: list[str]) -> list[str] | None:
    """``lines`` with its bold lines as headings; None if it has fewer than two of them."""
    skip = protected(lines)
    heads = {i: found for i, line in enumerate(lines) if i not in skip and (found := _head(line))}
    if len(heads) < 2:
        return None
    # Two kinds: the underlined ones are the topics. One kind: they all are.
    topics = {i for i, found in heads.items() if found["under"]} or set(heads)
    first = min(topics)
    out: list[str] = []
    listed = False  # whether ``out`` ends as a list
    before = None  # how the block before began, and whether it had points
    run: list[int] = []

    def flush() -> None:
        nonlocal listed, before
        if not run:
            return
        block = [lines[i] for i in run]
        new, ends = (block, False) if skip.intersection(run) else _block(block)
        starts = bool(_ITEM.match(new[0])) and not skip.intersection(run)
        shape = bool(_ITEM.match(block[0])), any(map(_ITEM.match, block))
        starts &= shape == before  # one list, written with gaps; any other gap is kept
        before = shape
        if out and not out[-1].startswith("## ") and not out[-1].startswith("### "):
            out.extend([] if listed and starts else [""])
        out.extend(new)
        listed = ends
        run.clear()

    for i, line in enumerate(lines):
        if i in heads:
            flush()
            mark = "##" if i in topics or i < first else "###"
            out.extend([""] if out else [])
            out.append(f"{mark} {heads[i]['text'].strip()}")
            listed = False
        elif i not in skip and not line.strip():
            flush()
        else:
            run.append(i)
    flush()
    left = iter(out)
    kept = all(lines[i] in left for i in sorted(skip))  # each, as it was and in order
    if not kept or _said(lines) != _said(out):
        return None  # not only laid out: the note is left to the other ways
    return out
