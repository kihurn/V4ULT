"""The timer routes, the same for agents (``/vault/v1``) and the dashboard (``/app/v1``)."""

from fastapi import APIRouter, Query
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict

from v4ult_hub.planner import Planner, PlannerError
from v4ult_hub.vault_api import GuardedRoute, _check_source

_MAX_SOURCE = 100


def check_source(source: str) -> None:
    """``source`` may be left out; given, it is held to the other agent routes' rules."""
    try:
        if len(source) > _MAX_SOURCE:
            raise ValueError("source is too long")
        _check_source(source)
    except ValueError:
        raise PlannerError(422, "invalid source") from None


class _Route(GuardedRoute):
    def classify(self, error: Exception) -> tuple[int, str]:
        status, detail = super().classify(error)
        return (422 if status == 400 else status), detail


# No length limits here: pydantic's refusal is a list, and these must answer with text.
class _Start(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str | None = None
    duration: str | None = None
    label: str = ""
    another: bool = False
    source: str = ""


class _Cancel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    which: str | None = None


class _Undo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    change: str


def router(planner: Planner, prefix: str, helper: bool) -> APIRouter:
    """``helper``: whether ``helper=1`` here marks the Windows helper as present."""
    api = APIRouter(prefix=prefix, route_class=_Route)

    # "async", so a held request takes no worker thread from the others.
    @api.get("/timers")
    async def timers(
        after: int | None = None, wait: float = 0, flag: str = Query("", alias="helper")
    ) -> dict:
        asks = helper and flag == "1"
        if asks:
            planner.helper_seen()  # before the wait, which can be most of the 30 s
        await planner.wait(after, wait)
        return await run_in_threadpool(planner.listing, asks)

    @api.post("/timers", status_code=201)
    def start(req: _Start) -> dict:
        check_source(req.source)
        return planner.start(**req.model_dump())

    @api.post("/timers/cancel")
    def cancel(req: _Cancel) -> dict:
        return planner.cancel(req.which)

    @api.post("/timers/{id}/dismiss", status_code=204)
    def dismiss(id: str) -> None:
        planner.dismiss(id)

    @api.post("/undo")
    def undo(req: _Undo) -> dict:
        return planner.undo(req.change)

    return api
