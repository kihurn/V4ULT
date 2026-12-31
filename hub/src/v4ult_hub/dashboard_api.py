"""The dashboard's ``/app/v1`` API, on its own listener. Not part of Kira's contract."""

import mimetypes
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from va_contracts.hub import SearchResponse

from v4ult_hub import attachments, calendar_api, planner_api, trash
from v4ult_hub import push as web_push
from v4ult_hub.api import invalid_request
from v4ult_hub.ask import MAX_VEC_DISTANCE, Answer, ask_notes
from v4ult_hub.cleanup import cleanup_router
from v4ult_hub.cloud import CloudPlanner, Hider
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_access import BodyLimitMiddleware, OwnerMiddleware
from v4ult_hub.dashboard_docs import DashboardDocs, VersionConflict
from v4ult_hub.dashboard_models import (
    AskBody,
    Conflict,
    DeleteBody,
    DocBody,
    DocMeta,
    MoveBody,
    PutBody,
    TickBody,
)
from v4ult_hub.format import format_router
from v4ult_hub.inbox import inbox_router
from v4ult_hub.labels import Labeller
from v4ult_hub.memory_map import MemoryMap, map_router
from v4ult_hub.organise import organise_router
from v4ult_hub.vault_api import GuardedRoute, run_search
from v4ult_hub.vault_models import VaultSearchRequest

_MAX_NOTE_BYTES = 5 * 1024 * 1024


class _Route(GuardedRoute):
    passes = (*GuardedRoute.passes, VersionConflict)  # answered with the current note

    def classify(self, error: Exception) -> tuple[int, str]:
        status, detail = super().classify(error)
        return (422 if status == 400 else status), detail


# Python 3.11 does not know it, and the wallpapers would be sent as text.
mimetypes.add_type("image/webp", ".webp")

# Checked on every launch, so a home-screen app finds a new build. Hashed assets never change.
_NO_CACHE = {"index.html", "sw.js", "registerSW.js", "manifest.webmanifest"}


class _Spa(StaticFiles):
    """The built front end: a path that is no file is one of the app's own screens."""

    async def get_response(self, path: str, scope):
        # ``path`` has this system's separators.
        parts = Path(path).parts
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as error:
            if error.status_code != 404 or parts[:1] == ("app",):
                raise
            response, parts = await super().get_response("index.html", scope), ()
        if parts[:1] == ("assets",):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        elif not parts or parts[-1] in _NO_CACHE:  # no parts: the app's root or one of its screens
            response.headers["Cache-Control"] = "no-cache"
        return response


def organiser_for(settings: HubSettings) -> Labeller | None:
    """A Labeller of its own for Organise, or None when Clean up's one will do."""
    url = settings.organise_url or settings.format_url
    model = settings.organise_model or settings.format_model
    gpu = (
        settings.format_num_gpu if settings.organise_num_gpu is None else settings.organise_num_gpu
    )
    key = settings.organise_key.get_secret_value() if settings.organise_key else None
    shared = (settings.format_url, settings.format_model, settings.format_num_gpu)
    if not key and (url, model, gpu) == shared:
        return None
    return Labeller(url, model, gpu, settings.data_dir, cache="organise-labels.json", key=key)


def cloud_for(settings: HubSettings) -> Callable[[], CloudPlanner] | None:
    """Makes the hosted model's client for one request, or None without a key."""
    key = settings.cloud_key.get_secret_value().strip() if settings.cloud_key else ""
    if not key:
        return None
    return lambda: CloudPlanner(
        settings.cloud_url,
        key,
        settings.cloud_model,
        Hider(settings.vault_path),  # read fresh: the vault's names change
        settings.data_dir,
    )


def _router(core: HubCore) -> APIRouter:
    docs = DashboardDocs(core.settings.vault_path, core.indexer, core.documents, core.indexer.now)
    api = APIRouter(prefix="/app/v1", route_class=_Route)

    @api.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    settings = core.settings
    api.include_router(format_router(_Route, core.labeller, core.cloud))
    organiser = core.organiser
    api.include_router(
        organise_router(
            _Route,
            organiser,
            mode="plan" if core.cloud else settings.organise_mode,
            ctx=settings.organise_ctx,
            budget_s=settings.organise_budget_s,
            cloud=core.cloud,
            cloud_budget_s=settings.cloud_budget_s,
        )
    )

    # Plain "def": the core blocks, so FastAPI runs these in its thread pool.
    @api.get("/access")
    def access(
        after: int = Query(0, ge=0, lt=2**63), limit: int = Query(100, ge=1, le=500)
    ) -> list[dict]:
        return core.access_log.since(after, limit)

    api.include_router(
        map_router(MemoryMap(core.store, core.access_log), lambda: core.planner.closing(), _Route)
    )

    @api.post("/search")
    def search(req: VaultSearchRequest) -> SearchResponse:
        return run_search(core, req, MAX_VEC_DISTANCE)

    @api.post("/ask")
    def ask(body: AskBody) -> Answer:
        return ask_notes(core, body.question.strip(), MAX_VEC_DISTANCE)

    @api.get("/documents")
    def list_documents() -> list[DocMeta]:
        return docs.list()

    @api.get("/documents/{path:path}")
    def read(path: str) -> DocBody:
        return docs.read(path)

    @api.put("/documents/{path:path}")
    def put(path: str, body: PutBody, response: Response) -> DocBody:
        # A chunked body declares no length for the middleware to judge.
        if len(body.text.encode()) > _MAX_NOTE_BYTES:
            raise HTTPException(413, "note too large")
        note, created = docs.save(path, body)
        if created:
            response.status_code = 201
        return note

    @api.post("/documents/{path:path}/move")
    def move(path: str, body: MoveBody) -> DocBody:
        return docs.move(path, body)

    @api.post("/documents/{path:path}/tick")
    def tick(path: str, body: TickBody) -> DocBody:
        return docs.tick(path, body)

    # POST, not DELETE: it carries a body.
    @api.post("/documents/{path:path}/delete")
    def delete(path: str, body: DeleteBody) -> None:
        docs.delete(path, body)

    api.include_router(cleanup_router(core.cleanup, _Route))
    api.include_router(inbox_router(core.inbox, _Route))
    vault = settings.vault_path
    api.include_router(attachments.router(_Route, vault, docs))
    api.include_router(trash.router(_Route, vault, docs, core.documents.check_writable))

    return api


def create_dashboard_app(
    core: HubCore, owner: str, static_dir: Path | None, push: web_push.Push | None = None
) -> FastAPI:
    # Starlette builds middleware on the first request: fail on a bad setting now.
    OwnerMiddleware(None, owner)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    uploads = {"/app/v1/attachments": attachments.MAX_BYTES}
    app.add_middleware(BodyLimitMiddleware, limit=_MAX_NOTE_BYTES, uploads=uploads)
    app.add_middleware(OwnerMiddleware, owner=owner)  # added last, so it runs first
    app.add_exception_handler(RequestValidationError, invalid_request)

    @app.exception_handler(VersionConflict)
    async def changed(_: Request, error: VersionConflict) -> JSONResponse:
        return JSONResponse(Conflict(current=error.current).model_dump(), 409)

    app.include_router(_router(core))
    app.include_router(web_push.router(push or web_push.Push.from_settings(core.settings)))
    app.include_router(calendar_api.router(core.calendar))
    app.include_router(planner_api.router(core.planner, "/app/v1", helper=False))
    if static_dir:  # last: a mount at "/" takes every path not routed above
        app.mount("/", _Spa(directory=static_dir, html=True))
    return app
