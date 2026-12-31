"""Organise by plan: the local model reads the whole note once and says which section each line
belongs in, which earlier line it adds detail to, and which lines are to-dos. It never writes a
line of the note; the only words it adds are section headings. Code here checks the plan and
builds the same ``Sorted`` the line labels build, so the render and the lock are shared.

A note too long for the model's context is planned in pieces, each told the headings found so
far. A line no piece placed fails the check: nothing is dropped.
"""

import hashlib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

from v4ult_hub.labels import Labeller

VARIANTS = ("ids", "pos")
MAX_SECTIONS = 12
HEADING_WORDS = 6
_FROM_WORDS = 8  # a line this short may become its section's heading
_CHARS_PER_TOKEN = 3.5
_REPLY_TOKENS = {"ids": 28, "pos": 18}  # per line, with room to spare
_REPLY_BASE = 60 + 24 * MAX_SECTIONS
_LINE_CHARS = 300  # a longer line is cut in the prompt only, never in the note
_HEADING_MARKS = re.compile(r"[#*_`\[\]<>|\\{}]")
_GUIDE = Path(__file__).with_name("organise_examples") / "PLAN.md"


@dataclass
class Placed:
    section: int  # index into ``Arrangement.sections``
    parent: int | None  # unit index of the line it adds detail to
    task: bool


@dataclass
class Arrangement:
    """A checked plan in unit indexes: sections as (heading, unit index of the line that is the
    heading or None), and where each placed unit goes."""

    sections: list[tuple[str, int | None]] = field(default_factory=list)
    blocks: dict[int, Placed] = field(default_factory=dict)


def placed(units) -> list[int]:
    """The units the model places: points and the short lines that name a group."""
    return [i for i, unit in enumerate(units) if unit.kind in ("line", "head")]


def _ids(prefix: str, count: int) -> list[str]:
    return [f"{prefix}{n}" for n in range(1, count + 1)]


def schema(count: int, variant: str) -> dict:
    """The reply's JSON schema: every reference is an enum of ids that exist."""
    blocks, sections = _ids("b", count), _ids("s", MAX_SECTIONS)
    block = {
        "section": {"enum": sections},
        "parent": {"enum": [*blocks, None]},
        "task": {"type": "boolean"},
    }
    if variant == "ids":
        block = {"id": {"enum": blocks}, **block}
    return {
        "type": "object",
        "required": ["sections", "blocks"],
        "properties": {
            "sections": {
                "type": "array",
                "minItems": 1,
                "maxItems": MAX_SECTIONS,
                "items": {
                    "type": "object",
                    "required": ["id", "heading", "from"],
                    "properties": {
                        "id": {"enum": sections},
                        "heading": {"type": "string"},
                        "from": {"enum": [*blocks, None]},
                    },
                },
            },
            "blocks": {
                "type": "array",
                "minItems": count,
                "maxItems": count,
                "items": {"type": "object", "required": list(block), "properties": block},
            },
        },
    }


def prompt(variant: str) -> str:
    guide = _GUIDE.read_text(encoding="utf-8").strip()
    if variant == "pos":
        guide += (
            "\n\nIn this reply, `blocks` has no `id`: give one entry per line, in the order the"
            " lines are shown (the first entry is b1, the second b2 ...)."
        )
    return guide


def version(variant: str) -> str:
    return f"plan-{variant}-{hashlib.sha256(prompt(variant).encode()).hexdigest()[:8]}"


def message(units, chunk: list[int], known: list[str]) -> str:
    """The note as the model sees it: each placed line with its id, code and the like as a
    one-line stand-in under the line it follows."""
    out = []
    title = next((u for u in units if u.kind == "title"), None)
    if title is not None:
        out.append(f"TITLE: {title.text[:_LINE_CHARS]}")
    if known:
        out.append("SECTIONS ALREADY USED EARLIER IN THIS NOTE: " + "; ".join(known))
    out.append("LINES:")
    ids = {i: f"b{n}" for n, i in enumerate(chunk, 1)}
    first, last = chunk[0], chunk[-1]
    kept = 0
    for i in range(first, len(units)):
        unit = units[i]
        if unit.kind == "kept":
            if i > first and unit.raw.strip():
                kept += 1
            continue
        if kept:
            out.append(f"    [code, table or the like: {kept} line(s), moves with the line above]")
            kept = 0
        if i > last:
            break
        if i in ids:
            out.append(f"{ids[i]}| {unit.text[:_LINE_CHARS]}")
    if kept:
        out.append(f"    [code, table or the like: {kept} line(s), moves with the line above]")
    return "\n".join(out)


def _tokens(text: str) -> int:
    return int(len(text) / _CHARS_PER_TOKEN) + 1


def chunks(units, ctx: int, variant: str) -> list[list[int]]:
    """Placed units split so each piece's prompt and reply fit ``ctx`` tokens."""
    order = placed(units)
    room = ctx - _tokens(prompt(variant)) - _REPLY_BASE - 200  # 200: headings and the like
    out: list[list[int]] = []
    current: list[int] = []
    used = 0
    for i in order:
        cost = _tokens(units[i].text[:_LINE_CHARS]) + 4 + _REPLY_TOKENS[variant]
        if current and used + cost > room:
            out.append(current)
            current, used = [], 0
        current.append(i)
        used += cost
    if current:
        out.append(current)
    return out


def _heading(text: object) -> str | None:
    if not isinstance(text, str):
        return None
    text = " ".join(text.split()).strip(" .:-")
    if not text or len(text.split()) > HEADING_WORDS or _HEADING_MARKS.search(text):
        return None
    return text[:1].upper() + text[1:]


