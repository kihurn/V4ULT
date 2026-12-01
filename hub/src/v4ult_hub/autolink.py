"""Wraps names of existing entity notes in a fact as wiki links.

It only ever adds brackets: a fact whose shown text would change is returned as it came.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable
from pathlib import PurePosixPath

from v4ult_hub.notes import extract_links, fold_name, link_stem, strip_links, visible

_MIN_NAME = 3
_LINK_SYNTAX = re.compile(r"[\[\]|#^\n\\]")
_LINKS = re.compile(r"!?\[\[[^\[\]]*\]\]")
# Text that must stay as it is, besides existing links.
_PROTECTED = re.compile(
    r"(`+).*?(?:(?<!`)\1(?!`)|$)"  # code span; an unclosed one runs to the end
    r"|!?\[[^\[\]]*\](?:\([^)]*\)|\[[^\[\]]*\])"  # Markdown link or image
    r"|<[^<>]*>"  # autolink or HTML tag
    r"|\S*(?:://|@)\S*|www\.\S+"  # URL, address, mention
    r"|\S*\w\.[A-Za-z]{2,}[/?]\S*",  # a URL typed without its scheme
    re.DOTALL,
)
# A whole word: not part of a longer one, a tag, a path, a domain or brackets.
_BEFORE = r"(?<![\w#@/\\\[\]])(?<!\w[-.'’])"
_AFTER = r"(?![\w@/\\\[\]])(?![-.]\w)"


def _targets(
    notes: Iterable[tuple[str, list[str]]], own: str, usable: Callable[[str], bool]
) -> list[tuple[str, Callable[[], str | None]]]:
    """``(name, stem to link or None)``, longest name first.

    A name with no stem (the note itself, shared by two notes, unusable) still claims its
    text, so that a shorter name inside it is not linked.
    """
    stems: dict[str, set[str]] = {}
    aliases: dict[str, set[str]] = {}
    spelled: dict[str, str] = {}
    for path, others in [*notes, (own, [])]:
        for owners, name in [
            (stems, PurePosixPath(path).stem),
            *((aliases, a) for a in others),
        ]:
            name = visible(name).strip()
            if len(name) >= _MIN_NAME and not _LINK_SYNTAX.search(name):
                key = fold_name(name)
                owners.setdefault(key, set()).add(path)
                spelled.setdefault(key, name)

    def stem_for(paths: set[str]) -> str | None:
        if len(paths) != 1 or own in paths:
            return None
        [path] = paths
        stem = PurePosixPath(path).stem
        if _LINK_SYNTAX.search(stem):
            return None
        return stem if usable(path) else None

    # A note's own name beats another note's alias, as when the writer resolves an entity.
    owners = aliases | stems
    return [
        (spelled[key], lambda paths=owners[key]: stem_for(paths))
        for key in sorted(owners, key=lambda key: (-len(spelled[key]), key))
    ]


def link_fact(
    fact: str,
    notes: Iterable[tuple[str, list[str]]],
    own: str,
    usable: Callable[[str], bool],
) -> str:
    """``fact`` with each named note linked once.

    ``notes`` holds ``(path, aliases)`` of the notes that may be linked, ``own`` is the note
    the fact goes into, ``usable(path)`` says whether ``[[stem]]`` can only mean ``path``.
    """
    # The writer sends NFC. Anything else is left alone: normalising it would rewrite bytes.
    if not unicodedata.is_normalized("NFC", fact):
        return fact
    taken = [match.span() for match in _LINKS.finditer(fact)]
    # A bracket pair with no partner: a link added next to it could swallow text.
    outside = _LINKS.sub(" ", fact)
    if "[[" in outside or "]]" in outside:
        return fact
    taken += [match.span() for match in _PROTECTED.finditer(fact)]
    found: list[tuple[int, int, str]] = []
    folded = fact.casefold()
    for name, stem_for in _targets(notes, own, usable):
        if name.casefold() not in folded:
            continue
        for match in re.finditer(_BEFORE + re.escape(name) + _AFTER, fact, re.IGNORECASE):
            start, end = match.span()
            if any(start < stop and begin < end for begin, stop in taken):
                continue
            if end < len(fact) and unicodedata.combining(fact[end]):
                continue
            taken.append((start, end))
            stem = stem_for()
            if stem:
                found.append((start, end, stem))
    linked = {link_stem(target) for target in extract_links(fact)}
    pieces, done = [], 0
    for start, end, stem in sorted(found):
        if link_stem(stem) in linked:
            continue
        linked.add(link_stem(stem))
        text = fact[start:end]
        pieces += [fact[done:start], f"[[{stem}]]" if text == stem else f"[[{stem}|{text}]]"]
        done = end
    result = "".join([*pieces, fact[done:]])
    return result if strip_links(result) == strip_links(fact) else fact
