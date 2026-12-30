import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "bench_memory.py"


def _load():
    spec = importlib.util.spec_from_file_location("bench_memory", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bm = _load()


def test_score_rank():
    row = bm.score({"q": "cgpa?", "want": "3.63"}, ["a", "My CGPA is 3.63", "c"], 12.0, 40)
    assert (row.found, row.rank, row.chars, row.ms, row.empty) == (True, 2, 40, 12.0, False)


def test_score_is_case_insensitive():
    assert bm.score({"q": "x", "want": "anua"}, ["Uses ANUA cleanser"], 1.0, 1).rank == 1


def test_score_none_question():
    assert bm.score({"q": "x", "none": True}, [], 1.0, 0).empty is True
    assert bm.score({"q": "x", "none": True}, ["x"], 1.0, 1).empty is False


def test_summary():
    rows = [
        ({"q": "a", "want": "a"}, bm.Row(True, 1, 400, 10.0, False)),
        ({"q": "b", "want": "b"}, bm.Row(True, 3, 800, 30.0, False)),
        ({"q": "c", "none": True}, bm.Row(False, None, 0, 20.0, True)),
    ]
    s = bm.summary(rows)
    assert s["first_pct"] == 50.0
    assert s["found_pct"] == 100.0
    assert s["none_ok_pct"] == 100.0
    assert s["median_tokens"] == 100  # median of 400, 800, 0 chars is 400; / 4
    assert s["p95_ms"] == 30.0


def test_recall_lines_parse():
    assert bm.lines_of("recall", "Nothing in the notes about that.") == []
    assert bm.lines_of("recall", "- a (x.md)\n- b (y.md)") == ["- a (x.md)", "- b (y.md)"]
    dated = "- a (x.md, 2026-01-02)"
    assert bm.lines_of("recall", dated) == ["- a (x.md)"]  # a date is not part of the fact
    assert bm.lines_of("search_notes", '{"hits": [{"text": "t1"}, {"text": "t2"}]}') == ["t1", "t2"]


def test_example_file_is_valid():
    rows = bm.read_questions(
        Path(__file__).parents[1] / "scripts" / "eval_example" / "memory.jsonl"
    )
    assert rows and all(
        ("want" in r) != bool(r.get("none")) and r["set"] in ("tune", "hold") for r in rows
    )
