"""Format cleanup: the word lock first, since it is what keeps the user's words safe."""

import importlib.util
import itertools
import os
import threading
import time
import unicodedata
from pathlib import Path
from random import Random

import pytest
from fastapi.testclient import TestClient

from v4ult_hub import format as fmt
from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.lexicon import read_lexicon
from v4ult_hub.vault_layout import PROFILE
from v4ult_hub.writer import list_items


def lock(before: str, after: str) -> bool:
    return fmt.word_lock(before.split("\n"), after.split("\n"))


_SCRIPT = Path(__file__).parents[1] / "scripts" / "format_assistant.py"
_spec = importlib.util.spec_from_file_location("format_assistant", _SCRIPT)
format_assistant = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(format_assistant)

# -- the word lock


@pytest.mark.parametrize(
    "before, after",
    [
        ("Optimisers", "## Optimisers"),
        ("adam uses momentum", "- adam uses momentum"),
        ("adam uses momentum", "  - adam uses **momentum**"),
        ("adam uses very high momentum", "1. *adam* uses __very high__ momentum"),
        ("buy milk", "- [ ] buy milk"),
        ("- buy milk", "- [ ] buy milk"),
        ("quoted line", "> quoted line"),
        ("run pip install", "run `pip install`"),
        ("apples\nbananas", "- apples\n- bananas"),
        ("first point second point", "- first point\n- second point"),
        ("1) setup\n2) train", "1. setup\n2. train"),
        ("* one\n* two", "- one\n- two"),
        ("a    b", "a b"),
        ("Key: value", "**Key:** value"),
        ("Key: value", "**Key**: value"),
        ("title\n\n\nbody", "## title\n\nbody"),
        ("naïve café 中文 🎉", "- naïve **café** 中文 🎉"),
        ("- [x] done thing", "- [x] **done** thing"),
        ("3. third", "## 3. third"),
        ("a b", "***a b***"),
    ],
)
def test_formatting_passes(before, after):
    assert lock(before, after)


@pytest.mark.parametrize(
    "before, after",
    [
        # words
        ("the model overfits", "the model underfits"),  # reworded
        ("do not delete it", "do delete it"),  # dropped
        ("delete it", "do delete it"),  # added
        ("loss then accuracy", "accuracy then loss"),  # reordered
        ("alpha\nbeta", "- beta\n- alpha"),
        ("alpha beta", "alphabeta"),
        ("alphabeta", "alpha beta"),
        ("same words", "same words same words"),
        ("some words", ""),
        ("", "new heading"),
        ("body", "## Summary\nbody"),
        # punctuation and case
        ("Optimisers", "Optimisers:"),
        ("wait, stop", "wait stop"),
        ("done.", "done"),
        ("a - b", "a b"),
        ("apples, pears", "- apples\n- pears"),
        ("bold move", "Bold move"),
        ("it's", "it’s"),
        ('"hi"', "“hi”"),
        ("café", unicodedata.normalize("NFD", "café")),
        ("a b", "a b\u200b"),
        ("2^10", "2¹⁰"),
        # symbols that are content, not marks
        ("-5 degrees", "5 degrees"),
        ("it was -5", "it was 5"),
        (">5ms latency", "5ms latency"),
        ("#1 priority", "1 priority"),
        ("use snake_case here", "use snakecase here"),
        ("call __init__ first", "call init first"),
        ("call _private_ first", "call private first"),
        ("ls *.py", "ls .py"),
        ("5 * 3 * 2", "5 3 2"),
        ("2**10 and 3**4", "210 and 34"),
        ("`*ptr*`", "`ptr`"),
        ("`__x__`", "x"),
        (r"\*literal\*", r"\literal\*"),
        ("costs 2.50", "costs 50"),
        ("costs 2.50", "costs 3.50"),
        ("see page 3. Then go", "see page Then go"),
        ("[[Note]]", "Note"),
        ("[a](http://x)", "a"),
        ("~~old~~", "old"),
        ("a | b", "a b"),
        ("pick [x] here", "pick here"),
        ("---", ""),
        ("", "---"),
        ("+ 5 bonus", "5 bonus"),
        # numbering and checkboxes carry meaning
        ("in\n12. place", "in\nplace"),
        ("1. apples", "- apples"),
        ("1. apples", "2. apples"),
        ("1. a\n2. b", "2. a\n1. b"),
        ("- [ ] pay rent", "- [x] pay rent"),
        ("- [x] pay rent", "- [ ] pay rent"),
        ("- [x] pay rent", "- pay rent"),
        ("- [ ] pay rent", "- pay rent"),
        ("pay rent", "- [x] pay rent"),
        ("- [ ] a\n- b", "- a\n- [ ] b"),
        # fences
        ("```\nx = 1\n```", "x = 1"),
        ("x = 1", "```\nx = 1\n```"),
        ("x = 1", "~~~\nx = 1\n~~~"),
        ("x = 1", "- ```\nx = 1"),
    ],
)
def test_changes_are_refused(before, after):
    assert not lock(before, after)


