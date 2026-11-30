"""Time ``POST /v1/search`` against a running hub, as its client sees it.

Prints p50, p95 and p99 in ms and exits 1 if p95 is 50 ms or more.
"""

import argparse
import os
import random
import statistics
from time import perf_counter

import httpx
from gen_vault import ENTITIES, ITEMS, PHRASES, PLACES, THINGS, TIMES, TOPICS
from va_contracts.hub import SearchRequest

_BUDGET_MS = 50.0
_NAMES = [name for _, pool in ENTITIES.values() for name in pool]
_TYPES = [kind for kind, _ in ENTITIES.values()] + ["session"]


def percentiles(samples: list[float]) -> tuple[float, float, float]:
    """p50, p95 and p99, interpolating linearly between the closest samples."""
    if len(samples) == 1:
        return samples[0], samples[0], samples[0]
    cuts = statistics.quantiles(samples, n=100, method="inclusive")
    return cuts[49], cuts[94], cuts[98]


def make_queries(count: int, seed: int) -> list[SearchRequest]:
    """Names and phrases from the synthetic vault; every fourth filtered by type, and so on."""
    rng = random.Random(seed)
    queries = []
    for i in range(count):
        if rng.random() < 0.5:
            text = rng.choice((*_NAMES, *PLACES, *TOPICS))
        else:
            text = f"{rng.choice(PHRASES)} {rng.choice((*THINGS, *ITEMS))} {rng.choice(TIMES)}"
        types = rng.sample(_TYPES, rng.randint(1, 2)) if i % 4 in (1, 3) else None
        queries.append(SearchRequest(query=text, types=types, expand_links=i % 4 in (2, 3)))
    return queries


def measure(
    client: httpx.Client, token: str, queries: list[SearchRequest], warmup: int
) -> list[float]:
    """Wall-clock ms of each query after the first ``warmup``. Raises on a refused one."""
    headers = {"Authorization": f"Bearer {token}"}
    samples = []
    for number, query in enumerate(queries):
        body = query.model_dump(mode="json")
        start = perf_counter()
        response = client.post("/v1/search", json=body, headers=headers)
        elapsed = (perf_counter() - start) * 1000
        response.raise_for_status()
        if number >= warmup:
            samples.append(elapsed)
    return samples


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--url", default="http://10.10.10.2:8775")
    parser.add_argument("--token", help="default: $V4ULT_HUB_TOKEN, which stays out of history")
    parser.add_argument("--queries", type=int, default=200, help="timed queries")
    parser.add_argument("--warmup", type=int, default=20, help="untimed queries before them")
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args(argv)
    # Stripped: a stray newline would make the header illegal, and the error would quote it.
    token = (args.token or os.environ.get("V4ULT_HUB_TOKEN") or "").strip()
    if not token:
        parser.error("no token: set V4ULT_HUB_TOKEN or pass --token")
    if args.queries < 1 or args.warmup < 0:
        parser.error("--queries must be at least 1 and --warmup at least 0")
    queries = make_queries(args.warmup + args.queries, args.seed)
    try:
        # One client, so one kept-alive connection. No proxy from the environment.
        with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as client:
            samples = measure(client, token, queries, args.warmup)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        print(f"FAIL {type(error).__name__}: {error}")
        return 1
    p50, p95, p99 = percentiles(samples)
    print(f"n={len(samples)} p50={p50:.2f} ms p95={p95:.2f} ms p99={p99:.2f} ms")
    if p95 >= _BUDGET_MS:
        print(f"FAIL p95 is not under {_BUDGET_MS:g} ms")
        return 1
    print(f"PASS p95 is under {_BUDGET_MS:g} ms")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
