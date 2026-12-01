"""``scripts/vault_chat.py`` against a fake Ollama and a fake hub: no network."""

import json

import httpx
import pytest
from test_scripts import load

load("eval_recall")  # vault_chat imports it by name, as when run
chat = load("vault_chat")


def fake_hub(seen):
    def handle(request):
        seen.append(request)
        path = request.url.path
        if path == "/vault/v1/search":
            hit = {
                "note_path": "Notes/A.md",
                "heading": "A",
                "text": "x" * 3000 + "needle" + "x" * 5000,
                "frontmatter": {"due": "2026-11-25"},
                "via_link": False,
            }
            return httpx.Response(200, json={"hits": [hit, hit], "took_ms": 1.0})
        if path == "/vault/v1/related":
            note = {"path": "Notes/B.md", "title": "B", "type": "note", "snippet": "b"}
            body = {"path": "Notes/A.md", "links": [note], "backlinks": [], "unresolved": ["Z"]}
            return httpx.Response(200, json=body)
        if path.endswith("Missing.md"):
            return httpx.Response(404, json={"detail": "no such note"})
        body = "0123456789" * 1000
        return httpx.Response(
            200, json={"path": "Notes/A.md", "frontmatter": {}, "body": body, "items": []}
        )

    return httpx.Client(
        base_url="http://hub",
        transport=httpx.MockTransport(handle),
        headers={"Authorization": "Bearer secret"},
    )


def fake_ollama(replies, seen):
    def handle(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"message": replies.pop(0), "prompt_eval_count": 10})

    return httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handle))


def tool_call(name, **arguments):
    return {
        "role": "assistant",
        "content": "",
        "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
    }


def test_search_maps_to_the_vault_search_endpoint():
    seen = []
    result = chat.call_tool(fake_hub(seen), "search_notes", {"query": "q", "folder": "Notes"})
    assert (seen[0].method, seen[0].url.path) == ("POST", "/vault/v1/search")
    assert json.loads(seen[0].content) == {
        "query": "q",
        "k": 5,
        "expand_links": True,
        "folder": "Notes",
    }
    assert result.paths == ["Notes/A.md"] and result.ok
    first = json.loads(result.text)[0]
    assert first["frontmatter"] == {"due": "2026-11-25"}
    assert "needle" in first["text"], "a whole ordinary passage is sent"
    assert len(first["text"]) < 4200 and "get_note" in first["text"], "a huge one says it is cut"


def test_get_note_quotes_the_path_and_pages_a_long_note():
    seen = []
    hub = fake_hub(seen)
    first = chat.call_tool(hub, "get_note", {"path": "Notes/A #1?.md"})
    assert seen[0].url.raw_path == b"/vault/v1/documents/Notes/A%20%231%3F.md"
    assert first.paths == ["Notes/A.md"]
    assert f"offset={chat.NOTE_CHARS}" in first.text
    rest = chat.call_tool(hub, "get_note", {"path": "Notes/A.md", "offset": chat.NOTE_CHARS})
    assert "offset=" not in rest.text


def test_related_maps_to_the_related_endpoint():
    seen = []
    result = chat.call_tool(fake_hub(seen), "related_notes", {"path": "Notes/A.md"})
    assert seen[0].url.path == "/vault/v1/related"
    assert seen[0].url.params["path"] == "Notes/A.md"
    assert result.paths == ["Notes/B.md"]


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("delete_note", {"path": "Notes/A.md"}),
        ("search_notes", {}),
        ("search_notes", "q"),
        ("get_note", {"path": "../../v1/profile"}),
        ("get_note", {"path": "Notes/A.md", "offset": "soon"}),
    ],
)
def test_a_bad_call_is_answered_without_asking_the_hub(name, arguments):
    seen = []
    result = chat.call_tool(fake_hub(seen), name, arguments)
    assert not result.ok and not result.paths and not seen


def test_a_missing_note_is_told_to_the_model_and_a_refused_token_is_raised():
    result = chat.call_tool(fake_hub([]), "get_note", {"path": "Notes/Missing.md"})
    assert not result.ok and "404" in result.text
    refused = httpx.Client(
        base_url="http://hub",
        transport=httpx.MockTransport(lambda request: httpx.Response(401)),
    )
    with pytest.raises(httpx.HTTPStatusError):
        chat.call_tool(refused, "search_notes", {"query": "q"})


