"""Runs Organise against the real local model.

The repo's examples are compared with their agreed output; any other note given is only counted
(sections, to-dos), so nothing of it is printed. Run on the laptop, from the hub's environment,
with an empty label cache each time:

    uv run python scripts/organise_eval.py [--url URL] [--model NAME] [note.md ...]

Read-only: it never writes a note.
"""

import argparse
import difflib
import json
import logging
import tempfile
import time
from pathlib import Path

from v4ult_hub import organise
from v4ult_hub.format import body_start, split_lines
from v4ult_hub.labels import Labeller


def run(text: str, url: str, model: str) -> tuple[organise.Organised | None, float, str]:
    """The result, the seconds it took, and why there is none."""
    with tempfile.TemporaryDirectory() as data:
        labeller = Labeller(url, model, 0, Path(data))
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
        found = organise._ask(Labeller(url, model, 0, Path(data)), units)
        return {units[i].text: label for i, label in found.items()}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("notes", nargs="*", type=Path)
    parser.add_argument("--url", default="http://127.0.0.1:11434")
    parser.add_argument("--model", default="granite4.1:3b")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="  log: %(message)s")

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
