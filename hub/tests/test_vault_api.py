import json
import logging
import time

import pytest
from fastapi.testclient import TestClient
from served_routes import served_routes

from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.notes import parse_note
from v4ult_hub.vault_models import DocumentList, DocumentResponse, WriteResult

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
DOCS = "/vault/v1/documents"
GROCERIES = "Lists/Groceries.md"
MARKER = "PRIVMARK"
SPEC_ROUTES = {
    ("POST", "/vault/v1/search"),
    ("GET", "/vault/v1/documents"),
    ("GET", "/vault/v1/documents/{path:path}"),
    ("POST", "/vault/v1/documents"),
    ("POST", "/vault/v1/documents/{path:path}/append"),
    ("POST", "/vault/v1/documents/{path:path}/check"),
    ("DELETE", "/vault/v1/documents/{path:path}"),
    ("GET", "/vault/v1/related"),
    ("GET", "/vault/v1/calendar"),
    ("POST", "/vault/v1/calendar/proposals"),
    ("GET", "/vault/v1/timers"),
    ("POST", "/vault/v1/timers"),
    ("POST", "/vault/v1/timers/cancel"),
    ("POST", "/vault/v1/timers/{id}/dismiss"),
    ("POST", "/vault/v1/undo"),
}


class Env:
    def __init__(self, root):
        self.vault = root / "vault"
        self.settings = HubSettings(vault_path=self.vault, data_dir=root / "data", token=TOKEN)
        self.now = time.time()
        self.core = HubCore.build(self.settings, HashEmbedder(), clock=lambda: self.now)
        self.app = create_app(self.core, TOKEN)

    def client(self, host="127.0.0.1", headers=AUTH):
        return TestClient(self.app, client=(host, 50000), headers=headers)

    def settle(self):
        """Index the vault and move past the human-edit grace of everything in it."""
        self.core.indexer.sync()
        self.now += 60


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def client(env):
    env.settle()
    return env.client()


@pytest.mark.parametrize("url", ["/docs", "/redoc", "/openapi.json"])
def test_no_docs_or_schema_routes(client, url):
    assert client.get(url).status_code == 404


def new(title="Groceries", folder="Lists", **changes):
    return {"folder": folder, "title": title, "body": "- [ ] milk", "source": "otto/1"} | changes


def create(client, **changes):
    res = client.post(DOCS, json=new(**changes))
    assert res.status_code == 201, res.text
    return WriteResult.model_validate(res.json())


def path_calls(client, path):
    """The four routes that take a document path."""
    return [
        client.get(f"{DOCS}/{path}"),
        client.post(f"{DOCS}/{path}/append", json={"items": ["x"], "source": "o"}),
        client.post(f"{DOCS}/{path}/check", json={"item": "x", "done": True, "source": "o"}),
        client.delete(f"{DOCS}/{path}", params={"source": "o"}),
    ]


def test_routes_are_exactly_the_spec(env):
    served = [r for r in served_routes(env.app.routes) if r[1].startswith("/vault")]
    assert sorted(served) == sorted(SPEC_ROUTES)


def test_create_then_read_document(env, client):
    result = create(client, frontmatter={"store": "corner"})
    assert (result.path, result.status) == (GROCERIES, "applied")
    res = client.get(f"{DOCS}/{GROCERIES}")
    assert res.status_code == 200
    note = DocumentResponse.model_validate(res.json())
    assert note.path == GROCERIES and note.frontmatter["store"] == "corner"
    assert note.body.startswith("# Groceries")
    assert [(i.text, i.done) for i in note.items] == [("milk", False)]
    # The same normalisation as /v1/notes.
    assert client.get(f"{DOCS}/Lists//Groceries.md").json()["path"] == GROCERIES
    again = client.post(DOCS, json=new())
    assert again.status_code == 409


