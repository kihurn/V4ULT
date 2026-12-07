"""Runs Organise against the real local model.

The repo's examples are compared with their agreed output; any other note given is only counted
(sections, to-dos), so nothing of it is printed. Run on the laptop, from the hub's environment,
with an empty label cache each time:

    uv run python scripts/organise_eval.py [--url URL] [--model NAME] [note.md ...]

The examples run only when --cases is not given. With --cases (a glob over the fixture folder
names, "*" for all), every note in tests/fixtures/organise_eval is run per mode, variant and
model, and scored against its gold.json: preservation, grouping and task scores, layout, fallback
and Ollama's token counts. Nothing of a note is printed; --out keeps the full numbers as JSON.

    uv run python scripts/organise_eval.py --cases "*" --mode both --model granite4.1:3b \\
        --variant ids --variant pos --out report.json

Read-only: it never writes a note.
"""

import argparse
import difflib
import json
import logging
import math
import re
import tempfile
import time
from collections import Counter
from fnmatch import fnmatch
from pathlib import Path

from v4ult_hub import organise
from v4ult_hub.format import body_start, split_lines
from v4ult_hub.labels import Labeller

FIXTURES = Path(__file__).parents[1] / "tests" / "fixtures" / "organise_eval"
NUM_GPU = 0  # layers on the GPU; 0 is CPU only, set by --num-gpu


def run(text: str, url: str, model: str) -> tuple[organise.Organised | None, float, str]:
    """The result, the seconds it took, and why there is none."""
    with tempfile.TemporaryDirectory() as data:
        labeller = Labeller(url, model, NUM_GPU, Path(data))
        start = time.monotonic()
        try:
            return organise.organise_text(text, labeller), time.monotonic() - start, ""
        except organise.OrganiseError as error:
            return None, time.monotonic() - start, str(error)


def body(text: str) -> list[str]:
    lines = split_lines(text)
    return lines[body_start(lines) :]


def asked(text: str, url: str, model: str) -> dict[str, str]:
    """What the model says for each line the rules would ask it about."""
    with tempfile.TemporaryDirectory() as data:
        units = organise._units(organise.unwrap_prose_fences(body(text)))
        found = organise._ask(Labeller(url, model, NUM_GPU, Path(data)), units)
        return {units[i].text: label for i, label in found.items()}


# -- metrics: pure functions, written here so they do not depend on the code under test

_LEAD = re.compile(r"[ \t]*(?:>[ \t]*)*(?:#{1,6}[ \t]+)?(?:(?:[-*+]|\d{1,3}[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?")
_HEADING = re.compile(r"[ \t]*#{2,6}[ \t]+\S")
_OPEN_BOX = re.compile(r"[ \t]*(?:[-*+]|\d{1,3}[.)])[ \t]+\[ \][ \t]+(\S.*)")


def norm(line: str) -> str:
    """A line without indent, list mark, box, heading hashes or quote mark, lower-cased."""
    return " ".join(_LEAD.sub("", line, count=1).split()).casefold()


def _tokens(lines: list[str]) -> Counter[str]:
    words = (w for line in lines for w in norm(line).split())
    return Counter(w for w in words if any(c.isalnum() for c in w))


def preserved(before: list[str], after: list[str]) -> bool:
    """Every word of the input is in the output, as often as it was written."""
    return not _tokens(before) - _tokens(after)


def must_stay(snippets: list[str], text: str) -> bool:
    return all(snippet in text for snippet in snippets)


def section_of(lines: list[str]) -> dict[str, int]:
    """Each line's section. A heading of level 2 or more starts one and belongs to it."""
    found: dict[str, int] = {}
    section = 0
    for line in lines:
        if _HEADING.match(line):
            section += 1
        if line.strip():
            found.setdefault(norm(line), section)
    return found


def _f1(p: float | None, r: float | None) -> float | None:
    if p is None or r is None:
        return None
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def grouping(groups: list[list[str]], lines: list[str]) -> tuple[float | None, float | None, float | None]:
    """Pair counting: gold pairs that share an output section, and pairs from different gold groups that do."""
    where = section_of(lines)
    kept = [[norm(x) for x in dict.fromkeys(g)] for g in groups]
    tp = fn = fp = 0
    for i, group in enumerate(kept):
        for a in range(len(group)):
            for b in range(a + 1, len(group)):
                together = group[a] in where and where[group[a]] == where.get(group[b])
                tp, fn = tp + together, fn + (not together)
            if group[a] in where:
                for other in kept[i + 1 :]:
                    fp += sum(where[group[a]] == where.get(x) for x in other)
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    return precision, recall, _f1(precision, recall)


