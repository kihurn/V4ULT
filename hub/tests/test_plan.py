"""Organise in plan mode, with a stand-in for the model."""

from v4ult_hub import organise, plan
from v4ult_hub.organise import _units, organise_text


class FakeModel:
    """Answers ask_json with the next canned plan (a callable gets the user message)."""

    def __init__(self, *plans):
        self.plans = list(plans)
        self.asked: list[str] = []
        self.stats: list[dict] = []

    def deadline(self, budget_s: float = 150.0) -> float:
        return float("inf")

    def ask_json(self, version, system, user, schema, *, num_ctx, num_predict, deadline):
        self.asked.append(user)
        found = self.plans.pop(0) if self.plans else None
        return found(user) if callable(found) else found


NOTE = """meeting notes tuesday

talked to sarah about the q4 budget
marketing spend is way over
grocery list
eggs
oat milk
ask david about the staging errors
"""


def sec(id_, heading, from_=None):
    return {"id": id_, "heading": heading, "from": from_}


def blk(id_, section, parent=None, task=False):
    return {"id": id_, "section": section, "parent": parent, "task": task}


GOOD = {
    "sections": [sec("s1", "Q4 budget"), sec("s2", "Groceries", "b3"), sec("s3", "Staging errors")],
    "blocks": [
        blk("b1", "s1"),
        blk("b2", "s1", parent="b1"),
        blk("b3", "s2"),
        blk("b4", "s2", task=True),
        blk("b5", "s2", task=True),
        blk("b6", "s3", task=True),
    ],
}


def test_a_plan_groups_lines_under_new_headings_and_keeps_every_word():
    result = organise_text(NOTE, FakeModel(GOOD), mode="plan")
    assert result.planned is True
    assert result.text == (
        "# meeting notes tuesday\n\n"
        "## Q4 budget\n- talked to sarah about the q4 budget\n  - marketing spend is way over\n\n"
        "## Grocery list\n- [ ] eggs\n- [ ] oat milk\n\n"
        "## Staging errors\n- [ ] ask david about the staging errors\n"
    )
    assert result.new_headings == ["Q4 budget", "Staging errors"]
    assert [t.text for t in result.todos] == [
        "eggs",
        "oat milk",
        "ask david about the staging errors",
    ]


def test_the_positional_variant_reads_lines_in_order():
    pos = {
        "sections": GOOD["sections"],
        "blocks": [{k: v for k, v in b.items() if k != "id"} for b in GOOD["blocks"]],
    }
    assert (
        organise_text(NOTE, FakeModel(pos), mode="plan", variant="pos").text
        == organise_text(NOTE, FakeModel(GOOD), mode="plan").text
    )


def test_a_plan_that_drops_a_line_falls_back_to_the_rules():
    dropped = {**GOOD, "blocks": GOOD["blocks"][:-1]}
    result = organise_text(NOTE, FakeModel(dropped), mode="plan")
    assert result.planned is False
    assert result.new_headings == []
    assert "ask david about the staging errors" in result.text


def test_no_model_answer_falls_back_to_the_rules():
    assert organise_text(NOTE, FakeModel(None), mode="plan").planned is False
    assert organise_text(NOTE, None, mode="plan").planned is False


def test_lines_mode_is_unchanged_and_reports_no_plan():
    assert organise_text(NOTE).planned is None


def test_a_structured_note_is_left_alone():
    text = "Title\n\n## Mine\n- a point\n- another\n"
    model = FakeModel(GOOD)
    assert organise_text(text, model, mode="plan").text == text
    assert model.asked == []


def check(raw, note=NOTE, variant="ids"):
    units = _units(note.splitlines())
    return plan.check(raw, units, plan.placed(units), variant)


