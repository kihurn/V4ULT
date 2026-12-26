"""The calendar's writes: what an event body holds, and the ICS that says so.

An update edits the event's own bytes line by line: what it does not change (alarms,
attendees, notes, properties nobody here knows) stays exactly as it was. Error texts are
fixed: they never repeat the event, its address or the server's answer.
"""

import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import icalendar
from pydantic import BaseModel, ConfigDict

from v4ult_hub.schedule import ZONE

_YEARS = range(1970, 2101)
_TITLE_MAX, _LOCATION_MAX, _CALENDAR_MAX = 500, 1000, 200


class CalendarError(Exception):
    """A refused or failed change, with the HTTP status and the fixed text to answer."""

    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


def changed_elsewhere() -> CalendarError:
    return CalendarError(409, "changed in Apple Calendar")


def repeating() -> CalendarError:
    return CalendarError(409, "repeating event")


class EventBody(BaseModel):
    """An event as the dashboard and the agents send it."""

    model_config = ConfigDict(extra="forbid")

    title: str
    start: str
    end: str | None = None
    all_day: bool = False
    location: str | None = None
    calendar: str | None = None


@dataclass(frozen=True)
class Draft:
    title: str
    start: date | datetime  # a date: all day
    end: date | datetime  # exclusive for dates
    location: str
    calendar: str | None


def _clean(value: str, limit: int, allowed: str = "") -> str:
    text = value.replace("\r\n", "\n").strip()
    bad = (c for c in text if unicodedata.category(c) in ("Cc", "Cs") and c not in allowed)
    if len(text) > limit or next(bad, None) is not None:
        raise CalendarError(422, "text is too long or holds control characters")
    return text


def _moment(value: str, all_day: bool) -> date | datetime:
    hint = "a date, 2026-12-31" if all_day else "a date and time, 2026-12-31T14:00"
    try:
        if all_day:
            found = date.fromisoformat(value)
        else:
            if len(value) <= len("2026-12-31"):
                raise ValueError("a date is not a time")
            found = datetime.fromisoformat(value)
            found = found.astimezone(ZONE) if found.tzinfo else found.replace(tzinfo=ZONE)
            found = found.replace(microsecond=0)
    except (ValueError, OverflowError):
        raise CalendarError(422, f"start and end must each be {hint}") from None
    if found.year not in _YEARS:
        raise CalendarError(422, "the year is out of range")
    return found


def draft(body: EventBody) -> Draft:
    title = _clean(body.title, _TITLE_MAX)
    if not title:
        raise CalendarError(422, "the title is empty")
    start = _moment(body.start, body.all_day)
    if body.end:
        end = _moment(body.end, body.all_day)
    else:
        end = start + (timedelta(days=1) if body.all_day else timedelta(hours=1))
    # A timed event may have no length, as one without an end has in the listing.
    if end < start or (body.all_day and end == start):
        raise CalendarError(422, "end must be after start (for all day, the day after the last)")
    location = _clean(body.location or "", _LOCATION_MAX, "\n\t")
    calendar = _clean(body.calendar or "", _CALENDAR_MAX) or None
    return Draft(title, start, end, location, calendar)


def is_repeating(parsed: icalendar.Calendar) -> bool:
    events = parsed.walk("VEVENT")
    return len(events) > 1 or any(
        name in event for event in events for name in ("RRULE", "RDATE", "EXRULE", "RECURRENCE-ID")
    )


def new_uid() -> str:
    return f"v4ult-{uuid.uuid4()}"


def new_event(uid: str, event: Draft, now: float) -> bytes:
    """A whole calendar object. Times are UTC, which needs no time zone definition."""
    calendar = icalendar.Calendar()
    calendar.add("VERSION", "2.0")
    calendar.add("PRODID", "-//V4ULT//hub//EN")
    part = icalendar.Event()
    part.add("UID", uid)
    part.add("DTSTAMP", datetime.fromtimestamp(now, UTC))
    part.add("SUMMARY", event.title)
    for name, value in (("DTSTART", event.start), ("DTEND", event.end)):
        if name == "DTEND" and event.end == event.start:
            continue  # DTEND must be later than DTSTART
        part.add(name, value.astimezone(UTC) if isinstance(value, datetime) else value)
    if event.location:
        part.add("LOCATION", event.location)
    calendar.add_component(part)
    return calendar.to_ical()


