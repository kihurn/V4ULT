"""The hub's own ``/vault/v1`` document API.

Error bodies and log lines are fixed text: they never repeat anything from the request.
"""

import errno
import logging
import time
import traceback
import unicodedata
from dataclasses import asdict

from fastapi import APIRouter, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException
from va_contracts.hub import SearchHit, SearchResponse, validate_note_path

from v4ult_hub.calendar_write import CalendarError, EventBody
from v4ult_hub.core import HubCore
from v4ult_hub.search import Scorer, related_notes, search_core
from v4ult_hub.vault_models import (
    DocumentAppend,
    DocumentCheck,
    DocumentCreate,
    DocumentList,
    DocumentResponse,
    RelatedResponse,
    VaultSearchRequest,
    WriteResult,
)

log = logging.getLogger(__name__)

# First match wins, so the ``OSError`` subclasses come before anything wider.
_ERRORS = (
    ((ValueError, RecursionError), 400, "invalid request"),
    (FileExistsError, 409, "already exists"),
    (PermissionError, 403, "not allowed there"),
    ((FileNotFoundError, NotADirectoryError), 404, "no such note"),
)


def _classify(error: Exception) -> tuple[int, str]:
    if isinstance(error, CalendarError):
        return error.status, error.detail
    for kinds, status, detail in _ERRORS:
        if isinstance(error, kinds):
            return status, detail
    if isinstance(error, OSError) and error.errno == errno.ENAMETOOLONG:
        return 404, "no such note"
    return 503, "the hub could not complete the request"


class CalendarProposals(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[EventBody]
    source: str = Field(min_length=1, max_length=100)


def _check_source(source: str) -> None:
    """``source`` goes into the note and the Changelog. U+FFFD marks bytes that were not UTF-8.

    Format characters (``Cf``) are invisible, and the bidi ones reorder the line.
    """
    if any(char == "\ufffd" or unicodedata.category(char) in ("Cc", "Cf") for char in source):
        raise ValueError("source holds a control, format or replacement character")


class GuardedRoute(APIRoute):
    """Turns every failure into a status with a fixed body: never a 500."""

    # Starlette's HTTPException: FastAPI's own is a subclass of it.
    passes: tuple[type[Exception], ...] = (HTTPException, RequestValidationError)

    def classify(self, error: Exception) -> tuple[int, str]:
        return _classify(error)

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def guarded(request: Request):
            try:
                return await handle(request)
            except self.passes:
                raise
            except Exception as error:  # noqa: BLE001 - the last stop before a 500
                status, detail = self.classify(error)
                # The route template, the type and (for our faults) the code locations:
                # an error's text, and the real path, can hold the request's own.
                where = ""
                if status >= 500:
                    frames = traceback.extract_tb(error.__traceback__)
                    where = " at " + " < ".join(f"{f.filename}:{f.lineno}" for f in frames[::-1])
                log.log(
                    logging.ERROR if status >= 500 else logging.WARNING,
                    "%s %s refused: %s%s",
                    request.method,
                    self.path,
                    type(error).__name__,
                    where,
                )
                return JSONResponse({"detail": detail}, status)

        return guarded


def run_search(
    core: HubCore,
    req: VaultSearchRequest,
    max_distance: float | None = None,
    reranker: Scorer | None = None,
) -> SearchResponse:
    """Full chunk text; re-ranked when given a re-ranker, never cut."""
    start = time.perf_counter()
    hits = search_core(
        core.store,
        core.embedder,
        req.query,
        req.k,
        req.types,
        req.folder,
        req.expand_links,
        max_distance,
        reranker=reranker,
    )
    took_ms = (time.perf_counter() - start) * 1000
    return SearchResponse(hits=[SearchHit(**asdict(hit)) for hit in hits], took_ms=took_ms)


def router(core: HubCore) -> APIRouter:
    api = APIRouter(prefix="/vault/v1", route_class=GuardedRoute)

    # Plain "def": the core blocks, so FastAPI runs these in its thread pool.
    @api.post("/search")
    def search(req: VaultSearchRequest) -> SearchResponse:
        return run_search(core, req, reranker=core.reranker)

    # A query parameter: a path in the URL would swallow any route added after it.
    @api.get("/related")
    def related(path: str) -> RelatedResponse:
        return related_notes(core.store, path)

    @api.get("/calendar")
    def calendar(
        start: str | None = None, end: str | None = None, category: str | None = None
    ) -> dict:
        return core.calendar.listing(start, end, category)

    # Agents only propose: no route here changes the calendar.
    @api.post("/calendar/proposals")
    def propose(req: CalendarProposals) -> dict:
        _check_source(req.source)
        return core.calendar.proposals.stage(req.events, req.source)

    @api.get("/documents")
    def list_documents(
        folder: str | None = None,
        type: str | None = None,
        since: str | None = None,
        until: str | None = None,
        limit: int = 50,
    ) -> DocumentList:
        return core.documents.list(folder, type, since, until, limit)

    @api.get("/documents/{path:path}")
    def read(path: str) -> DocumentResponse:
        return core.documents.read(validate_note_path(path))

    @api.post("/documents", status_code=201)
    def create(req: DocumentCreate) -> WriteResult:
        _check_source(req.source)
        return core.documents.create(req)

    @api.post("/documents/{path:path}/append")
    def append(path: str, req: DocumentAppend) -> WriteResult:
        _check_source(req.source)
        return core.documents.append(validate_note_path(path), req)

    @api.post("/documents/{path:path}/check")
    def check(path: str, req: DocumentCheck) -> WriteResult:
        _check_source(req.source)
        return core.documents.check(validate_note_path(path), req)

    @api.delete("/documents/{path:path}")
    def delete(path: str, source: str) -> WriteResult:
        _check_source(source)
        return core.documents.delete(validate_note_path(path), source)

    return api
