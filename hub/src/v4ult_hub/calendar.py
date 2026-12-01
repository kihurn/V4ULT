"""iCloud Calendar, read only: the sync, what the user chose per event, the nags and the routes.

State is ``<data_dir>/calendar.sqlite``. The events come back with the next sync; the
categories, switches and completions cannot be rebuilt. Log lines and the ``error`` the API
shows are fixed text and exception types: an error's own text can hold the account's
address or the server's answer.
"""

import hashlib
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import icalendar
import recurring_ical_events
from caldav.lib.error import AuthorizationError

log = logging.getLogger(__name__)

# Asia/Kuala_Lumpur has no daylight saving, and Windows has no zone database.
_ZONE = timezone(timedelta(hours=8))
_PAST = timedelta(days=30)
_AHEAD = timedelta(days=90)
_MOST = 500  # occurrences of one calendar object in the window; past that it is nonsense

CATEGORIES = ("holiday", "event", "deadline", "urgent")
_NAGGING = ("deadline", "urgent")
_DEADLINE = re.compile(
    r"\b(due|deadline|submit|submission|assignment|quiz|test|exam|midterm|final|project|report)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Found:
    """One calendar as fetched. ``objects`` is None if it could not be read."""

    id: str
    name: str
    objects: list[str] | None


# The calendars of the account, with the events between two times.
Fetch = Callable[[datetime, datetime], list[Found]]


@dataclass(frozen=True)
class Occurrence:
    uid: str
    start: date | datetime  # a date: an all-day event
    end: date | datetime  # exclusive for dates
    title: str
    location: str


def category_of(title: str, calendar: str) -> str:
    """The first rule that matches."""
    if "holiday" in calendar.casefold():
        return "holiday"
    text = title.strip()
    if "urgent" in text.casefold() or text.startswith("!") or text.endswith("!"):
        return "urgent"
    return "deadline" if _DEADLINE.search(text) else "event"


def _local(value: date | datetime) -> date | datetime:
    """A time in Kuala Lumpur, where a time without a zone already is; a date as it is."""
    if not isinstance(value, datetime):
        return value
    return value.astimezone(_ZONE) if value.tzinfo else value.replace(tzinfo=_ZONE)


def _instant(value: date | datetime) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime(value.year, value.month, value.day, tzinfo=_ZONE)


def occurrences(text: str, start: datetime, end: datetime) -> list[Occurrence]:
    """Every occurrence between ``start`` and ``end``, recurring events expanded.

    ``ValueError`` (or whatever the parser raises) for an object that cannot be read.
    """
    found = []
    parsed = icalendar.Calendar.from_ical(text)
    for part in parsed.walk("VEVENT"):
        # Expanding these takes minutes before the count below could stop it.
        if {"SECONDLY", "MINUTELY"} & set(part.get("RRULE", {}).get("FREQ", [])):
            raise ValueError("repeats too often")
    events = recurring_ical_events.of(parsed)
    for number, event in enumerate(events.after(start)):
        begins = _local(event["DTSTART"].dt)
        if _instant(begins) >= end:
            break
        if number >= _MOST:
            raise ValueError("too many occurrences")
        if str(event.get("STATUS", "")).upper() == "CANCELLED":
            continue
        if "DTEND" in event:
            ends = _local(event["DTEND"].dt)
        elif "DURATION" in event:
            ends = begins + event["DURATION"].dt
        else:
            ends = begins if isinstance(begins, datetime) else begins + timedelta(days=1)
        title = str(event.get("SUMMARY", "")).strip()
        # An event without a UID is against the standard; its title and time stand in.
        uid = str(event.get("UID") or f"{title}\n{begins.isoformat()}")
        found.append(Occurrence(uid, begins, ends, title, str(event.get("LOCATION", "")).strip()))
    return found


def _key(uid: str, start: str) -> str:
    return hashlib.sha256(f"{uid}\n{start}".encode("utf-8", "surrogateescape")).hexdigest()[:32]


def _text(value: date | datetime) -> str:
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else str(value)


def _bound(value: str | None, *, end: bool) -> float | None:
    """A ``start``/``end`` filter: a date or a date-time. A date as ``end`` includes its day."""
    if not value:
        return None
    if len(value) == len("2026-12-01"):
        day = date.fromisoformat(value) + timedelta(days=1 if end else 0)
        return _instant(day).timestamp()
    # A "+" before the offset arrives from a query string as a space.
    return _local(datetime.fromisoformat(value.replace(" ", "+"))).timestamp()


_SCHEMA = """
CREATE TABLE IF NOT EXISTS events(
    key TEXT PRIMARY KEY, uid TEXT, source TEXT, calendar TEXT, title TEXT, location TEXT,
    start TEXT, "end" TEXT, starts REAL, ends REAL, all_day INTEGER);
CREATE TABLE IF NOT EXISTS overrides(uid TEXT PRIMARY KEY, category TEXT, notify INTEGER);
CREATE TABLE IF NOT EXISTS completed(key TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
"""

_SELECT = """
SELECT e.key, e.uid, e.title, e.start, e."end", e.all_day, e.location, e.calendar,
       e.starts, e.ends, o.category, o.notify, c.key IS NOT NULL AS completed
FROM events e
LEFT JOIN overrides o ON o.uid = e.uid
LEFT JOIN completed c ON c.key = e.key
"""

_SHOWN = ("key", "uid", "title", "start", "end", "all_day", "location", "calendar")


def _event(row: sqlite3.Row) -> dict:
    """A stored row as the API shows it, with the rules and the user's choices applied."""
    category = row["category"] or category_of(row["title"], row["calendar"])
    nagging = category in _NAGGING
    notify = nagging if row["notify"] is None else bool(row["notify"])
    return {name: row[name] for name in _SHOWN} | {
        "all_day": bool(row["all_day"]),
        "category": category,
        "notify": notify,
        "nag": nagging and notify,
        "completed": bool(row["completed"]),
    }


class ICloudCalendar:
    """Without ``fetch`` it is switched off: it holds nothing and opens no file."""

    def __init__(
        self, db_path: Path, fetch: Fetch | None, clock: Callable[[], float] = time.time
    ) -> None:
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.RLock()  # the sync, the scheduler and the requests share it
        self._syncing = threading.Lock()
        self._db = None
        if fetch is None:
            return
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    @property
    def enabled(self) -> bool:
        return self._db is not None

    def _rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def _note(self, key: str, value: str | None) -> None:
        self._db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, value))

    # -- syncing

    def sync(self) -> None:
        """Fetch and store. A failure is recorded and leaves the stored events alone."""
        if not self.enabled:
            return
        with self._syncing:
            try:
                self._sync()
            except Exception as error:  # noqa: BLE001 - it is shown, and tried again
                log.warning("calendar sync failed: %s", type(error).__name__)
                if isinstance(error, AuthorizationError):
                    text = "sign-in failed: check the Apple ID and the app-specific password"
                else:
                    text = f"sync failed ({type(error).__name__})"
                self._failed(text)

    def _failed(self, text: str) -> None:
        with self._lock, self._db:
            self._note("error", text)

    def _sync(self) -> None:
        now = datetime.fromtimestamp(self._clock(), _ZONE)
        start, end = now - _PAST, now + _AHEAD
        calendars = self._fetch(start, end)
        if not calendars:  # an account always has one: the answer is wrong, not empty
            self._failed("sync failed: no calendars found")
            return
        rows: dict[str, tuple] = {}
        unread, bad = [], 0
        # In a fixed order, so an event in two calendars always shows under the same one.
        for calendar in sorted(calendars, key=lambda c: (c.name, c.id)):
            if calendar.objects is None:
                unread.append(calendar.id)
                continue
            for text in calendar.objects:
                try:
                    found = occurrences(text, start, end)
                except Exception as error:  # noqa: BLE001 - one event must not stop the rest
                    log.warning("calendar event not read: %s", type(error).__name__)
                    bad += 1
                    continue
                for item in found:
                    begins = _text(item.start)
                    key = _key(item.uid, begins)
                    rows.setdefault(
                        key,
                        (
                            key,
                            item.uid,
                            calendar.id,
                            calendar.name,
                            item.title,
                            item.location,
                            begins,
                            _text(item.end),
                            _instant(item.start).timestamp(),
                            _instant(item.end).timestamp(),
                            not isinstance(item.start, datetime),
                        ),
                    )
        problems = []
        if unread:
            problems.append(f"{len(unread)} calendar(s)")
        if bad:
            problems.append(f"{bad} event(s)")
        error = f"sync incomplete: {' and '.join(problems)} could not be read" if problems else None
        with self._lock, self._db:
            keep = ",".join("?" * len(unread))
            self._db.execute(f"DELETE FROM events WHERE source NOT IN ({keep})", unread)
            self._db.executemany(
                "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows.values()
            )
            self._note("synced_at", _text(now))
            self._note("error", error)

    # -- reading and changing

    def listing(
        self, start: str | None = None, end: str | None = None, category: str | None = None
    ) -> dict:
        """Events overlapping the range. ``ValueError`` for a bad date or category."""
        after, before = _bound(start, end=False), _bound(end, end=True)
        if category and category not in CATEGORIES:
            raise ValueError("no such category")
        if not self.enabled:
            return {"synced_at": None, "error": "not configured", "events": []}
        with self._lock:
            meta = dict(self._rows("SELECT key, value FROM meta"))
            rows = self._rows(_SELECT + " ORDER BY e.starts, e.title, e.key")
        events = []
        for row in rows:
            if before is not None and row["starts"] >= before:
                continue
            # An event without a length is in the range that holds its start.
            if after is not None and not (row["ends"] > after or row["starts"] >= after):
                continue
            event = _event(row)
            if not category or event["category"] == category:
                events.append(event)
        return {"synced_at": meta.get("synced_at"), "error": meta.get("error"), "events": events}

    def change(
        self,
        key: str,
        category: str | None = None,
        notify: bool | None = None,
        completed: bool | None = None,
    ) -> dict | None:
        """The changed event, or None if there is no such event.

        ``category`` and ``notify`` hold for every occurrence, ``completed`` for this one.
        """
        if not self.enabled:
            return None
        with self._lock:
            rows = self._rows(_SELECT + " WHERE e.key = ?", (key,))
            if not rows:
                return None
            with self._db:
                if category is not None or notify is not None:
                    self._db.execute(
                        "INSERT INTO overrides VALUES (?,?,?) ON CONFLICT(uid) DO UPDATE SET "
                        "category = coalesce(excluded.category, category), "
                        "notify = coalesce(excluded.notify, notify)",
                        (rows[0]["uid"], category, notify),
                    )
                if completed:
                    self._db.execute("INSERT OR IGNORE INTO completed VALUES (?)", (key,))
                elif completed is not None:
                    self._db.execute("DELETE FROM completed WHERE key = ?", (key,))
            return _event(self._rows(_SELECT + " WHERE e.key = ?", (key,))[0])

    # -- nags

    def due(self, now: float):
        return iter(())