@pytest.mark.parametrize(
    "before, after",
    [
        # 1. an added number counts up
        ("milk", "500. milk"),
        ("milk", "2. milk"),
        ("a\nb", "1. a\n3. b"),
        ("a\nb\nc", "1. a\n- b\n2. c"),
        ("a\n## T\nb", "1. a\n## T\n2. b"),
        # 6. code and non-breaking spaces are exact
        ("run `a  b`", "run `a b`"),
        ("run `a b`", "run a b"),
        ("10\u00a0000", "10 000"),
        ("10 000", "10\u00a0000"),
        ("<pre>a  b</pre>", "<pre>a b</pre>"),
        # 7. callouts, quotes, headings and code by indentation
        ("> [!note] Title", "[!note] Title"),
        ("> quoted", "quoted"),
        (">> deep", "> deep"),
        ("## Title", "Title"),
        ("## Title", "- Title"),
        ("## two words", "## two\nwords"),
        ("para", "    para"),
        ("a\n\npara", "a\n\n\tpara"),
        # 8. the characters code is held with
        ("a \ue0000\ue001", "- a \ue0000\ue001"),
        ("`x` \ue001", "x \ue001"),
    ],
)
def test_review_findings_are_refused(before, after):
    assert not lock(before, after)


@pytest.mark.parametrize(
    "before, after",
    [
        ("milk", "1. milk"),
        ("a\nb\nc", "1. a\n2. b\n3. c"),
        ("a\ns\nb", "1. a\n   - s\n2. b"),
        ("4. a\nb", "4. a\n5. b"),
        ("a\n## T\nb", "1. a\n## T\n1. b"),
        ("## Title", "# Title"),
        ("> a b", "> a\n> b"),
        ("- a\n\nmore", "- a\n\n    more"),
        ("a\nb", "a\n    b"),
        ("run `a  b` now", "- run `a  b` now"),
    ],
)
def test_review_findings_still_allow_layout(before, after):
    assert lock(before, after)


def test_numbers_count_up_from_the_lines_before():
    assert fmt.word_lock(["b"], ["2. b"], ["1. a"])
    assert not fmt.word_lock(["b"], ["3. b"], ["1. a"])


def test_protected_lines():
    lines = [
        "text",  # 0
        "```py",  # 1
        "x",  # 2
        "```",  # 3
        "| a | b |",  # 4
        "|---|---|",  # 5
        "",  # 6
        "c | d",  # 7
        "--|--",  # 8
        "e | f",  # 9
        "",  # 10
        "    code",  # 11
        "    more",  # 12
        "$$",  # 13
        "y",  # 14
        "$$",  # 15
        "<!-- a",  # 16
        "b -->",  # 17
        "- item",  # 18
        "",  # 19
        "    continuation of the item",  # 20
        "> ```",  # 21
        "open to the end",  # 22
    ]
    assert fmt.protected(lines) == {*range(1, 6), 7, 8, 9, 11, 12, *range(13, 18), 21, 22}