def test_a_turn_runs_the_tools_and_returns_the_answer():
    sent, asked = [], []
    ollama = fake_ollama(
        [tool_call("search_notes", query="q"), {"role": "assistant", "content": "In Notes/A.md"}],
        sent,
    )
    messages = [{"role": "user", "content": "q"}]
    turn = chat.run_turn(ollama, fake_hub(asked), "m", messages)
    assert turn.answer == "In Notes/A.md"
    assert [call.name for call in turn.calls] == ["search_notes"]
    reply = sent[1]["messages"][-1]
    assert reply["role"] == "tool" and reply["tool_name"] == "search_notes"
    assert sent[0]["model"] == "m" and sent[0]["think"] is False
    assert "secret" not in json.dumps(sent), "the hub token never reaches the model"
    assert messages == [{"role": "user", "content": "q"}], "tool traffic is not kept"


def test_a_turn_that_never_stops_calling_tools_is_made_to_answer():
    sent = []
    replies = [tool_call("search_notes", query="q") for _ in range(chat.MAX_ROUNDS)]
    replies.append({"role": "assistant", "content": "done"})
    turn = chat.run_turn(fake_ollama(replies, sent), fake_hub([]), "m", [])
    assert turn.answer == "done" and len(turn.calls) == chat.MAX_ROUNDS
    assert "tools" not in sent[-1]


def test_score_tells_fetched_opened_and_cited_apart():
    calls = [
        chat.Call("search_notes", {}, ["Notes/A.md", "Notes/B.md"], True),
        chat.Call("get_note", {}, ["Notes/A.md"], True),
        chat.Call("get_note", {}, [], False),
    ]
    expected = ["Notes/A.md", "Notes/B.md", "Notes/CVNLP.md", "Notes/Sea.md"]
    answer = "See notes/a.md and [[B]] and Notes/CVNLP. Sea is a word, not a citation."
    score = chat.score(expected, calls, answer)
    assert score.fetched == ["Notes/A.md", "Notes/B.md"]
    assert score.opened == ["Notes/A.md"]
    assert score.cited == ["Notes/A.md", "Notes/B.md", "Notes/CVNLP.md"]


def test_eval_reports_totals_keeps_going_after_a_failure_and_writes_answers(tmp_path, capsys):
    replies = [
        {"role": "assistant", "content": "warm"},
        tool_call("search_notes", query="q"),
        {"role": "assistant", "content": "Notes/A.md"},
    ]

    def handle(request):
        if not replies:
            return httpx.Response(500, text="out of tokens")
        return httpx.Response(200, json={"message": replies.pop(0)})

    ollama = httpx.Client(base_url="http://ollama", transport=httpx.MockTransport(handle))
    questions = [{"question": q, "expected": ["Notes/A.md"]} for q in ("one", "two")]
    out = tmp_path / "answers.jsonl"
    assert chat.evaluate(ollama, fake_hub([]), "m", questions, out) == 1
    printed = capsys.readouterr().out
    assert "fetched=1/2 opened=0/2 cited=1/2 errors=1" in printed
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows[0]["answer"] == "Notes/A.md" and rows[0]["calls"][0]["name"] == "search_notes"
    assert "answered 500: out of tokens" in rows[1]["error"]


def test_an_answer_made_without_tools_is_marked(capsys):
    ollama = fake_ollama([{"role": "assistant", "content": "Made up."}], [])
    assert chat.chat(ollama, fake_hub([]), "m", False, "q") == 0
    assert "not from the vault" in capsys.readouterr().out


@pytest.mark.parametrize("token", ["", "badΓtoken"])
def test_a_missing_or_unusable_token_stops_without_echoing_it(monkeypatch, capsys, token):
    monkeypatch.setenv("V4ULT_HUB_TOKEN", token)
    with pytest.raises(SystemExit) as stop:
        chat.main(["--ask", "q"])
    assert stop.value.code == 2
    said = capsys.readouterr().err
    assert "V4ULT_HUB_TOKEN" in said and "bad" not in said
