"""When a deadline or an event notifies. The calendar and the tasks share this."""

from datetime import date, datetime, time, timedelta, timezone

# Asia/Kuala_Lumpur has no daylight saving, and Windows has no zone database.
ZONE = timezone(timedelta(hours=8))

CATEGORIES = ("event", "deadline")

_QUIET_FROM, _QUIET_TO = 23, 8  # Kuala Lumpur hours without nags
_DAYS_BEFORE = (7, 3, 2)  # a deadline's early pushes, each at 08:00
_NAG_HOURS = range(_QUIET_TO, _QUIET_FROM, 2)  # 08:00, 10:00 ... 22:00
_OVERDUE = timedelta(days=3)  # how long an overdue deadline nags
_EARLY = timedelta(hours=1)  # a timed event's push
_EVE = 20  # an all-day event's push: this hour the day before


def _clock(day: date, hour: int) -> datetime:
    return datetime.combine(day, time(hour), ZONE)


def push_due(
    category: str,
    start: date | datetime,
    end: date | None,
    now: float,
    since: float = float("-inf"),
) -> tuple[float, bool] | None:
    """``(time, overdue)`` of the latest push due by ``now``; earlier ones are not made up.

    ``start``: an aware Kuala Lumpur time, or the first day of an all-day item, whose
    ``end`` is the day after its last. A deadline overdue before ``since`` is not news.
    ``OverflowError`` for a date at the edge of the calendar.
    """
    moment = datetime.fromtimestamp(now, ZONE)
    quiet = not _QUIET_TO <= moment.hour < _QUIET_FROM
    all_day = not isinstance(start, datetime)
    if category != "deadline":
        if all_day:
            if quiet:  # a late retry must not wake anyone
                return None
            at = _clock(start - timedelta(days=1), _EVE)
        elif moment > start:
            return None  # it has begun
        else:  # at any hour: an early start needs its push early
            at = start - _EARLY
        return (at.timestamp(), False) if at <= moment else None
    if quiet:
        return None
    # An all-day deadline is due on its last day, and overdue when that day ends.
    day = end - timedelta(days=1) if all_day else start.date()
    overdue = _clock(end, 0) if all_day else start
    if overdue.timestamp() < since:
        return None
    last = overdue + _OVERDUE
    slots = [_clock(day - timedelta(days=before), _QUIET_TO) for before in _DAYS_BEFORE]
    # Due before the first nag of its day: they begin the day before, not once overdue.
    early = not all_day and start.hour < _QUIET_TO
    first = day - timedelta(days=1) if early else day
    for number in range((last.date() - first).days + 1):
        slots += [_clock(first + timedelta(days=number), hour) for hour in _NAG_HOURS]
    at = max((slot for slot in slots if slot <= min(moment, last)), default=None)
    return None if at is None else (at.timestamp(), at > overdue)
