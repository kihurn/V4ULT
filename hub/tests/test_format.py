"""Format cleanup: the word lock first, since it is what keeps the user's words safe."""

import importlib.util
import itertools
import json
import os
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from v4ult_hub import format as fmt
from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.lexicon import read_lexicon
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
    """A model: ``reply`` maps the chunk it is sent to its answer."""

    def __init__(self, reply):
        self.reply, self.seen = reply, []

    def __call__(self, chunk, left_s=None):
        self.seen.append(chunk)
        return self.reply(chunk)


def replacing(*pairs):
    def reply(chunk):
        for old, new in pairs:
            chunk = chunk.replace(old, new)
        return chunk

    return Fake(reply)


def spans(result):
    return [(c.start_line, c.end_line, c.before, c.after) for c in result.changes]


def test_every_line_changed_still_gives_a_hunk_per_line():
    result = fmt.format_text("one\ntwo\nthree", Fake(lambda _: "- one\n- two\n- three"))
    assert spans(result) == [
        (0, 1, "one", "- one"),
        (1, 2, "two", "- two"),
        (2, 3, "three", "- three"),
    ]
    assert result.rejected == 0
    assert len({c.id for c in result.changes}) == 3


def test_a_list_numbered_line_by_line_counts_across_hunks_and_parts():
    result = fmt.format_text("a\nb\nc", Fake(lambda _: "1. a\n2. b\n3. c"))
    assert len(result.changes) == 3 and result.rejected == 0
    # The first line fills a part on its own.
    text = "1. " + "w " * fmt.CHUNK_CHARS + "\nsecond"
    model = replacing(("second", "2. second"))
    result = fmt.format_text(text, model)
    assert len(model.seen) == 2 and [c.after for c in result.changes] == ["2. second"]


def test_a_number_after_a_refused_one_is_refused():
    result = fmt.format_text("a\nb", Fake(lambda _: "500. a\n501. b"))
    assert result.changes == [] and result.rejected == 2


def test_a_hunk_that_turns_a_paragraph_into_code_is_refused():
    result = fmt.format_text("a\nb", Fake(lambda _: "a\n\n    b"))
    assert result.changes == [] and result.rejected == 1


@pytest.mark.parametrize(
    "text, answer",
    [
        ("- Topic\n\n    detail", "## Topic\n\n    detail"),
        ("- a\n\n    more", "a\n\n    more"),
    ],
)
def test_a_hunk_that_turns_the_lines_after_it_into_code_is_refused(text, answer):
    result = fmt.format_text(text, Fake(lambda _: answer))
    assert result.changes == [] and result.rejected == 1


def test_the_lines_after_a_hunk_are_checked_into_the_next_part():
    text = "- " + "w " * fmt.CHUNK_CHARS + "\n\n    detail"
    result = fmt.format_text(text, replacing(("- w", "## w")))
    assert result.changes == [] and result.rejected == 1


def test_pre_blocks_are_never_sent():
    model = Fake(lambda c: c)
    fmt.format_text("a\n<pre>\nsecret  x\n</pre>\nb", model)
    assert "secret" not in "".join(model.seen) and "pre" not in "".join(model.seen)


def test_a_part_without_an_answer_is_counted():
    assert fmt.format_text("a", Fake(lambda _: None)).unanswered == 1


def test_a_reworded_line_is_dropped_alone():
    result = fmt.format_text("one\ntwo\nthree", Fake(lambda _: "- one\n- 2\n- three"))
    assert [c.after for c in result.changes] == ["- one", "- three"]
    assert result.rejected == 1


def test_reordered_lines_are_all_refused():
    result = fmt.format_text("one\ntwo", Fake(lambda _: "two\none"))
    assert result.changes == [] and result.rejected >= 1


def test_a_split_line_is_one_hunk():
    result = fmt.format_text("a b c\nd", Fake(lambda _: "- a\n- b c\nd"))
    assert spans(result) == [(0, 1, "a b c", "- a\n- b c")]


def test_joined_lines_are_one_hunk():
    result = fmt.format_text("a\nb", Fake(lambda _: "a b"))
    assert spans(result) == [(0, 2, "a\nb", "a b")]


def test_inserted_blank_lines_never_make_an_empty_side():
    result = fmt.format_text("head\nbody", Fake(lambda _: "## head\n\nbody"))
    assert all(c.end_line > c.start_line for c in result.changes)
    assert fmt.apply_changes("head\nbody", result.changes) == "## head\n\nbody"