def test_body_starts_after_frontmatter():
    assert fmt.body_start(["---", "a: 1", "---", "x"]) == 3
    assert fmt.body_start(["\ufeff---", "---"]) == 2
    assert fmt.body_start(["", "---", "a: 1", "--- ", ""]) == 4
    assert fmt.body_start(["---", "never closed"]) == 0
    assert fmt.body_start(["x", "---", "y", "---"]) == 0


# -- hunks and the engine


class Fake:
    """A layout: ``reply`` maps the body it is given, as text, to the text it should be."""

    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def __call__(self, lines, name):
        text = "\n".join(lines)
        self.seen.append(text)
        return self.reply(text).split("\n")


def run(text, reply):
    return fmt.format_text(text, layout=Fake(reply))


def replacing(*pairs):
    def reply(text):
        for old, new in pairs:
            text = text.replace(old, new)
        return text

    return Fake(reply)


def spans(result):
    return [(c.start_line, c.end_line, c.before, c.after) for c in result.changes]


def words(text):
    return list(itertools.chain(*fmt._tokens(fmt.split_lines(text))[0]))


def every_subset_keeps_the_words(text, changes):
    for size in range(len(changes) + 1):
        for ticked in itertools.combinations(changes, size):
            assert words(fmt.apply_changes(text, list(ticked))) == words(text)


def test_every_line_changed_still_gives_a_hunk_per_line():
    result = run("one\ntwo\nthree", lambda _: "- one\n- two\n- three")
    assert spans(result) == [
        (0, 1, "one", "- one"),
        (1, 2, "two", "- two"),
        (2, 3, "three", "- three"),
    ]
    assert result.rejected == 0
    assert len({c.id for c in result.changes}) == 3


def test_a_list_numbered_line_by_line_counts_across_hunks():
    result = run("a\nb\nc", lambda _: "1. a\n2. b\n3. c")
    assert len(result.changes) == 3 and result.rejected == 0


def test_a_number_after_a_refused_one_is_refused():
    result = run("a\nb", lambda _: "500. a\n501. b")
    assert result.changes == [] and result.rejected == 2


def test_a_hunk_that_turns_a_paragraph_into_code_is_refused():
    result = run("a\nb", lambda _: "a\n\n    b")
    assert result.changes == [] and result.rejected == 1


@pytest.mark.parametrize(
    "text, answer",
    [
        ("- Topic\n\n    detail", "## Topic\n\n    detail"),
        ("- a\n\n    more", "a\n\n    more"),
        # and out of it: under a list item that code is only a continuation
        ("a\n| b |\n    code", "- a\n| b |\n    code"),
    ],
)
def test_a_hunk_that_changes_what_is_code_after_it_is_refused(text, answer):
    result = run(text, lambda _: answer)
    assert result.changes == [] and result.rejected == 1


def test_a_reworded_line_is_dropped_alone():
    result = run("one\ntwo\nthree", lambda _: "- one\n- 2\n- three")
    assert [c.after for c in result.changes] == ["- one", "- three"]
    assert result.rejected == 1


def test_reordered_lines_are_all_refused():
    result = run("one\ntwo", lambda _: "two\none")
    assert result.changes == [] and result.rejected >= 1


def test_a_split_line_is_one_hunk():
    result = run("a b c\nd", lambda _: "- a\n- b c\nd")
    assert spans(result) == [(0, 1, "a b c", "- a\n- b c")]


def test_joined_lines_are_one_hunk():
    assert spans(run("a\nb", lambda _: "a b")) == [(0, 2, "a\nb", "a b")]


def test_inserted_blank_lines_never_make_an_empty_side():
    result = run("head\nbody", lambda _: "## head\n\nbody")
    assert all(c.end_line > c.start_line for c in result.changes)
    assert fmt.apply_changes("head\nbody", result.changes) == "## head\n\nbody"


def test_no_change_no_hunks():
    assert run("## a\n\n- b\n", lambda c: c).changes == []


def test_trailing_space_only_changes_are_not_offered():
    assert run("a  \nb", lambda _: "a\nb").changes == []


