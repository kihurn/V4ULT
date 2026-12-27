"""Timers: the store, the rules for durations, and the loop that rings them.

State is ``<data_dir>/planner.sqlite``; it cannot be rebuilt. Errors and log lines are fixed
text and exception types: they never repeat a label or anything else from a request.
"""

import asyncio
import json
import logging
import math
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from v4ult_hub.calendar_write import CalendarError
from v4ult_hub.schedule import ZONE

log = logging.getLogger(__name__)


class PlannerError(CalendarError):
    """A refused request, with the HTTP status and the fixed text to answer."""


# -- durations and labels

_SAY_A_UNIT = "say a unit, such as 30s, 10m or 1h 30m"
_UNITS = {"s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1}
_UNITS |= {"m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60}
_UNITS |= {"h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600}
_NUMBER = r"\d+(?:\.\d+)?"
# Not followed by a letter, rather than \b: "1h30m" has no boundary after the h.
_UNIT = rf"(?:{'|'.join(sorted(_UNITS, key=len, reverse=True))})(?![a-z])"
_PART = rf"{_NUMBER}\s*{_UNIT}"
_DURATION = rf"{_PART}(?:\s*(?:,\s*)?(?:and(?![a-z])\s*)?{_PART})*"
_MIN_S, _MAX_S = 5, 24 * 3600
_MAX_TEXT, _MAX_LABEL = 500, 80


def _seconds(total: float) -> int:
    # Checked before rounding: a huge number is infinite here.
    if not _MIN_S <= total <= _MAX_S:
        raise PlannerError(422, "a timer is 5 seconds to 24 hours")
    return round(total)


def parse_duration(text: str) -> int:
    """Seconds in "10m", "1 hour and 30 minutes" and the like."""
    text = text.strip().lower()
    if len(text) > _MAX_TEXT or not re.fullmatch(_DURATION, text, re.ASCII):
        raise PlannerError(422, _SAY_A_UNIT)
    parts = re.findall(rf"({_NUMBER})\s*({_UNIT})", text, re.ASCII)
    return _seconds(sum(float(number) * _UNITS[unit] for number, unit in parts))


def _clean_label(label: str) -> str:
    """Without control and format characters or lone surrogates, at most 80 characters."""
    kept = (
        " " if char in "\t\r\n" else char
        for char in label
        if char in "\t\r\n" or unicodedata.category(char) not in ("Cc", "Cf", "Cs")
    )
    return "".join(kept).strip()[:_MAX_LABEL].strip()


_LEADING = re.compile(r"^(?:(?:timer|for|of)(?![\w])[\s:,]*)+", re.IGNORECASE)
_FLAGS = re.IGNORECASE | re.ASCII
# A unit at either end wins over a bare number: "2 eggs 10m" is ten minutes.
_PLACES = (
    (re.compile(rf"^{_DURATION}(?=$|[\s,])", _FLAGS), False),
    (re.compile(rf"(?<![^\s,]){_DURATION}$", _FLAGS), False),
    (re.compile(rf"^{_NUMBER}(?=$|\s)", _FLAGS), True),
    (re.compile(rf"(?<!\S){_NUMBER}$", _FLAGS), True),
)


def split_text(text: str) -> tuple[int, str]:
    """``(seconds, label)`` of a line such as "10m pasta" or "pasta 10"."""
    if len(text) > _MAX_TEXT:
        raise PlannerError(422, "that is too long")
    text = _LEADING.sub("", " ".join(text.split()))
    for pattern, bare in _PLACES:
        found = pattern.search(text)
        if not found:
            continue
        seconds = _seconds(float(found[0]) * 60) if bare else parse_duration(found[0])
        rest = f"{text[: found.start()]} {text[found.end() :]}".strip(" ,")
        return seconds, _clean_label(_LEADING.sub("", rest))
    raise PlannerError(422, _SAY_A_UNIT)


def _length(seconds: int) -> str:
    """ "1 h 30 min"."""
    parts = (seconds // 3600, "h"), (seconds % 3600 // 60, "min"), (seconds % 60, "s")
    return " ".join(f"{number} {unit}" for number, unit in parts if number)


def _named(timer: dict) -> str:
    label = f" ({timer['label']})" if timer["label"] else ""
    return f"timer for {_length(timer['seconds'])}{label}"


def push_payload(timer: dict) -> dict:
    return {
        "title": timer["label"] or "Timer",
        "body": f"Time's up ({_length(timer['seconds'])})",
        "tag": f"timer-{timer['id']}",
    }


def ring_by(push, planner: "Planner") -> Callable[[dict], None]:
    """What ``Planner.run`` calls for a timer that rang on time: the phone's push."""

    def ring(timer: dict) -> None:
        if not push.enabled:
            return
        skip = None
        if planner.helper_present():
            # shortcut: the helper stands in for every non-Apple browser, so an Android phone
            # is skipped too; mark subscriptions by device if one is ever used.
            def skip(subscription: dict) -> bool:
                return urlparse(subscription["endpoint"]).hostname != "web.push.apple.com"

        push.deliver(push_payload(timer), ttl=_LATE_S, skip=skip)

    return ring


# -- the store and the service

_LATE_S = 120  # past this a timer is missed, and a push no longer worth delivering
_SHOWN_S = 10 * 60  # how long an ended timer stays listed
_KEEP_S = 7 * 24 * 3600
_MOST_RUNNING = 50
_SAME_START_S = 60  # a start sent again after a lost reply
_HELPER_S = 30.0
_LOOP_S = 5.0  # the longest sleep: a computer that slept must notice
_POLL_S = 0.1
_MOST_WAIT_S = 20.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS timers(
    id TEXT PRIMARY KEY, label TEXT, seconds INTEGER, started_at REAL, ends_at REAL,
    state TEXT, source TEXT, done_at REAL, dismissed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS changes(
    id TEXT PRIMARY KEY, at REAL, kind TEXT, timer_id TEXT, before TEXT, after TEXT,
    undone INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS meta(version INTEGER);
INSERT INTO meta SELECT 0 WHERE NOT EXISTS (SELECT 1 FROM meta);
"""

_FIELDS = ("id", "label", "seconds", "started_at", "ends_at", "state")
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_AHEAD = timedelta(days=14)


def _public(row: sqlite3.Row) -> dict:
    return {name: row[name] for name in _FIELDS}


class Planner:
    def __init__(self, path: Path, calendar, clock: Callable[[], float] = time.time) -> None:
        self.calendar = calendar
        self._clock = clock
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._helper_at = -math.inf
        # The server points this at the REST listener, so a waiting request ends with it.
        self.closing: Callable[[], bool] = lambda: False
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(_SCHEMA)
        old = clock() - _KEEP_S
        with self._db:
            self._db.execute("DELETE FROM timers WHERE ends_at < ?", (old,))
            self._db.execute("DELETE FROM changes WHERE at < ?", (old,))
        (self._version,) = self._db.execute("SELECT version FROM meta").fetchone()

    def _commit(self, *statements: tuple[str, tuple]) -> None:
        """One transaction that also raises the version. The caller holds the lock."""
        with self._db:
            for sql, params in statements:
                self._db.execute(sql, params)
            self._db.execute("UPDATE meta SET version = version + 1")
        self._version += 1  # only once it is stored
        self._wake.set()

    def _rows(self, where: str, params: tuple = ()) -> list[dict]:
        sql = f"SELECT * FROM timers WHERE {where}"
        return [_public(row) for row in self._db.execute(sql, params)]

    def _running(self) -> list[dict]:
        return self._rows("state = 'running' ORDER BY ends_at")

    def _get(self, id: str) -> sqlite3.Row | None:
        return self._db.execute("SELECT * FROM timers WHERE id = ?", (id,)).fetchone()

    @staticmethod
    def _change(kind: str, at: float, before: dict | None, after: dict) -> tuple[str, tuple]:
        change = secrets.token_hex(8)
        values = (change, at, kind, after["id"], json.dumps(before), json.dumps(after))
        return change, ("INSERT INTO changes VALUES (?,?,?,?,?,?,0)", values)

    # -- reading

    def helper_seen(self) -> None:
        self._helper_at = self._clock()

    def helper_present(self) -> bool:
        return 0 <= self._clock() - self._helper_at < _HELPER_S

    def listing(self, helper: bool = False) -> dict:
        """``helper``: the asker is the Windows helper."""
        if helper:
            self.helper_seen()
        with self._lock:
            now = self._clock()
            ended = self._rows(
                "state IN ('rung', 'missed') AND dismissed = 0 AND done_at > ? ORDER BY ends_at",
                (now - _SHOWN_S,),
            )
            return {
                "now": now,
                "version": self._version,
                "helper": self.helper_present(),
                "timers": self._running() + ended,
            }

    async def wait(self, after: int | None, wait: float) -> None:
        """Return once the version is not ``after``, ``wait`` seconds pass or the hub stops."""
        if not wait > 0:  # NaN too
            return
        # Polled, holding no thread: the listeners run on different event loops.
        until = time.monotonic() + min(wait, _MOST_WAIT_S)
        while after == self._version and not self.closing() and time.monotonic() < until:
            await asyncio.sleep(_POLL_S)

    # -- changing

    def start(
        self,
        text: str | None = None,
        duration: str | None = None,
        label: str = "",
        another: bool = False,
        source: str = "",
    ) -> dict:
        if (text is None) == (duration is None):
            raise PlannerError(422, "send text or duration, one of the two")
        if len(label) > _MAX_TEXT:
            raise PlannerError(422, "that is too long")
        label = _clean_label(label)
        if text is None:
            seconds = parse_duration(duration)
        else:
            seconds, from_text = split_text(text)
            label = label or from_text
        with self._lock:
            now = self._clock()
            running = self._running()
            if not another:
                for timer in running:
                    if (timer["label"], timer["seconds"]) == (label, seconds) and (
                        now - timer["started_at"] < _SAME_START_S
                    ):
                        (change,) = self._db.execute(
                            "SELECT id FROM changes WHERE timer_id = ? AND kind = 'start'",
                            (timer["id"],),
                        ).fetchone()
                        return self._started(timer, change, True, now)
            if len(running) >= _MOST_RUNNING:
                raise PlannerError(429, "there are already 50 timers running")
            timer = {
                "id": secrets.token_hex(8),
                "label": label,
                "seconds": seconds,
                "started_at": now,
                "ends_at": now + seconds,
                "state": "running",
            }
            change, record = self._change("start", now, None, timer)
            insert = (
                (
                    "INSERT INTO timers(id, label, seconds, started_at, ends_at, state, source) "
                    "VALUES (?,?,?,?,?,?,?)"
                ),
                (*timer.values(), source),
            )
            self._commit(insert, record)
        return self._started(timer, change, False, now)

    @staticmethod
    def _started(timer: dict, change: str, existing: bool, now: float) -> dict:
        ends = datetime.fromtimestamp(timer["ends_at"], ZONE)
        clock = ends.strftime("%H:%M:%S" if timer["ends_at"] - now < _LATE_S else "%H:%M")
        label = f" ({timer['label']})" if timer["label"] else ""
        say = f"Timer for {_length(timer['seconds'])}{label}, ends {clock}."
        return {"timer": timer, "change": change, "say": say, "existing": existing}

    def cancel(self, which: str | None = None) -> dict:
        """``which``: an id, a label or part of one; blank for the only timer running."""
        wanted = (which or "").strip().casefold()
        with self._lock:
            running = self._running()
            if not running:
                raise PlannerError(404, "no timer is running")
            found = running
            if wanted:
                found = (
                    [t for t in running if t["id"] == wanted]
                    or [t for t in running if t["label"].casefold() == wanted]
                    or [t for t in running if wanted in t["label"].casefold()]
                )
            if not found:
                raise PlannerError(404, "no running timer is called that")
            if len(found) > 1:
                names = "; ".join(_named(timer) for timer in found)
                say = f"{len(found)} timers match, so none was cancelled. Which one? {names}."
                return {"cancelled": None, "change": None, "choices": found, "say": say}
            (timer,) = found
            now = self._clock()
            change, record = self._change("cancel", now, timer, timer | {"state": "cancelled"})
            update = (
                "UPDATE timers SET state = 'cancelled', done_at = ? WHERE id = ?",
                (now, timer["id"]),
            )
            self._commit(update, record)
        say = f"Cancelled the {_named(timer)}."
        return {"cancelled": timer, "change": change, "choices": [], "say": say}

    def dismiss(self, id: str) -> None:
        """Stop showing an ended timer."""
        with self._lock:
            row = self._get(id)
            if row is None:
                raise PlannerError(404, "no such timer")
            # A client can reach zero a moment before the hub does; earlier is not "Done".
            early = row["state"] == "running" and row["ends_at"] > self._clock() + 5
            if not (early or row["dismissed"] or row["state"] == "cancelled"):
                self._commit(("UPDATE timers SET dismissed = 1 WHERE id = ?", (id,)))

    def undo(self, change: str) -> dict:
        with self._lock:
            row = self._db.execute("SELECT * FROM changes WHERE id = ?", (change,)).fetchone()
            if row is None:
                raise PlannerError(404, "no such change")
            found = self._get(row["timer_id"])
            after = json.loads(row["after"])
            if (
                row["undone"]
                or found is None
                or (found["state"], found["ends_at"]) != (after["state"], after["ends_at"])
            ):
                raise PlannerError(409, "that changed since")
            timer, now = _public(found), self._clock()
            if row["kind"] == "start":
                update = "UPDATE timers SET state = 'cancelled', done_at = ? WHERE id = ?"
                params = (now, timer["id"])
                say = f"Undone: the {_named(timer)} is cancelled."
            else:
                if timer["ends_at"] <= now:
                    raise PlannerError(409, "its time has passed")
                if len(self._running()) >= _MOST_RUNNING:
                    raise PlannerError(429, "there are already 50 timers running")
                update = "UPDATE timers SET state = 'running', done_at = NULL WHERE id = ?"
                params = (timer["id"],)
                ends = datetime.fromtimestamp(timer["ends_at"], ZONE).strftime("%H:%M")
                say = f"Undone: the {_named(timer)} is running again, ends {ends}."
            mark = ("UPDATE changes SET undone = 1 WHERE id = ?", (change,))
            self._commit((update, params), mark)
        return {"say": say}

    # -- ringing

    def wake(self) -> None:
        """Have ``run`` look again now, which is how it is told to look at ``stop``."""
        self._wake.set()

    def run(self, stop: threading.Event, ring: Callable[[dict], None]) -> None:
        """Mark each timer as it ends and hand those on time to ``ring``."""
        while True:
            self._wake.clear()  # before the check, so no ``wake`` after it is lost
            if stop.is_set():
                break
            try:
                pause = self._tick(ring)
            except Exception as error:  # noqa: BLE001 - such as a full disk: try again
                log.error("could not check the timers: %s", type(error).__name__)
                pause = _LOOP_S
            self._wake.wait(pause)

    def _tick(self, ring: Callable[[dict], None]) -> float:
        """How long until there is something to do."""
        with self._lock:
            now = self._clock()
            due, updates = [], []
            for row in self._db.execute(
                "SELECT * FROM timers WHERE state = 'running' AND ends_at <= ?", (now,)
            ).fetchall():
                state = "missed" if now - row["ends_at"] > _LATE_S else "rung"
                updates.append(
                    (
                        "UPDATE timers SET state = ?, done_at = ? WHERE id = ?",
                        (state, now, row["id"]),
                    )
                )
                if state == "rung" and not row["dismissed"]:
                    due.append(_public(row) | {"state": state})
            if updates:
                self._commit(*updates)  # stored first: never rung twice, also after a restart
            (ends,) = self._db.execute(
                "SELECT MIN(ends_at) FROM timers WHERE state = 'running'"
            ).fetchone()
        for timer in due:
            # A thread each: a slow push delays no other timer.
            threading.Thread(target=self._ring, args=(ring, timer), daemon=True).start()
        return _LOOP_S if ends is None else min(max(ends - self._clock(), 0.0), _LOOP_S)

    @staticmethod
    def _ring(ring: Callable[[dict], None], timer: dict) -> None:
        try:
            ring(timer)
        except Exception as error:  # noqa: BLE001 - the next timer must still ring
            log.error("could not ring a timer: %s", type(error).__name__)

    # -- today

    def today(self, day: str = "today") -> dict:
        """Now, the running timers, the day's events and the open deadlines."""
        now = datetime.fromtimestamp(self._clock(), ZONE)
        wanted = _day(day, now.date())
        found = self.calendar.listing(wanted.isoformat(), wanted.isoformat(), "event")
        last = wanted + _AHEAD
        deadlines = []
        # No start: overdue ones are wanted however old.
        for event in self.calendar.listing(None, last.isoformat(), "deadline")["events"]:
            if event["completed"]:
                continue
            due = date.fromisoformat(event["start"][:10])
            if event["all_day"]:  # the end is the day after its last
                due = date.fromisoformat(event["end"][:10]) - timedelta(days=1)
            if due <= last:
                deadlines.append(_shown(event) | {"days_left": (due - now.date()).days})
        timers = []
        if wanted == now.date():
            with self._lock:
                running = self._running()
            for timer in running:
                ends = datetime.fromtimestamp(timer["ends_at"], ZONE)
                left = max(math.ceil(timer["ends_at"] - now.timestamp()), 0)
                timers.append(
                    {
                        "label": timer["label"],
                        "left": _length(left) or "0 s",
                        "ends": ends.strftime("%H:%M"),
                    }
                )
        return {
            "now": now.strftime("%a %d %b %Y %H:%M"),
            "day": wanted.isoformat(),
            "timers": timers,
            "events": [_shown(event) for event in found["events"]],
            "deadlines": deadlines,
            "calendar_error": found["error"],
        }


def _shown(event: dict) -> dict:
    return {name: event[name] for name in ("title", "start", "end", "all_day", "location")} | {
        "title": event["title"][:200]
    }


def _day(value: str, today: date) -> date:
    name = value.strip().lower()
    if name in ("today", "tomorrow"):
        return today + timedelta(days=name == "tomorrow")
    if name in _WEEKDAYS:  # the next one, today counts
        return today + timedelta(days=(_WEEKDAYS.index(name) - today.weekday()) % 7)
    try:
        found = date.fromisoformat(name)
    except ValueError:
        found = None
    # The bounds keep the date sums in range.
    if found is None or not 2000 <= found.year <= 2100:
        raise PlannerError(422, "day is today, tomorrow, a weekday name or a date like 2026-12-27")
    return found
