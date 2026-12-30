"""Hybrid search: keyword and vector candidates fused by reciprocal rank."""

import logging
import math
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Protocol

from va_contracts.hub import (
    SearchHit,
    SearchRequest,
    SearchResponse,
    validate_note_path,
)

from v4ult_hub.embed import Embedder
from v4ult_hub.store import Store, StoredChunk
from v4ult_hub.vault_layout import INBOX, LOG, MEMORY_FOLDERS, PROFILE
from v4ult_hub.vault_models import RelatedNote, RelatedResponse

_log = logging.getLogger(__name__)
_warned: set[str] = set()

_CANDIDATES = 30
_LINK_WEIGHT = 0.5
_SNIPPET = 200
# 12 × 300 characters re-ranks in about 95 ms on the laptop CPU. 20 took 185 ms and found no more
# on the memory benchmark; 8 lost answers.
RERANK_POOL = 12
RERANK_CHARS = 300
# Below the gate, how far a hit may score and still be kept: tuned on the benchmark, in logits.
CUT_SPREAD = 1.1
# Curated memory outranks the user's own notes, which outrank unfiled inbox text and the logs
# of past days. Raising project pages too found nothing more on the memory benchmark.
_MEMORY_FOLDERS = frozenset({*MEMORY_FOLDERS.values(), PurePosixPath(PROFILE).parent.as_posix()})
_ACTIVITY_LOG = "me/work-activity-log.md"  # in the profile's folder, but a log


def folder_weight(note_path: str) -> float:
    folder = note_path.split("/", 1)[0] if "/" in note_path else ""
    if folder in (INBOX, LOG) or note_path == _ACTIVITY_LOG:
        return 0.5
    return 1.0 if folder in _MEMORY_FOLDERS else 0.8


EXCERPT_CHARS = 300  # what an agent gets per hit: a fact whole, a long chunk around the match
_WORD = re.compile(r"\w{3,}")