def test_frontmatter_is_never_given_and_lines_are_offset():
    text = "---\ntitle: secret plan\ntags: [x]\n---\nfirst\nsecond"
    layout = replacing(("second", "- second"))
    result = fmt.format_text(text, layout=layout)
    assert layout.seen == ["first\nsecond"]
    assert spans(result) == [(5, 6, "second", "- second")]
    assert fmt.apply_changes(text, result.changes).startswith(text[: text.index("first")])


def test_a_fence_the_layout_invents_is_refused():
    assert run("x = 1", lambda c: f"~~~\n{c}\n~~~\nmore").changes == []


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_line_endings_and_bom_are_kept(newline):
    text = "﻿one\ntwo\nkeep\n".replace("\n", newline)
    result = fmt.format_text(text, layout=replacing(("one", "- one"), ("two", "- two\n")))
    first = result.changes[0]
    assert (first.start_line, first.before) == (0, "﻿one")
    out = fmt.apply_changes(text, result.changes)
    assert out.startswith("﻿- one" + newline) and out.endswith("keep" + newline)
    assert set(out.replace(newline, "")) & {"\r", "\n"} == set()


def test_any_ticked_subset_keeps_every_word():
    text = "alpha beta\ngamma\n\ndelta epsilon\nzeta\neta"
    answer = "## alpha beta\n- gamma\n\n- delta\n- epsilon\nzeta eta\nrubbish"
    changes = run(text, lambda _: answer).changes
    assert changes
    every_subset_keeps_the_words(text, changes)
    starts = [c.start_line for c in changes]
    assert starts == sorted(starts)
    assert all(a.end_line <= b.start_line for a, b in itertools.pairwise(changes))


# -- the rules

FIXTURES = Path(__file__).parent / "fixtures" / "format"
NAMES = sorted(p.name.removesuffix(".in.md") for p in FIXTURES.glob("*.in.md"))


def fixture(name, side):
    return (FIXTURES / f"{name}.{side}.md").read_text(encoding="utf-8")


def format_all(text, name=""):
    result = fmt.format_text(text, name=name)
    assert result.rejected == 0  # a rule that the word lock refuses is a broken rule
    return fmt.apply_changes(text, result.changes)


def test_there_are_fixtures():
    assert len(NAMES) >= 8


@pytest.mark.parametrize("name", NAMES)
def test_golden(name):
    text, expected = fixture(name, "in"), fixture(name, "out")
    out = format_all(text, name)
    assert out == expected
    assert words(out) == words(text)
    assert fmt.format_text(expected, name=name).changes == []


@pytest.mark.parametrize("newline", ["\r\n", "\r"])
def test_golden_with_other_line_endings(newline):
    text = "﻿" + fixture("lectures", "in").replace("\n", newline)
    expected = "﻿" + fixture("lectures", "out").replace("\n", newline)
    assert format_all(text, "lectures") == expected


@pytest.mark.parametrize("name", ["packing", "light-fixes"])
def test_any_ticked_subset_of_a_fixture_keeps_every_word(name):
    text = fixture(name, "in")
    every_subset_keeps_the_words(text, fmt.format_text(text, name=name).changes)


PIECES = [
    "", "", "  ", "Title", "Lecture 2", "Grocery list", "short line", "end,", "Term: a value",
    "AI is the broad field", "this is a sentence that ends here.", "1. one", "2) two",
    "- dash", " - one space", "  - two space", "    - four", "   continued", "* star", "+ plus",
    "[ ] box", "- [x] done", "## Head", "# Top", "> quote", "```", "$$", "<!--", "-->", "%%",
    "---", "===", "| a | b |", "|---|---|", "a | b", "--|--", "[[Link]]", "![[e.png]]",
    "x = foo(1)", "print(x)", "# comment", "\ttab", "-5 degrees", "• apple", "**bold** is here",
    "<pre>", "</pre>", "#tag", "- ", "1.", "`code` is x", "a ", "10 000 is big",
]  # fmt: skip


def test_rules_on_random_notes_settle_and_keep_every_word():
    random = Random(1)
    for _ in range(3000):
        text = "\n".join(random.choice(PIECES) for _ in range(random.randint(1, 12)))
        name = random.choice(["a", "todo"])
        result = fmt.format_text(text, name=name)
        out = fmt.apply_changes(text, result.changes)
        assert words(out) == words(text), repr(text)
        if not result.rejected:
            assert fmt.format_text(out, name=name).changes == [], repr(text)


