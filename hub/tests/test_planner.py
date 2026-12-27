"""Timers: durations, the store, undo, the ring loop and ``today``."""

import asyncio
import threading
import time
from datetime import datetime

import pytest
from test_calendar import Env as CalendarEnv
from test_calendar import vevent

from v4ult_hub.planner import (
    Planner,
    PlannerError,
    parse_duration,
    push_payload,
    ring_by,
    split_text,
)
from v4ult_hub.schedule import ZONE

# A Sunday.
NOW = datetime(2026, 12, 27, 18, 32, tzinfo=ZONE).timestamp()


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("5s", 5),
        ("30 sec", 30),
        ("45secs", 45),
        ("1 second and 10 seconds", 11),
        ("10m", 600),
        ("10 MIN", 600),
        ("2 mins", 120),
        ("1 minute", 60),
        ("3 minutes", 180),
        ("2h", 7200),
        ("1 hr", 3600),
        ("2hrs", 7200),
        ("1 Hour", 3600),
        ("24 hours", 86400),
        ("1.5h", 5400),
        ("1h 30m", 5400),
        ("1h30m", 5400),
        ("1h, 30m", 5400),
        ("1 hour and 30 minutes", 5400),
    ],
)
def test_parse_duration(text, seconds):
    assert parse_duration(text) == seconds


@pytest.mark.parametrize(
    ("text", "detail"),
    [
        ("10x", "say a unit"),
        ("", "say a unit"),
        ("10", "say a unit"),
        ("timer", "say a unit"),
        ("10m pasta", "say a unit"),
        ("0m", "5 seconds to 24 hours"),
        ("4s", "5 seconds to 24 hours"),
        ("25h", "5 seconds to 24 hours"),
        ("9" * 400 + "h", "5 seconds to 24 hours"),
        ("1m" * 400, "say a unit"),
    ],
)
def test_parse_duration_refuses(text, detail):
    with pytest.raises(PlannerError, match=detail) as refused:
        parse_duration(text)
    assert refused.value.status == 422


@pytest.mark.parametrize(
    ("text", "seconds", "label"),
    [
        ("10m pasta", 600, "pasta"),
        ("pasta 10 min", 600, "pasta"),
        ("for 1h 30m laundry", 5400, "laundry"),
        ("timer 10m pasta", 600, "pasta"),
        ("10m for pasta", 600, "pasta"),
        ("timer of 10m", 600, ""),
        ("10 pasta", 600, "pasta"),
        ("pasta 10", 600, "pasta"),
        ("1.5", 90, ""),
        ("b2b call 10m", 600, "b2b call"),
        ("2 eggs 10m", 600, "2 eggs"),
        ("10mangoes 5", 300, "10mangoes"),
        ("forest walk 20m", 1200, "forest walk"),
        ("10m, tea\x00\x1b\u202e\ud800", 600, "tea"),
        ("1m " + "x" * 90, 60, "x" * 80),
    ],
)
def test_split_text(text, seconds, label):
    assert split_text(text) == (seconds, label)


@pytest.mark.parametrize("text", ["", "timer", "pasta", "10x", "0m", "25h tea", "m" * 501])
def test_split_text_refuses(text):
    with pytest.raises(PlannerError):
        split_text(text)


class Env:
    def __init__(self, root):
        self.path = root / "planner.sqlite"
        self.calendar = CalendarEnv(root)
        self.now = self.calendar.now = NOW
        self.rang = []
        self.planner = self.new()

    def new(self):
        return Planner(self.path, self.calendar.calendar, clock=lambda: self.now)

    def start(self, duration="10m", label="", **more):
        return self.planner.start(duration=duration, label=label, **more)

    def states(self):
        return [(t["label"], t["state"]) for t in self.planner.listing()["timers"]]

    def tick(self, after, planner=None):
        """One pass of the loop at ``NOW + after``; the rings are joined."""
        self.now = NOW + after
        before = set(threading.enumerate())
        pause = (planner or self.planner)._tick(self.rang.append)
        for thread in set(threading.enumerate()) - before:
            thread.join(5)
        return pause


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def refused(call, status, detail):
    with pytest.raises(PlannerError) as error:
        call()
    assert (error.value.status, error.value.detail) == (status, detail)


def test_start(env):
    result = env.start("10m", "pasta")
    timer = result["timer"]
    assert result["say"] == "Timer for 10 min (pasta), ends 18:42."
    assert not result["existing"] and result["change"]
    assert timer == {
        "id": timer["id"],
        "label": "pasta",
        "seconds": 600,
        "started_at": NOW,
        "ends_at": NOW + 600,
        "state": "running",
    }
    listing = env.planner.listing()
    assert listing == {"now": NOW, "version": 1, "helper": False, "timers": [timer]}


