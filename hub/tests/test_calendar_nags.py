"""The calendar's pushes, through Module 4's scheduler."""

import json
from datetime import datetime, timedelta

import pytest
from test_calendar import KL, Env, kl, vevent, weekly

from v4ult_hub.push import Push


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


class Phone:
    """The push scheduler with this calendar as its source."""

    def __init__(self, env, root):
        self.env, self.root = env, root
        self.sent = []  # (time, payload)
        self.fail = False
        (root / "vault" / "Tasks").mkdir(parents=True)
        self.push = self.new()
        endpoint = "https://web.push.apple.com/phone"
        self.push.subscribe({"endpoint": endpoint, "keys": {"p256dh": "p", "auth": "a"}})

    def new(self):
        vault = self.root / "vault"
        push = Push(vault, self.root, "public", self.send, clock=lambda: self.env.now)
        push.sources.append(self.env.calendar.due)
        return push

    def send(self, subscription, data):
        if self.fail:
            raise ConnectionError
        self.sent.append((datetime.fromtimestamp(self.env.now, KL), json.loads(data)))

    def run(self, start, end):
        """Tick every five minutes from ``start`` to ``end``; when something was sent."""
        before = len(self.sent)
        while start <= end:
            self.env.now = start.timestamp()
            self.push.tick()
            start += timedelta(minutes=5)
        return [at for at, _ in self.sent[before:]]


@pytest.fixture
def phone(env, tmp_path):
    return Phone(env, tmp_path)


def due_at_two(env, summary="Essay due"):
    env.add(vevent(summary=summary, start="20261210T140000"))
    return env.sync()["events"][0]["key"]


def day(number, first=8, last=22):
    return [kl(number, hour) for hour in range(first, last + 1, 2)]


def test_a_deadline_from_a_week_before_until_three_days_after(env, phone):
    due_at_two(env)
    assert phone.run(kl(1, 9), kl(15, 12)) == [
        kl(3, 8),
        kl(7, 8),
        kl(8, 8),
        *day(10),
        *day(11),
        *day(12),
        *day(13, last=14),  # 14:00 is three days overdue: the last
    ]
    titles = {at: payload["title"] for at, payload in phone.sent}
    assert titles[kl(10, 14)] == "Essay due"
    assert titles[kl(10, 16)] == "Overdue: Essay due"


def test_the_payload(env, phone):
    key = due_at_two(env)
    phone.run(kl(3, 8), kl(3, 8))
    assert phone.sent[0][1] == {
        "title": "Essay due",
        "path": "",
        "remind": "2026-12-10T14:00",
        "due": "",
        "tag": f"calendar:{key}",
        "calendar_key": key,
    }


def test_a_deadline_late_at_night_keeps_its_days(env, phone):
    env.add(vevent(summary="Essay due", start="20261210T235900"))
    env.sync()
    assert phone.run(kl(1, 9), kl(11, 8)) == [
        kl(3, 8),
        kl(7, 8),
        kl(8, 8),
        *day(10),
        kl(11, 8),  # the one catch-up for the night
    ]
    assert phone.sent[-2][1]["title"] == "Essay due"
    assert phone.sent[-1][1]["title"] == "Overdue: Essay due"


def test_nothing_is_sent_in_quiet_hours_even_when_a_send_failed(env, phone):
    due_at_two(env)
    phone.fail = True
    phone.run(kl(10, 22), kl(10, 22, 55))
    phone.fail = False
    assert phone.run(kl(10, 23), kl(11, 7, 55)) == []


def test_all_day_deadlines_are_overdue_when_the_day_ends(env, phone):
    env.add(vevent(summary="Report due", start="20261210"))
    env.sync()
    assert phone.run(kl(1, 9), kl(10, 22)) == [kl(3, 8), kl(7, 8), kl(8, 8), *day(10)]
    assert {payload["title"] for _, payload in phone.sent} == {"Report due"}  # not yet over
    first = phone.sent[0][1]
    assert (first["due"], first["remind"]) == ("2026-12-10", "")
    later = phone.run(kl(10, 22, 5), kl(16, 0))
    assert later == [*day(11), *day(12), *day(13)]  # 08:00 on the 14th is past three days
    assert phone.sent[-1][1]["title"] == "Overdue: Report due"


def test_a_longer_all_day_deadline_counts_from_its_last_day(env, phone):
    env.add(vevent(summary="Project", start="20261210", end="20261213"))  # the 10th to the 12th
    env.sync()
    assert phone.run(kl(1, 9), kl(12, 8)) == [kl(5, 8), kl(9, 8), kl(10, 8), *day(12, last=8)]


def test_completing_stops_the_pushes_of_that_occurrence_only(env, phone):
    env.add(weekly())  # the 3rd and the 10th
    first = env.sync()["events"][0]["key"]
    env.calendar.change(first, completed=True)
    assert phone.run(kl(1, 9), kl(7, 9)) == [kl(3, 8), kl(7, 8)]  # next week's


def test_completing_stops_the_nags(env, phone):
    key = due_at_two(env)
    assert phone.run(kl(10, 8), kl(10, 10)) == day(10, last=10)
    env.calendar.change(key, completed=True)
    assert phone.run(kl(10, 10, 5), kl(14, 0)) == []