def _text_line(name: str, value: str) -> bytes:
    """One escaped and folded property."""
    part = icalendar.Event()
    part.add(name, value)
    return b"".join(part.to_ical().splitlines(keepends=True)[1:-1])


def _time_line(name: str, value: date | datetime, old) -> bytes:
    """``value`` in the zone of the property it replaces (``old``, or None), else in UTC."""
    if not isinstance(value, datetime):
        return f"{name};VALUE=DATE:{value:%Y%m%d}\r\n".encode()
    tzid = old.params.get("TZID") if old is not None else None
    zone = getattr(old.dt, "tzinfo", None) if tzid else None
    if zone is None or '"' in tzid:  # no zone, or one the library does not know
        return f"{name}:{value.astimezone(UTC):%Y%m%dT%H%M%SZ}\r\n".encode()
    if any(char in tzid for char in ";:,"):
        tzid = f'"{tzid}"'
    return f"{name};TZID={tzid}:{value.astimezone(zone):%Y%m%dT%H%M%S}\r\n".encode()


def _properties(data: bytes) -> list[tuple[str, bytes]]:
    """``(name, bytes)`` per logical line. The name is set only for a VEVENT's own lines."""
    lines: list[bytes] = []
    for raw in re.findall(rb"[^\n]*\n|[^\n]+\Z", data):
        if lines and raw[:1] in (b" ", b"\t"):
            lines[-1] += raw
        else:
            lines.append(raw)
    found, inside = [], []
    for line in lines:
        head = re.match(rb"[^;:\r\n]*", line)[0].decode("ascii", "replace").upper()
        value = line.partition(b":")[2].strip().decode("ascii", "replace").upper()
        if head == "END" and inside:
            inside.pop()
        own = inside and inside[-1] == "VEVENT" and head not in ("BEGIN", "END")
        name = head if own else ""
        if head == "END" and value == "VEVENT":
            name = "END"
        found.append((name, line))
        if head == "BEGIN":
            inside.append(value)
    return found


def edit_event(data: bytes, old, new: Draft) -> bytes:
    """``data`` with the title, times and location of ``new``.

    ``old`` is how the event reads now (an ``Occurrence``): only what differs is rewritten.
    """
    (part,) = icalendar.Calendar.from_ical(data).walk("VEVENT")
    replaced: dict[str, bytes] = {}  # property -> its new line; empty removes it
    if new.title != old.title:
        replaced["SUMMARY"] = _text_line("SUMMARY", new.title)
    if new.location != old.location:
        replaced["LOCATION"] = _text_line("LOCATION", new.location) if new.location else b""
        replaced["X-APPLE-STRUCTURED-LOCATION"] = b""  # the map pin of the old place
    all_day = not isinstance(new.start, datetime)
    was_all_day = not isinstance(old.start, datetime)
    start_changed = all_day != was_all_day or new.start != old.start
    end_changed = all_day != was_all_day or new.end != old.end
    # Both or neither: an end that is only implied would move with the start.
    if start_changed or end_changed:
        replaced["DTSTART"] = _time_line("DTSTART", new.start, part.get("DTSTART"))
        zone_of = part.get("DTEND") or part.get("DTSTART")
        line = b"" if new.end == new.start else _time_line("DTEND", new.end, zone_of)
        replaced["DTEND"], replaced["DURATION"] = line, b""
    if not replaced:
        return data
    newline = b"\r\n" if b"\r\n" in data else b"\n"
    out, written = [], set()
    for name, line in _properties(data):
        if name == "END":
            out += [
                value.replace(b"\r\n", newline)
                for key, value in replaced.items()
                if key not in written
            ]
        if name in replaced:
            if name not in written:
                out.append(replaced[name].replace(b"\r\n", newline))
            written.add(name)
        else:
            out.append(line)
    return b"".join(out)