def test_list_documents_by_folder(env, client):
    create(client)
    create(client, title="Idea", folder="Notes")
    res = client.get(DOCS, params={"folder": "Lists"})
    assert res.status_code == 200
    listed = DocumentList.model_validate(res.json()).documents
    assert [(d.path, d.title, d.type) for d in listed] == [(GROCERIES, "Groceries", "lists")]

    def paths(**params):
        return [d["path"] for d in client.get(DOCS, params=params).json()["documents"]]

    assert {GROCERIES, "Notes/Idea.md"} <= set(paths())
    assert paths(type="notes") == ["Notes/Idea.md"]
    assert paths(since="2999-01-01") == [] and paths(until="1999-01-01") == []
    assert len(paths(limit=1)) == 1
    assert client.get(DOCS, params={"limit": MARKER}).status_code == 422


def test_append_and_check_roundtrip(env, client):
    path = create(client, folder="Lists/Sub").path
    env.now += 60
    body = {"items": ["eggs", "Milk."], "source": "otto/1"}
    res = client.post(f"{DOCS}/{path}/append", json=body)
    assert res.status_code == 200 and res.json()["status"] == "applied"
    env.now += 60
    done = {"item": "eggs", "done": True, "source": "otto/1"}
    res = client.post(f"{DOCS}/{path}/check", json=done)
    assert res.status_code == 200 and res.json()["status"] == "applied"
    items = client.get(f"{DOCS}/{path}").json()["items"]
    assert items == [{"text": "milk", "done": False}, {"text": "eggs", "done": True}]
    env.now += 60
    res = client.post(f"{DOCS}/{path}/check", json=done | {"item": "caviar"})
    assert (res.status_code, res.json()["status"]) == (200, "skipped")
    assert client.post(f"{DOCS}/{path}/append", json={"source": "o"}).status_code == 400


def test_delete_then_404(env, client):
    create(client)
    env.now += 60
    assert client.delete(f"{DOCS}/{GROCERIES}").status_code == 422  # source is required
    res = client.delete(f"{DOCS}/{GROCERIES}", params={"source": "otto/del"})
    assert res.status_code == 200 and res.json()["status"] == "applied"
    assert (env.vault / ".trash" / GROCERIES).is_file()
    assert "(source: otto/del)" in (env.vault / "Assistant/Changelog.md").read_text("utf-8")
    assert [r.status_code for r in path_calls(client, GROCERIES)] == [404] * 4


def test_deferred_create_is_201(env, client):
    create(client)
    env.settle()
    # A human is editing: the delete waits, and so does the create queued behind it.
    (env.vault / GROCERIES).write_text("# Groceries" + chr(10) + "mine")
    env.now = (env.vault / GROCERIES).stat().st_mtime + 1
    res = client.delete(f"{DOCS}/{GROCERIES}", params={"source": "o"})
    assert (res.status_code, res.json()["status"]) == (200, "deferred")
    assert create(client).status == "deferred"
    assert client.post(DOCS, json=new()).status_code == 409  # already queued


def test_vault_search_any_type(env, client):
    create(client, title="Pasta", folder="Recipes", type="recipe", body="Boil the rigatoni.")
    create(client, title="Rig", folder="Notes", body="rigatoni shop")

    def search(**changes):
        res = client.post("/vault/v1/search", json={"query": "rigatoni"} | changes)
        assert res.status_code == 200, res.text
        return [hit["note_path"] for hit in res.json()["hits"]]

    assert search(types=["recipe"]) == ["Recipes/Pasta.md"]
    assert search(folder="Notes", types=["recipe", "notes", "made-up"]) == ["Notes/Rig.md"]
    assert search(types=["made-up"]) == []
    assert {"Recipes/Pasta.md", "Notes/Rig.md"} <= set(search(k=50, expand_links=True))
    assert client.post("/vault/v1/search", json={"query": ""}).status_code == 422


def test_vault_search_drops_unsafe_paths(env, client):
    for path in ("Notes/Odd: y.md", "../x.md", "Notes/Rig.md"):
        note = parse_note(path, "rigatoni")
        env.core.store.upsert_note(
            note, 0.0, env.core.embedder.embed(["rigatoni"] * len(note.chunks))
        )
    res = client.post("/vault/v1/search", json={"query": "rigatoni", "k": 50})
    assert res.status_code == 200
    found = {hit["note_path"] for hit in res.json()["hits"]}
    assert "Notes/Rig.md" in found and "../x.md" not in found


