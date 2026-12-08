import threading

import pytest

from v4ult_hub.rerank import Reranker


class FakeEncoder:
    def rerank(self, query, texts):
        return [float(len(t)) for t in texts]


def test_reranker_not_ready_until_loaded():
    gate = threading.Event()
    loaded = threading.Event()

    def load(model):
        gate.wait(5)
        loaded.set()
        return FakeEncoder()

    r = Reranker("m", load=load)
    r.start()
    assert r.score("q", ["a"]) is None
    gate.set()
    loaded.wait(5)
    for _ in range(100):
        if r.score("q", ["a"]) is not None:
            break
        threading.Event().wait(0.01)
    assert r.score("q", ["a", "bbb"]) == [1.0, 3.0]


def test_reranker_off_when_no_model():
    r = Reranker("", load=lambda m: pytest.fail("must not load"))
    r.start()
    assert r.score("q", ["a"]) is None and r.threshold() is None


def test_reranker_load_failure_stays_off(caplog):
    r = Reranker("m", load=lambda m: 1 / 0)
    r._start()
    assert r.score("q", ["a"]) is None
    assert "did not load" in caplog.text


def test_reranker_scoring_error_returns_none(caplog):
    class Broken:
        def rerank(self, query, texts):
            raise RuntimeError("boom")

    r = Reranker("m", load=lambda m: Broken())
    r._start()
    assert r.score("q", ["a"]) is None and r.score("q", ["a"]) is None
    assert caplog.text.count("re-ranker failed") == 1


@pytest.mark.slow
def test_reranker_model_loads():
    r = Reranker("jinaai/jina-reranker-v1-tiny-en")
    r._start()
    good, bad = r.score(
        "what laptop do I use", ["My test laptop has an Intel i5", "I like flowers"]
    )
    assert good > bad
