"""Score what agents get from the hub's memory tools: right fact, its rank, size and speed.

Questions are JSON lines: ``{"q": ..., "want": "<text the right hit contains>", "set": "tune"}``,
or ``{"q": ..., "none": true, "set": "hold"}`` for a question the vault cannot answer. The real
file is private: keep it outside the repository (see ``eval_example/memory.jsonl``).

Reads only, through MCP. Token from ``$V4ULT_HUB_TOKEN``. Example, on the laptop:
``uv run python scripts/bench_memory.py --questions ~/.local/share/v4ult-hub/eval/memory.jsonl``
"""

import argparse
import asyncio
import json
import os
import re
import statistics
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

NOTHING = "Nothing in the notes about that."
_DATE = re.compile(r", \d{4}-\d{2}-\d{2}(?=\)$)")  # in "(path, date)": not part of the fact


@dataclass
class Row:
    found: bool
    rank: int | None  # 1-based, of the first line containing ``want``
    chars: int  # raw tool result: what the agent pays for
    ms: float
    empty: bool  # the tool returned nothing


def read_questions(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def lines_of(tool: str, raw: str) -> list[str]:
    if tool == "recall":
        lines = [] if raw.strip() == NOTHING else raw.splitlines()
        return [_DATE.sub("", ln) for ln in lines if ln.strip()]
    return [hit["text"] for hit in json.loads(raw)["hits"]]


def score(question: dict, lines: list[str], took_ms: float, chars: int) -> Row:
    want = question.get("want", "").casefold()
    rank = next((i for i, ln in enumerate(lines, 1) if want and want in ln.casefold()), None)
    return Row(rank is not None, rank, chars, took_ms, not lines)


def _pct(part: int, whole: int) -> float:
    return round(100 * part / whole, 1) if whole else 0.0


def summary(rows: list[tuple[dict, Row]]) -> dict:
    answerable = [r for q, r in rows if not q.get("none")]
    unanswerable = [r for q, r in rows if q.get("none")]
    ms = sorted(r.ms for _, r in rows)
    return {
        "questions": len(rows),
        "first_pct": _pct(sum(r.rank == 1 for r in answerable), len(answerable)),
        "found_pct": _pct(sum(r.found for r in answerable), len(answerable)),
        "none_ok_pct": _pct(sum(r.empty for r in unanswerable), len(unanswerable)),
        "median_tokens": int(statistics.median(r.chars for _, r in rows)) // 4 if rows else 0,
        "p95_ms": ms[min(len(ms) - 1, int(0.95 * len(ms)))] if ms else 0.0,
    }


async def _run(url: str, token: str, tool: str, questions: list[dict]) -> list[tuple[dict, Row]]:
    import httpx2
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    client = httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=60)
    rows = []
    async with (
        streamable_http_client(url, http_client=client) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        for q in questions:
            args = {"question": q["q"]} if tool == "recall" else {"query": q["q"]}
            start = time.perf_counter()
            result = await session.call_tool(tool, {**args, "k": 5})
            took = (time.perf_counter() - start) * 1000
            raw = " ".join(getattr(c, "text", "") for c in result.content)
            rows.append((q, score(q, lines_of(tool, raw), took, len(raw))))
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--questions", type=Path, required=True)
    parser.add_argument("--tool", choices=["search_notes", "recall"], default="recall")
    parser.add_argument("--set", choices=["tune", "hold", "all"], default="all")
    parser.add_argument("--url", default="http://127.0.0.1:8766/mcp")
    args = parser.parse_args(argv)
    token = os.environ.get("V4ULT_HUB_TOKEN", "").strip()
    if not token:
        parser.error("no token: set V4ULT_HUB_TOKEN")
    questions = [q for q in read_questions(args.questions) if args.set in ("all", q["set"])]
    rows = asyncio.run(_run(args.url, token, args.tool, questions))
    for q, r in rows:
        mark = (
            ("ok  " if r.empty else "MISS")
            if q.get("none")
            else ("ok  " if r.rank == 1 else "MISS" if not r.found else f"r={r.rank} ")
        )
        print(f"{mark} {r.ms:6.0f}ms {r.chars:6d}ch | {q['q']}")
    print(
        json.dumps(
            {
                "tool": args.tool,
                "set": args.set,
                **summary(rows),
                "rows": [asdict(r) | {"q": q["q"]} for q, r in rows],
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
