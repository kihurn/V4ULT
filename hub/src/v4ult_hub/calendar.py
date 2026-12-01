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
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

import caldav
import icalendar
import recurring_ical_events
import requests
from caldav.lib.error import AuthorizationError

from v4ult_hub.config import HubSettings

log = logging.getLogger(__name__)
# Its own lines can quote the account's address, URLs and event data.
logging.getLogger("caldav").setLevel(logging.CRITICAL + 1)

_URL = "https://caldav.icloud.com/"
# iCloud moves an account to a numbered host such as p01-caldav.icloud.com.
_HOST = re.compile(r"([a-z0-9-]+\.)*icloud\.com")
_READS = ("GET", "OPTIONS", "PROPFIND", "REPORT")
_TIMEOUT_S = 30
_EVERY_S = 15 * 60.0
# After a refused sign-in the wait doubles up to this: repeats can lock the Apple ID.
_SLOWEST_S = 6 * 3600.0
_AGAIN_S = 60.0  # a sync asked for sooner after the last try is ignored

# Asia/Kuala_Lumpur has no daylight saving, and Windows has no zone database.
_ZONE = timezone(timedelta(hours=8))
_PAST = timedelta(days=30)
_AHEAD = timedelta(days=90)
_MOST = 3000  # occurrences of one calendar object in the window; past that it is nonsense

_HOUR = 3600.0
# A deadline's nags: a day before it is due, then every two hours from twelve hours before
# until three days after it is overdue.
_FIRST_NAG, _STEADY, _EVERY_NAG = -24 * _HOUR, -12 * _HOUR, 2 * _HOUR
_LAST_NAG = 72 * _HOUR
_QUIET_FROM, _QUIET_TO = 23, 8  # Kuala Lumpur hours without nags
_EARLY = 30 * 60  # how long before an event its push goes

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


class _AppleReadOnly(requests.Session):
    """The password goes with every request: reads only, to iCloud only, over https only."""

    def request(self, method, url, *args, **kwargs):
        parts = urlparse(str(url))
        host = parts.hostname or ""
        if not (
            method.upper() in _READS
            and parts.scheme == "https"
            # Nothing but the name and the https port: no user, no backslash.
            and parts.netloc.lower() in (host, f"{host}:443")
            and _HOST.fullmatch(host)
        ):
            raise ValueError("not a read from iCloud")
        kwargs["allow_redirects"] = False  # the library would follow without asking here
        return super().request(method, url, *args, **kwargs)


def icloud_fetch(user: str, password: str) -> Fetch:
    """The account's event calendars over CalDAV."""

    def fetch(start: datetime, end: datetime) -> list[Found]:
        with caldav.DAVClient(
            url=_URL,
            username=user,
            password=password,
            auth_type="basic",
            features="icloud",
            enable_rfc6764=False,  # no looking the server up in DNS
            timeout=_TIMEOUT_S,
        ) as client:
            client.session = _AppleReadOnly()
            found = []
            for calendar in client.principal().get_calendars():
                source, name = str(calendar.url.path), ""
                try:
                    name = str(calendar.get_display_name() or "")
                    if "VEVENT" not in calendar.get_supported_components():
                        continue  # a list of iOS reminders
                    # Unfiltered: the expansion and the range check are this module's.
                    hits = calendar.search(start=start, end=end, event=True, post_filter=False)
                    objects = [hit.data for hit in hits]
                except Exception as error:  # noqa: BLE001 - the others still sync
                    log.warning("calendar not read: %s", type(error).__name__)
                    objects = None
                found.append(Found(source, name, objects))
            return found

    return fetch


class _TooOften(ValueError):
    """An event that repeats hourly or more often: too slow to expand, and not a plan."""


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
        # Expanding these can take minutes before the count below could stop it.
        if {"SECONDLY", "MINUTELY", "HOURLY"} & set(part.get("RRULE", {}).get("FREQ", [])):
            raise _TooOften("repeats too often")
        # All day with a length in hours: the expansion would make it a timed event.
        start_of = part.get("DTSTART")
        if "DURATION" in part and start_of and not isinstance(start_of.dt, datetime):
            first, length = start_of.dt, part.pop("DURATION").dt
            part.add("DTEND", max(first + length, first + timedelta(days=1)))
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
            ends = begins
        if not isinstance(begins, datetime):  # all day: at least that day
            ends = max(ends, begins + timedelta(days=1))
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


def _quiet(at: datetime) -> bool:
    return at.hour >= _QUIET_FROM or at.hour < _QUIET_TO


