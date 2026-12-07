from datetime import datetime

from test_cleanup import Hub

from v4ult_hub import conflicts

FACTS = ["lives in Penang", "lives in Kuala Lumpur", "likes tea"]


class Fake:
    model = "m"

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def deadline(self, budget):
        return budget

    def ask_json(self, version, system, user, schema, **kw):
        self.calls.append(user)
        return self.answer


def find(fake, tmp_path, notes=None):
    return conflicts.find(fake, notes or {"people/A.md": FACTS}, tmp_path / "c.json")


def test_conflict_pair_reported(tmp_path):
    assert find(Fake({"pairs": [[0, 1]]}), tmp_path) == [
        ("people/A.md", "lives in Penang", "lives in Kuala Lumpur")
    ]


def test_out_of_range_and_self_pairs_dropped(tmp_path):
    assert find(Fake({"pairs": [[0, 0], [1, 9]]}), tmp_path) == []


def test_model_unavailable_gives_nothing(tmp_path):
    fake = Fake(None)
    assert find(fake, tmp_path) == []
    find(fake, tmp_path)
    assert len(fake.calls) == 2  # not cached: retried


def test_unchanged_note_not_asked_twice(tmp_path):
    fake = Fake({"pairs": [[0, 1]]})
    assert find(fake, tmp_path) == find(fake, tmp_path)
    assert len(fake.calls) == 1
    assert fake.calls[0].startswith("0. lives in Penang\n1. ")


def test_notes_with_one_fact_skipped(tmp_path):
    fake = Fake({"pairs": []})
    assert find(fake, tmp_path, {"people/A.md": ["x"]}) == []
    assert fake.calls == []


def test_total_cap_leaves_the_rest(tmp_path):
    fake, now = Fake({"pairs": []}), [0.0]

    def clock():
        now[0] += 200
        return now[0]

    notes = {f"people/{n}.md": FACTS for n in "ab"}
    notes["people/b.md"] = FACTS[:2]
    conflicts.find(fake, notes, tmp_path / "c.json", clock=clock)
    assert len(fake.calls) == 1


def memory_hub(tmp_path, day, fake):
    hub = Hub(tmp_path)
    hub.now = datetime(2026, 12, day, 12).timestamp()
    hub.cleanup._labeller = fake
    hub.write("people/Sam.md", "".join(f"- {f}\n" for f in FACTS))
    return hub


def test_sunday_run_marks_the_pair(tmp_path):
    fake = Fake({"pairs": [[0, 1]]})
    items = memory_hub(tmp_path, 6, fake).run()
    item = items[("fact_conflict", "people/Sam.md")]
    assert (item.detail, item.fixable) == ("lives in Penang / lives in Kuala Lumpur", False)
    assert len(fake.calls) == 1


def test_weekday_run_makes_no_call(tmp_path):
    fake = Fake({"pairs": [[0, 1]]})
    items = memory_hub(tmp_path, 7, fake).run()
    assert ("fact_conflict", "people/Sam.md") not in items
    assert fake.calls == []