@pytest.mark.parametrize(
    "text",
    [
        "buy milk",  # one line is no title
        "## Mine\nplain prose stays\n**bold** stays",  # Markdown already
        "Title\n\nprose under the title only, it stays prose.",
        "```\nTitle\nshort line\n- a\n```",
        "> Title\n> text",
    ],
)
def test_rules_leave_these_alone(text):
    assert [c for c in fmt.format_text(text).changes if c.after != "# Title"] == []


def test_the_note_name_marks_a_checklist():
    assert format_all("Shop\n\nmilk\neggs", "Groceries") == "# Shop\n\n- [ ] milk\n- [ ] eggs"
    assert format_all("Shop\n\nmilk\neggs", "Notes") == "# Shop\n\nmilk\neggs"


@pytest.mark.parametrize(
    "line",
    ["- it is small", "- Q: why", "- a = b, c", "- x_y is odd", "- one two three four five six, x"],
)
def test_no_term_is_bolded_here(line):
    assert format_all(f"Title\n{line}") == f"# Title\n{line}"


# One per review finding: the exact result, and that it stays so.
@pytest.mark.parametrize(
    "name, text, expected",
    [
        # a comma ends a term of one or two words only
        (
            "",
            "Diary\n- Yesterday I went shopping, then home.\n- Mum called today, she is fine.",
            "# Diary\n- Yesterday I went shopping, then home.\n- Mum called today, she is fine.",
        ),
        (
            "",
            "Types\n- Anomaly detection, finds odd points",
            "# Types\n- **Anomaly detection**, finds odd points",
        ),
        # a name only mentioning a list word makes no checklist
        (
            "Bin packing",
            "Bin packing\n- First fit is greedy",
            "# Bin packing\n- First fit is greedy",
        ),
        ("To do", "Today\n\nrent\nbins", "# Today\n\n- [ ] rent\n- [ ] bins"),
        # nor does a sentence mentioning one make a heading
        (
            "",
            "Meeting\n\nWe discussed the todo list for next week\n- John is lead",
            "# Meeting\n\n## We discussed the todo list for next week\n- **John** is lead",
        ),
        (
            "",
            "Meeting\n\nWe discussed the todo list for next week\nJohn is lead",
            "# Meeting\n\nWe discussed the todo list for next week\nJohn is lead",
        ),
        # a continuation line never splits sibling bullets
        ("", "## T\n1. a\n- b\n    more b\n- c", "## T\n1. a\n- b\n    more b\n- c"),
        ("", "## T\n1. a\n- b\nmore b\n- c", "## T\n1. a\n- b\nmore b\n- c"),
        ("", "## T\n1. a\n- b\n\n  more b", "## T\n1. a\n- b\n\n  more b"),
        # nothing is pushed past two levels
        ("", "## T\n1. a\n- b\n  - c\n    - d", "## T\n1. a\n- b\n  - c\n    - d"),
        # a question is no title
        ("", "Q: what is it\n- a thing", "Q: what is it\n- a thing"),
    ],
)
def test_review_findings_in_the_rules(name, text, expected):
    assert format_all(text, name) == expected
    assert fmt.format_text(expected, name=name).changes == []


def test_a_long_note_is_quick():
    text = (
        "Title\n\n" + "Topic words\n- Term is here\n\n" * 500
    )  # far denser in changes than a real note
    started = time.monotonic()
    assert fmt.format_text(text).changes
    assert time.monotonic() - started < 20


# -- the route

OWNER = "owner@example.com"


def app_client(tmp_path, headers=None, format_model=""):
    headers = {"Tailscale-User-Login": OWNER} if headers is None else headers
    settings = HubSettings(
        vault_path=tmp_path / "vault",
        data_dir=tmp_path / "data",
        token="t",
        format_model=format_model,
    )
    app = create_dashboard_app(HubCore.build(settings, HashEmbedder()), OWNER, None)
    return TestClient(app, client=("127.0.0.1", 50000), headers=headers)