def test_no_change_no_hunks():
    assert fmt.format_text("## a\n\n- b\n", Fake(lambda c: c)).changes == []


def test_trailing_space_only_changes_are_not_offered():
    assert fmt.format_text("a  \nb", Fake(lambda _: "a\nb")).changes == []


def test_frontmatter_is_never_sent_and_lines_are_offset():
    text = "---\ntitle: secret plan\ntags: [x]\n---\nfirst\nsecond"
    model = replacing(("second", "- second"))
    result = fmt.format_text(text, model)
    assert "secret" not in "".join(model.seen) and "---" not in "".join(model.seen)
    assert spans(result) == [(5, 6, "second", "- second")]
    assert fmt.apply_changes(text, result.changes).startswith(text[: text.index("first")])


def test_frontmatter_alone_asks_nothing():
    model = Fake(lambda c: c)
    assert fmt.format_text("---\na: 1\n---\n", model).changes == []
    assert model.seen == []


def test_code_is_never_sent_or_changed():
    text = "intro\n```\nsecret_code()\n```\noutro"
    model = replacing(("intro", "- intro"), ("outro", "- outro"))
    result = fmt.format_text(text, model)
    assert "secret_code" not in "".join(model.seen)
    assert [(c.start_line, c.end_line) for c in result.changes] == [(0, 1), (4, 5)]


def test_a_fence_the_model_invents_is_refused():
    result = fmt.format_text("x = 1", Fake(lambda c: f"~~~\n{c}\n~~~\nmore"))
    assert result.changes == []


def test_a_fence_around_the_whole_answer_is_stripped():
    result = fmt.format_text("a", Fake(lambda _: "```markdown\n- a\n```"))
    assert [c.after for c in result.changes] == ["- a"]


def test_no_answer_changes_nothing():
    assert fmt.format_text("a b", Fake(lambda _: None)).changes == []


def test_a_long_note_goes_in_pieces():
    text = "\n\n".join(f"para {i} " + "word " * 60 for i in range(40))
    model = Fake(lambda c: c.replace("para", "## para"))
    result = fmt.format_text(text, model)
    assert len(model.seen) > 1 and max(map(len, model.seen)) <= fmt.CHUNK_CHARS
    assert len(result.changes) == 40
    assert fmt.apply_changes(text, result.changes) == text.replace("para", "## para")


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_line_endings_and_bom_are_kept(newline):
    text = "\ufeffone\ntwo\nkeep\n".replace("\n", newline)
    result = fmt.format_text(text, replacing(("one", "- one"), ("two", "- two\n")))
    first = result.changes[0]
    assert (first.start_line, first.before) == (0, "\ufeffone")
    out = fmt.apply_changes(text, result.changes)
    assert out.startswith("\ufeff- one" + newline) and out.endswith("keep" + newline)
    assert set(out.replace(newline, "")) & {"\r", "\n"} == set()


def test_any_ticked_subset_keeps_every_word():
    text = "alpha beta\ngamma\n\ndelta epsilon\nzeta\neta"
    answer = "## alpha beta\n- gamma\n\n- delta\n- epsilon\nzeta eta\nrubbish"
    changes = fmt.format_text(text, Fake(lambda _: answer)).changes
    assert changes
    for size in range(len(changes) + 1):
        for ticked in itertools.combinations(changes, size):
            out = fmt.apply_changes(text, list(ticked))
            assert fmt.word_lock(text.split("\n"), out.split("\n"))
    starts = [c.start_line for c in changes]
    assert starts == sorted(starts)
    assert all(a.end_line <= b.start_line for a, b in itertools.pairwise(changes))


def test_a_budget_stops_before_a_part_that_would_not_finish_in_time():
    text = "\n\n".join(f"para {i} " + "word " * 60 for i in range(40))
    now, given = [0.0], []

    def slow(chunk, left_s):
        given.append(left_s)
        now[0] += 50
        return chunk.replace("para", "## para")

    result = fmt.format_text(text, slow, budget_s=170, clock=lambda: now[0])
    assert now[0] == 150 and 0 < len(result.changes) < 40
    assert given == [170, 120, 70]


# -- Ollama