def task_scores(
    gold_tasks: list[str], gold_not: list[str], lines: list[str], todos: list[str]
) -> tuple[float | None, float | None, float | None]:
    """Lines predicted as tasks are the to-dos and the unticked boxes. Lines gold does not name are ignored."""
    found = {norm(m.group(1)) for line in lines if (m := _OPEN_BOX.match(line))} | {norm(t) for t in todos}
    want = {norm(x) for x in gold_tasks}
    other = {norm(x) for x in gold_not} - want
    hit = len(found & want)
    seen = hit + len(found & other)
    precision = hit / seen if seen else None
    recall = hit / len(want) if want else None
    return precision, recall, _f1(precision, recall)


def layout(lines: list[str]) -> tuple[float, int]:
    """Sections per 10 non-blank lines, and the number of sections that hold a single line."""
    sizes: list[int] = []
    content = 0
    for line in lines:
        if _HEADING.match(line):
            sizes.append(0)
        elif line.strip():
            content += 1
            if sizes:
                sizes[-1] += 1
    return (10 * len(sizes) / content if content else 0.0), sum(n == 1 for n in sizes)


def percentile(values: list[float], p: float) -> float | None:
    """Nearest rank."""
    ordered = sorted(values)
    return ordered[max(math.ceil(p / 100 * len(ordered)) - 1, 0)] if ordered else None


_STATS = ("prompt_eval_count", "eval_count", "prompt_eval_duration", "eval_duration", "total_duration")


def score(
    text: str, gold: dict, out: "organise.Organised | None", error: str, seconds: float, stats: list[dict]
) -> dict:
    """One run's numbers. ``ok`` means nothing was lost: no error, every word and protected snippet kept."""
    row: dict = {"error": error[:120], "secs": round(seconds, 2), "fallback": None, "planned": None}
    row |= {key: sum(s.get(key) or 0 for s in stats) for key in _STATS}
    if out is None:
        return row | {"ok": False}
    before, after = body(text), body(out.text)
    row["planned"] = out.planned
    row["fallback"] = out.planned is False
    row["preserved"] = preserved(before, after)
    row["must_stay"] = must_stay(gold.get("must_stay", []), out.text)
    row["ok"] = row["preserved"] and row["must_stay"]
    row["grouping"] = dict(zip("prf", grouping(gold.get("groups", []), after)))
    todos = [t.text for t in out.todos]
    row["tasks"] = dict(zip("prf", task_scores(gold.get("tasks", []), gold.get("not_tasks", []), after, todos)))
    row["sections_per_10"], row["orphans"] = layout(after)
    row["new_headings"] = len(out.new_headings)
    if gold.get("structured"):
        row["unchanged"] = after == before
    return row


def _mean(values) -> float | None:
    values = [float(v) for v in values if v is not None]
    return sum(values) / len(values) if values else None


def aggregate(rows: list[dict]) -> list[dict]:
    """One entry per (mode, variant, model)."""
    result = []
    for mode, variant, model in sorted({(r["mode"], r["variant"], r["model"]) for r in rows}):
        mine = [r for r in rows if (r["mode"], r["variant"], r["model"]) == (mode, variant, model)]
        done = [r for r in mine if not r["error"]]
        secs = [r["secs"] for r in mine]
        result.append(
            {
                "mode": mode,
                "variant": variant,
                "model": model,
                "n": len(mine),
                "ok": _mean(r["ok"] for r in mine),
                "errors": sum(bool(r["error"]) for r in mine),
                "grouping_f1": _mean(r["grouping"]["f"] for r in done),
                "task_f1": _mean(r["tasks"]["f"] for r in done),
                "sections_per_10": _mean(r["sections_per_10"] for r in done),
                "orphans": _mean(r["orphans"] for r in done),
                "fallback": _mean(r["fallback"] for r in done),
                "structured_unchanged": _mean(r["unchanged"] for r in done if "unchanged" in r),
                "p50": percentile(secs, 50),
                "p95": percentile(secs, 95),
            }
        )
    return result


def _fmt(value, spec: str = ".2f") -> str:
    return "-" if value is None else format(value, spec)


# -- running the fixtures


def run_case(text: str, gold: dict, url: str, model: str, mode: str, variant: str, ctx: int, budget: float) -> dict:
    """One note, one mode, a fresh labeller with an empty cache."""
    with tempfile.TemporaryDirectory() as data:
        labeller = Labeller(url, model, NUM_GPU, Path(data))
        start = time.monotonic()
        out, error = None, ""
        try:
            out = organise.organise_text(text, labeller, mode=mode, variant=variant, ctx=ctx, budget_s=budget)
        except organise.OrganiseError as why:
            error = f"OrganiseError: {why}"
        seconds = time.monotonic() - start
        return score(text, gold, out, error, seconds, list(getattr(labeller, "stats", [])))