@pytest.mark.parametrize(
    "call",
    [
        lambda c: c.post(DOCS, json=new(title="x", folder="Assistant")),
        lambda c: c.post(DOCS, json=new(title="x", folder="assistant/Memory")),
        lambda c: c.post(DOCS, json=new(title="x", folder="../out")),
        lambda c: c.post(f"{DOCS}/me/me.md/append", json={"text": "x", "source": "o"}),
        lambda c: c.post(
            f"{DOCS}/me/me.md/check",
            json={"item": "x", "done": True, "source": "o"},
        ),
        lambda c: c.delete(f"{DOCS}/me/me.md", params={"source": "o"}),
    ],
)
def test_assistant_write_403(env, client, call):
    before = (env.vault / "me/me.md").read_bytes()
    assert call(client).status_code == 403
    assert (env.vault / "me/me.md").read_bytes() == before
    assert client.get(f"{DOCS}/me/me.md").status_code == 200  # reading is allowed


def test_requires_token_401(env):
    env.settle()
    assert env.client(headers={}).get(DOCS).status_code == 401
    assert env.client(headers={"Authorization": "Bearer no"}).get(DOCS).status_code == 401
    assert env.client(host="192.168.100.41").get(DOCS).status_code == 403


@pytest.mark.parametrize(
    "path",
    [
        f"..%2F{MARKER}.md",
        f"%2E%2E%2F{MARKER}.md",
        f"%2Fetc%2F{MARKER}.md",
        f"C:/{MARKER}.md",
        f"a%5C{MARKER}.md",
        f"{MARKER}%00.md",
    ],
)
def test_unsafe_path_400(env, client, caplog, path):
    with caplog.at_level(logging.DEBUG, logger="v4ult_hub"):
        for res in path_calls(client, path):
            assert res.status_code == 400, res.request.method
            assert MARKER not in res.text
    assert MARKER not in caplog.text


@pytest.mark.parametrize(
    ("call", "status"),
    [
        (lambda c: c.get(f"{DOCS}/.obsidian/{MARKER}.md"), 403),
        (lambda c: c.get(f"{DOCS}/Notes/{MARKER}.md"), 404),
        (lambda c: c.get(f"{DOCS}/" + MARKER * 40 + ".md"), 404),
        (lambda c: c.delete(f"{DOCS}/" + MARKER * 40 + ".md?source=o"), 404),
        (lambda c: c.post(DOCS, json=new(title="..", folder=MARKER)), 400),
        (lambda c: c.post(DOCS, json=new(title=MARKER, type="person")), 400),
        (lambda c: c.post(DOCS, json=new(folder=f"{MARKER}/" * 2000)), None),
        (lambda c: c.post(DOCS, json={"title": MARKER}), 422),
        (lambda c: c.post(DOCS, content=f'{{"title": "{MARKER}'), 422),
    ],
)
def test_errors_never_500_or_echo(env, client, caplog, call, status):
    with caplog.at_level(logging.DEBUG, logger="v4ult_hub.vault_api"):
        res = call(client)
    assert res.status_code == status if status else res.status_code < 500
    if res.status_code >= 400:
        assert MARKER not in res.text
    assert MARKER not in caplog.text


def test_conflict_does_not_echo(env, client, caplog):
    create(client, title=MARKER)
    res = client.post(DOCS, json=new(title=MARKER))
    assert res.status_code == 409 and MARKER not in res.text
    assert MARKER not in "".join(
        r.getMessage() for r in caplog.records if r.name == "v4ult_hub.vault_api"
    )


def test_deeply_nested_frontmatter_400(env, client):
    nested = "[" * 3000 + "]" * 3000
    body = f'{{"folder":"Notes","title":"x","source":"o","frontmatter":{{"a":{nested}}}}}'
    res = client.post(DOCS, content=body, headers={"content-type": "application/json"})
    assert res.status_code == 400
    assert not (env.vault / "Notes/x.md").exists()