class FakeOllama:
    def __init__(self):
        self.reply = lambda chunk: f"- {chunk}"
        self.done_reason, self.status, self.requests = "stop", 200, []
        self.version_status = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(outer.version_status, {"version": "0"})

            def do_POST(self):
                sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append((self.path, sent))
                content = outer.reply(sent["messages"][-1]["content"])
                body = {"message": {"content": content}, "done_reason": outer.done_reason}
                self._send(outer.status, body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def ollama():
    fake = FakeOllama()
    yield fake
    fake.close()


def test_client_sends_a_bounded_deterministic_request(ollama):
    assert fmt.Ollama(ollama.url, "m", 5).ask("hello") == "- hello"
    path, sent = ollama.requests[0]
    assert path == "/api/chat" and sent["model"] == "m"
    assert sent["stream"] is False and sent["think"] is False
    assert sent["options"]["temperature"] == 0
    assert sent["options"]["num_ctx"] >= 8192 and sent["options"]["num_predict"] > 0


def test_client_ignores_a_truncated_answer(ollama):
    ollama.done_reason = "length"
    assert fmt.Ollama(ollama.url, "m", 5).ask("hello") is None


@pytest.mark.parametrize("status", [404, 500])
def test_client_skips_a_part_the_model_fails_on(ollama, status):
    ollama.status = status
    assert fmt.Ollama(ollama.url, "m", 5).ask("hello") is None


def test_client_waits_no_longer_than_the_time_left(ollama):
    def slow(chunk):
        time.sleep(1)
        return chunk

    ollama.reply = slow
    started = time.monotonic()
    assert fmt.Ollama(ollama.url, "m", 30).ask("hello", 0.2) is None
    assert time.monotonic() - started < 0.9


def test_client_skips_a_part_when_the_connection_drops_after_the_check(ollama):
    def drop(chunk):
        raise ConnectionError  # the handler dies and the socket closes with no answer

    ollama.reply = drop
    ollama.server.handle_error = lambda *args: None
    assert fmt.Ollama(ollama.url, "m", 5).ask("hello") is None


def test_client_failing_version_check_is_unavailable(ollama):
    ollama.version_status = 500
    with pytest.raises(fmt.OllamaUnavailable):
        fmt.Ollama(ollama.url, "m", 5).ask("hello")
    assert ollama.requests == []


def test_client_nothing_listening_is_unavailable():
    with pytest.raises(fmt.OllamaUnavailable):
        fmt.Ollama("http://127.0.0.1:9", "m", 5).ask("hello")


def test_settings_defaults(tmp_path):
    settings = HubSettings(vault_path=tmp_path, data_dir=tmp_path, token="t")
    assert settings.ollama_url == "http://10.10.10.1:11434"
    assert settings.ollama_model == "gemma4-12b-otto:latest"
    assert settings.ollama_timeout_s > 0


# -- the route

OWNER = "owner@example.com"


def app_client(tmp_path, url, headers=None):
    headers = {"Tailscale-User-Login": OWNER} if headers is None else headers
    settings = HubSettings(
        vault_path=tmp_path / "vault",
        data_dir=tmp_path / "data",
        token="t",
        ollama_url=url,
        ollama_timeout_s=5,
    )
    app = create_dashboard_app(HubCore.build(settings, HashEmbedder()), OWNER, None)
    return TestClient(app, client=("127.0.0.1", 50000), headers=headers)


def test_route_returns_changes_and_writes_nothing(tmp_path, ollama):
    client = app_client(tmp_path, ollama.url)
    res = client.post("/app/v1/format", json={"path": "Notes/a.md", "text": "hello"})
    assert res.status_code == 200
    [change] = res.json()["changes"]
    assert change.pop("id")
    assert change == {"start_line": 0, "end_line": 1, "before": "hello", "after": "- hello"}
    assert not (tmp_path / "vault" / "Notes" / "a.md").exists()


def test_route_503_when_ollama_is_unreachable(tmp_path):
    client = app_client(tmp_path, "http://127.0.0.1:9")
    res = client.post("/app/v1/format", json={"path": "Notes/a.md", "text": "hello"})
    assert (res.status_code, res.json()) == (503, {"detail": "Desktop is off, try later"})


def test_route_needs_the_owner(tmp_path, ollama):
    client = app_client(tmp_path, ollama.url, headers={})
    assert client.post("/app/v1/format", json={"path": "a.md", "text": "x"}).status_code == 403
    assert ollama.requests == []


def test_route_refuses_bad_and_huge_bodies(tmp_path, ollama):
    client = app_client(tmp_path, ollama.url)
    assert client.post("/app/v1/format", json={"text": "x"}).status_code == 422
    huge = {"path": "a.md", "text": "x" * (fmt.MAX_CHARS + 1)}
    assert client.post("/app/v1/format", json=huge).status_code == 413
    assert ollama.requests == []


# -- the Assistant/ batch


class Env:
    def __init__(self, root):
        self.vault, self.data = root / "vault", root / "data"
        settings = HubSettings(vault_path=self.vault, data_dir=self.data, token="t")
        self.now = time.time() + 3600  # every file written by a test is long settled
        self.core = HubCore.build(settings, HashEmbedder(), clock=lambda: self.now)
        for path in (self.vault / "Assistant").rglob("*.md"):
            path.unlink()  # the seeds
        self.model = Fake(lambda c: c.replace("tidy me", "- tidy me"))

    def write(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def run(self, ask=None):
        return fmt.tidy_assistant(
            self.vault,
            self.data,
            ask or self.model,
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


def test_batch_tidies_logs_once_and_remembers(env):
    note = env.write("Assistant/Sessions/s.md", "---\ntype: session\n---\r\ntidy me\r\n")
    result = env.run()
    assert result.changed == ["Assistant/Sessions/s.md"]
    assert note.read_bytes() == b"---\ntype: session\n---\r\n- tidy me\r\n"
    assert env.log().count("Assistant/Sessions/s.md") == 1
    asked = len(env.model.seen)
    assert env.run().changed == [] and len(env.model.seen) == asked
    note.write_bytes(note.read_bytes() + b"tidy me too\r\n")
    assert env.run().changed == ["Assistant/Sessions/s.md"]


def test_batch_only_touches_assistant_and_never_the_changelog(env):
    user = env.write("Notes/mine.md", "tidy me\n")
    log = env.write("Assistant/Changelog.md", "tidy me\n")
    conflict = env.write("Assistant/a.sync-conflict-1.md", "tidy me\n")
    assert env.run().changed == []
    assert env.model.seen == []
    for path in (user, log, conflict):
        assert path.read_bytes() == b"tidy me\n"


def test_batch_does_not_write_a_note_with_nothing_to_change(env):
    note = env.write("Assistant/a.md", "fine\n")
    before = note.stat().st_mtime_ns
    result = env.run()
    assert result.unchanged == ["Assistant/a.md"] and note.stat().st_mtime_ns == before
    assert env.log() == ""


def test_batch_leaves_a_note_being_edited_for_next_time(env):
    note = env.write("Assistant/a.md", "tidy me\n")
    env.now = note.stat().st_mtime + 1
    assert env.run().skipped == ["Assistant/a.md"]
    assert note.read_bytes() == b"tidy me\n"
    env.now += 3600
    assert env.run().changed == ["Assistant/a.md"]


def test_batch_never_overwrites_an_edit_made_while_the_model_ran(env):
    note = env.write("Assistant/a.md", "tidy me\n")

    def edit_meanwhile(chunk, left_s):
        note.write_bytes(b"the human typed\n")
        return f"- {chunk}"

    assert env.run(edit_meanwhile).skipped == ["Assistant/a.md"]
    assert note.read_bytes() == b"the human typed\n"


def test_batch_stops_when_the_desktop_is_off_and_retries(env):
    env.write("Assistant/a.md", "tidy me\n")
    env.write("Assistant/b.md", "tidy me\n")
    calls = []

    def off(chunk, left_s):
        calls.append(chunk)
        raise fmt.OllamaUnavailable("off")

    result = env.run(off)
    assert result.offline and len(calls) == 1
    assert env.run().changed == ["Assistant/a.md", "Assistant/b.md"]


def test_batch_tries_a_failed_part_again(env):
    note = env.write("Assistant/a.md", "tidy me\n")
    assert env.run(Fake(lambda _: None)).skipped == ["Assistant/a.md"]
    assert env.run().changed == ["Assistant/a.md"]
    assert note.read_bytes() == b"- tidy me\n"


def test_batch_tries_the_rest_of_a_half_done_note_again(env):
    text = "tidy me\n```\nx\n```\ntidy me\n"
    env.write("Assistant/a.md", text)
    answers = iter(["- tidy me", None])
    assert env.run(Fake(lambda _: next(answers))).changed == ["Assistant/a.md"]
    assert env.run().changed == ["Assistant/a.md"]


def test_batch_one_bad_note_does_not_stop_the_rest(env):
    (env.vault / "Assistant").mkdir(exist_ok=True)
    (env.vault / "Assistant/a.md").write_bytes(b"\xff\xfe")
    env.write("Assistant/b.md", "tidy me\n")
    result = env.run()
    assert result.skipped == ["Assistant/a.md"] and result.changed == ["Assistant/b.md"]


def test_batch_keeps_memory_facts_matchable(env):
    text = "# Ana\n- likes green tea\n- [[Bo]] is a friend\nloose line\n"
    note = env.write("Assistant/Memory/People/Ana.md", text)
    answer = "## Ana\n- likes **green tea**\n  - [[Bo]] is a friend\n- loose line"
    assert env.run(Fake(lambda _: answer)).changed
    out = note.read_text(encoding="utf-8")
    facts = list(list_items(out.split("\n")).values())
    assert ("- ", "likes green tea") in facts and ("- ", "[[Bo]] is a friend") in facts
    assert "- loose line" in out and out.startswith("# Ana\n")


def test_batch_keeps_the_lexicon_readable(env):
    text = "words\n\n| term | respelling | stt_hint |\n| --- | --- | --- |\n| Kira | KEE-ra |  |\n"
    env.write("Assistant/Lexicon.md", text)
    before = read_lexicon(env.vault)
    env.run(Fake(lambda c: f"## {c}"))
    assert read_lexicon(env.vault) == before


# -- the script


def test_script_runs_the_batch_once(tmp_path, ollama, capsys):
    note = tmp_path / "vault" / "Assistant" / "a.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(b"hello\n")
    os.utime(note, (time.time() - 3600,) * 2)
    argv = ["--vault", str(tmp_path / "vault"), "--data-dir", str(tmp_path / "data")]
    assert format_assistant.main([*argv, "--url", ollama.url]) == 0
    assert note.read_bytes() == b"- hello\n"
    assert "changed 1" in capsys.readouterr().out


def test_script_says_when_the_desktop_is_off(tmp_path, capsys):
    note = tmp_path / "vault" / "Assistant" / "a.md"
    note.parent.mkdir(parents=True)
    note.write_bytes(b"hello\n")
    argv = ["--vault", str(tmp_path / "vault"), "--data-dir", str(tmp_path / "data")]
    assert format_assistant.main([*argv, "--url", "http://127.0.0.1:9"]) == 1
    assert "Desktop is off" in capsys.readouterr().out
    assert note.read_bytes() == b"hello\n"


# -- the nightly batch


def batch(env, url):
    env.core.settings.ollama_url = url
    env.core.settings.ollama_timeout_s = 5
    return fmt.AssistantBatch(env.core.settings, env.core.indexer, clock=lambda: env.now)


def test_nightly_batch_tidies_and_the_hub_knows_its_own_write(env, ollama):
    ollama.reply = lambda chunk: chunk.replace("tidy me", "- tidy me")
    note = env.write("Assistant/Profile.md", "tidy me\n")
    batch(env, ollama.url).start().join(30)
    assert note.read_bytes() == b"- tidy me\n"
    # Within the grace period of that write: taken for a human's, it would count as recent.
    now = note.stat().st_mtime + 1
    assert not vaultio.is_human_recent(note, env.core.indexer, now, 5.0, vault=env.vault)


def test_nightly_batch_does_nothing_when_the_desktop_is_off(env):
    note = env.write("Assistant/a.md", "tidy me\n")
    batch(env, "http://127.0.0.1:9").start().join(30)
    assert note.read_bytes() == b"tidy me\n" and env.log() == ""
    assert not (env.data / "format").exists()


def test_nightly_batch_never_runs_twice_at_once(env, monkeypatch):
    entered, leave, runs = threading.Event(), threading.Event(), []

    def slow(*args, **kwargs):
        runs.append(1)
        entered.set()
        leave.wait(30)
        return fmt.Tidied()

    monkeypatch.setattr(fmt, "tidy_assistant", slow)
    nightly = batch(env, "http://127.0.0.1:9")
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
    nightly = batch(env, "http://127.0.0.1:9")
    nightly.start().join(30)
    nightly.start().join(30)
    assert caplog.text.count("the Assistant/ tidy-up failed") == 2