def _after_quiet(stamp: float) -> float:
    """``stamp``, or the 08:00 that ends the quiet hours it falls in."""
    at = datetime.fromtimestamp(stamp, _ZONE)
    if not _quiet(at):
        return stamp
    morning = at.replace(hour=_QUIET_TO, minute=0, second=0, microsecond=0)
    if at.hour >= _QUIET_FROM:
        morning += timedelta(days=1)
    return morning.timestamp()


def _nag(due: float, overdue: float, now: float) -> float | None:
    """When the latest nag due by now was to go. Earlier ones are never made up for."""
    if _quiet(datetime.fromtimestamp(now, _ZONE)):
        return None
    last = overdue + _LAST_NAG
    slots = [due + _FIRST_NAG]
    slot = due + _STEADY
    while slot <= last:
        slots.append(slot)
        slot += _EVERY_NAG
    times = (_after_quiet(slot) for slot in slots)
    return max((at for at in times if at <= min(now, last)), default=None)


def _overdue_from(row: sqlite3.Row) -> float:
    """An all-day item is overdue when its last day ends, a timed one when it starts."""
    return row["ends"] if row["all_day"] else row["starts"]


def _reminder(
    row: sqlite3.Row, event: dict, now: float, known_since: float
) -> tuple[float, str] | None:
    """``(time, title)`` of the push this event has due, if any."""
    if event["nag"]:
        overdue = _overdue_from(row)
        if overdue < known_since:  # over before the first sync: not news
            return None
        # An all-day item's nags count from the start of its last day.
        at = _nag(overdue - 24 * _HOUR if event["all_day"] else overdue, overdue, now)
        if at is None:
            return None
        return at, f"Overdue: {event['title']}" if at > overdue else event["title"]
    if event["all_day"] or event["category"] == "holiday":
        day = date.fromisoformat(event["start"][:10])
        at = (_instant(day) + timedelta(hours=_QUIET_TO)).timestamp()
    elif now > row["starts"]:
        return None  # it has begun
    else:
        at = row["starts"] - _EARLY
    return (at, event["title"]) if at <= now else None