def test_unexpected_error_is_not_500(env, client, caplog, monkeypatch):
    def bug(path):
        raise TypeError(MARKER)

    monkeypatch.setattr(env.core.documents, "read", bug)
    res = client.get(f"{DOCS}/Notes/odd.md")
    assert res.status_code == 503 and MARKER not in res.text
    assert "TypeError" in caplog.text and MARKER not in caplog.text


@pytest.mark.parametrize(
    ("url", "body"),
    [
        (DOCS, new(body="\ud800")),
        (DOCS, new(frontmatter={"\ud800": 1})),
        (f"{DOCS}/{GROCERIES}/append", {"items": ["\udc00"], "source": "o"}),
        ("/vault/v1/search", {"query": "\ud800"}),
    ],
)
def test_surrogate_400(env, client, url, body):
    res = client.post(url, content=json.dumps(body), headers={"content-type": "application/json"})
    assert res.status_code == 400 and "surrogate" in res.json()["detail"]


SEEDED = {"Assistant", "me", "README.md", "AGENTS.md"}  # what seed_vault makes


@pytest.mark.parametrize("invisible", ["\u200b", "\u200d", "\u202e", "\ufeff", "\u00ad"])
def test_invisible_characters_make_no_lookalike_folder(env, client, invisible):
    for folder in (f"Assistant{invisible}", f"{invisible}assistant/Memory"):
        res = client.post(DOCS, json=new(title="x", folder=folder))
        assert res.status_code == 403, folder
    assert create(client, title=f"Gro{invisible}ceries", folder=f"Li{invisible}sts").path == (
        GROCERIES
    )
    assert {p.name for p in env.vault.iterdir()} == SEEDED | {"Lists"}


# Zero-width-joiner emoji, which a person can type in Obsidian.
CODER = "\U0001f469\u200d\U0001f4bb"
COOK = "\U0001f9d1\u200d\U0001f373"


def by_hand(env, rel, text="# hand\n"):
    path = env.vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return path


@pytest.mark.parametrize("folder", [f"{CODER} Work", f"{CODER} Work".replace("\u200d", "")])
def test_hand_made_joined_emoji_folder_is_reused(env, client, folder):
    (env.vault / f"{CODER} Work").mkdir(parents=True)
    assert create(client, title="x", folder=folder).path == f"{CODER} Work/x.md"
    assert {p.name for p in env.vault.iterdir()} == SEEDED | {f"{CODER} Work"}


@pytest.mark.parametrize("title", [f"{COOK} cook", f"{COOK} cook".replace("\u200d", "")])
def test_hand_made_joined_emoji_title_409(env, client, title):
    by_hand(env, f"Notes/{COOK} cook.md")
    res = client.post(DOCS, json=new(title=title, folder="Notes"))
    assert res.status_code == 409, res.text
    assert [p.name for p in (env.vault / "Notes").iterdir()] == [f"{COOK} cook.md"]


def test_lookalike_assistant_folder_is_not_writable(env, client):
    note = by_hand(env, "Assistant\u200b/x.md")
    env.settle()
    res = client.post(f"{DOCS}/Assistant%E2%80%8B/x.md/append", json={"text": "y", "source": "o"})
    assert res.status_code == 403
    assert note.read_bytes() == b"# hand\n"


@pytest.mark.parametrize(
    ("yaml", "expected"),
    [
        ("when: 2026-11-29 10:00:00", {"when": "2026-11-29T10:00:00"}),
        ("log:\n  2026-11-28: done", {"log": {"2026-11-28": "done"}}),
        ("log:\n  seen: [2026-11-27 09:30:00]", {"log": {"seen": ["2026-11-27T09:30:00"]}}),
        ("log: [{2026-11-28: 2026-11-29}]", {"log": [{"2026-11-28": "2026-11-29"}]}),
        ("1: {null: yes}", {"1": {"None": True}}),
        ("x: [.nan, -.inf, 1.5]", {"x": ["nan", "-inf", 1.5]}),
        ("x: &a [1, *a]", {"x": [1, "..."]}),
        ("x: &a [1]\ny: *a", {"x": [1], "y": [1]}),
    ],
)
def test_any_valid_frontmatter_reads_the_same_everywhere(env, yaml, expected):
    by_hand(env, "Notes/d.md", f"---\n{yaml}\n---\n# D\nzebra\n")
    env.settle()
    client = env.client()
    for url in (f"{DOCS}/Notes/d.md", "/v1/notes/Notes/d.md"):
        res = client.get(url)
        assert res.status_code == 200, res.text
        assert res.json()["frontmatter"] == expected, url
    hits = client.post("/vault/v1/search", json={"query": "zebra", "folder": "Notes"}).json()
    assert [hit["frontmatter"] for hit in hits["hits"]] == [expected]


