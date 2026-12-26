from datetime import date, datetime, timedelta, timezone

import pytest
from caldav.lib.error import AuthorizationError

from v4ult_hub.calendar import Found, ICloudCalendar, category_of, occurrences

KL = timezone(timedelta(hours=8))


def kl(day, hour=0, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=KL)


NOW = kl(1, 9)
WINDOW = (NOW - timedelta(days=30), NOW + timedelta(days=90))


def vevent(uid="a", summary="Lunch", start="20261203T140000", end=None, extra=""):
    """One VEVENT. ``start``/``end``: 8 digits are a date, a trailing Z is UTC, else Kuala Lumpur."""

    def stamp(name, value):
        if len(value) == 8:
            return f"{name};VALUE=DATE:{value}"
        if value.endswith("Z"):
            return f"{name}:{value}"
        return f"{name};TZID=Asia/Kuala_Lumpur:{value}"

    lines = ["BEGIN:VEVENT", f"UID:{uid}", f"SUMMARY:{summary}", stamp("DTSTART", start)]
    if end:
        lines.append(stamp("DTEND", end))
    return "\r\n".join(lines + ([extra] if extra else []) + ["END:VEVENT"])


def ics(*events):
    return "\r\n".join(
        ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//test//EN", *events, "END:VCALENDAR", ""]
    )


def starts(text):
    return [item.start for item in occurrences(text, *WINDOW)]


# -- category rules


@pytest.mark.parametrize(
    ("title", "calendar", "expected"),
    [
        ("Assignment due", "Malaysia Holidays", "event"),  # the calendar wins over the title
        ("URGENT: call", "Uni", "deadline"),
        ("Non-urgently needed", "Home", "deadline"),  # "contains", as the spec says
        ("! call the bank", "Home", "deadline"),
        ("call the bank!", "Home", "deadline"),
        ("wow! lunch", "Home", "event"),
        ("CVNLP Assignment 2", "Uni", "deadline"),
        ("Quiz", "Uni", "deadline"),
        ("report: DUE", "Uni", "deadline"),
        ("Submit form", "Uni", "deadline"),
        ("Contest night", "Home", "event"),  # whole words only
        ("Projector pickup", "Home", "event"),
        ("Finals party", "Home", "event"),
        ("Lunch", "Home", "event"),
    ],
)
def test_category_rules(title, calendar, expected):
    assert category_of(title, calendar) == expected


@pytest.mark.parametrize(
    "word",
    [
        "due",
        "deadline",
        "submit",
        "submission",
        "assignment",
        "quiz",
        "test",
        "exam",
        "midterm",
        "final",
    ],
)
def test_every_deadline_word(word):
    assert category_of(f"Maths {word}", "Uni") == "deadline"


# -- expansion


def test_recurring_with_a_moved_and_a_dropped_instance():
    master = vevent(
        start="20261201T100000",
        end="20261201T110000",
        extra="RRULE:FREQ=WEEKLY;COUNT=4\r\nEXDATE;TZID=Asia/Kuala_Lumpur:20261208T100000",
    )
    moved = vevent(
        summary="Moved",
        start="20261216T120000",
        end="20261216T130000",
        extra="RECURRENCE-ID;TZID=Asia/Kuala_Lumpur:20261215T100000",
    )
    found = occurrences(ics(master, moved), *WINDOW)
    assert [(item.start, item.title) for item in found] == [
        (kl(1, 10), "Lunch"),
        (kl(16, 12), "Moved"),
        (kl(22, 10), "Lunch"),
    ]
    assert found[0].end == kl(1, 11)


def test_an_endless_rule_stays_inside_the_window():
    found = starts(ics(vevent(start="20200101T100000", extra="RRULE:FREQ=DAILY")))
    assert found[0] == datetime(2026, 11, 1, 10, tzinfo=KL)
    assert WINDOW[0] <= found[0] and found[-1] < WINDOW[1]
    assert len(found) == 120


@pytest.mark.parametrize("frequency", ["SECONDLY", "MINUTELY", "HOURLY"])
def test_a_flood_of_occurrences_is_refused(frequency):
    with pytest.raises(ValueError):
        occurrences(ics(vevent(extra=f"RRULE:FREQ={frequency};COUNT=2")), *WINDOW)


