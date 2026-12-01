"""Clean up with the local model's judgment calls. The model here is a fake."""

import itertools
import json
from pathlib import Path
from random import Random

import pytest
import requests
from test_format import PIECES, app_client, words

from v4ult_hub import format as fmt
from v4ult_hub import labels
from v4ult_hub.config import HubSettings

FIXTURES = Path(__file__).parent / "fixtures" / "format_model"
HEADINGS = {"entity recognition", "relationship extraction"}
TERMS = ("Computational Powers (GPUs)", "Max pooling", "batch size", "examples")


class Reply:
    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"message": {"content": self.content}}


def is_heading(body):
    return "heading" in body["format"]["properties"]["answers"]["items"].get("enum", [])


def sensible(body):
    """Headings from the list; the term of a bullet that opens with a known one."""
    asked = body["messages"][1]["content"]
    if is_heading(body):
        line = asked.split("\n")[0].removeprefix("LINE: ")
        return json.dumps({"answers": ["heading" if line in HEADINGS else "entry"]})
    bullets = [row.split("| ", 1)[1] for row in asked.split("\n")]
    found = [next((t for t in TERMS if b.startswith(t)), "") for b in bullets]
    return json.dumps({"answers": found})


class Model:
    """Stands in for Ollama: ``reply(body)`` gives the message's content, or raises."""

    def __init__(self, monkeypatch, reply=sensible):
        self.reply, self.bodies, self.urls = reply, [], []

        def post(session, url, json, timeout):
            self.urls.append(url)
            self.bodies.append(json)
            return Reply(self.reply(json))

        monkeypatch.setattr(requests.Session, "post", post)


def labeller(tmp_path, **kwargs):
    return labels.Labeller("http://127.0.0.1:11434", "small:1b", 0, tmp_path, **kwargs)


def clean(text, tmp_path, name="notes"):
    result = fmt.format_text(text, name=name, layout=fmt.model_layout(labeller(tmp_path)))
    return result, fmt.apply_changes(text, result.changes)


def rules(text, name="notes"):
    return fmt.apply_changes(text, fmt.format_text(text, name=name).changes)


def note():
    return (FIXTURES / "midterm-notes.in.md").read_text(encoding="utf-8")