def excerpt(text: str, query: str, limit: int = EXCERPT_CHARS) -> str:
    """``text`` whole when short, else at most ``limit`` characters around the first query word."""
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    folded = text.lower()
    found = [i for w in _WORD.findall(query.lower()) if (i := folded.find(w)) >= 0]
    width = limit - 2  # room for the two marks
    start = max(0, min(min(found, default=0) - width // 3, len(text) - width))
    end = start + width
    if start > 0:
        start = text.find(" ", start) + 1 or start  # move past the cut word
    if end < len(text) and (space := text.rfind(" ", start, end)) > start:
        end = space  # stop before the cut word
    head = "…" if start > 0 else ""
    tail = "…" if end < len(text) else ""
    return f"{head}{text[start:end].strip()}{tail}"


class Scorer(Protocol):
    def score(self, query: str, texts: list[str]) -> list[float] | None: ...
    def threshold(self) -> float | None: ...


@dataclass
class Hit:
    note_path: str
    heading: str
    text: str
    score: float
    frontmatter: dict
    via_link: bool = False


def rrf(rankings: list[list[int]], k: int = 60) -> list[tuple[int, float]]:
    """``(id, fused score)`` pairs, best first."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, 1):
            scores[item] = scores.get(item, 0.0) + 1 / (k + rank)
    return sorted(scores.items(), key=lambda pair: pair[1], reverse=True)


def _hit(chunk: StoredChunk, score: float, via_link: bool = False) -> Hit:
    return Hit(chunk.note_path, chunk.heading_path, chunk.text, score, chunk.frontmatter, via_link)


def _safe_path(path: str) -> bool:
    """Whether the contract's ``NotePath`` accepts ``path``; warns once per rejected path."""
    try:
        validate_note_path(path)
    except ValueError:
        if path not in _warned:
            _warned.add(path)
            _log.warning("search skips unsafe note path: %r", path)
        return False
    return True


def _connected(
    store: Store, parents: list[StoredChunk]
) -> Iterator[tuple[StoredChunk, str | None, bool]]:
    """``(parent, note path, is a backlink)``: every parent's links, then its backlinkers."""
    for parent in parents:
        for target in parent.links:
            yield parent, store.resolve_link(target), False
    for parent in parents:
        for source in store.backlinks(parent.note_path):
            yield parent, source, True


def search_core(
    store: Store,
    embedder: Embedder,
    query: str,
    k: int,
    types: list[str] | None,
    folder: str | None,
    expand_links: bool,
    max_distance: float | None = None,
    *,
    reranker: Scorer | None = None,
    cut: bool = False,
) -> list[Hit]:
    """The top ``k`` hits, skipping notes whose path the contract rejects.

    Candidates are ranked by RRF times ``folder_weight``. A ``reranker`` that answers re-scores
    the best ``RERANK_POOL`` (or ``k``, if more); with ``cut`` it also drops hits below its
    threshold, so 0 to k come back. ``expand_links`` appends the first chunk of each note the hits link to, then of
    each note linking to a hit's note, whatever its type or folder, up to ``2 * k`` hits.
    ``max_distance`` drops vector candidates farther than it; keyword candidates are kept.
    """
    [vector] = embedder.embed([query])
    near = [
        i
        for i, distance in store.vec_scored(vector, _CANDIDATES, types, folder)
        if max_distance is None or distance <= max_distance
    ]
    fused = dict(rrf([store.fts_candidates(query, _CANDIDATES, types, folder), near]))
    # Filter before cutting to k, so a rejected note takes no slot and expands no links.
    ranked = [c for c in store.get_chunks(list(fused)) if _safe_path(c.note_path)]
    scores = {c.id: fused[c.id] * folder_weight(c.note_path) for c in ranked}
    ranked.sort(key=lambda c: scores[c.id], reverse=True)
    if reranker is not None:
        ranked, scores = _reranked(query, ranked, scores, reranker, cut, max(RERANK_POOL, k))
    parents = ranked[:k]
    hits = [_hit(chunk, scores[chunk.id]) for chunk in parents]
    if expand_links:
        seen = {chunk.id for chunk in parents}
        shown = {chunk.note_path for chunk in parents}
        # Parents are best first, so a note reached twice gets the higher score.
        for parent, path, backlink in _connected(store, parents):
            if len(hits) >= 2 * k:
                break
            # A backlinker already among the hits would only repeat that note.
            if not path or (backlink and path in shown):
                continue
            linked = store.first_chunk(path)
            if linked and linked.id not in seen and _safe_path(path):
                seen.add(linked.id)
                shown.add(path)
                hits.append(_hit(linked, scores[parent.id] * _LINK_WEIGHT, via_link=True))
    return hits


def _reranked(
    query: str,
    ranked: list[StoredChunk],
    scores: dict[int, float],
    reranker: Scorer,
    cut: bool,
    size: int,
) -> tuple[list[StoredChunk], dict[int, float]]:
    """The pool re-scored, best first, scores as 0 to 1; unchanged if the re-ranker is not ready."""
    pool = ranked[:size]
    texts = [
        f"{c.heading_path}: {c.text[:RERANK_CHARS]}" if c.heading_path else c.text[:RERANK_CHARS]
        for c in pool
    ]
    got = reranker.score(query, texts) if pool else None
    if got is None:
        return ranked, scores
    raw = {c.id: g for c, g in zip(pool, got, strict=True)}
    final = {c.id: raw[c.id] + math.log(folder_weight(c.note_path)) for c in pool}
    pool.sort(key=lambda c: final[c.id], reverse=True)
    gate = reranker.threshold() if cut else None
    if gate is not None:
        # The best hit must pass the gate with its folder's weight, so a weak guess from a low
        # folder is no answer; then a fact a little weaker still counts.
        best_ok = bool(pool) and final[pool[0].id] >= gate
        pool = [c for c in pool if best_ok and raw[c.id] >= gate - CUT_SPREAD]
    return pool, {i: 1 / (1 + math.exp(-f)) for i, f in final.items()}


def related_notes(store: Store, note_path: str) -> RelatedResponse:
    """One hop both ways. ``ValueError`` for an unsafe path, ``FileNotFoundError`` if unknown.

    A note the contract rejects is left out; a link that names no note is listed as typed.
    """
    validate_note_path(note_path)
    if not store.note_meta(note_path):
        raise FileNotFoundError(f"no such note: {note_path}")
    targets = {target: store.resolve_link(target) for target in store.links(note_path)}

    def described(paths: list[str]) -> list[RelatedNote]:
        found = []
        for path in dict.fromkeys(paths):
            meta = store.note_meta(path) if path != note_path and _safe_path(path) else None
            if meta:
                chunk = store.first_chunk(path)
                snippet = chunk.text[:_SNIPPET] if chunk else ""
                note = RelatedNote(path=path, title=meta.title, type=meta.type, snippet=snippet)
                found.append(note)
        return found

    return RelatedResponse(
        path=note_path,
        links=described([path for path in targets.values() if path]),
        backlinks=described(store.backlinks(note_path)),
        unresolved=[target for target, path in targets.items() if not path],
    )


def search(
    store: Store,
    embedder: Embedder,
    req: SearchRequest,
    clock: Callable[[], float] = time.perf_counter,
    reranker: Scorer | None = None,
) -> SearchResponse:
    """``search_core`` behind Kira's contract: re-ranked when a re-ranker is given, never cut."""
    types = None if req.types is None else [t.value for t in req.types]
    start = clock()
    hits = search_core(
        store, embedder, req.query, req.k, types, None, req.expand_links, reranker=reranker
    )
    took_ms = (clock() - start) * 1000
    return SearchResponse(hits=[SearchHit(**asdict(hit)) for hit in hits], took_ms=took_ms)
