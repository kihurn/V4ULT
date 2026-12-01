"""Check which expected notes ``POST /v1/search`` brings back, with and without link expansion.

The question file is JSON lines: ``{"question": "...", "expected": ["Notes/A.md", ...]}``.
Questions about a real vault are private: keep that file outside the repository (see
``eval_example/`` for a synthetic one). Reads only: it changes nothing on the hub.
"""

import argparse
import json
import os
from dataclasses import dataclass
from pathlib import Path

import httpx
from va_contracts.hub import SearchRequest


@dataclass
class Score:
    recall: float  # share of the expected notes among the hits
    missed: list[str]
    notes: int  # distinct notes returned: what a gain in recall costs in noise


def read_questions(path: Path) -> list[dict]:
    questions = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
            expected = item["expected"]
            if not (item["question"].strip() and expected and isinstance(expected, list)):
                raise ValueError
        except (ValueError, KeyError, TypeError, AttributeError):
            raise SystemExit(
                f"{path}, line {number}: need a question and a list of expected paths"
            ) from None
        questions.append(item)
    if not questions:
        raise SystemExit(f"{path}: no questions")
    return questions


def run(
    client: httpx.Client, token: str, questions: list[dict], k: int, expand_links: bool
) -> list[Score]:
    headers = {"Authorization": f"Bearer {token}"}
    scores = []
    for item in questions:
        request = SearchRequest(query=item["question"], k=k, expand_links=expand_links)
        response = client.post("/v1/search", json=request.model_dump(mode="json"), headers=headers)
        response.raise_for_status()
        found = {hit["note_path"] for hit in response.json()["hits"]}
        missed = [path for path in item["expected"] if path not in found]
        scores.append(Score(1 - len(missed) / len(item["expected"]), missed, len(found)))
    return scores


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--url", default="http://127.0.0.1:8765")
    parser.add_argument("--k", type=int, nargs="+", default=[1, 3, 5])
    parser.add_argument("--quiet", action="store_true", help="print the totals only")
    args = parser.parse_args(argv)
    # The environment only: an argument would show in the process list.
    token = os.environ.get("V4ULT_HUB_TOKEN", "").strip()
    if not token:
        parser.error("no token: set V4ULT_HUB_TOKEN")
    questions = read_questions(args.questions)
    totals = []
    try:
        with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as client:
            for k in args.k:
                for expand in (False, True):
                    scores = run(client, token, questions, k, expand)
                    label = f"k={k} expand_links={'on ' if expand else 'off'}"
                    if not args.quiet:
                        for item, score in zip(questions, scores, strict=True):
                            print(f"{label} {score.recall:.2f} {item['question']}")
                            for path in score.missed:
                                print(f"    missed {path}")
                    recall = sum(s.recall for s in scores) / len(scores)
                    full = sum(not s.missed for s in scores)
                    notes = sum(s.notes for s in scores) / len(scores)
                    totals.append(
                        f"{label} recall={recall:.3f} complete={full}/{len(scores)} "
                        f"notes_per_question={notes:.1f}"
                    )
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        print(f"FAIL {type(error).__name__}: {error}")
        return 1
    print("\n".join(totals))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
