"""Events agents propose: nothing reaches iCloud until the user accepts one.

State is ``<data_dir>/calendar_proposals.json``, like the memory inbox's file.
"""

import hashlib
import json
import logging
import os
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from v4ult_hub.calendar_write import CalendarError, Draft, EventBody, draft, new_uid
from v4ult_hub.lexicon import replace_file

_WAITING_MAX, _CALL_MAX = 200, 100
MESSAGE = "Proposed only: nothing is in the calendar until the user approves it in V4ULT."

log = logging.getLogger(__name__)


class Proposal(BaseModel):
    id: str
    received_at: str  # ISO 8601 with offset
    source: str
    uid: str  # of the event once accepted: a second try cannot make a second event
    event: EventBody


_FILE = TypeAdapter(list[Proposal])


def _normal(item: Draft, calendar: str | None) -> EventBody:
    """One way to write each event, so the same one proposed twice is one proposal."""
    all_day = not isinstance(item.start, datetime)
    return EventBody(
        title=item.title,
        start=item.start.isoformat(),
        end=item.end.isoformat(),
        all_day=all_day,
        location=item.location,
        calendar=calendar,
    )


class Proposals:
    def __init__(self, path: Path, calendar, clock: Callable[[], float]) -> None:
        self.path, self.calendar, self.clock = path, calendar, clock
        # Held through an accept, so two of one proposal cannot both write.
        self._lock = threading.Lock()

    def _load(self) -> list[Proposal]:
        try:
            return _FILE.validate_json(self.path.read_bytes())
        except FileNotFoundError:
            return []
        except ValueError:  # keep the bad bytes: starting empty must not overwrite them
            bad = self.path.with_name(f"{self.path.name}.corrupt-{int(self.clock())}")
            os.replace(self.path, bad)
            log.error("the calendar proposals file is unreadable; moved aside")
            return []

    def _save(self, items: list[Proposal]) -> None:
        replace_file(self.path, _FILE.dump_json(items))

    def _check_on(self) -> None:
        if not self.calendar.enabled:
            raise CalendarError(503, "not configured")

    def stage(self, events: list[EventBody], source: str) -> dict:
        """All of them, or none: ``CalendarError`` names the first that is wrong."""
        self._check_on()
        if not events or len(events) > _CALL_MAX:
            raise CalendarError(422, f"send 1 to {_CALL_MAX} events")
        fresh = []
        for number, body in enumerate(events, 1):
            try:
                item = draft(body)
            except CalendarError as error:
                raise CalendarError(error.status, f"event {number}: {error.detail}") from None
            calendar = item.calendar
            if calendar and self.calendar.calendars():  # unknown before the first sync
                calendar = self.calendar.writable_name(calendar)  # unknown: the default
            fresh.append(_normal(item, calendar))
        now = datetime.fromtimestamp(self.clock()).astimezone().isoformat()
        with self._lock:
            items = self._load()
            have = {p.id for p in items}
            ids, duplicates = [], []
            for event in fresh:
                # Without the calendar: naming the default does not make it another event.
                key = json.dumps(event.model_dump(exclude={"calendar"}), sort_keys=True).encode()
                found = hashlib.sha256(key).hexdigest()[:16]
                ids.append(found)
                if self.calendar.exists(event.title, event.start):
                    duplicates.append(event.title)
                if found not in have:
                    have.add(found)
                    items.append(
                        Proposal(
                            id=found,
                            received_at=now,
                            source=source,
                            uid=new_uid(),
                            event=event,
                        )
                    )
            if len(items) > _WAITING_MAX:
                raise CalendarError(
                    429,  # 409 is for an event that repeats or changed
                    f"{_WAITING_MAX} proposals are waiting: the user must accept or "
                    "dismiss some in V4ULT first",
                )
            self._save(items)
        return {"staged": ids, "duplicates": duplicates, "message": MESSAGE}

    def pending(self) -> list[dict]:
        with self._lock:
            items = self._load()
        return [
            p.event.model_dump()
            | {
                "id": p.id,
                "calendar": p.event.calendar or self.calendar.writable_name(None) or "",
                "source": p.source,
                "received_at": p.received_at,
                "duplicate": self.calendar.enabled
                and self.calendar.exists(p.event.title, p.event.start),
            }
            for p in items
        ]

    def accept(self, proposal: str, edited: EventBody | None = None) -> dict:
        """The new event. The proposal stays if it could not be written."""
        self._check_on()
        with self._lock:
            items = self._load()
            found = next((p for p in items if p.id == proposal), None)
            if found is None:
                raise CalendarError(404, "no such proposal")
            item = draft(edited or found.event)
            event = self.calendar.create(item, uid=found.uid, edited=edited is not None)
            self._save([p for p in items if p.id != proposal])
        return event

    def dismiss(self, proposal: str) -> None:
        with self._lock:
            items = self._load()
            if all(p.id != proposal for p in items):
                raise CalendarError(404, "no such proposal")
            self._save([p for p in items if p.id != proposal])
