"""What a task's ``due`` and ``category`` push, through the scheduler."""

import json
from datetime import datetime, timedelta

import pytest
from test_calendar import KL, kl
from test_push import sub

from v4ult_hub.push import Push


class Tasks:
    def __init__(self, root):
        self.root = root
        (root / "Tasks").mkdir()
        self.now = kl(1, 9).timestamp()
        self.sent = []  # (time, payload)
        self.push = self.new()
        self.push.subscribe(sub())
        self.push.tick()  # the first look, on the 1st at 09:00

    def new(self):
        return Push(self.root, self.root / "data", "public", self.send, clock=lambda: self.now)

    def send(self, subscription, data):
        self.sent.append((datetime.fromtimestamp(self.now, KL), json.loads(data)))

    def write(self, due="2026-12-10", name="Essay", **fields):
        fields = {"type": "task", "status": "todo", "due": due} | fields
        head = "".join(f"{key}: {value}\n" for key, value in fields.items())
        (self.root / "Tasks" / f"{name}.md").write_text(f"---\n{head}---\n", encoding="utf-8")

    def run(self, start, end):
        before = len(self.sent)
        while start <= end:
            self.now = start.timestamp()
            self.push.tick()
            start += timedelta(minutes=5)
        return [at for at, _ in self.sent[before:]]


@pytest.fixture
def tasks(tmp_path):
    return Tasks(tmp_path)


def day(number, first=8, last=22):
    return [kl(number, hour) for hour in range(first, last + 1, 2)]


def test_a_dated_deadline_task(tasks):
    tasks.write(category="deadline")
    assert tasks.run(kl(1, 9), kl(16, 0)) == [
        kl(3, 8),
        kl(7, 8),
        kl(8, 8),
        *day(10),
        *day(11),
        *day(12),
        *day(13),
    ]
    assert tasks.sent[0][1] == {
        "title": "Essay",
        "path": "Tasks/Essay.md",
        "remind": "",
        "due": "2026-12-10",
    }
    assert tasks.sent[-1][1]["title"] == "Overdue: Essay"


@pytest.mark.parametrize(
    "due", ["2026-12-10T14:00", "2026-12-10T14:00:00", '"2026-12-10T06:00:00Z"']
)
def test_a_timed_deadline_task(tasks, due):
    # YAML reads a time without a zone as it stands: Kuala Lumpur.
    tasks.write(due=due, category="Deadline")
    assert tasks.run(kl(10, 14), kl(10, 16)) == [kl(10, 14), kl(10, 16)]
    assert [payload["title"] for _, payload in tasks.sent] == ["Essay", "Overdue: Essay"]
    assert tasks.sent[0][1]["remind"] == "2026-12-10T14:00"
    assert tasks.run(kl(13, 14), kl(16, 0)) == [kl(13, 14)]  # three days overdue: the last


@pytest.mark.parametrize("fields", [{}, {"category": "event"}, {"category": "urgent"}])
def test_a_task_is_an_event_unless_it_says_deadline(tasks, fields):
    tasks.write(due="2026-12-10T14:00", **fields)
    assert tasks.run(kl(1, 9), kl(14, 0)) == [kl(10, 13)]


def test_a_dated_event_task_notifies_the_evening_before(tasks):
    tasks.write()
    assert tasks.run(kl(1, 9), kl(14, 0)) == [kl(9, 20)]


def test_done_stops_everything(tasks):
    tasks.write(category="deadline", remind="2026-12-10T12:30")
    assert tasks.run(kl(10, 8), kl(10, 10)) == day(10, last=10)
    tasks.write(category="deadline", remind="2026-12-10T12:30", status="done")
    assert tasks.run(kl(10, 10, 5), kl(14, 0)) == []


@pytest.mark.parametrize("category", ["deadline", "event"])
def test_a_remind_in_the_minute_of_a_slot_pushes_once(tasks, category):
    # The slot: 08:00 a week before, or 20:00 the evening before.
    at = kl(3, 8) if category == "deadline" else kl(9, 20)
    tasks.write(category=category, remind=f"{at:%Y-%m-%dT%H:%M}")
    assert tasks.run(at, at.replace(minute=30)) == [at]