def test_start_shows_seconds_for_a_short_timer(env):
    assert env.start("90s")["say"] == "Timer for 1 min 30 s, ends 18:33:30."
    assert env.planner.start(text="1h 30m")["say"] == "Timer for 1 h 30 min, ends 20:02."


def test_start_takes_text_or_duration(env):
    for given in ({}, {"text": "1m", "duration": "1m"}):
        refused(
            lambda given=given: env.planner.start(**given),
            422,
            "send text or duration, one of the two",
        )
    refused(lambda: env.start("10"), 422, "say a unit, such as 30s, 10m or 1h 30m")


def test_the_same_start_twice_is_one_timer(env):
    first = env.start("10m", "pasta")
    env.now += 59
    again = env.start("600s", "pasta")
    assert again["existing"] and again["change"] == first["change"]
    assert again["timer"] == first["timer"]
    assert env.planner.listing()["version"] == 1

    assert not env.start("10m", "rice")["existing"]
    assert not env.start("11m", "pasta")["existing"]
    assert not env.start("10m", "pasta", another=True)["existing"]
    env.now += 61
    assert not env.start("10m", "rice")["existing"]
    assert len(env.planner.listing()["timers"]) == 5


def test_a_cancelled_timer_can_be_started_again(env):
    env.start("10m")
    env.planner.cancel()
    assert not env.start("10m")["existing"]


def test_at_most_fifty_running(env):
    for _ in range(50):
        env.start("1h", another=True)
    refused(lambda: env.start("1h", another=True), 429, "there are already 50 timers running")
    assert env.start("1h")["existing"]  # a repeat of one of them still answers


def test_cancel_the_only_one(env):
    timer = env.start("10m", "pasta")["timer"]
    result = env.planner.cancel("  ")
    assert result["cancelled"] == timer and result["choices"] == []
    assert result["say"] == "Cancelled the timer for 10 min (pasta)."
    assert env.states() == []
    refused(env.planner.cancel, 404, "no timer is running")


def test_cancel_by_id_label_and_part(env):
    pasta = env.start("10m", "Pasta")["timer"]
    env.start("20m", "pasta sauce")
    env.start("30m", "100% rye")
    assert env.planner.cancel("PASTA")["cancelled"] == pasta  # the exact label first
    assert env.planner.cancel("sauc")["cancelled"]["label"] == "pasta sauce"
    refused(lambda: env.planner.cancel("%z"), 404, "no running timer is called that")
    other = env.start("5m", "tea")["timer"]
    assert env.planner.cancel(other["id"])["cancelled"] == other


def test_two_matches_cancel_nothing(env):
    env.start("10m", "egg one")
    env.start("20m", "egg two")
    version = env.planner.listing()["version"]
    for which in ("egg", None):
        result = env.planner.cancel(which)
        assert (result["cancelled"], result["change"]) == (None, None)
        assert [t["label"] for t in result["choices"]] == ["egg one", "egg two"]
    assert env.planner.listing()["version"] == version
    assert env.states() == [("egg one", "running"), ("egg two", "running")]


def test_undo_a_start_and_a_cancel(env):
    started = env.start("10m", "pasta")
    cancelled = env.planner.cancel()
    env.now += 60
    said = env.planner.undo(cancelled["change"])["say"]
    assert said == "Undone: the timer for 10 min (pasta) is running again, ends 18:42."
    assert env.planner.listing()["timers"] == [started["timer"]]  # the first end
    refused(lambda: env.planner.undo(cancelled["change"]), 409, "that changed since")

    said = env.planner.undo(started["change"])["say"]
    assert said == "Undone: the timer for 10 min (pasta) is cancelled."
    assert env.states() == []
    # As the first cancel left it, but that change was already undone.
    refused(lambda: env.planner.undo(cancelled["change"]), 409, "that changed since")
    refused(lambda: env.planner.undo(started["change"]), 409, "that changed since")
    refused(lambda: env.planner.undo("nope"), 404, "no such change")


def test_undo_refuses_what_moved_on(env):
    started = env.start("10m")
    env.tick(600)
    refused(lambda: env.planner.undo(started["change"]), 409, "that changed since")
    env.start("10m")
    cancelled = env.planner.cancel()
    env.now += 600
    refused(lambda: env.planner.undo(cancelled["change"]), 409, "its time has passed")


