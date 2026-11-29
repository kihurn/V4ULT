"""Kira's ``/v1`` REST contract over ``HubCore``. Bodies are the contract's own models."""

import errno
import logging
from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import FastAPI, HTTPException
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

log = logging.getLogger(__name__)


@contextmanager
def _bad_request() -> Iterator[None]:
    """Per route, not app-wide: a ``ValueError`` elsewhere is a bug and should stay a 500."""
    try:
        yield
    except ValueError as error:
        log.warning("bad request: %r", error)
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
    if not token:  # the middleware is only built on the first request
        raise ValueError("the hub token must not be empty")
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(AccessMiddleware, allowed_clients=core.settings.allowed_clients, token=token)

    @app.exception_handler(RequestValidationError)
    async def invalid(_, error: RequestValidationError) -> JSONResponse:
        # The default echoes the input, and answers 500 if that holds a lone surrogate.
        detail = [{"type": e["type"], "msg": e["msg"]} for e in error.errors()]
        return JSONResponse({"detail": detail}, 422)

    # Plain "def": the core blocks, so FastAPI runs these in its thread pool.
    @app.post("/v1/search")
    def search(req: SearchRequest) -> SearchResponse:
        return core.search(req)

    @app.get("/v1/notes/{note_path:path}")
    def note(note_path: str) -> NoteResponse:
        with _bad_request(), _not_found():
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
        with _bad_request():
            core.add_lexicon(req.entries)
        return core.lexicon()

    @app.post("/v1/memory")
    def memory(req: WriteMemoryRequest) -> WriteMemoryResponse:
        with _bad_request():
            res = core.write_memory(req)
            res.model_dump_json()  # labels echo the request: fail here, not while sending
        return res

    @app.post("/v1/sessions", status_code=201)
    def session(req: SessionIngest) -> SessionIngestResponse:
        with _bad_request():
            return core.ingest(req)

    @app.get("/v1/health")
    def health() -> HealthResponse:
        return core.health()

    return app