def check(
    plan: object, units, chunk: list[int], variant: str
) -> tuple[list[tuple[str, int | None]], dict[int, Placed]] | str:
    """The plan for one piece in unit indexes, or why it cannot be used."""
    if not isinstance(plan, dict):
        return "not an object"
    raw_sections, raw_blocks = plan.get("sections"), plan.get("blocks")
    if not isinstance(raw_sections, list) or not isinstance(raw_blocks, list):
        return "no sections or blocks"
    by_id = {f"b{n}": i for n, i in enumerate(chunk, 1)}
    sections: list[tuple[str, int | None]] = []
    section_at: dict[str, int] = {}
    used_from: set[int] = set()
    for raw in raw_sections[:MAX_SECTIONS]:
        if not isinstance(raw, dict) or raw.get("id") in section_at:
            return "a section repeated or malformed"
        source = by_id.get(raw.get("from"))
        if source is not None and (
            source in used_from or len(units[source].text.split()) > _FROM_WORDS
        ):
            source = None
        heading = _heading(raw.get("heading"))
        if source is None and heading is not None:
            # A heading that only repeats a short line is that line made a heading.
            same = [
                i for i in chunk if units[i].text.casefold().strip(" ?!:.") == heading.casefold()
            ]
            source = next(
                (
                    i
                    for i in same
                    if i not in used_from and len(units[i].text.split()) <= _FROM_WORDS
                ),
                None,
            )
        if source is not None:
            used_from.add(source)
            heading = units[source].text
        if heading is None:
            return "a section with no usable heading"
        section_at[raw["id"]] = len(sections)
        sections.append((heading, source))
    if variant == "ids":
        if not all(isinstance(b, dict) for b in raw_blocks):
            return "a malformed line entry"
        ids = [b.get("id") for b in raw_blocks]
        if sorted(ids, key=str) != sorted(by_id, key=str) or len(set(ids)) != len(ids):
            return "lines missing, repeated or unknown"
        entries = {by_id[b["id"]]: b for b in raw_blocks}
    else:
        if len(raw_blocks) != len(chunk) or not all(isinstance(b, dict) for b in raw_blocks):
            return "lines missing or extra"
        entries = dict(zip(chunk, raw_blocks, strict=True))
    blocks: dict[int, Placed] = {}
    for i in chunk:
        entry = entries[i]
        if entry.get("section") not in section_at:
            return "a line in a section that does not exist"
        section = section_at[entry["section"]]
        parent = by_id.get(entry.get("parent"))
        if parent is not None and (parent >= i or parent in used_from):
            parent = None  # only an earlier point can hold sub-points
        blocks[i] = Placed(section, parent, entry.get("task") is True)
    for i, placed_ in blocks.items():  # a parent in another section holds nothing
        if placed_.parent is not None and blocks[placed_.parent].section != placed_.section:
            placed_.parent = None
    for n, (heading, source) in enumerate(sections):
        # A line heading nothing would be lost with its empty section: it stays a point.
        if (
            source is not None
            and not any(placed_.section == n for i, placed_ in blocks.items() if i != source)
            and not (source + 1 < len(units) and units[source + 1].kind == "kept")
        ):
            sections[n] = (heading, None)
    return sections, blocks


def _key(heading: str) -> str:
    return " ".join(heading.casefold().strip(" ?!:.").split())


def fold_singles(arrangement: Arrangement) -> None:
    """Fold a section holding one line into the previous section, else the next.

    A section whose one line is its own heading line stays, and so does the only section.
    """
    while len(arrangement.sections) > 1:
        counts = [0] * len(arrangement.sections)
        for placed_ in arrangement.blocks.values():
            counts[placed_.section] += 1
        lone = next(
            (
                n
                for n, (_, source) in enumerate(arrangement.sections)
                if counts[n] == 1
                and not (source is not None and arrangement.blocks[source].section == n)
            ),
            None,
        )
        if lone is None:
            return
        into = lone - 1 if lone else 1
        for placed_ in arrangement.blocks.values():
            if placed_.section == lone:
                placed_.section = into
                if (
                    placed_.parent is not None
                    and arrangement.blocks[placed_.parent].section != into
                ):
                    placed_.parent = None
        del arrangement.sections[lone]
        for placed_ in arrangement.blocks.values():
            if placed_.section > lone:
                placed_.section -= 1


def ask(labeller: Labeller, units, *, variant: str, ctx: int, deadline: float) -> Arrangement | str:
    """The model's checked plan for the whole note, or why there is none."""
    if variant not in VARIANTS:
        raise ValueError(f"unknown plan variant {variant!r}")
    arrangement = Arrangement()
    at_key: dict[str, int] = {}
    pieces = chunks(units, ctx, variant)
    for piece in pieces:
        known = [heading for heading, _ in arrangement.sections]
        plan = labeller.ask_json(
            version(variant),
            prompt(variant),
            message(units, piece, known),
            schema(len(piece), variant),
            num_ctx=ctx,
            num_predict=_REPLY_BASE + _REPLY_TOKENS[variant] * len(piece),
            deadline=deadline,
        )
        if plan is None:
            return "the model gave no plan in time"
        found = check(plan, units, piece, variant)
        if isinstance(found, str):
            return found
        local, blocks = found
        moved: dict[int, int] = {}
        for n, (heading, source) in enumerate(local):
            key = _key(heading)
            if key in at_key and source is None:
                moved[n] = at_key[key]
                continue
            if key in at_key:
                key = f"{key}#{len(arrangement.sections)}"
            at_key[key] = moved[n] = len(arrangement.sections)
            arrangement.sections.append((heading, source))
        for i, placed_ in blocks.items():
            arrangement.blocks[i] = replace(placed_, section=moved[placed_.section])
    missing = set(placed(units)) - set(arrangement.blocks)
    if missing:
        return f"{len(missing)} line(s) not placed"
    fold_singles(arrangement)
    return arrangement
