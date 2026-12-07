"""Weekly model pass: which facts in one note cannot both be true."""

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # labels is heavy and cleanup imports this module
    from v4ult_hub.labels import Labeller

log = logging.getLogger(__name__)

_SYSTEM = (
    "Here are facts about one person, place or thing. List pairs that cannot both be true now. "
    "Different times are not a conflict when the facts say so."
)
_SCHEMA = {
    "type": "object",
    "properties": {
        "pairs": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}}
    },
    "required": ["pairs"],
}
_VERSION = "conflicts-1"
_MAX_FACTS = 60
_NOTE_S = 20.0
TOTAL_S = 300.0


def _read(cache: Path) -> dict:
    try:
        found = json.loads(cache.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError:
        log.warning("ignoring unreadable %s", cache.name)
        return {}


def _write(cache: Path, value: dict) -> None:
    cache.parent.mkdir(parents=True, exist_ok=True)
    temp = cache.with_name(cache.name + ".tmp")
    with open(temp, "w", encoding="utf-8") as file:
        json.dump(value, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp, cache)


def _valid(pairs: object, count: int) -> list[list[int]]:
    """The in-range pairs of two different facts, each once, smaller index first."""
    found: set[tuple[int, int]] = set()
    for pair in pairs if isinstance(pairs, list) else []:
        if (
            isinstance(pair, list)
            and len(pair) == 2
            and all(type(i) is int and 0 <= i < count for i in pair)
            and pair[0] != pair[1]
        ):
            found.add((min(pair), max(pair)))
    return [list(p) for p in sorted(found)]


def find(
    labeller: "Labeller",
    notes: dict[str, list[str]],
    cache: Path,
    *,
    ask: bool = True,
    clock: Callable[[], float] = time.time,
    total_s: float = TOTAL_S,
) -> list[tuple[str, str, str]]:
    """``(path, fact_a, fact_b)`` for each pair the model calls contradictory.

    A note whose facts are unchanged is not asked again; a failed ask is retried next time.
    Notes left when ``total_s`` runs out (on ``clock``) wait for the next pass; cached
    findings are still reported then. With ``ask`` False the model is never called.
    """
    stored = _read(cache)
    out: list[tuple[str, str, str]] = []
    started = clock()
    dirty = False
    for path, facts in notes.items():
        facts = facts[:_MAX_FACTS]  # shortcut: later facts go unchecked, split the note if it matters
        if len(facts) < 2:
            continue
        digest = hashlib.sha256(json.dumps(facts).encode()).hexdigest()
        key = f"{labeller.model}|{_VERSION}|{digest}"
        pairs = stored.get(key)
        if pairs is None:
            if not ask or clock() - started >= total_s:
                continue
            user = "\n".join(f"{n}. {fact}" for n, fact in enumerate(facts))
            answer = labeller.ask_json(
                _VERSION,
                _SYSTEM,
                user,
                _SCHEMA,
                num_ctx=4096,
                num_predict=256,
                deadline=labeller.deadline(_NOTE_S),
            )
            if answer is None:
                continue
            pairs = stored[key] = _valid(answer.get("pairs"), len(facts))
            dirty = True
        out += [(path, facts[a], facts[b]) for a, b in _valid(pairs, len(facts))]
    if dirty:
        try:
            _write(cache, stored)
        except OSError:
            log.exception("could not save the conflict cache")
    return out