def test_many_occurrences_a_day_are_kept_up_to_a_limit():
    def daily(per_day):
        hours = ",".join(str(hour) for hour in range(per_day))
        return ics(vevent(start="20261101T000000", extra=f"RRULE:FREQ=DAILY;BYHOUR={hours}"))

    assert len(starts(daily(20))) > 2000
    with pytest.raises(ValueError):
        occurrences(daily(24).replace("BYHOUR", "BYMINUTE=0,30;BYHOUR"), *WINDOW)


@pytest.mark.parametrize("length", ["PT5H", "PT0S", "P0D"])
def test_an_all_day_event_shorter_than_a_day_lasts_the_day(length):
    (item,) = occurrences(ics(vevent(start="20261203", extra=f"DURATION:{length}")), *WINDOW)
    assert (item.start, item.end) == (date(2026, 12, 3), date(2026, 12, 4))


def test_a_repeating_all_day_event_with_a_short_duration():
    rule = "DURATION:PT5H\r\nRRULE:FREQ=WEEKLY;COUNT=2"
    found = occurrences(ics(vevent(start="20261203", extra=rule)), *WINDOW)
    assert [(i.start, i.end) for i in found] == [
        (date(2026, 12, 3), date(2026, 12, 4)),
        (date(2026, 12, 10), date(2026, 12, 11)),
    ]


def test_an_all_day_event_keeps_a_longer_duration():
    (item,) = occurrences(ics(vevent(start="20261203", extra="DURATION:P3D")), *WINDOW)
    assert item.end == date(2026, 12, 6)


def test_utc_floating_and_zoned_times_become_kuala_lumpur():
    floating = "BEGIN:VEVENT\r\nUID:f\r\nSUMMARY:x\r\nDTSTART:20261203T140000\r\nEND:VEVENT"
    zoned = (
        "BEGIN:VEVENT\r\nUID:z\r\nSUMMARY:x\r\n"
        "DTSTART;TZID=Europe/London:20261203T060000\r\nEND:VEVENT"
    )
    text = ics(vevent(uid="u", start="20261203T060000Z"), floating, zoned)
    found = {item.uid: item.start for item in occurrences(text, *WINDOW)}
    assert found == {"u": kl(3, 14), "f": kl(3, 14), "z": kl(3, 14)}


def test_all_day_events_keep_dates_with_an_exclusive_end():
    one = vevent(uid="one", start="20261203")
    two = vevent(uid="two", start="20261204", end="20261206")
    found = {i.uid: (i.start, i.end) for i in occurrences(ics(one, two), *WINDOW)}
    assert found == {
        "one": (date(2026, 12, 3), date(2026, 12, 4)),
        "two": (date(2026, 12, 4), date(2026, 12, 6)),
    }


def test_a_timed_event_without_an_end_ends_when_it_starts():
    (item,) = occurrences(ics(vevent()), *WINDOW)
    assert item.start == item.end == kl(3, 14)


def test_cancelled_events_are_left_out():
    assert starts(ics(vevent(extra="STATUS:CANCELLED"))) == []


# -- sync and storage


