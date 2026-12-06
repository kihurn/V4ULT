import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "organise_eval.py"
FIXTURES = Path(__file__).parent / "fixtures" / "organise_eval"


def _load():
    spec = importlib.util.spec_from_file_location("organise_eval", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ev = _load()


def test_preserved_ignores_marks_headings_and_order():
    before = ["milk", "- [ ] call mum", "a | b"]
    after = ["## Shopping", "- milk", "", "## To do", "- [ ] call mum", "a | b"]
    assert ev.preserved(before, after)


def test_preserved_catches_loss_and_dropped_repeat():
    assert not ev.preserved(["milk and eggs"], ["milk"])
    assert not ev.preserved(["go go"], ["go"])
    assert ev.preserved(["go"], ["go go"])


def test_must_stay():
    assert ev.must_stay(["x = 1", "[[A]]"], "a\nx = 1\n[[A]]")
    assert not ev.must_stay(["x = 1"], "x=1")


def test_grouping_perfect_and_split_and_merged():
    groups = [["a", "b"], ["c", "d"]]
    assert ev.grouping(groups, ["## One", "a", "b", "## Two", "c", "d"]) == (1.0, 1.0, 1.0)
    p, r, f = ev.grouping(groups, ["## One", "a", "## Two", "b", "## Three", "c", "d"])
    assert (p, r) == (1.0, 0.5)
    assert abs(f - 2 / 3) < 1e-9
    p, r, _ = ev.grouping(groups, ["## All", "a", "b", "c", "d"])
    assert (p, r) == (2 / 6, 1.0)


def test_grouping_missing_line_and_no_pairs():
    assert ev.grouping([["a", "b"]], ["## One", "a"]) == (None, 0.0, None)
    assert ev.grouping([["a"], ["b"]], ["x"]) == (None, None, None)


def test_tasks_from_boxes_and_todos():
    lines = ["- [ ] call mum", "- [x] done thing", "- [ ] extra", "- note"]
    p, r, f = ev.task_scores(["call mum", "buy milk"], ["note", "done thing"], lines, ["buy milk"])
    assert (p, r, f) == (1.0, 1.0, 1.0)
    p, r, _ = ev.task_scores(["call mum", "buy milk"], ["note"], lines + ["- [ ] note"], [])
    assert (p, r) == (0.5, 0.5)
    assert ev.task_scores([], [], [], []) == (None, None, None)


def test_layout_sections_and_orphans():
    lines = ["# Title", "## A", "x", "y", "## B", "z", "## C", "", "w", "v"]
    per_10, orphans = ev.layout(lines)
    assert orphans == 1
    assert abs(per_10 - 10 * 3 / 6) < 1e-9


def test_percentile_nearest_rank():
    assert ev.percentile([], 50) is None
    assert ev.percentile([5.0], 95) == 5.0
    assert ev.percentile([1.0, 2.0, 3.0, 4.0], 50) == 2.0
    assert ev.percentile([1.0, 2.0, 3.0, 4.0], 95) == 4.0


class _Out:
    def __init__(self, text, planned=True, todos=()):
        self.text, self.planned, self.new_headings = text, planned, ["A"]
        self.todos = [type("T", (), {"text": t}) for t in todos]


def test_score_ok_fallback_and_error():
    gold = {"groups": [["a", "b"]], "tasks": ["a"], "not_tasks": [], "must_stay": ["b"], "structured": True}
    stats = [{"eval_count": 3, "total_duration": 10}, {"eval_count": 4, "prompt_eval_count": 7}]
    row = ev.score("a\nb", gold, _Out("a\nb", planned=False, todos=["a"]), "", 1.234, stats)
    assert row["ok"] and row["fallback"] and row["unchanged"]
    assert (row["eval_count"], row["prompt_eval_count"], row["total_duration"]) == (7, 7, 10)
    assert row["tasks"]["f"] == 1.0 and row["secs"] == 1.23
    lost = ev.score("a\nb", gold, _Out("a"), "", 0.0, [])
    assert not lost["ok"] and lost["fallback"] is False and not lost["unchanged"]
    err = ev.score("a", gold, None, "OrganiseError: x", 0.0, [])
    assert err["error"] and not err["ok"]


def test_aggregate():
    def r(secs, ok, f, fallback):
        return {"mode": "plan", "variant": "ids", "model": "m", "ok": ok, "secs": secs, "error": "",
                "grouping": {"f": f}, "tasks": {"f": None}, "sections_per_10": 2.0, "orphans": 0,
                "fallback": fallback}

    (a,) = ev.aggregate([r(1.0, True, 0.5, False), r(9.0, False, 1.0, True)])
    assert (a["n"], a["ok"], a["grouping_f1"], a["task_f1"], a["fallback"]) == (2, 0.5, 0.75, None, 0.5)
    assert (a["p50"], a["p95"]) == (1.0, 9.0)


def test_fixture_set_is_complete_and_consistent():
    folders = sorted(p for p in FIXTURES.iterdir() if p.is_dir())
    cats = {}
    for p in folders:
        cats.setdefault(p.name.rsplit("-", 1)[0], []).append(p)
    assert len(cats) == 8
    assert all(len(v) == 4 for v in cats.values())
    frontmatter = 0
    for p in folders:
        text = (p / "in.md").read_text(encoding="utf-8")
        gold = json.loads((p / "gold.json").read_text(encoding="utf-8"))
        frontmatter += text.startswith("---\n")
        lines = {ev.norm(line) for line in text.splitlines()}
        for key in ("tasks", "not_tasks"):
            assert all(ev.norm(x) in lines for x in gold[key]), p.name
        assert all(ev.norm(x) in lines for g in gold["groups"] for x in g), p.name
        assert all(x in text for x in gold["must_stay"]), p.name
        assert bool(gold.get("structured")) == p.name.startswith("markdown")
        if p.name.startswith("long"):
            assert len(text.splitlines()) > 250
    assert frontmatter == 4
