"""A cross-encoder that re-scores search candidates against the question.

It loads on a background thread: until it is ready, or if it fails, ``score`` returns None
and search keeps its own order, so the hub never waits for it or breaks because of it.
"""

import logging
import threading
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)

# The score the best hit must reach when a caller asks for the cut, per model
# (search.CUT_SPREAD sets how far below it others may be). A model with no entry gets no cut.
# Set low on purpose: this model scores real answers as low as -0.7 and unanswerable questions
# as high as 0.4, so the gate only drops clearly unrelated hits and agents judge the rest.
THRESHOLDS: dict[str, float] = {"jinaai/jina-reranker-v1-tiny-en": -0.75}


def _load_cross_encoder(model: str) -> Any:
    from fastembed.rerank.cross_encoder import TextCrossEncoder  # slow import: only when used

    return TextCrossEncoder(model)


class Reranker:
    def __init__(self, model: str, load: Callable[[str], Any] = _load_cross_encoder) -> None:
        self.model = model
        self._load = load
        self._encoder: Any = None
        self._warned = False

    def start(self) -> None:
        """Load the model on a daemon thread; an empty model name means re-ranking is off."""
        if self.model:
            threading.Thread(target=self._start, name="reranker", daemon=True).start()

    def _start(self) -> None:
        try:
            self._encoder = self._load(self.model)
        except Exception:
            log.exception("re-ranker %s did not load; search runs without it", self.model)
            return
        log.info("re-ranker ready: %s", self.model)

    def score(self, query: str, texts: list[str]) -> list[float] | None:
        """One score per text, higher is better; None when not loaded or on error."""
        encoder = self._encoder
        if encoder is None:
            return None
        try:
            return [float(s) for s in encoder.rerank(query, texts)]
        except Exception:
            if not self._warned:
                self._warned = True
                log.exception("re-ranker failed; search runs without it")
            return None

    def threshold(self) -> float | None:
        return THRESHOLDS.get(self.model)