class ICloudCalendar:
    """Without ``fetch`` it is switched off: it holds nothing and opens no file."""

    def __init__(
        self, db_path: Path, fetch: Fetch | None, clock: Callable[[], float] = time.time
    ) -> None:
        self._fetch = fetch
        self._clock = clock
        self._lock = threading.RLock()  # the sync, the scheduler and the requests share it
        self._syncing = threading.Lock()
        self._wake = threading.Event()
        self._tried: float | None = None  # when the last sync began
        self._refusals = 0  # refused sign-ins since the last success
        self.pause = _EVERY_S  # until the next sync, unless woken
        self._db = None
        if fetch is None:
            return
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)

    @classmethod
    def from_settings(
        cls, settings: HubSettings, clock: Callable[[], float] = time.time
    ) -> "ICloudCalendar":
        """Switched off, saying so if that looks like a mistake, without both credentials."""
        user, password = (
            secret.get_secret_value().strip() if secret else ""
            for secret in (settings.icloud_user, settings.icloud_app_password)
        )
        fetch = icloud_fetch(user, password) if user and password else None
        if fetch is None and (user or password):
            log.error("the calendar is off: only one of the two iCloud settings is set")
        return cls(settings.data_dir / "calendar.sqlite", fetch, clock)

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
            self._tried = self._clock()
            try:
                if self._sync():
                    self._refusals, self.pause = 0, _EVERY_S
            except Exception as error:  # noqa: BLE001 - it is shown, and tried again
                log.warning("calendar sync failed: %s", type(error).__name__)
                if isinstance(error, AuthorizationError):
                    text = "sign-in failed: check the Apple ID and the app-specific password"
                    self._refusals += 1
                    doubled = _EVERY_S * 2 ** min(self._refusals - 1, 10)
                    self.pause = min(doubled, _SLOWEST_S)
                else:
                    text = f"sync failed ({type(error).__name__})"
                self._failed(text)

    def run(self, stop: threading.Event) -> None:
        """Sync now, then every ``pause`` seconds or when woken, until ``stop``."""
        while True:
            self._wake.clear()  # before the check, so no ``wake`` after it is lost
            if stop.is_set():
                break
            try:
                self.sync()
            except Exception as error:  # noqa: BLE001 - such as a full disk: try again
                log.error("could not store the calendar: %s", type(error).__name__)
            self._wake.wait(self.pause)

    def wake(self, force: bool = False) -> None:
        """Have ``run`` sync now. Ignored within a minute of the last try, unless forced
        (which is how ``run`` is told to look at ``stop``).
        """
        if not force and self._tried is not None and 0 <= self._clock() - self._tried < _AGAIN_S:
            return
        self._wake.set()

    def _failed(self, text: str) -> None:
        with self._lock, self._db:
            self._note("error", text)

    def _sync(self) -> bool:
        """False if the answer was unusable."""
        now = datetime.fromtimestamp(self._clock(), _ZONE)
        start, end = now - _PAST, now + _AHEAD
        calendars = self._fetch(start, end)
        if not calendars:  # an account always has one: the answer is wrong, not empty
            self._failed("sync failed: no calendars found")
            return False
        rows: dict[str, tuple] = {}
        unread, bad, often = [], 0, 0
        # In a fixed order, so an event in two calendars always shows under the same one.
        for calendar in sorted(calendars, key=lambda c: (c.name, c.id)):
            if calendar.objects is None:
                unread.append(calendar.id)
                continue
            for text in calendar.objects:
                try:
                    found = occurrences(text, start, end)
                except _TooOften:
                    log.warning("calendar event not read: it repeats too often")
                    often += 1
                    continue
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
        unreadable = [f"{len(unread)} calendar(s)"] if unread else []
        if bad:
            unreadable.append(f"{bad} event(s)")
        if unreadable:
            problems.append(f"{' and '.join(unreadable)} could not be read")
        if often:
            problems.append(f"{often} event(s) repeating hourly or more often skipped")
        error = f"sync incomplete: {'; '.join(problems)}" if problems else None
        with self._lock, self._db:
            keep = ",".join("?" * len(unread))
            self._db.execute(f"DELETE FROM events WHERE source NOT IN ({keep})", unread)
            self._db.executemany(
                "INSERT OR IGNORE INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows.values()
            )
            self._note("synced_at", _text(now))
            self._note("error", error)
            self._db.execute(
                "INSERT OR IGNORE INTO meta VALUES ('first_synced_at', ?)", (_text(now),)
            )
        return True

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
        notify: bool | str | None = None,
        completed: bool | None = None,
    ) -> dict | None:
        """The changed event, or None if there is no such event.

        ``category`` and ``notify`` hold for every occurrence, ``completed`` for this one.
        None leaves a value as it is; ``"auto"`` gives it back to the rules.
        """
        if not self.enabled:
            return None
        with self._lock:
            rows = self._rows(_SELECT + " WHERE e.key = ?", (key,))
            if not rows:
                return None
            with self._db:
                if category is not None or notify is not None:
                    uid = rows[0]["uid"]
                    chosen = [
                        rows[0][name] if new is None else None if new == "auto" else new
                        for name, new in (("category", category), ("notify", notify))
                    ]
                    if chosen == [None, None]:
                        self._db.execute("DELETE FROM overrides WHERE uid = ?", (uid,))
                    else:
                        self._db.execute(
                            "INSERT OR REPLACE INTO overrides VALUES (?,?,?)", (uid, *chosen)
                        )
                if completed:
                    self._db.execute("INSERT OR IGNORE INTO completed VALUES (?)", (key,))
                elif completed is not None:
                    self._db.execute("DELETE FROM completed WHERE key = ?", (key,))
            return _event(self._rows(_SELECT + " WHERE e.key = ?", (key,))[0])

    # -- nags

    def due(self, now: float) -> Iterator[tuple[float, str, dict]]:
        """``(time, name, payload)`` of the pushes due, for ``Push.sources``.

        The payloads share a ``tag`` per occurrence, so a nag replaces the one before it.
        """
        if not self.enabled:
            return
        # Nothing further out has anything due yet, and nothing older is still nagged.
        span = (now - 5 * 24 * _HOUR, now + 2 * 24 * _HOUR)
        first = self._rows("SELECT value FROM meta WHERE key = 'first_synced_at'")
        if not first:
            return  # never synced: there is nothing stored
        known_since = datetime.fromisoformat(first[0]["value"]).timestamp()
        for row in self._rows(_SELECT + " WHERE e.ends >= ? AND e.starts <= ?", span):
            event = _event(row)
            if not event["notify"] or event["completed"]:
                continue
            found = _reminder(row, event, now, known_since)
            if found is None:
                continue
            at, title = found
            all_day = event["all_day"]
            payload = {
                "title": title,
                "path": "",  # no note to open
                "remind": "" if all_day else event["start"][: len("2026-12-01T09:00")],
                "due": event["start"] if all_day else "",
                "tag": f"calendar:{event['key']}",
                "calendar_key": event["key"],
            }
            yield at, f"calendar\n{event['key']}\n{int(at)}", payload