def test_escaped_surrogate_in_frontmatter_reads(env, client):
    # The parser refuses the escape, so the note reads as one without frontmatter.
    by_hand(env, "Notes/d.md", '---\n"k\\ud800": "v\\udc00"\n---\n# D\n')
    for url in (f"{DOCS}/Notes/d.md", "/v1/notes/Notes/d.md"):
        res = client.get(url)
        assert res.status_code == 200 and res.json()["frontmatter"] == {}, url


def alias_bomb(levels):
    """``levels`` lists, each holding the one before nine times: 9**levels leaves."""
    lines = ["a0: &a0 [" + ", ".join(["x"] * 9) + "]"]
    for i in range(1, levels):
        lines.append(f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 9) + "]")
    return "\n".join([*lines, f"aliases: [Bombo, *a{levels - 1}]", f"sources: *a{levels - 1}"])


def memory(client, entity):
    op = {"op": "upsert", "type": "person", "entity": entity, "fact": "likes tea", "source": "o"}
    res = client.post("/v1/memory", json={"ops": [op]})
    assert res.status_code == 200, res.text
    return res.json()


def test_alias_bomb_is_bounded(env):
    note = "people/Bomb.md"
    by_hand(env, note, f"---\n{alias_bomb(9)}\n---\n# Bomb\nzebra\n")
    by_hand(env, "Notes/bomb.md", f"---\n{alias_bomb(9)}\n---\n# Bomb\nyak\n")
    client = env.client()
    start = time.perf_counter()
    env.core.indexer.sync()
    env.now += 60
    for url in (f"{DOCS}/{note}", f"/v1/notes/{note}"):
        res = client.get(url)
        assert res.status_code == 200 and len(res.content) < 500_000, url
    written = memory(client, "Bombo")
    appended = client.post(f"{DOCS}/Notes/bomb.md/append", json={"text": "y", "source": "o"})
    assert time.perf_counter() - start < 1
    assert written["applied"] == 1, written
    assert [p.name for p in (env.vault / note).parent.iterdir()] == ["Bomb.md"]
    assert appended.json()["status"] == "applied", appended.text


def flow(depth):
    return "a: " + "[" * depth + "]" * depth


def block(depth):
    return "".join(" " * i + "k:\n" for i in range(depth))


@pytest.mark.parametrize(
    ("head", "parsed"),
    [(flow(5000), False), (block(3000), False), (flow(700), True), (block(700), True)],
    ids=["flow5000", "block3000", "flow700", "block700"],
)
def test_deep_frontmatter_is_never_fatal(env, head, parsed):
    text = f"---\n{head}\n---\n# Deep\nzebra\n"
    notes = ["people/Deep.md", "Notes/deep.md"]
    paths = [by_hand(env, rel, text) for rel in notes]
    by_hand(env, "Notes/z.md", "# Z\nyak\n")
    env.now += 60
    env.core.indexer.sync()
    client = env.client()

    def search(query):
        res = client.post("/vault/v1/search", json={"query": query, "folder": "Notes"})
        assert res.status_code == 200, res.text
        return {hit["note_path"]: hit["frontmatter"] for hit in res.json()["hits"]}

    found = search("zebra yak")
    assert "Notes/z.md" in found
    for url in (f"{DOCS}/Notes/deep.md", "/v1/notes/Notes/deep.md"):
        res = client.get(url)
        assert res.status_code == 200, url
        assert res.json()["frontmatter"] == found["Notes/deep.md"], url
        assert bool(res.json()["frontmatter"]) == parsed
        assert res.json()["body"].startswith("---") != parsed
    written = memory(client, "Deep")
    assert (written["applied"], len(written["skipped"])) == (0, 1), written
    appended = client.post(f"{DOCS}/Notes/deep.md/append", json={"text": "y", "source": "o"})
    assert appended.status_code == 200 and appended.json()["status"] == "skipped", appended.text
    assert [path.read_bytes() for path in paths] == [text.encode()] * 2


