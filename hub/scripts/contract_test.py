"""Check a running hub against Kira's ``/v1`` contract. It writes test data.

Prints one PASS or FAIL line per check and exits 1 on any FAIL.
"""

import argparse
import os
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta
from typing import NamedTuple
from urllib.parse import quote, urlsplit

import httpx
from va_contracts.hub import (
    ENDPOINTS,
    HealthResponse,
    LexiconEntry,
    LexiconResponse,
    MemoryOp,
    NoteResponse,
    NoteType,
    ProfileResponse,
    SearchRequest,
    SearchResponse,
    WriteMemoryRequest,
    WriteMemoryResponse,
)
from va_contracts.session import SessionIngest, SessionIngestResponse, TurnRecord

from v4ult_hub.vault_layout import PROFILE

SOURCE = "contract-test"
_LIVE_PORT = 8765
_NOTE = PROFILE  # seeded by the hub, if search names no other note
_LEXICON_NOTE = (
    "NOTE the contract leaves the shape of POST /v1/lexicon undefined (no request or "
    "response model): sent entries, validated the reply as LexiconResponse"
)
_SOURCE_NOTE = (
    f"NOTE only memory facts carry source={SOURCE!r}: session ingest and lexicon rows take "
    "no source"
)


class Check(NamedTuple):
    name: str
    ok: bool
    detail: str = ""


def _requests() -> dict[str, tuple[type, dict | None]]:
    """Per route: the model of its answer, and the body to send."""
    fact = MemoryOp(
        op="upsert",
        type=NoteType.person,
        entity="Contract Test",
        fact="The contract test ran",
        source=SOURCE,
    )
    started = datetime(2026, 1, 1, 12, 0).astimezone()
    session = SessionIngest(
        session_id=SOURCE,
        started_at=started,
        ended_at=started + timedelta(minutes=1),
        turns=[TurnRecord(turn_id=1, role="user", text="contract test", t_start=0, t_end=1)],
        summary="A session written by the contract test.",
        facts=[fact],
    )
    search = SearchRequest(query="contract test", k=3, expand_links=True)
    lexicon = LexiconResponse(entries=[LexiconEntry(term=SOURCE)])
    memory = WriteMemoryRequest(ops=[fact])
    return {
        "search": (SearchResponse, search.model_dump(mode="json")),
        "note": (NoteResponse, None),
        "profile": (ProfileResponse, None),
        "lexicon_get": (LexiconResponse, None),
        "lexicon_add": (LexiconResponse, lexicon.model_dump(mode="json")),
        "memory": (WriteMemoryResponse, memory.model_dump(mode="json")),
        "session": (SessionIngestResponse, session.model_dump(mode="json")),
        "health": (HealthResponse, None),
    }


def _reason(error: Exception) -> str:
    """Why an answer failed, without quoting it: a real vault's text would be printed."""
    errors = getattr(error, "errors", None)
    if errors:  # pydantic
        return "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in errors()[:3])
    return f"{type(error).__name__}: {error}"


def _tokenless_health(client: httpx.Client, method: str, path: str) -> Check:
    """Health is the one open route: it must answer 200 with no ``Authorization``."""
    name = "health without token is 200"
    try:
        response = client.request(method, path)
        if response.status_code != 200:
            return Check(name, False, f"status {response.status_code}")
        HealthResponse.model_validate(response.json())
        return Check(name, True)
    except (httpx.HTTPError, ValueError) as error:
        return Check(name, False, _reason(error))


def run_checks(client: httpx.Client, token: str) -> Iterator[Check]:
    """Every contract route, then each again without a token: 401, except health.

    ``client`` has the hub as its base URL and sends no ``Authorization`` of its own.
    """
    requests = _requests()
    auth = {"Authorization": f"Bearer {token}"}
    note_path = _NOTE
    for route, spec in ENDPOINTS.items():
        method, template = spec.split(" ", 1)
        known = route in requests
        model, body = requests[route] if known else (None, None)
        path = template.replace("{note_path}", quote(note_path))
        if not known:
            yield Check(route, False, f"no check for the contract route {spec}")
        else:
            try:
                response = client.request(method, path, json=body, headers=auth)
                if not response.is_success:
                    yield Check(route, False, f"status {response.status_code}")
                else:
                    result = model.model_validate(response.json())
                    if route == "search" and result.hits:
                        note_path = result.hits[0].note_path
                    yield Check(route, True)
            except (httpx.HTTPError, ValueError) as error:
                yield Check(route, False, _reason(error))
        if route == "health":
            yield _tokenless_health(client, method, path)
            continue
        name = f"{route} without token is 401"
        try:
            status = client.request(method, path, json=body).status_code
            yield Check(name, status == 401, "" if status == 401 else f"status {status}")
        except httpx.HTTPError as error:
            yield Check(name, False, _reason(error))


def report(checks: Iterable[Check]) -> int:
    """Print the checks; 1 if any failed."""
    failed = total = 0
    for check in checks:
        total += 1
        failed += not check.ok
        detail = f": {check.detail}" if check.detail else ""
        print(f"{'PASS' if check.ok else 'FAIL'} {check.name}{detail}", flush=True)
    print(_LEXICON_NOTE)
    print(_SOURCE_NOTE)
    print(f"{total - failed}/{total} checks passed")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--url", default="http://10.10.10.2:8775")
    parser.add_argument("--token", help="default: $V4ULT_HUB_TOKEN, which stays out of history")
    parser.add_argument(
        "--allow-live", action="store_true", help=f"allow port {_LIVE_PORT}, the live hub"
    )
    args = parser.parse_args(argv)
    # Stripped: a stray newline would make the header illegal, and the error would quote it.
    token = (args.token or os.environ.get("V4ULT_HUB_TOKEN") or "").strip()
    if not token:
        parser.error("no token: set V4ULT_HUB_TOKEN or pass --token")
    try:
        url = urlsplit(args.url)
        port = url.port
    except ValueError as error:
        parser.error(f"bad --url: {error}")
    if url.scheme not in ("http", "https") or not url.hostname:
        parser.error("--url must be http://host:port")
    if port == _LIVE_PORT and not args.allow_live:
        parser.error(
            f"port {_LIVE_PORT} is the live hub and this test writes data: "
            "pass --allow-live to run it anyway"
        )
    # trust_env=False: a proxy from the environment must not see the token.
    with httpx.Client(base_url=args.url, timeout=30, trust_env=False) as client:
        return report(run_checks(client, token))


if __name__ == "__main__":
    raise SystemExit(main())