def test_route_returns_changes_and_writes_nothing(tmp_path):
    client = app_client(tmp_path)
    body = {"path": "Notes/todo.md", "text": "Shop\nmilk"}
    res = client.post("/app/v1/format", json=body)
    assert res.status_code == 200
    changes = res.json()["changes"]
    assert all(change.pop("id") for change in changes)
    assert changes == [
        {"start_line": 0, "end_line": 1, "before": "Shop", "after": "# Shop", "kind": "headings"},
        {
            "start_line": 1,
            "end_line": 2,
            "before": "milk",
            "after": "- [ ] milk",
            "kind": "checklist",
        },
    ]
    assert not (tmp_path / "vault" / "Notes" / "todo.md").exists()


def test_route_needs_the_owner(tmp_path):
    client = app_client(tmp_path, headers={})
    assert client.post("/app/v1/format", json={"path": "a.md", "text": "x"}).status_code == 403


def test_route_refuses_bad_and_huge_bodies(tmp_path):
    client = app_client(tmp_path)
    assert client.post("/app/v1/format", json={"text": "x"}).status_code == 422
    huge = {"path": "a.md", "text": "x" * (fmt.MAX_CHARS + 1)}
    assert client.post("/app/v1/format", json=huge).status_code == 413


# -- the Assistant/ batch