def test_dismiss(env):
    timer = env.start("10m")["timer"]
    env.planner.dismiss(timer["id"])  # nothing to be done with yet
    assert env.states() == [("", "running")]
    env.tick(600)
    version = env.planner.listing()["version"]
    env.planner.dismiss(timer["id"])
    assert env.states() == []
    env.planner.dismiss(timer["id"])
    assert env.planner.listing()["version"] == version + 1
    refused(lambda: env.planner.dismiss("nope"), 404, "no such timer")


def test_done_a_moment_early_means_no_ring(env):
    timer = env.start("10m")["timer"]
    env.now += 598
    env.planner.dismiss(timer["id"])
    env.tick(600)
    assert env.rang == [] and env.states() == []


def test_rings_once_and_stays_listed_for_ten_minutes(env):
    env.start("10m", "pasta")
    assert env.tick(598) == pytest.approx(2)
    assert env.rang == []
    assert env.tick(600) == 5
    env.tick(601)
    assert [(t["label"], t["state"]) for t in env.rang] == [("pasta", "rung")]
    assert env.states() == [("pasta", "rung")]
    env.now = NOW + 600 + 599
    assert env.states() == [("pasta", "rung")]
    env.now += 2
    assert env.states() == []


def test_running_first_then_ended(env):
    env.start("1m", "old")
    env.tick(60)
    env.start("1h", "late")
    env.start("5m", "soon")
    assert [label for label, _ in env.states()] == ["soon", "late", "old"]


@pytest.mark.parametrize(("late", "state", "rings"), [(120, "rung", 1), (121, "missed", 0)])
def test_after_a_restart(env, late, state, rings):
    env.start("10m", "pasta")
    again = env.new()
    env.now = NOW + 600 + late
    env.tick(600 + late, again)
    assert len(env.rang) == rings
    assert [t["state"] for t in again.listing()["timers"]] == [state]
    env.tick(600 + late + 1, env.new())
    assert len(env.rang) == rings


def test_missed_hours_ago_is_still_shown(env):
    env.start("10m", "pasta")
    env.tick(4 * 3600)
    assert env.states() == [("pasta", "missed")]


def test_version_grows_across_a_restart(env):
    env.start()
    env.planner.cancel()
    again = env.new()
    assert again.listing()["version"] == 2
    again.start(duration="1m")
    assert again.listing()["version"] == 3


def test_old_timers_and_changes_are_dropped_on_start(env):
    change = env.start("10m")["change"]
    env.now = NOW + 6 * 86400
    assert env.new()._db.execute("SELECT COUNT(*) FROM changes").fetchone()[0] == 1
    env.now = NOW + 8 * 86400
    again = env.new()
    assert again._db.execute("SELECT COUNT(*) FROM timers").fetchone()[0] == 0
    refused(lambda: again.undo(change), 404, "no such change")