def test_golden_midterm_notes(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    result, out = clean(note(), tmp_path)
    assert result.rejected == 0
    assert out == (FIXTURES / "midterm-notes.out.md").read_text(encoding="utf-8")
    assert words(out) == words(note())
    assert out != rules(note())
    calls = len(model.bodies)
    # Formatted: nothing more to do, whatever the model would now say.
    model.reply = lambda body: pytest.fail("a formatted note is not asked about")
    assert clean(out, tmp_path)[0].changes == []
    assert len(model.bodies) == calls


def test_a_second_press_gives_the_same_result_from_memory(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    first = clean(note(), tmp_path)
    calls = len(model.bodies)
    model.reply = lambda body: pytest.fail("already answered")
    assert clean(note(), tmp_path) == first
    assert len(model.bodies) == calls


def test_another_model_is_asked_afresh(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    clean(note(), tmp_path)
    calls = len(model.bodies)
    other = labels.Labeller("http://127.0.0.1:11434", "other:1b", 0, tmp_path)
    fmt.format_text(note(), layout=fmt.model_layout(other))
    assert len(model.bodies) == 2 * calls


def test_a_note_without_headings_settles_too(tmp_path, monkeypatch):
    text = "- Max pooling, takes the largest value\n- one more point"
    model = Model(monkeypatch)
    _, out = clean(text, tmp_path)
    assert out == "- **Max pooling**, takes the largest value\n- one more point"
    calls = len(model.bodies)
    assert clean(out, tmp_path)[0].changes == []
    assert len(model.bodies) == calls


def test_a_markdown_note_is_not_asked_about(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    assert clean("## Mine\n- Max pooling, takes it", tmp_path)[0].changes == []
    assert model.bodies == []


def test_the_request(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    clean(note(), tmp_path)
    assert set(model.urls) == {"http://127.0.0.1:11434/api/chat"}
    for body in model.bodies:
        assert body["model"] == "small:1b" and body["keep_alive"] == "2m"
        assert body["think"] is False and body["stream"] is False
        assert body["options"] | {"temperature": 0, "seed": 1, "num_gpu": 0} == body["options"]
        count = body["format"]["properties"]["answers"]["minItems"]
        assert count == (1 if is_heading(body) else count) and count <= 8


def test_default_settings_use_this_machine_on_the_cpu(tmp_path):
    settings = HubSettings(vault_path=tmp_path, data_dir=tmp_path, token="t")
    assert settings.format_model == "granite4.1:3b"
    assert settings.format_url == "http://127.0.0.1:11434"
    assert settings.format_num_gpu == 0


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"answers": []}',
        '{"answers": ["heading", "heading"]}',
        '{"answers": ["subheading"]}',
        '{"answers": [7]}',
        '{"answers": "heading"}',
        '{"other": 1}',
        "[]",
        "null",
    ],
)
def test_an_unusable_answer_leaves_it_to_the_rules(tmp_path, monkeypatch, content):
    model = Model(monkeypatch, lambda body: content)
    result, out = clean(note(), tmp_path)
    assert out == rules(note()) and result.rejected == 0
    assert len(model.bodies) > 1  # the next question is still asked
    assert not (tmp_path / "format" / "labels.json").exists()


def test_one_bad_chunk_does_not_lose_the_others(tmp_path, monkeypatch):
    Model(monkeypatch, lambda body: "x" if is_heading(body) else sensible(body))
    _, out = clean(note(), tmp_path)
    assert "- **Computational Powers (GPUs)**, where" in out
    assert "## relationship extraction" not in out


@pytest.mark.parametrize("error", [requests.ConnectionError, requests.ReadTimeout])
def test_no_model_means_the_rules_alone_after_one_try(tmp_path, monkeypatch, error):
    def fail(body):
        raise error("no")

    model = Model(monkeypatch, fail)
    assert clean(note(), tmp_path)[1] == rules(note())
    assert len(model.bodies) == 1


def test_an_error_status_means_the_rules(tmp_path, monkeypatch):
    model = Model(monkeypatch)

    def refused(self):
        raise requests.HTTPError("404 model not found")

    monkeypatch.setattr(Reply, "raise_for_status", refused)
    assert clean(note(), tmp_path)[1] == rules(note())
    assert len(model.bodies) == 1


def test_a_bug_in_asking_means_the_rules(tmp_path, monkeypatch):
    monkeypatch.setattr(fmt, "judge", lambda *args: 1 / 0)
    assert clean(note(), tmp_path)[1] == rules(note())


def test_asking_stops_when_the_time_is_up(tmp_path, monkeypatch):
    now = [0.0]

    def slow(body):
        now[0] += 100
        return sensible(body)

    model = Model(monkeypatch, slow)
    lab = labeller(tmp_path, clock=lambda: now[0])
    fmt.format_text(note(), layout=fmt.model_layout(lab))
    assert len(model.bodies) == 2  # 150 s of budget, 100 s a call


def test_a_busy_model_is_not_waited_for_past_the_deadline(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    lab = labeller(tmp_path)
    asked = [(labels._HEADING, ["LINE: a"])]
    lab._lock.acquire()
    assert lab.answers(asked, lab.deadline() - labels.BUDGET_S + 0.05) == [[None]]
    assert lab.answers(asked, lab.deadline() - 2 * labels.BUDGET_S) == [[None]]
    assert model.bodies == []
    lab._lock.release()
    assert lab.answers(asked, lab.deadline()) == [["entry"]]
    assert not lab._lock.locked()


def test_the_lock_is_freed_after_a_failure(tmp_path, monkeypatch):
    lab = labeller(tmp_path)
    monkeypatch.setattr(lab, "_read", lambda: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        lab.answers([], lab.deadline())
    assert not lab._lock.locked()


def test_only_the_first_call_waits_for_a_cold_model(tmp_path, monkeypatch):
    Model(monkeypatch)
    waits = []
    post = requests.Session.post

    def timed(session, url, json, timeout):
        waits.append(timeout[1])
        return post(session, url, json=json, timeout=timeout)

    monkeypatch.setattr(requests.Session, "post", timed)
    clean(note(), tmp_path)
    assert waits[0] == 90 and len(waits) > 1 and set(waits[1:]) == {60}


def test_answers_in_use_are_the_last_forgotten(tmp_path, monkeypatch):
    monkeypatch.setattr(labels, "_CACHE_ENTRIES", 2)
    model = Model(monkeypatch)
    lab = labeller(tmp_path)

    def ask(*lines):
        lab.answers([(labels._HEADING, [f"LINE: {line}"]) for line in lines], lab.deadline())

    ask("a")
    ask("b")
    ask("a")  # used again, in a request with nothing new
    ask("c")  # "b" goes, not "a"
    calls = len(model.bodies)
    ask("a", "c")
    assert len(model.bodies) == calls
    ask("b")
    assert len(model.bodies) == calls + 1


@pytest.mark.parametrize(
    "line",
    ["mod 26 arithmetic", "mod 26", "tut 2"],  # mid-list, whatever the number
)
def test_a_short_section_word_in_a_list_is_no_section(line):
    text = ["Crypto notes", "Caesar shift", "- each letter moves", line, "- wraps around"]
    assert f"- {line}" in rules(chr(10).join(text)).split(chr(10))


@pytest.mark.parametrize("line", ["Mod 4", "tut. 5", "tut 2"])
def test_a_short_section_line_alone_is_a_section(line):
    text = ["Course", "", line, "", "Setup", "- y"]
    out = rules(chr(10).join(text)).split(chr(10))
    assert f"## {line}" in out and "### Setup" in out


def test_the_title_starts_no_section(tmp_path, monkeypatch):
    Model(monkeypatch, lambda body: json.dumps({"answers": ["heading"]}))
    text = chr(10).join(["Lecture 3", "Intro", "- x", "Setup", "- y"])
    out = clean(text, tmp_path)[1].split(chr(10))
    assert out[0] == "# Lecture 3" and "## Intro" in out and "## Setup" in out


def test_an_unreadable_memory_is_ignored(tmp_path, monkeypatch):
    (tmp_path / "format").mkdir()
    (tmp_path / "format" / "labels.json").write_bytes(b"\xff{")
    Model(monkeypatch)
    assert "## entity recognition" in clean(note(), tmp_path)[1]


@pytest.mark.parametrize(
    "term",
    [
        "something else",  # not in the line
        "the largest",  # not at its start
        "Max pool",  # half a word
        "Max pooling, takes the largest value",  # more than a term
        "**Max pooling**",
        "",
    ],
)
def test_a_term_that_does_not_fit_is_ignored(tmp_path, monkeypatch, term):
    text = "- Max pooling takes the largest value"
    Model(monkeypatch, lambda body: json.dumps({"answers": [term]}))
    assert clean(text, tmp_path)[0].changes == []


@pytest.mark.parametrize(
    "text, answer, expected",
    [
        ("- AI is the broad field", "", "- AI is the broad field"),
        ("- Dropout, randomly drops", "", "- **Dropout**, randomly drops"),
        ("- AI is the broad field", "AI", "- **AI** is the broad field"),
        ("- 1 target variable (y)", "1 target variable", "- 1 target variable (y)"),
    ],
)
def test_what_the_model_says_about_bold(tmp_path, monkeypatch, text, answer, expected):
    Model(monkeypatch, lambda body: json.dumps({"answers": [answer]}))
    assert clean(text, tmp_path)[1] == expected


@pytest.mark.parametrize(
    "line", ["10.1.1.0 range", "a -> b", "Zone user_net any", "ip: 4", "Eg", "He left."]
)
def test_a_value_is_never_asked_about_as_a_heading(tmp_path, monkeypatch, line):
    model = Model(monkeypatch)
    clean(chr(10).join(["Title", "", line, "- one"]), tmp_path)
    assert not any(is_heading(body) for body in model.bodies)


@pytest.mark.parametrize(
    "lines",
    [
        ["Title", "", "Tap", "# Top"],  # gets a blank line before the heading under it
        ["Title", "Tap", "# Top"],  # the line over it becomes a heading
        ["Title", "", "end,", "[x] ticked", "x"],  # the line under it gets a dash
    ],
)
def test_a_second_press_asks_nothing_new(tmp_path, monkeypatch, lines):
    model = Model(monkeypatch)
    _, out = clean(chr(10).join(lines), tmp_path)
    calls = len(model.bodies)
    assert clean(out, tmp_path)[0].changes == []
    assert len(model.bodies) == calls


def test_a_model_answering_at_random_keeps_every_word_and_settles(tmp_path, monkeypatch):
    random = Random(2)

    def anything(body):
        asked = body["messages"][1]["content"]
        if is_heading(body):
            return json.dumps({"answers": [random.choice(["heading", "entry"])]})
        found = []
        for row in asked.split("\n"):
            parts = row.split("| ", 1)[-1].split(" ")
            found.append(" ".join(parts[: random.randint(1, 3)]).rstrip(",:"))
        return json.dumps({"answers": found})

    Model(monkeypatch, anything)
    pieces = [*PIECES, "Max pooling, takes it", "- Stride: the step", "tut 2", "Tap"]
    pieces += ["", "", "[x] ticked", "x"]
    for round_ in range(3000):
        text = "\n".join(random.choice(pieces) for _ in range(random.randint(1, 12)))
        name = random.choice(["a", "todo"])
        data = tmp_path / str(round_)
        result, out = clean(text, data, name)
        assert words(out) == words(text), repr(text)
        if not result.rejected:
            model = Model(monkeypatch, lambda body: "")  # a second press asks nothing
            assert clean(out, data, name)[0].changes == [], repr(text)
            assert not model.bodies, (text, model.bodies[0]["messages"][1])
            Model(monkeypatch, anything)
        changes = result.changes[:6]
        for size in range(len(changes) + 1):
            for ticked in itertools.combinations(changes, size):
                assert words(fmt.apply_changes(text, list(ticked))) == words(text), repr(text)


def test_route_asks_the_configured_model(tmp_path, monkeypatch):
    model = Model(monkeypatch)
    client = app_client(tmp_path, format_model="granite4.1:3b")
    res = client.post("/app/v1/format", json={"path": "n.md", "text": note()})
    assert res.status_code == 200 and model.bodies
    assert (tmp_path / "data" / "format" / "labels.json").exists()
