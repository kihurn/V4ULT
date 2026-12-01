"""The dashboard's calendar routes. The agents' one is in ``vault_api``."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, field_validator

from v4ult_hub.calendar import CATEGORIES, ICloudCalendar
from v4ult_hub.vault_api import GuardedRoute

# What an app from before there were two categories still sends.
_OLD = {"urgent": "deadline", "holiday": "event"}


class _Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    # "auto" drops the user's choice: the rules decide again.
    category: Literal[(*CATEGORIES, "auto", *_OLD)] | None = None
    notify: bool | Literal["auto"] | None = None
    completed: bool | None = None

    @field_validator("category")
    @classmethod
    def _today(cls, value: str | None) -> str | None:
        return _OLD.get(value, value)


def router(calendar: ICloudCalendar) -> APIRouter:
    def configured() -> None:
        if not calendar.enabled:
            raise HTTPException(503, "not configured")

    api = APIRouter(prefix="/app/v1/calendar", route_class=GuardedRoute)

    @api.get("")
    def listing(start: str | None = None, end: str | None = None) -> dict:
        return calendar.listing(start, end)

    @api.patch("/{key}", dependencies=[Depends(configured)])
    def change(key: str, body: _Change) -> dict:
        event = calendar.change(key, **body.model_dump())
        if event is None:
            raise HTTPException(404, "no such event")
        return event

    @api.post("/sync", status_code=202, dependencies=[Depends(configured)])
    def sync() -> None:
        calendar.wake()

    return api
