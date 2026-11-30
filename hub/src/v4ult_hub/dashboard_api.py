"""The dashboard's ``/app/v1`` API, on its own listener. Not part of Kira's contract."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError

from v4ult_hub.api import invalid_request
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_access import OwnerMiddleware


def create_dashboard_app(core: HubCore, owner: str, static_dir: Path | None) -> FastAPI:
    # Starlette builds middleware on the first request: fail on a bad setting now.
    OwnerMiddleware(None, owner)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(OwnerMiddleware, owner=owner)
    app.add_exception_handler(RequestValidationError, invalid_request)

    @app.get("/app/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    return app