def test_a_remind_goes_beside_the_schedule_even_at_night(tasks):
    tasks.write(category="deadline", remind="2026-12-10T02:00")
    assert tasks.run(kl(10, 2), kl(10, 8)) == [kl(10, 2), kl(10, 8)]


def test_a_failed_push_in_a_shared_minute_is_tried_once_a_minute(tasks):
    def fail(subscription, data):
        raise ConnectionError

    tasks.write(category="deadline", remind="2026-12-03T08:00")
    tasks.push = Push(tasks.root, tasks.root / "data", "public", fail, clock=lambda: tasks.now)
    tasks.run(kl(3, 8), kl(3, 8))
    marks = json.loads((tasks.root / "data" / "push" / "sent.json").read_text())
    assert [mark["tries"] for mark in marks.values()] == [1]


def test_a_restart_does_not_repeat(tasks):
    tasks.write(category="deadline")
    assert tasks.run(kl(10, 8), kl(10, 8)) == [kl(10, 8)]
    tasks.push = tasks.new()
    assert tasks.run(kl(10, 8, 5), kl(10, 9, 55)) == []


def test_what_was_overdue_at_the_first_look_is_not_nagged(tasks):
    tasks.write(due="2026-11-30", name="Old", category="deadline")
    tasks.write(due="2026-12-01", name="Today", category="deadline")
    tasks.push = tasks.new()  # a restart does not move the line
    tasks.run(kl(1, 9), kl(2, 8))
    assert {payload["path"] for _, payload in tasks.sent} == {"Tasks/Today.md"}


@pytest.mark.parametrize(
    "due", ["soon", '"2026-13-01"', "0001-01-01", "9999-12-31", "5", "[1]", '""']
)
def test_an_unusable_due_costs_nothing_else(tasks, due):
    tasks.write(due=due, name="Bad", category="deadline", remind="2026-12-03T08:00")
    tasks.write(due="2026-12-03", name="Good", category="deadline", remind="nonsense")
    tasks.run(kl(3, 8), kl(3, 8))
    assert sorted(payload["title"] for _, payload in tasks.sent) == ["Bad", "Good"]


def first_look(tasks, at):
    """As if the hub with these schedules first ran at ``at``."""
    (tasks.root / "data" / "push" / "since.json").unlink()
    tasks.now = at.timestamp()
    tasks.push = tasks.new()


def test_slots_from_before_the_first_look_are_not_sent(tasks):
    tasks.write(category="deadline")  # a slot on the 3rd at 08:00
    tasks.write(due="2026-12-04", name="Trip")  # one on the 3rd at 20:00
    first_look(tasks, kl(3, 21))
    assert tasks.run(kl(3, 21), kl(3, 22)) == []
    tasks.push = tasks.new()  # a restart does not move the line
    assert tasks.run(kl(7, 9), kl(7, 10)) == [kl(7, 9)]


def test_a_remind_from_before_the_first_look_still_goes(tasks):
    tasks.write(category="deadline", remind="2026-12-03T08:30")
    first_look(tasks, kl(3, 9))
    assert tasks.run(kl(3, 9), kl(3, 10)) == [kl(3, 9)]
    assert tasks.sent[0][1]["remind"] == "2026-12-03T08:30"


@pytest.mark.parametrize("due", ["", '""'])
def test_a_deadline_without_due_is_anchored_on_its_remind(tasks, due):
    fields = {"category": "deadline", "remind": "2026-12-10T14:00"}
    tasks.write(due=due, **fields)
    assert tasks.run(kl(1, 9), kl(10, 16)) == [
        kl(3, 8),
        kl(7, 8),
        kl(8, 8),
        *day(10, last=16),  # 14:00 once: the remind and the slot are one push
    ]
    assert tasks.sent[-1][1] == {
        "title": "Overdue: Essay",
        "path": "Tasks/Essay.md",
        "remind": "2026-12-10T14:00",
        "due": "",
    }


def test_an_event_without_due_only_reminds(tasks):
    tasks.write(due="", remind="2026-12-10T14:00")
    assert tasks.run(kl(1, 9), kl(11, 0)) == [kl(10, 14)]


def test_an_unusable_due_is_not_replaced_by_the_remind(tasks):
    tasks.write(due="soon", category="deadline", remind="2026-12-10T14:00")
    assert tasks.run(kl(1, 9), kl(11, 0)) == [kl(10, 14)]