class Env:
    def __init__(self, root):
        self.path = root / "calendar.sqlite"
        self.now = NOW.timestamp()
        self.calendars = {"Home": []}  # name -> list of ICS texts, or None: unreadable
        self.error = None
        self.tags = {}  # name -> ctag; a calendar without one is always fetched
        self.read = []  # the calendars fetched whole, per sync
        self.calendar = self.new()

    def new(self):
        return ICloudCalendar(self.path, self.fetch, clock=lambda: self.now)

    def fetch(self, start, end, known):
        if self.error:
            raise self.error
        found, read = [], []
        for name, texts in self.calendars.items():
            source, tag = f"/{name}/", self.tags.get(name)
            if tag and known.get(source) == tag:
                found.append(Found(source, name, None, tag, same=True))
            else:
                read.append(name)
                found.append(Found(source, name, texts, tag if texts is not None else None))
        self.read.append(read)
        return found

    def add(self, *events, calendar="Home"):
        self.calendars.setdefault(calendar, []).extend(ics(event) for event in events)

    def sync(self):
        self.calendar.sync()
        return self.calendar.listing()

    def titles(self):
        return [event["title"] for event in self.calendar.listing()["events"]]

    def one(self, title):
        (event,) = [e for e in self.calendar.listing()["events"] if e["title"] == title]
        return event


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_listing_shape(env):
    env.add(vevent(summary="Essay due", end="20261203T150000", extra="LOCATION:Library"))
    result = env.sync()
    assert result["synced_at"] == "2026-12-01T09:00:00+08:00" and result["error"] is None
    (event,) = result["events"]
    assert len(event.pop("key")) == 32
    assert event == {
        "uid": "a",
        "title": "Essay due",
        "start": "2026-12-03T14:00:00+08:00",
        "end": "2026-12-03T15:00:00+08:00",
        "all_day": False,
        "location": "Library",
        "calendar": "Home",
        "category": "deadline",
        "notify": True,
        "nag": True,
        "completed": False,
        "editable": False,  # fetched without its URL and ETag
    }


def test_defaults_by_category(env):
    env.add(vevent(uid="e", summary="Lunch"), vevent(uid="u", summary="urgent thing"))
    env.add(vevent(uid="h", summary="Deepavali"), calendar="Holidays in Malaysia")
    env.sync()
    flags = {e["category"]: (e["notify"], e["nag"]) for e in env.calendar.listing()["events"]}
    assert flags == {"event": (True, False), "deadline": (True, True)}


def test_listing_filters_by_range_and_category(env):
    env.add(
        vevent(uid="1", summary="first", start="20261203T140000", end="20261203T150000"),
        vevent(uid="2", summary="all day due", start="20261204"),
        vevent(uid="3", summary="later", start="20261210T140000"),
    )
    env.sync()

    def listed(**given):
        return [event["title"] for event in env.calendar.listing(**given)["events"]]

    assert listed(start="2026-12-04", end="2026-12-04") == ["all day due"]  # that whole day
    assert listed(start="2026-12-03T15:00:00+08:00", end="2026-12-04T00:00:00+08:00") == []
    assert listed(start="2026-12-03T14:30:00+08:00", end="2026-12-03T15:00:00+08:00") == ["first"]
    assert listed(start="2026-12-03T07:30:00Z", end="2026-12-03T08:00:00Z") == []
    # A "+" in a query string arrives as a space.
    assert listed(start="2026-12-10T14:00:00 08:00") == ["later"]
    assert listed(category="deadline") == ["all day due"]
    assert listed() == ["first", "all day due", "later"]


@pytest.mark.parametrize("given", [{"start": "soon"}, {"end": "2026-13-01"}, {"category": "x"}])
def test_a_bad_filter_is_refused(env, given):
    with pytest.raises(ValueError):
        env.calendar.listing(**given)


def test_kept_across_restarts_and_a_deleted_event_goes(env):
    env.add(vevent(uid="1", summary="one"), vevent(uid="2", summary="two"))
    env.sync()
    env.calendar = env.new()
    assert env.titles() == ["one", "two"]
    env.calendars["Home"].pop()
    env.sync()
    assert env.titles() == ["one"]


def weekly(summary="Lab report"):
    return vevent(summary=summary, start="20261203T140000", extra="RRULE:FREQ=WEEKLY;COUNT=2")


def test_override_applies_to_the_uid_and_completion_to_the_occurrence(env):
    env.add(weekly())
    first, second = env.sync()["events"]
    assert first["key"] != second["key"]
    changed = env.calendar.change(first["key"], category="event", notify=False, completed=True)
    assert (changed["category"], changed["notify"], changed["nag"], changed["completed"]) == (
        "event",
        False,
        False,
        True,
    )
    env.sync()  # a sync keeps what the user chose
    first, second = env.new().listing()["events"]
    assert [first["category"], second["category"]] == ["event", "event"]
    assert [first["notify"], second["notify"]] == [False, False]
    assert [first["completed"], second["completed"]] == [True, False]
    env.calendar.change(first["key"], completed=False)
    assert env.calendar.listing()["events"][0]["completed"] is False


