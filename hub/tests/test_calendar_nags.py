"""The nags, through Module 4's scheduler."""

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
    env.add(vevent(summary=summary, start="20261203T140000"))
    return env.sync()["events"][0]["key"]


def test_a_deadline_nags_from_a_day_before_until_three_days_after(env, phone):
    due_at_two(env)
    assert phone.run(kl(1, 9), kl(8, 12)) == [
        kl(2, 14),
        # 12 hours before is 02:00: the night's slots become one push at 08:00.
        *[kl(day, hour) for day in (3, 4, 5) for hour in range(8, 23, 2)],
        *[kl(6, hour) for hour in range(8, 15, 2)],  # 14:00 is three days overdue: the last
    ]


def test_the_payload(env, phone):
    key = due_at_two(env)
    phone.run(kl(2, 14), kl(2, 14))
    assert phone.sent[0][1] == {
        "title": "Essay due",
        "path": "",
        "remind": "2026-12-03T14:00",
        "due": "",
        "tag": f"calendar:{key}",
        "calendar_key": key,
    }
    phone.run(kl(3, 16), kl(3, 16))
    assert phone.sent[-1][1]["title"] == "Overdue: Essay due"


def test_the_night_gets_one_catch_up_at_eight(env, phone):
    env.add(vevent(summary="Essay due", start="20261203T223000"))
    env.sync()
    # A day before is 22:30, then 10:30, 12:30 ... 22:30, 00:30 ... 06:30, 08:30.
    assert phone.run(kl(2, 22), kl(4, 10, 45)) == [
        kl(2, 22, 30),
        *[kl(3, hour, 30) for hour in range(10, 23, 2)],
        kl(4, 8),
        kl(4, 8, 30),
        kl(4, 10, 30),
    ]


def test_nothing_is_sent_in_quiet_hours_even_when_a_send_failed(env, phone):
    env.add(vevent(summary="Essay due", start="20261203T223000"))
    env.sync()
    phone.fail = True
    phone.run(kl(2, 22, 30), kl(2, 22, 55))
    phone.fail = False
    assert phone.run(kl(2, 23), kl(3, 7, 55)) == []


def test_all_day_deadlines_are_due_when_the_day_ends(env, phone):
    env.add(vevent(summary="Report due", start="20261203"))
    env.sync()
    # Counted from the start of the 3rd: a day before is quiet, 12 hours before is noon.
    assert phone.run(kl(1, 9), kl(3, 10, 5)) == [
        kl(2, 8),
        *[kl(2, hour) for hour in range(12, 23, 2)],
        kl(3, 8),
        kl(3, 10),
    ]
    assert {payload["title"] for _, payload in phone.sent} == {"Report due"}  # not yet over
    first = phone.sent[0][1]
    assert (first["title"], first["due"], first["remind"]) == ("Report due", "2026-12-03", "")
    later = phone.run(kl(3, 22), kl(9, 0))
    assert later[:2] == [kl(3, 22), kl(4, 8)]
    assert later[-1] == kl(6, 22)  # midnight on the 7th is quiet, and 08:00 is past three days
    assert phone.sent[-1][1]["title"] == "Overdue: Report due"


def test_completing_stops_the_nags_of_that_occurrence_only(env, phone):
    env.add(weekly())
    first = env.sync()["events"][0]["key"]
    assert phone.run(kl(2, 14), kl(3, 9)) == [kl(2, 14), kl(3, 8)]
    env.calendar.change(first, completed=True)
    assert phone.run(kl(3, 9, 5), kl(9, 13)) == []
    assert phone.run(kl(9, 13, 5), kl(9, 14)) == [kl(9, 14)]  # next week's


def test_switching_off_stops_and_urgent_nags_like_a_deadline(env, phone):
    key = due_at_two(env, "urgent: call")
    assert phone.run(kl(2, 14), kl(3, 8)) == [kl(2, 14), kl(3, 8)]
    env.calendar.change(key, notify=False)
    assert phone.run(kl(3, 8, 5), kl(5, 0)) == []


def test_an_event_notifies_once_and_only_when_switched_on(env, phone):
    env.add(vevent(summary="Lunch"))
    key = env.sync()["events"][0]["key"]
    assert phone.run(kl(2, 9), kl(3, 15)) == []
    env.calendar.change(key, notify=True)
    assert phone.run(kl(3, 9), kl(3, 15)) == [kl(3, 13, 30)]


def test_an_event_push_ignores_quiet_hours_but_not_its_start(env, phone):
    env.add(vevent(summary="Run", start="20261203T070000"))
    key = env.sync()["events"][0]["key"]
    env.calendar.change(key, notify=True)
    assert phone.run(kl(3, 7, 5), kl(3, 9)) == []
    assert phone.run(kl(3, 6), kl(3, 7)) == [kl(3, 6, 30)]


@pytest.mark.parametrize(
    ("calendar", "start"), [("Home", "20261203"), ("Holidays", "20261203T200000")]
)
def test_all_day_events_and_holidays_notify_at_eight(env, phone, calendar, start):
    env.add(vevent(summary="Trip", start=start), calendar=calendar)
    key = env.sync()["events"][0]["key"]
    assert phone.run(kl(2, 9), kl(3, 7)) == []
    env.calendar.change(key, notify=True)
    assert phone.run(kl(3, 7, 5), kl(4, 12)) == [kl(3, 8)]


def test_after_downtime_one_push_each_not_a_burst(env, phone):
    env.add(vevent(uid="1", summary="Essay due", start="20261201T140000"))
    env.add(vevent(uid="2", summary="Old exam", start="20261120T140000"))
    env.sync()
    assert phone.run(kl(2, 11), kl(2, 11, 55)) == [kl(2, 11)]
    assert phone.sent[0][1]["title"] == "Overdue: Essay due"


def test_a_restart_does_not_repeat_a_nag(env, phone):
    due_at_two(env)
    assert phone.run(kl(2, 14), kl(2, 14)) == [kl(2, 14)]
    env.calendar = env.new()
    phone.push = phone.new()
    assert phone.run(kl(2, 14, 5), kl(2, 20)) == []


def test_a_failing_source_does_not_stop_the_reminders(env, phone, tmp_path):
    def broken(now):
        raise RuntimeError

    phone.push.sources[:] = [broken]
    note = "---\ntype: task\nremind: 2026-12-01T09:00\n---\n"
    (tmp_path / "vault" / "Tasks" / "Pay.md").write_text(note, encoding="utf-8")
    assert phone.run(kl(1, 9), kl(1, 9)) == [kl(1, 9)]


def test_a_longer_all_day_deadline_counts_from_its_last_day(env, phone):
    env.add(vevent(summary="Project", start="20261203", end="20261206"))  # the 3rd to the 5th
    env.sync()
    assert phone.run(kl(1, 9), kl(4, 9)) == [kl(4, 8)]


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