def test_note_starting_with_blank_lines(env):
    top = "\r\n  \r\n"
    text = f"{top}---\r\ntype: note\r\n---\r\n# D\r\nzebra\r\n"
    paths = [by_hand(env, rel, text) for rel in ("people/Ana.md", "Notes/d.md")]
    env.settle()
    client = env.client()
    res = client.get(f"{DOCS}/Notes/d.md")
    hits = client.post("/vault/v1/search", json={"query": "zebra", "folder": "Notes"}).json()
    assert res.json()["frontmatter"] == hits["hits"][0]["frontmatter"] == {"type": "note"}
    assert memory(client, "Ana")["applied"] == 1
    appended = client.post(f"{DOCS}/Notes/d.md/append", json={"text": "y", "source": "o"})
    assert appended.json()["status"] == "applied", appended.text
    for path in paths:
        written = path.read_bytes().decode()
        assert written.startswith(f"{top}---\r\ntype: note\r\n")
        assert written.count("---") == 2


@pytest.mark.parametrize(
    "bad",
    ["%ED%A0%80", "%FF", "a%0Ab", "a%00", "a%7F", "a%C2%85", "a%E2%80%8B", "a%E2%80%AE"],
)
def test_bad_query_source_400(env, client, bad):
    create(client)
    env.now += 60
    res = client.delete(f"{DOCS}/{GROCERIES}?source={MARKER}{bad}")
    assert res.status_code == 400
    assert MARKER not in res.text and "\ufffd" not in res.text
    assert (env.vault / GROCERIES).is_file()


@pytest.mark.parametrize("bad", ["\ufffd", "\n", "\t", "\x00", "\x9f", "\u200b", "\u202e"])
def test_bad_body_source_400(env, client, bad):
    create(client)
    env.now += 60
    before = (env.vault / GROCERIES).read_bytes()
    source = MARKER + bad
    calls = [
        client.post(DOCS, json=new(title="Other", source=source)),
        client.post(f"{DOCS}/{GROCERIES}/append", json={"items": ["x"], "source": source}),
        client.post(
            f"{DOCS}/{GROCERIES}/check", json={"item": "milk", "done": True, "source": source}
        ),
    ]
    for res in calls:
        assert res.status_code == 400 and MARKER not in res.text
    assert (env.vault / GROCERIES).read_bytes() == before
    assert not (env.vault / "Lists/Other.md").exists()


def test_a_name_matching_two_notes_is_409_and_changes_neither(env, client):
    folder = env.vault / "Notes"
    folder.mkdir(exist_ok=True)
    for name in ("Mom.md", "mom.md"):
        (folder / name).write_text("- [ ] x\n", encoding="utf-8")
    if len(list(folder.iterdir())) < 2:
        pytest.skip("this file system folds case")
    env.settle()
    statuses = [r.status_code for r in path_calls(client, "Notes/MOM.md")]
    assert statuses == [200, 409, 409, 409]  # reading still shows one of them
    assert [p.read_text(encoding="utf-8") for p in folder.iterdir()] == ["- [ ] x\n"] * 2


def test_related_route(env, client):
    create(client, body="- [ ] milk from [[me]]")
    url = "/vault/v1/related"
    res = client.get(url, params={"path": "me/me.md"})
    assert res.status_code == 200
    assert [note["path"] for note in res.json()["backlinks"]] == [GROCERIES]
    assert client.get(url, params={"path": "Nope.md"}).status_code == 404
    assert client.get(url, params={"path": f"../{MARKER}.md"}).status_code == 400
    assert client.get(url).status_code == 422
    assert env.client(headers={}).get(url, params={"path": GROCERIES}).status_code == 401