def test_check_refuses_repeated_unknown_and_missing_lines():
    assert isinstance(check({**GOOD, "blocks": GOOD["blocks"] + [blk("b1", "s1")]}), str)
    assert isinstance(check({**GOOD, "blocks": [blk("b9", "s1"), *GOOD["blocks"][1:]]}), str)
    assert isinstance(check({**GOOD, "blocks": [blk("b1", "s9"), *GOOD["blocks"][1:]]}), str)
    assert isinstance(
        check({"sections": [sec("s1", "a"), sec("s1", "b")], "blocks": GOOD["blocks"]}), str
    )
    assert isinstance(check("nonsense"), str)


def test_check_refuses_headings_with_marks_or_too_many_words():
    long = {
        **GOOD,
        "sections": [sec("s1", "one two three four five six seven"), *GOOD["sections"][1:]],
    }
    marked = {**GOOD, "sections": [sec("s1", "## Budget"), *GOOD["sections"][1:]]}
    assert isinstance(check(long), str)
    assert isinstance(check(marked), str)


def test_a_parent_later_or_in_another_section_is_dropped():
    raw = {
        **GOOD,
        "blocks": [
            blk("b1", "s1", parent="b2"),
            blk("b2", "s1"),
            *GOOD["blocks"][2:5],
            blk("b6", "s3", parent="b1"),
        ],
    }
    _, blocks = check(raw)
    units = _units(NOTE.splitlines())
    first, last = plan.placed(units)[0], plan.placed(units)[-1]
    assert blocks[first].parent is None
    assert blocks[last].parent is None


def test_a_heading_that_repeats_a_short_line_becomes_that_line():
    raw = {
        **GOOD,
        "sections": [GOOD["sections"][0], sec("s2", "Grocery list"), GOOD["sections"][2]],
    }
    sections, _ = check(raw)
    assert sections[1][0] == "grocery list" and sections[1][1] is not None


def test_code_moves_with_its_line_and_is_shown_only_as_a_stand_in():
    note = "notes\n\nrun the build\n```\nconst x = 1;\n```\nbuy bread\n"
    model = FakeModel(
        {
            "sections": [sec("s1", "Build"), sec("s2", "Shopping")],
            "blocks": [blk("b1", "s1"), blk("b2", "s2", task=True)],
        }
    )
    result = organise_text(note, model, mode="plan")
    assert result.planned is True
    assert "```\nconst x = 1;\n```" in result.text
    assert "const x" not in model.asked[0]
    assert "[code, table or the like: 3 line(s)" in model.asked[0]


def test_a_long_note_is_planned_in_pieces_that_share_headings():
    lines = [f"point number {n} about the garden shed roof and the gutters" for n in range(60)]
    note = "shed\n\n" + "\n".join(lines) + "\n"
    units = _units(note.splitlines())
    pieces = plan.chunks(units, 1500, "ids")
    assert len(pieces) > 1
    assert sum(map(len, pieces)) == len(plan.placed(units))

    def answer(user):
        count = sum(1 for line in user.splitlines() if line.startswith("b") and "| " in line)
        return {
            "sections": [sec("s1", "Shed")],
            "blocks": [blk(f"b{n}", "s1") for n in range(1, count + 1)],
        }

    model = FakeModel(*[answer] * len(pieces))
    result = organise_text(note, model, mode="plan", ctx=1500)
    assert result.planned is True
    assert [s.title for s in result.sections] == ["Shed"]
    assert "SECTIONS ALREADY USED EARLIER IN THIS NOTE: Shed" in model.asked[1]
    assert all(line in result.text for line in lines)


def test_the_lock_allows_only_the_given_new_headings():
    before = ["a point", "another point"]
    after = ["## Garden", "- a point", "- another point"]
    assert organise.lock_problem(before, after, frozenset({"Garden"})) == ""
    assert organise.lock_problem(before, after) != ""


def test_the_schema_offers_only_real_ids():
    found = plan.schema(3, "ids")
    item = found["properties"]["blocks"]["items"]["properties"]
    assert item["id"]["enum"] == ["b1", "b2", "b3"]
    assert item["parent"]["enum"] == ["b1", "b2", "b3", None]
    assert "id" not in plan.schema(3, "pos")["properties"]["blocks"]["items"]["properties"]