def test_switching_off_stops_and_urgent_is_a_deadline(env, phone):
    key = due_at_two(env, "urgent: call")
    assert phone.run(kl(3, 8), kl(3, 9)) == [kl(3, 8)]
    env.calendar.change(key, notify=False)
    assert phone.run(kl(3, 9, 5), kl(14, 0)) == []


def test_an_event_notifies_once_an_hour_before(env, phone):
    env.add(vevent(summary="Lunch"))
    env.sync()
    assert phone.run(kl(1, 9), kl(4, 12)) == [kl(3, 13)]
    assert phone.sent[0][1]["title"] == "Lunch"


def test_a_switched_off_event_is_silent(env, phone):
    env.add(vevent(summary="Lunch"))
    env.calendar.change(env.sync()["events"][0]["key"], notify=False)
    assert phone.run(kl(1, 9), kl(4, 12)) == []


def test_an_event_push_ignores_quiet_hours_but_not_its_start(env, phone):
    env.add(vevent(summary="Run", start="20261203T070000"))
    env.sync()
    assert phone.run(kl(3, 7, 5), kl(3, 9)) == []
    assert phone.run(kl(3, 5), kl(3, 7)) == [kl(3, 6)]


@pytest.mark.parametrize(
    ("calendar", "start", "end"),
    [("Home", "20261203", None), ("Home", "20261203", "20261206"), ("Holidays", "20261203", None)],
)
def test_all_day_events_notify_the_evening_before(env, phone, calendar, start, end):
    env.add(vevent(summary="Trip", start=start, end=end), calendar=calendar)
    env.sync()
    assert phone.run(kl(1, 9), kl(7, 12)) == [kl(2, 20)]


def test_a_late_all_day_event_push_waits_out_no_night(env, phone):
    env.add(vevent(summary="Trip", start="20261203"))
    env.sync()
    assert phone.run(kl(2, 23), kl(3, 12)) == []


def test_after_downtime_one_push_each_not_a_burst(env, phone):
    env.add(vevent(uid="1", summary="Essay due", start="20261201T140000"))
    env.add(vevent(uid="2", summary="Old exam", start="20261120T140000"))
    env.sync()
    assert phone.run(kl(2, 11), kl(2, 11, 55)) == [kl(2, 11)]
    assert phone.sent[0][1]["title"] == "Overdue: Essay due"


def test_a_restart_does_not_repeat_a_nag(env, phone):
    due_at_two(env)
    assert phone.run(kl(10, 14), kl(10, 14)) == [kl(10, 14)]
    env.calendar = env.new()
    phone.push = phone.new()
    assert phone.run(kl(10, 14, 5), kl(10, 15, 55)) == []


def test_a_failing_source_does_not_stop_the_reminders(env, phone, tmp_path):
    def broken(now):
        raise RuntimeError

    phone.push.sources[:] = [broken]
    note = "---\ntype: task\nremind: 2026-12-01T09:00\n---\n"
    (tmp_path / "vault" / "Tasks" / "Pay.md").write_text(note, encoding="utf-8")
    assert phone.run(kl(1, 9), kl(1, 9)) == [kl(1, 9)]


# -- what was already over when the calendar was first synced


def test_the_first_sync_does_not_nag_what_was_already_over(env, phone):
    env.add(vevent(uid="1", summary="Past due", start="20261130T140000"))
    env.add(vevent(uid="2", summary="Past report", start="20261130"))
    env.add(vevent(uid="3", summary="Essay due", start="20261201T140000"))
    env.sync()  # on the 1st at 09:00
    env.now += 86400
    env.sync()  # a later sync does not move the line
    env.calendar = env.new()
    phone.push = phone.new()
    phone.run(kl(1, 9), kl(2, 12))
    assert {payload["title"] for _, payload in phone.sent} == {"Essay due", "Overdue: Essay due"}


def test_a_failed_first_attempt_does_not_count_as_the_first_sync(env, phone):
    env.add(vevent(summary="Essay due", start="20261201T140000"))
    env.error = ConnectionError()
    env.sync()
    env.error = None
    env.now = kl(2, 9).timestamp()
    env.sync()
    assert phone.run(kl(2, 10), kl(2, 12)) == []


@pytest.mark.parametrize("clock", ["000000", "073000"])
def test_a_deadline_before_eight_nags_from_the_day_before(env, phone, clock):
    env.add(vevent(summary="Essay due", start=f"20261210T{clock}"))
    env.sync()
    assert phone.run(kl(1, 9), kl(10, 10)) == [
        kl(3, 8),
        kl(7, 8),
        kl(8, 8),
        *day(9),
        *day(10, last=10),
    ]
    titles = {at: payload["title"] for at, payload in phone.sent}
    assert titles[kl(9, 22)] == "Essay due"
    assert titles[kl(10, 8)] == "Overdue: Essay due"


# -- the deploy of these slots over a calendar synced before it


def test_slots_from_before_the_first_run_are_not_sent(env, phone):
    due_at_two(env)  # its first slot: the 3rd at 08:00
    with env.calendar._db:
        env.calendar._db.execute("DELETE FROM meta WHERE key = 'slots_since'")
    env.now = kl(3, 9).timestamp()
    env.calendar = env.new()
    phone.push = phone.new()
    assert phone.run(kl(3, 9), kl(3, 12)) == []
    env.now = kl(7, 9).timestamp()
    env.calendar = env.new()  # a restart does not move the line: 08:00 still goes
    phone.push = phone.new()
    assert phone.run(kl(7, 9), kl(7, 12)) == [kl(7, 9)]
