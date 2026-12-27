"""Kira's ``/v1`` REST contract over ``HubCore``. Bodies are the contract's own models."""

import errno
import json
import logging
import re
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from va_contracts.hub import (
    HealthResponse,
    LexiconResponse,
    NoteResponse,
    ProfileResponse,
    SearchRequest,
    SearchResponse,
    WriteMemoryRequest,
    WriteMemoryResponse,
)
from va_contracts.session import SessionIngest, SessionIngestResponse

from v4ult_hub.access import AccessMiddleware
from v4ult_hub.core import HubCore
from v4ult_hub.planner_api import router as planner_router
from v4ult_hub.vault_api import router as vault_router

log = logging.getLogger(__name__)

_SURROGATE = re.compile("[\ud800-\udfff]")


async def _refuse_surrogates(request: Request) -> None:
    """400 for a lone surrogate anywhere in a JSON body: it would reach the vault as junk."""
    try:
        pending = [json.loads(await request.body())]
    except (ValueError, RecursionError):
        return  # not JSON: the body's own validation answers
    while pending:  # a loop, so deep nesting cannot overflow the stack
        value = pending.pop()
        if isinstance(value, dict):
            pending += [*value.keys(), *value.values()]
        elif isinstance(value, list):
            pending += value
        elif isinstance(value, str) and _SURROGATE.search(value):
            raise HTTPException(400, "request text holds a lone surrogate")


async def invalid_request(_, error: RequestValidationError) -> JSONResponse:
    # The default handler echoes the input back.
    detail = [{"type": e["type"], "msg": e["msg"]} for e in error.errors()]
    return JSONResponse({"detail": detail}, 422)


@contextmanager
def _bad_request(route: str) -> Iterator[None]:
    """Per route, not app-wide: a ``ValueError`` elsewhere is a bug and should stay a 500."""
    try:
        yield
    except ValueError as error:
        # The type only: an error's text or repr can hold the request's own.
        log.warning("bad request on %s: %s", route, type(error).__name__)
        # ascii(): the message may quote text that cannot be encoded.
        raise HTTPException(400, ascii(str(error))) from None


@contextmanager
def _not_found() -> Iterator[None]:
    try:
        yield
    except OSError as error:
        hidden = isinstance(error, (FileNotFoundError, PermissionError))
        if not hidden and error.errno != errno.ENAMETOOLONG:
            raise
        raise HTTPException(404, "no such note") from None


def create_app(core: HubCore, token: str) -> FastAPI:
    # Starlette builds middleware on the first request: fail on a bad setting now.
    AccessMiddleware(None, core.settings.allowed_clients, token)
    app = FastAPI(
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(_refuse_surrogates)],
    )
    app.add_middleware(AccessMiddleware, allowed_clients=core.settings.allowed_clients, token=token)

    app.add_exception_handler(RequestValidationError, invalid_request)

    # Plain "def": the core blocks, so FastAPI runs these in its thread pool.
    @app.post("/v1/search")
    def search(req: SearchRequest) -> SearchResponse:
        return core.search(req)

    @app.get("/v1/notes/{note_path:path}")
    def note(note_path: str) -> NoteResponse:
        with _bad_request("GET /v1/notes/{note_path}"), _not_found():
            return core.get_note(note_path)

    @app.get("/v1/profile")
    def profile() -> ProfileResponse:
        with _not_found():
            return core.profile()

    @app.get("/v1/lexicon")
    def lexicon_get() -> LexiconResponse:
        return core.lexicon()

    @app.post("/v1/lexicon")
    def lexicon_add(req: LexiconResponse) -> LexiconResponse:
        # The contract names no body for this route and has no field for pending terms:
        # take its one lexicon model both ways, and answer with what is written so far.
        with _bad_request("POST /v1/lexicon"):
            core.add_lexicon(req.entries)
        return core.lexicon()

    @app.post("/v1/memory")
    def memory(req: WriteMemoryRequest) -> WriteMemoryResponse:
        with _bad_request("POST /v1/memory"):
            return core.write_memory(req)

    @app.post("/v1/sessions", status_code=201)
    def session(req: SessionIngest) -> SessionIngestResponse:
        with _bad_request("POST /v1/sessions"):
            return core.ingest(req)

    @app.get("/v1/health")
    def health() -> HealthResponse:
        return core.health()

    app.include_router(vault_router(core))
    app.include_router(planner_router(core.planner, "/vault/v1", helper=True))
    return app