def evaluate(args: argparse.Namespace) -> None:
    folders = sorted(p for p in FIXTURES.iterdir() if p.is_dir() and fnmatch(p.name, args.cases))
    modes = ["lines", "plan"] if args.mode == "both" else [args.mode]
    rows: list[dict] = []
    print(f"{'case':<14} {'mode':<5} {'var':<4} {'model':<14} {'ok':<3} {'grpF1':>6} {'taskF1':>6} {'secs':>7} fallback")
    for folder in folders:
        text = (folder / "in.md").read_text(encoding="utf-8")
        gold = json.loads((folder / "gold.json").read_text(encoding="utf-8"))
        for model in args.model:
            for mode in modes:
                for variant in args.variant if mode == "plan" else ["-"]:
                    ran = variant if mode == "plan" else "ids"
                    row = {"case": folder.name, "mode": mode, "variant": variant, "model": model}
                    row |= run_case(text, gold, args.url, model, mode, ran, args.ctx, args.budget)
                    rows.append(row)
                    ok = "ERR" if row["error"] else ("yes" if row["ok"] else "NO")
                    print(
                        f"{folder.name:<14} {mode:<5} {variant:<4} {model:<14} {ok:<3} "
                        f"{_fmt(row.get('grouping', {}).get('f')):>6} {_fmt(row.get('tasks', {}).get('f')):>6} "
                        f"{row['secs']:>7.1f} {_fmt(row['fallback'], '')}",
                        flush=True,
                    )
    summary = aggregate(rows)
    print(
        f"\n{'mode':<5} {'var':<4} {'model':<14} {'n':>3} {'ok':>5} {'grpF1':>6} {'taskF1':>6} "
        f"{'sec/10':>6} {'orph':>5} {'fallbk':>6} {'p50':>7} {'p95':>7}"
    )
    for a in summary:
        print(
            f"{a['mode']:<5} {a['variant']:<4} {a['model']:<14} {a['n']:>3} {_fmt(a['ok']):>5} "
            f"{_fmt(a['grouping_f1']):>6} {_fmt(a['task_f1']):>6} {_fmt(a['sections_per_10'], '.1f'):>6} "
            f"{_fmt(a['orphans'], '.1f'):>5} {_fmt(a['fallback']):>6} {_fmt(a['p50'], '.1f'):>7} "
            f"{_fmt(a['p95'], '.1f'):>7}"
        )
    if args.out:
        args.out.write_text(json.dumps({"runs": rows, "aggregate": summary}, indent=1) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notes", nargs="*", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", action="append", help="repeatable; default granite4.1:3b")
    parser.add_argument("--mode", choices=["lines", "plan", "both"], default="both")
    parser.add_argument("--variant", action="append", choices=["ids", "pos"], help="plan only; repeatable")
    parser.add_argument("--ctx", type=int, default=8192)
    parser.add_argument("--budget", type=float, default=600, help="seconds per note")
    parser.add_argument("--cases", help="glob over fixture folder names; runs the fixtures, not the examples")
    parser.add_argument("--out", type=Path, help="full results as JSON")
    parser.add_argument("--num-gpu", type=int, default=0, help="layers on the GPU; 0 is CPU only")
    args = parser.parse_args()
    global NUM_GPU
    NUM_GPU = args.num_gpu
    args.model = args.model or ["granite4.1:3b"]
    args.variant = args.variant or ["ids", "pos"]
    logging.basicConfig(level=logging.WARNING, format="  log: %(message)s")
    if args.cases:
        evaluate(args)
        return
    args.model = args.model[0]

    for folder in sorted(p for p in organise.EXAMPLES.iterdir() if p.is_dir()):
        text = (folder / "in.md").read_text(encoding="utf-8")
        agreed = (folder / "out.md").read_text(encoding="utf-8")
        out, seconds, why = run(text, args.url, args.model)
        if out is None:
            print(f"{folder.name}: LOCK FAILED ({why}) {seconds:.1f}s")
            continue
        lock = organise.organise_lock(body(text), body(out.text))
        again = organise.organise_text(out.text, None).text == out.text
        same = out.text == agreed
        print(f"{folder.name}: lock={lock} matches_agreed={same} idempotent={again} {seconds:.1f}s")
        want = dict(json.loads((folder / "labels.json").read_text(encoding="utf-8")))
        for line, label in asked(text, args.url, args.model).items():
            if want.get(line, "").casefold() != label.casefold():
                print(f"  label: {line[:40]!r} want {want.get(line)!r} got {label!r}")
        if not same:
            diff = difflib.unified_diff(
                agreed.splitlines(), out.text.splitlines(), "agreed", "model", lineterm="", n=0
            )
            print("\n".join(diff))
    for n, path in enumerate(args.notes, 1):
        text = path.read_text(encoding="utf-8")
        out, seconds, why = run(text, args.url, args.model)
        label = f"note {n} ({len(split_lines(text))} lines)"
        if out is None:
            print(f"{label}: LOCK FAILED {seconds:.1f}s")
            continue
        lock = organise.organise_lock(body(text), body(out.text))
        again = organise.organise_text(out.text, None).text == out.text
        print(
            f"{label}: lock={lock} changed={out.text != text} idempotent={again} "
            f"sections={len(out.sections)} todos={len(out.todos)} {seconds:.1f}s"
        )


if __name__ == "__main__":
    main()