def test_one_choice_does_not_reset_the_other(env):
    env.add(vevent())
    key = env.sync()["events"][0]["key"]
    env.calendar.change(key, notify=False)
    env.calendar.change(key, category="deadline")
    event = env.calendar.listing()["events"][0]
    assert (event["category"], event["notify"], event["nag"]) == ("deadline", False, False)


def test_notify_is_on_whatever_the_category_until_set(env):
    env.add(vevent())
    key = env.sync()["events"][0]["key"]
    assert env.calendar.change(key, category="deadline")["notify"] is True
    assert env.calendar.change(key, category="event")["notify"] is True


def test_auto_gives_a_choice_back_to_the_rules(env):
    env.add(weekly())
    key = env.sync()["events"][0]["key"]
    env.calendar.change(key, category="event", notify=False, completed=True)
    event = env.calendar.change(key, category="auto")
    assert (event["category"], event["notify"], event["completed"]) == ("deadline", False, True)
    env.calendar.change(key, category="event")
    event = env.calendar.change(key, notify="auto")
    assert (event["category"], event["notify"]) == ("event", True)
    env.calendar.change(key, category="auto")
    assert env.calendar._rows("SELECT * FROM overrides") == []
    assert [e["category"] for e in env.calendar.listing()["events"]] == ["deadline"] * 2


@pytest.mark.parametrize("gone", ["urgent", "holiday"])
def test_the_old_categories_are_refused(env, gone):
    env.sync()
    with pytest.raises(ValueError):
        env.calendar.listing(category=gone)


def test_stored_choices_of_the_old_categories_are_migrated_once(env):
    old = [
        ("u", "urgent", None),
        ("u0", "urgent", 0),
        ("h", "holiday", None),
        ("h1", "holiday", 1),
        ("d", "deadline", 0),
        ("e", "event", None),
        ("n", None, 0),
    ]
    with env.calendar._db:
        env.calendar._db.executemany("INSERT INTO overrides VALUES (?,?,?)", old)
    expected = {
        "u": ("deadline", None),
        "u0": ("deadline", 0),
        "h": ("event", None),
        "h1": ("event", 1),
        "d": ("deadline", 0),
        "e": ("event", None),
        "n": (None, 0),
    }
    for _ in range(2):  # a second start changes nothing
        rows = env.new()._rows("SELECT * FROM overrides")
        assert {r["uid"]: (r["category"], r["notify"]) for r in rows} == expected
        assert len(rows) == len(old)


def test_changing_an_unknown_event(env):
    assert env.calendar.change("0" * 32, completed=True) is None


def test_the_same_event_in_two_calendars_is_listed_once(env):
    env.add(vevent())
    env.add(vevent(), calendar="Shared")
    assert len(env.sync()["events"]) == 1


@pytest.mark.parametrize(
    ("error", "text"),
    [
        (
            AuthorizationError(url="https://x/SECRET", reason="SECRET"),
            "sign-in failed: check the Apple ID and the app-specific password",
        ),
        (ConnectionError("SECRET"), "sync failed (ConnectionError)"),
    ],
)
def test_a_failed_sync_says_so_and_keeps_the_events(env, caplog, error, text):
    env.add(vevent())
    env.sync()
    env.now += 900
    env.error = error
    result = env.sync()
    assert result["error"] == text
    assert result["synced_at"] == "2026-12-01T09:00:00+08:00"
    assert env.titles() == ["Lunch"]
    assert "SECRET" not in caplog.text
    env.error = None
    assert env.sync()["error"] is None


def test_no_calendar_at_all_is_a_failure(env):
    env.add(vevent())
    env.sync()
    env.calendars = {}
    assert env.sync()["error"] == "sync failed: no calendars found"
    assert env.titles() == ["Lunch"]


def test_an_unreadable_calendar_keeps_its_events(env):
    env.add(vevent(uid="1", summary="home"))
    env.add(vevent(uid="2", summary="uni"), calendar="Uni")
    env.sync()
    env.calendars["Uni"] = None
    env.calendars["Home"] = [ics(vevent(uid="3", summary="new"))]
    result = env.sync()
    assert result["error"] == "sync incomplete: 1 calendar(s) could not be read"
    assert env.titles() == ["new", "uni"]