def test_concurrent_starts(env):
    together = threading.Barrier(20)
    results = []

    def start():
        together.wait()
        results.append(env.start("10m", "pasta"))

    threads = [threading.Thread(target=start) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert len(results) == 20 and sum(not r["existing"] for r in results) == 1
    assert env.planner.listing()["version"] == 1


@pytest.fixture
def running(tmp_path):
    """A planner on the real clock with its loop running; ``rang`` gets ``(timer, when)``."""
    planner = Planner(tmp_path / "planner.sqlite", None)
    stop, rang = threading.Event(), []
    behaviour = []

    def ring(timer):
        rang.append((timer["label"], time.time()))
        if behaviour:
            behaviour[0](timer)

    thread = threading.Thread(target=planner.run, args=(stop, ring), daemon=True)
    thread.start()
    planner.behaviour, planner.rang = behaviour, rang
    yield planner
    stop.set()
    planner.wake()
    thread.join(5)
    assert not thread.is_alive()


def until(condition, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        time.sleep(0.05)
    return condition()


def test_the_loop_rings_on_time_despite_a_slow_and_a_failing_ring(running, caplog):
    release = threading.Event()

    def behave(timer):
        if timer["label"] == "slow":
            release.wait(20)
        else:
            raise RuntimeError("secret label")

    running.behaviour.append(behave)
    time.sleep(0.2)  # asleep with nothing to do: a start must wake it
    first = running.start(duration="5s", label="slow")["timer"]
    second = running.start(duration="6s", label="broken")["timer"]
    third = running.start(duration="7s", label="last")["timer"]
    assert until(lambda: len(running.rang) == 3, 30)  # generous: a busy machine is slow to start
    release.set()
    for (label, when), timer in zip(running.rang, (first, second, third), strict=True):
        assert label == timer["label"]
        assert -0.05 < when - timer["ends_at"] < 0.8
    assert "could not ring a timer: RuntimeError" in caplog.text
    assert "secret" not in caplog.text


def test_wait_returns_at_once_on_a_change(env):
    async def waited(after, wait, change=None):
        began = time.monotonic()
        if change:
            threading.Timer(0.3, change).start()
        await env.planner.wait(after, wait)
        return time.monotonic() - began

    version = env.planner.listing()["version"]
    assert asyncio.run(waited(version, 0)) < 0.1
    assert asyncio.run(waited(version + 1, 5)) < 0.1
    assert asyncio.run(waited(None, 5)) < 0.1
    assert asyncio.run(waited(version, float("nan"))) < 0.1
    assert 0.9 < asyncio.run(waited(version, 1)) < 2
    assert 0.25 < asyncio.run(waited(version, 5, env.start)) < 2
    env.planner.closing = lambda: True
    assert asyncio.run(waited(env.planner.listing()["version"], 5)) < 0.1


def test_helper_is_present_for_thirty_seconds(env):
    assert not env.planner.listing()["helper"]
    assert env.planner.listing(helper=True)["helper"]
    env.now += 29
    assert env.planner.listing()["helper"]
    env.now += 2
    assert not env.planner.listing()["helper"]
    assert env.planner.listing()["version"] == 0


class Sent:
    enabled = True

    def __init__(self):
        self.calls = []

    def deliver(self, payload, ttl=None, skip=None):
        self.calls.append((payload, ttl, skip))


def test_the_ring_pushes(env):
    push = Sent()
    timer = env.start("10m")["timer"]
    ring = ring_by(push, env.planner)
    ring(timer)
    env.planner.helper_seen()
    ring(timer | {"label": "pasta"})
    (plain, ttl, skip), (named, _, with_helper) = push.calls
    assert plain == {"title": "Timer", "body": "Time's up (10 min)", "tag": f"timer-{timer['id']}"}
    assert named == push_payload(timer | {"label": "pasta"}) and named["title"] == "pasta"
    assert ttl == 120 and skip is None
    assert not with_helper({"endpoint": "https://web.push.apple.com/x"})
    assert with_helper({"endpoint": "https://fcm.googleapis.com/x"})
    push.enabled = False
    ring(timer)
    assert len(push.calls) == 2


def test_today(env):
    env.calendar.add(
        vevent("a", "Dinner", "20261227T200000", "20261227T210000", "LOCATION:Home"),
        vevent("b", "Lunch tomorrow", "20261228T120000", "20261228T130000"),
        vevent("c", "Report due " + "x" * 300, "20261201T090000", "20261201T100000"),
        vevent("d", "Slides deadline", "20270110T090000", "20270110T100000"),
        vevent("e", "Far deadline", "20270111T090000", "20270111T100000"),
        vevent("f", "Essay due", "20261227", "20261228"),
        vevent("g", "Done deadline", "20261228T090000", "20261228T100000"),
    )
    env.calendar.sync()
    done = env.calendar.one("Done deadline")["key"]
    env.calendar.calendar.change(done, completed=True)
    env.start("10m", "pasta")
    env.now += 30

    found = env.planner.today()
    assert found["now"] == "Sun 27 Dec 2026 18:32" and found["day"] == "2026-12-27"
    assert found["timers"] == [{"label": "pasta", "left": "9 min 30 s", "ends": "18:42"}]
    assert found["events"] == [
        {
            "title": "Dinner",
            "start": "2026-12-27T20:00:00+08:00",
            "end": "2026-12-27T21:00:00+08:00",
            "all_day": False,
            "location": "Home",
        }
    ]
    deadlines = [(e["title"][:10], e["days_left"]) for e in found["deadlines"]]
    assert deadlines == [("Report due", -26), ("Essay due", 0), ("Slides dea", 14)]
    assert len(found["deadlines"][0]["title"]) == 200
    assert found["calendar_error"] is None

    tomorrow = env.planner.today("Tomorrow")
    assert tomorrow["day"] == "2026-12-28" and tomorrow["timers"] == []
    assert [e["title"] for e in tomorrow["events"]] == ["Lunch tomorrow"]
    assert tomorrow["deadlines"][-1]["title"] == "Far deadline"
    assert tomorrow["deadlines"][-1]["days_left"] == 15  # from today, not the day asked
    assert env.planner.today("sunday")["day"] == "2026-12-27"
    assert env.planner.today("Monday")["day"] == "2026-12-28"
    assert env.planner.today("2027-01-02")["day"] == "2027-01-02"
    for bad in ("", "someday", "9999-12-31"):
        with pytest.raises(PlannerError):
            env.planner.today(bad)