class Env:
    def __init__(self, root):
        self.vault, self.data = root / "vault", root / "data"
        settings = HubSettings(vault_path=self.vault, data_dir=self.data, token="t")
        self.now = time.time() + 3600  # every file written by a test is long settled
        self.core = HubCore.build(settings, HashEmbedder(), clock=lambda: self.now)
        for path in (self.vault / "Assistant").rglob("*.md"):
            path.unlink()  # the seeds
        (self.vault / PROFILE).unlink(missing_ok=True)

    def write(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def run(self):
        return fmt.tidy_assistant(
            self.vault,
            self.data,
            self.core.indexer,
            grace_s=5.0,
            clock=lambda: self.now,
        )

    def log(self):
        path = self.vault / "Assistant/Changelog.md"
        return path.read_text(encoding="utf-8") if path.exists() else ""


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


# Notes the rules change in one way: a blank line goes before the heading.
MESSY, TIDIED = b"a\n## T\n", b"a\n\n## T\n"


def test_batch_tidies_logs_once_and_remembers(env, monkeypatch):
    head = "---\r\ntype: session\r\n---\r\n"
    note = env.write("Assistant/Sessions/s.md", head + "a\r\n## T\r\n")
    result = env.run()
    assert result.changed == ["Assistant/Sessions/s.md"]
    assert note.read_bytes() == (head + "a\r\n\r\n## T\r\n").encode()
    assert env.log().count("Assistant/Sessions/s.md") == 1
    with monkeypatch.context() as patched:
        patched.setattr(fmt, "format_text", None)  # a done note is not looked at again
        assert env.run().skipped == []
    note.write_bytes(note.read_bytes() + b"c\r\n## U\r\n")
    assert env.run().changed == ["Assistant/Sessions/s.md"]


def test_batch_only_touches_assistant_and_never_the_changelog(env):
    paths = ["Notes/mine.md", "Assistant/Changelog.md", "Assistant/a.sync-conflict-1.md"]
    notes = [env.write(rel, MESSY.decode()) for rel in paths]
    assert env.run().changed == []
    for path in notes:
        assert path.read_bytes() == MESSY


def test_batch_does_not_write_a_note_with_nothing_to_change(env):
    note = env.write("Assistant/a.md", "fine\n")
    before = note.stat().st_mtime_ns
    result = env.run()
    assert result.unchanged == ["Assistant/a.md"] and note.stat().st_mtime_ns == before
    assert env.log() == ""


def test_batch_leaves_a_note_being_edited_for_next_time(env):
    note = env.write("Assistant/a.md", MESSY.decode())
    env.now = note.stat().st_mtime + 1
    assert env.run().skipped == ["Assistant/a.md"]
    assert note.read_bytes() == MESSY
    env.now += 3600
    assert env.run().changed == ["Assistant/a.md"]


def test_batch_never_overwrites_an_edit_made_meanwhile(env, monkeypatch):
    note = env.write("Assistant/a.md", MESSY.decode())
    real = fmt.format_text

    def edit_meanwhile(*args, **kwargs):
        note.write_bytes(b"the human typed\n")
        return real(*args, **kwargs)

    monkeypatch.setattr(fmt, "format_text", edit_meanwhile)
    assert env.run().skipped == ["Assistant/a.md"]
    assert note.read_bytes() == b"the human typed\n"


def test_batch_one_bad_note_does_not_stop_the_rest(env):
    (env.vault / "Assistant").mkdir(exist_ok=True)
    (env.vault / "Assistant/a.md").write_bytes(b"\xff\xfe")
    env.write("Assistant/b.md", MESSY.decode())
    result = env.run()
    assert result.skipped == ["Assistant/a.md"] and result.changed == ["Assistant/b.md"]


def test_batch_never_reindents_a_list_item(env):
    note = env.write("Assistant/a.md", "1. a\n- b\n")  # the memory writer matches on "- "
    assert env.run().unchanged == ["Assistant/a.md"]
    assert note.read_bytes() == b"1. a\n- b\n"


def test_batch_keeps_memory_facts_matchable(env):
    text = "# Ana\n- likes green tea\n- [[Bo]] is a friend\n## More\nloose line\n1. x\n- y\n"
    note = env.write("people/Ana.md", text)
    before = list(list_items(text.split("\n")).values())
    env.run()
    out = note.read_text(encoding="utf-8")
    assert all(fact in list(list_items(out.split("\n")).values()) for fact in before)
    assert out.startswith("# Ana\n")


def test_batch_keeps_the_lexicon_readable(env):
    text = "Words\n\n| term | respelling | stt_hint |\n| --- | --- | --- |\n| Kira | KEE-ra |  |\n"
    env.write("Assistant/Lexicon.md", text)
    before = read_lexicon(env.vault)
    env.run()
    assert read_lexicon(env.vault) == before


# -- the script


def test_script_runs_the_batch_once(tmp_path, capsys):
    note = tmp_path / "vault" / "Assistant" / "a.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(MESSY)
    os.utime(note, (time.time() - 3600,) * 2)
    argv = ["--vault", str(tmp_path / "vault"), "--data-dir", str(tmp_path / "data")]
    assert format_assistant.main(argv) == 0
    assert note.read_bytes() == TIDIED
    assert "changed 1" in capsys.readouterr().out


# -- the nightly batch


def batch(env):
    return fmt.AssistantBatch(env.core.settings, env.core.indexer, clock=lambda: env.now)


def test_nightly_batch_tidies_and_the_hub_knows_its_own_write(env):
    note = env.write("me/me.md", MESSY.decode())
    batch(env).start().join(30)
    assert note.read_bytes() == TIDIED
    # Within the grace period of that write: taken for a human's, it would count as recent.
    now = note.stat().st_mtime + 1
    assert not vaultio.is_human_recent(note, env.core.indexer, now, 5.0, vault=env.vault)


def test_nightly_batch_never_runs_twice_at_once(env, monkeypatch):
    entered, leave, runs = threading.Event(), threading.Event(), []

    def slow(*args, **kwargs):
        runs.append(1)
        entered.set()
        leave.wait(30)
        return fmt.Tidied()

    monkeypatch.setattr(fmt, "tidy_assistant", slow)
    nightly = batch(env)
    first = nightly.start()  # returns while the batch still runs
    assert entered.wait(30)
    assert nightly.start() is None
    leave.set()
    first.join(30)
    nightly.start().join(30)
    assert len(runs) == 2


def test_nightly_batch_failure_is_logged_and_the_next_still_runs(env, monkeypatch, caplog):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(fmt, "tidy_assistant", broken)
    nightly = batch(env)
    nightly.start().join(30)
    nightly.start().join(30)
    assert caplog.text.count("the Assistant/ tidy-up failed") == 2