def test_an_unreadable_event_is_reported_and_the_rest_synced(env):
    env.calendars["Home"] = ["not a calendar SECRET", ics(vevent())]
    result = env.sync()
    assert result["error"] == "sync incomplete: 1 event(s) could not be read"
    assert env.titles() == ["Lunch"]


def test_without_credentials(tmp_path):
    calendar = ICloudCalendar(tmp_path / "calendar.sqlite", None)
    calendar.sync()
    assert calendar.enabled is False
    assert calendar.listing() == {"synced_at": None, "error": "not configured", "events": []}
    assert calendar.change("x", completed=True) is None
    assert list(calendar.due(NOW.timestamp())) == []
    assert not (tmp_path / "calendar.sqlite").exists()


def test_an_event_repeating_hourly_is_named_in_the_error_and_the_rest_synced(env):
    env.add(vevent(uid="h", extra="RRULE:FREQ=HOURLY;COUNT=3"))
    env.add(vevent(uid="ok", summary="kept"))
    result = env.sync()
    assert result["error"] == ("sync incomplete: 1 event(s) repeating hourly or more often skipped")
    assert env.titles() == ["kept"]
    env.calendars["Home"].append("broken")
    env.calendars["Uni"] = None
    assert env.sync()["error"] == (
        "sync incomplete: 1 calendar(s) and 1 event(s) could not be read; "
        "1 event(s) repeating hourly or more often skipped"
    )


# -- how often it tries


def refused():
    return AuthorizationError(url="https://x", reason="no")


def test_a_refused_sign_in_backs_off_to_six_hours_until_it_works(env):
    waits = []
    env.error = refused()
    for _ in range(8):
        env.calendar.sync()
        waits.append(env.calendar.pause / 60)
    assert waits == [15, 30, 60, 120, 240, 360, 360, 360]
    assert env.calendar.listing()["error"].startswith("sign-in failed")
    env.error = ConnectionError()
    env.calendar.sync()
    assert env.calendar.pause == 360 * 60  # no success yet
    env.error = None
    env.add(vevent())
    env.calendar.sync()
    assert env.calendar.pause == 5 * 60
    env.error = refused()
    env.calendar.sync()
    assert env.calendar.pause == 15 * 60


def test_a_manual_sync_within_a_minute_of_the_last_try_is_ignored(env):
    woken = env.calendar._wake.is_set
    env.calendar.wake()
    assert woken()  # nothing tried yet
    env.calendar._wake.clear()
    env.error = refused()
    env.calendar.sync()
    env.now += 59
    env.calendar.wake()
    assert not woken()
    env.calendar.wake(force=True)  # to stop
    assert woken()
    env.calendar._wake.clear()
    env.now += 1
    env.calendar.wake()
    assert woken()


def test_an_unchanged_ctag_skips_the_fetch_and_keeps_the_events(env):
    env.tags = {"Home": "1", "Work": "7"}
    env.add(vevent(summary="Lunch"))
    env.add(vevent(uid="w", summary="Standup"), calendar="Work")
    env.sync()
    assert env.read[-1] == ["Home", "Work"]  # the first sync reads everything
    env.now += 60
    env.calendars["Home"].clear()  # gone, but the tag says nothing changed: not looked at
    env.sync()
    assert env.read[-1] == []
    assert sorted(env.titles()) == ["Lunch", "Standup"]
    env.tags["Home"] = "2"
    env.now += 60
    env.sync()
    assert env.read[-1] == ["Home"]
    assert env.titles() == ["Standup"]


def test_every_calendar_is_fetched_whole_each_hour(env):
    env.tags = {"Home": "1"}
    env.add(vevent())
    env.sync()
    env.now += 59 * 60
    env.sync()
    assert env.read[-1] == []
    env.now += 60
    env.sync()
    assert env.read[-1] == ["Home"]


def test_a_calendar_without_a_ctag_is_always_fetched(env):
    env.add(vevent())
    env.sync()
    env.now += 60
    env.sync()
    assert env.read == [["Home"], ["Home"]]
