"""The dashboard's calendar routes. The agents' ones are in ``vault_api``."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, field_validator

from v4ult_hub.calendar import CATEGORIES, ICloudCalendar
from v4ult_hub.calendar_write import EventBody, draft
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

    @api.get("/calendars", dependencies=[Depends(configured)])
    def calendars() -> list[dict]:
        return calendar.calendars()

    @api.post("/events", status_code=201, dependencies=[Depends(configured)])
    def create(body: EventBody) -> dict:
        event = calendar.create(draft(body))
        # The user picked "Event" in the app, so a word like "exam" must not make it a deadline.
        return calendar.change(event["key"], category="event") or event

    @api.put("/events/{key}", dependencies=[Depends(configured)])
    def update(key: str, body: EventBody) -> dict:
        return calendar.update(key, draft(body))

    @api.delete("/events/{key}", status_code=204, dependencies=[Depends(configured)])
    def delete(key: str) -> None:
        calendar.delete(key)

    @api.get("/proposals")
    def proposals() -> list[dict]:
        return calendar.proposals.pending()

    @api.post("/proposals/{proposal}/accept", status_code=201, dependencies=[Depends(configured)])
    def accept(proposal: str, body: EventBody | None = None) -> dict:
        return calendar.proposals.accept(proposal, body)

    @api.delete("/proposals/{proposal}", status_code=204)
    def dismiss(proposal: str) -> None:
        calendar.proposals.dismiss(proposal)

    return api
