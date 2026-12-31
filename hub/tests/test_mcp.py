import asyncio
import json
import logging
import signal
import socket
import threading
import time
from datetime import date

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client._probe import _parse_supported
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types.version import MODERN_PROTOCOL_VERSIONS
from starlette.testclient import TestClient

from v4ult_hub import server
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.mcp_server import _scrubbed, build_mcp, create_mcp_app

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MARK = "PRIVMARK"
JSON = {"Content-Type": "application/json"}
TOOLS = {
    "search_notes",
    "get_note",
    "get_profile",
    "write_memory",
    "list_documents",
    "read_document",
    "create_document",
    "append_to_document",
    "check_item",
    "delete_document",
    "replace_document",
    "project_context",
    "related_notes",
    "calendar_events",
    "propose_calendar_events",
    "add_to_inbox",
    "ask_notes",
    "recall",
    "start_timer",
    "cancel_timer",
    "get_today",
    "undo",
}
FACT = {"op": "upsert", "type": "person", "entity": "Mom", "fact": "Likes ramen", "source": "t"}
LIST = {"folder": "Lists", "title": "Groceries", "source": "t"}


class Env:
    def __init__(self, root, **options):
        self.vault = root / "vault"
        settings = HubSettings(
            vault_path=self.vault, data_dir=root / "data", token=TOKEN, **options
        )
        self.now = time.time()
        self.core = HubCore.build(settings, HashEmbedder(), clock=lambda: self.now)
        self.core.indexer.sync()
        self.now += 60  # past the human-edit grace of the seeded files
        self.mcp = build_mcp(self.core)

    def call(self, name, **arguments):
        async def run():
            async with Client(self.mcp) as client:
                return await client.call_tool(name, arguments)

        return asyncio.run(run())

    def ok(self, name, **arguments):
        result = self.call(name, **arguments)
        assert not result.is_error, result.content[0].text
        return result.structured_content

    def error(self, name, **arguments):
        result = self.call(name, **arguments)
        assert result.is_error
        return result.content[0].text

    def settle(self):
        self.now += 60

    def files(self):
        return {p: p.read_bytes() for p in self.vault.rglob("*") if p.is_file()}


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def test_tools_listed(env):
    async def run():
        async with Client(env.mcp) as client:
            return await client.list_tools()

    assert {tool.name for tool in asyncio.run(run()).tools} == TOOLS


def test_search_tool_returns_hits(tmp_path):
    env = Env(tmp_path, agent_inbox=False)
    assert env.ok("write_memory", ops=[FACT])["applied"] == 1
    hits = env.ok("search_notes", query="ramen", types=["person"])["hits"]
    assert hits[0]["note_path"] == "people/Mom.md"
    assert set(hits[0]) == {"note_path", "heading", "text", "score", "via_link"}


def test_ask_notes_tool_without_a_model(tmp_path):
    env = Env(tmp_path, agent_inbox=False, ask_model="")
    env.ok("write_memory", ops=[FACT])
    got = env.ok("ask_notes", question="ramen")
    assert got["used_model"] is False and got["sources"][0] == "people/Mom.md"


def test_write_memory_is_staged(env):
    result = env.ok("write_memory", ops=[FACT])
    assert len(result["staged"]) == 1
    assert result["note"] == "Waiting for the user to accept in the dashboard."
    assert not (env.vault / "people/Mom.md").exists()
    assert len(env.core.inbox.pending()) == 1


def test_write_memory_direct_when_inbox_off(tmp_path):
    env = Env(tmp_path, agent_inbox=False)
    assert env.ok("write_memory", ops=[FACT])["applied"] == 1
    assert (env.vault / "people/Mom.md").is_file()


def test_add_to_inbox_creates_a_dated_note(env):
    day = time.strftime("%Y-%m-%d", time.localtime(env.now))
    result = env.ok("add_to_inbox", title="Day", text="Went well", source="t")
    assert result["path"] == f"inbox/{day} Day.md"
    assert "Went well" in (env.vault / result["path"]).read_text(encoding="utf-8")


def test_add_to_inbox_same_title_twice(env):
    day = time.strftime("%Y-%m-%d", time.localtime(env.now))
    env.ok("add_to_inbox", title="Day", text="a", source="t")
    assert env.ok("add_to_inbox", title="Day", text="b", source="t")["path"] == (
        f"inbox/{day} Day 2.md"
    )


def test_create_document_tool(env):
    created = env.ok("create_document", **LIST, body="- [ ] Milk")
    assert created == {"path": "Lists/Groceries.md", "status": "applied", "reason": None}
    assert (env.vault / "Lists/Groceries.md").is_file()
    hits = env.ok("search_notes", query="milk", types=["lists"])["hits"]
    assert hits[0]["note_path"] == "Lists/Groceries.md"


def test_document_tools_round_trip(env):
    env.ok("create_document", **LIST)
    path = "Lists/Groceries.md"
    env.settle()
    assert env.ok("append_to_document", path=path, items=["Eggs"], source="t")["status"] == (
        "applied"
    )
    env.settle()
    env.ok("check_item", path=path, item="Eggs", done=True, source="t")
    assert env.ok("read_document", path=path)["items"] == [{"text": "Eggs", "done": True}]
    listed = env.ok("list_documents", folder="Lists")["documents"]
    assert [d["path"] for d in listed] == [path]
    env.settle()
    assert env.ok("delete_document", path=path, source="t")["status"] == "applied"
    assert env.error("read_document", path=path).endswith("not found")


def test_replace_document_tool(env):
    env.ok("create_document", **LIST, body="- [ ] Milk")
    path = "Lists/Groceries.md"
    env.settle()
    version = env.ok("read_document", path=path)["version"]
    done = env.ok("replace_document", path=path, body="- [ ] Eggs", version=version, source="t")
    assert done["status"] == "applied"
    env.settle()
    late = env.ok("replace_document", path=path, body="- [ ] Jam", version=version, source="t")
    assert late["status"] == "conflict" and late["current"]["items"][0]["text"] == "Eggs"
    assert late["current"]["version"] == done["version"]


def test_note_and_profile_tools(env):
    assert env.ok("get_note", note_path="me//me.md")["note_path"] == ("me/me.md")
    assert env.ok("get_profile")["result"].strip() == "# Profile"


@pytest.mark.parametrize(
    "name, arguments, expected",
    [
        ("search_notes", {"query": MARK, "k": MARK}, "invalid arguments: k"),
        ("search_notes", {"query": MARK, "k": 99}, "invalid arguments: k"),
        ("write_memory", {"ops": [FACT | {"type": MARK}]}, "invalid arguments: ops"),
        ("write_memory", {"ops": MARK}, "invalid arguments: ops"),
        ("get_note", {"note_path": f"../{MARK}.md"}, "invalid request"),
        ("get_note", {"note_path": f"{MARK}.md"}, "not found"),
        ("read_document", {"path": f"../{MARK}.md"}, "not allowed"),
        ("read_document", {"path": MARK * 60 + ".md"}, "not found"),
        ("create_document", LIST | {"folder": "Assistant", "title": MARK}, "not allowed"),
        ("create_document", LIST | {"type": MARK}, "invalid request"),
        (
            "check_item",
            {"path": f"{MARK}.md", "item": "x", "done": True, "source": "t"},
            "not found",
        ),
        (
            "replace_document",
            {"path": f"{MARK}.md", "body": MARK, "version": MARK, "source": "t"},
            "not found",
        ),
        (
            "replace_document",
            {"path": "people/x.md", "body": MARK, "version": MARK, "source": "t"},
            "not allowed",
        ),
        (f"no_{MARK}", {}, "unknown tool"),
    ],
)
def test_errors_never_echo_input(env, caplog, name, arguments, expected):
    caplog.set_level("INFO", logger="v4ult_hub")
    text = env.error(name, **arguments)
    assert expected in text
    assert MARK not in text
    assert MARK not in "".join(r.getMessage() for r in caplog.records if r.name[:5] == "v4ult")


def test_duplicate_title_is_a_tool_error(env):
    env.ok("create_document", **LIST)
    assert "already exists" in env.error("create_document", **LIST)


def test_crash_is_a_generic_tool_error(env, caplog):
    def boom(*args):
        raise RuntimeError(MARK)

    env.core.profile = boom
    text = env.error("get_profile")
    assert "internal error" in text and MARK not in text
    assert "RuntimeError" in caplog.text and MARK not in caplog.text


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("create_document", LIST | {"body": f"{MARK}\ud800"}),
        ("create_document", LIST | {"frontmatter": {"\ud800": MARK}}),
        ("write_memory", {"ops": [FACT | {"source": "\ud800"}]}),
        # The SDK parses a JSON string given for a list, so the surrogate appears after that.
        ("append_to_document", {"path": "x.md", "items": '["\\ud800"]', "source": "t"}),
        ("search_notes", {"query": "\udfff"}),
    ],
)
def test_lone_surrogate_refused(env, name, arguments):
    before = env.files()

    async def run():  # in process: a client could not even encode this
        with pytest.raises(ToolError) as refused:
            await env.mcp.call_tool(name, arguments)
        return str(refused.value)

    assert asyncio.run(run()) == "request text holds a lone surrogate"
    assert env.files() == before


# -- over HTTP


def post(env, host="127.0.0.1", headers=AUTH, **kwargs):
    app = create_mcp_app(env.core, TOKEN)
    base = f"http://10.10.10.2:{env.core.settings.mcp_port}"  # not localhost: the desktop's view
    accept = {"Accept": "application/json, text/event-stream"}
    with TestClient(app, base_url=base, client=(host, 5000)) as client:
        return client.post("/mcp", headers=accept | headers, **kwargs)


INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "1"},
    },
}


def test_mcp_initialize_over_http(env):
    res = post(env, json=INITIALIZE)
    assert res.status_code == 200
    assert res.json()["result"]["serverInfo"]["name"] == "v4ult-hub"


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}])
def test_mcp_requires_token(env, headers):
    assert post(env, headers=headers, json=INITIALIZE).status_code == 401


def test_mcp_disallowed_client_403(env):
    assert post(env, host="192.168.100.41", json=INITIALIZE).status_code == 403


def test_mcp_empty_token_refused(env):
    with pytest.raises(ValueError, match="token"):
        create_mcp_app(env.core, "")


@pytest.mark.parametrize(
    "body",
    [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": 5, "params": MARK}),
        json.dumps(INITIALIZE | {"params": MARK}),
        f'{{"jsonrpc": "2.0", "{MARK}\\ud800": 1}}',
        f"{MARK} not json",
    ],
)
def test_mcp_protocol_errors_do_not_echo(env, caplog, body):
    caplog.set_level("INFO")
    res = post(env, content=body, headers=AUTH | {"Content-Type": "application/json"})
    assert res.status_code == 400
    assert MARK not in res.text and MARK not in caplog.text


# -- the service


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def run_main(tmp_path, monkeypatch):
    """``server.main`` with REST's ``run`` replaced and the real MCP server; the exit code."""
    monkeypatch.setenv("V4ULT_HUB_TOKEN", TOKEN)
    monkeypatch.setattr("v4ult_hub.core.FastEmbedder", lambda name: HashEmbedder())

    def start(run, mcp_port):
        monkeypatch.setattr("uvicorn.Server.run", run)
        before = signal.getsignal(signal.SIGTERM)
        try:
            with pytest.raises(SystemExit) as stopped:
                server.main(
                    ["--vault", str(tmp_path / "v"), "--data-dir", str(tmp_path / "d")]
                    + ["--mcp-port", str(mcp_port)]
                )
        finally:
            signal.signal(signal.SIGTERM, before)
        assert "mcp" not in {t.name for t in threading.enumerate()}
        return stopped.value.code

    return start


async def list_over_http(port):
    url = f"http://127.0.0.1:{port}/mcp"
    async with (
        httpx2.AsyncClient(headers=AUTH) as http,
        Client(streamable_http_client(url, http_client=http)) as client,
    ):
        return {tool.name for tool in (await client.list_tools()).tools}


def test_main_serves_mcp_and_stops_it(run_main):
    port = free_port()
    seen = []

    def run(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            with socket.socket() as sock:
                if sock.connect_ex(("127.0.0.1", port)) == 0:
                    break
            time.sleep(0.05)
        seen.append(asyncio.run(list_over_http(port)))
        # Push is off here: the timers must run all the same.
        assert "timers" in {thread.name for thread in threading.enumerate()}
        signal.raise_signal(signal.SIGTERM)

    assert run_main(run, port) == 0
    assert seen == [TOOLS]
    with socket.socket() as sock:
        assert sock.connect_ex(("127.0.0.1", port)) != 0


def test_main_exits_nonzero_when_mcp_cannot_start(run_main, caplog):
    def run(self):
        deadline = time.monotonic() + 10
        while not self.should_exit and time.monotonic() < deadline:
            time.sleep(0.01)
        assert self.should_exit

    with socket.socket() as taken:
        taken.bind(("0.0.0.0", 0))
        taken.listen()
        assert run_main(run, taken.getsockname()[1]) == 1
    assert any(
        r.levelno == logging.ERROR and "mcp stopped" in r.getMessage() for r in caplog.records
    )


def test_watcher_crash_at_start_exits_at_once(run_main, monkeypatch):
    def watcher(settings, indexer, stop, ready):
        raise OSError("inotify limit reached")

    monkeypatch.setattr(server, "run_watcher", watcher)
    served = []
    started = time.monotonic()
    assert run_main(lambda self: served.append(self), free_port()) == 1
    assert time.monotonic() - started < server._WATCHER_READY_S / 2
    assert not served


def modern(method="tools/call", **params):
    meta = {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    return {"jsonrpc": "2.0", "id": 1, "method": method, "params": {"_meta": meta, **params}}


def post_modern(env, body, **headers):
    fixed = {
        "Content-Type": "application/json",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "tools/call",
        "Mcp-Name": "search_notes",
    }
    return post(env, content=json.dumps(body), headers=AUTH | fixed | headers)


@pytest.mark.parametrize(
    "body, status, expected",
    [
        (modern(name="search_notes", arguments=MARK), 400, "Invalid request parameters"),
        (
            modern(name="search_notes", arguments={"query": MARK, "k": MARK}),
            200,
            "search_notes: invalid arguments: k",
        ),
        (
            modern(name="search_notes", arguments={"query": f"{MARK}\ud800"}),
            200,
            "request text holds a lone surrogate",
        ),
        (
            {"jsonrpc": "2.0", "id": 1, "method": 5, "params": MARK},
            400,
            "Body must be a single JSON-RPC request",
        ),
    ],
)
def test_mcp_current_protocol_errors_do_not_echo(env, caplog, body, status, expected):
    caplog.set_level("INFO")
    res = post_modern(env, body)
    assert res.status_code == status and expected in res.text
    assert MARK not in res.text and MARK not in caplog.text


def test_mcp_unknown_protocol_version_is_not_echoed(env, caplog):
    caplog.set_level("INFO")
    body = modern(name="search_notes")
    body["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"] = MARK
    res = post_modern(env, body, **{"MCP-Protocol-Version": MARK})
    assert res.status_code == 400
    error = res.json()["error"]
    assert error["message"] == "Unsupported protocol version"
    assert error["data"] == {"supported": list(MODERN_PROTOCOL_VERSIONS), "requested": ""}
    # The SDK client can now read it.
    assert _parse_supported(error["data"]) == list(MODERN_PROTOCOL_VERSIONS)
    assert MARK not in res.text and MARK not in caplog.text


@pytest.mark.parametrize(
    "method, headers",
    [
        (f"no/{MARK}", {}),
        (f"no/{MARK}", {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": f"no/{MARK}"}),
        # The one method answered as an event stream.
        (
            "subscriptions/listen",
            {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "subscriptions/listen"},
        ),
    ],
)
def test_mcp_errors_carry_only_code_and_message(env, caplog, method, headers):
    caplog.set_level("INFO")
    body = modern(method, notifications=MARK)
    if not headers:
        body["params"] = {"x": MARK}
    res = post(env, content=json.dumps(body), headers=AUTH | headers | JSON)
    text = res.text.removeprefix("event: message").strip().removeprefix("data: ")
    assert set(json.loads(text)["error"]) == {"code", "message"}, res.text
    assert MARK not in res.text and MARK not in caplog.text


@pytest.mark.parametrize(
    "headers, status",
    [
        ({"Host": "evil.example"}, 421),
        ({"Host": "evil.example:8766"}, 421),
        ({"Origin": "http://evil.example"}, 403),
        ({"Host": "127.0.0.1:8766"}, 200),
        ({"Host": "localhost:8766"}, 200),
        ({"Host": "10.10.10.2:8766"}, 200),
    ],
)
def test_mcp_dns_rebinding_protection(env, headers, status):
    assert post(env, headers=AUTH | headers, json=INITIALIZE).status_code == status


@pytest.mark.parametrize("current", [False, True])
@pytest.mark.parametrize(
    "method, params",
    [
        ("prompts/get", {"name": MARK}),
        ("resources/read", {"uri": f"file:///{MARK}"}),
        ("completion/complete", {"ref": MARK}),
        ("logging/setLevel", {"level": MARK}),
        ("resources/subscribe", {"uri": MARK}),
        (None, None),  # a batch
    ],
)
def test_mcp_error_messages_do_not_echo(env, caplog, method, params, current):
    caplog.set_level("INFO")
    headers = AUTH | JSON
    if method is None:
        body = [modern(f"no/{MARK}")]
    elif current:
        body = modern(method, **params)
        name = params.get("name") or params.get("uri")
        headers |= {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": method}
        headers |= {"Mcp-Name": name} if name else {}
    else:
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    res = post(env, content=json.dumps(body), headers=headers)
    assert "error" in res.text and MARK not in res.text, res.text
    assert MARK not in caplog.text


@pytest.mark.parametrize(
    "data, kept",
    [
        ({"supported": ["2026-07-28"], "requested": MARK, "x": MARK}, ["2026-07-28"]),
        ({"supported": ["2026-07-28", MARK]}, None),  # not the server's own list
        ({"supported": MARK}, None),
        ({"supported": [{MARK: 1}]}, None),
        ({"supported": []}, None),
        ([MARK], None),
        (MARK, None),
    ],
)
def test_error_data_keeps_only_the_servers_versions(data, kept):
    error = {"code": -32022, "message": "Unsupported protocol version", "data": data}
    body = _scrubbed(json.dumps({"jsonrpc": "2.0", "id": 1, "error": error}).encode())
    assert MARK.encode() not in body
    assert json.loads(body)["error"].get("data") == (kept and {"supported": kept, "requested": ""})


def test_sdk_client_retries_with_a_version_the_hub_has(env, monkeypatch):
    # A client newer than the hub: its first probe names a version the hub does not have.
    monkeypatch.setattr("mcp.client._probe.LATEST_MODERN_VERSION", "2099-01-01")
    port = free_port()
    http = uvicorn.Server(uvicorn.Config(create_mcp_app(env.core, TOKEN), port=port, lifespan="on"))
    thread = threading.Thread(target=lambda: asyncio.run(http.serve()), daemon=True)
    thread.start()
    statuses = []

    async def connect():
        async def seen(response):
            statuses.append(response.status_code)

        async with (
            httpx2.AsyncClient(headers=AUTH, event_hooks={"response": [seen]}) as client,
            Client(
                streamable_http_client(f"http://127.0.0.1:{port}/mcp", http_client=client)
            ) as mcp,
        ):
            return mcp.protocol_version, len((await mcp.list_tools()).tools)

    try:
        deadline = time.monotonic() + 10
        while not http.started and time.monotonic() < deadline:
            time.sleep(0.01)
        version, tools = asyncio.run(connect())
    finally:
        http.should_exit = True
        thread.join(10)
    assert statuses[0] == 400  # the probe was refused
    # It read data.supported and probed again, instead of dropping to the old handshake.
    assert version == MODERN_PROTOCOL_VERSIONS[-1] and tools == len(TOOLS)


@pytest.mark.parametrize("mode", ["legacy", "modern"])
def test_unknown_tool_name_is_not_logged(env, caplog, mode):
    caplog.set_level("INFO")
    name = f"{MARK}zq"
    if mode == "modern":
        res = post_modern(env, modern(name=name, arguments={}), **{"Mcp-Name": name})
    else:
        call = {"name": name, "arguments": {}}
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call}
        res = post(env, headers=AUTH, json=body)
    assert res.status_code == 200
    result = res.json()["result"]
    assert result["isError"] and result["content"][0]["text"] == "unknown tool"
    assert MARK not in res.text and MARK not in caplog.text


@pytest.mark.parametrize("header, status", [("Host", 421), ("Origin", 403)])
def test_refused_host_and_origin_are_not_logged(env, caplog, header, status):
    caplog.set_level("INFO")
    res = post(env, headers=AUTH | {header: f"{MARK} zq"}, json=INITIALIZE)
    assert res.status_code == status
    assert MARK not in res.text and MARK not in caplog.text


def test_related_notes_tool(env):
    body = "see [[me]] [[Gone]]"
    env.ok("create_document", folder="Notes", title="Trip", body=body, source="t")
    assert env.ok("related_notes", note_path="me/me.md") == {
        "path": "me/me.md",
        "links": [],
        "backlinks": [{"path": "Notes/Trip.md", "title": "Trip", "type": "notes", "snippet": body}],
        "unresolved": [],
    }
    assert env.ok("related_notes", note_path="Notes/Trip.md")["unresolved"] == ["Gone"]
    assert env.error("related_notes", note_path=f"../{MARK}.md").endswith("invalid request")
    assert env.error("related_notes", note_path=f"{MARK}.md").endswith("not found")


def test_add_to_inbox_gives_up_after_nine(env):
    for _ in range(9):
        env.ok("add_to_inbox", title="Day", text="a", source="t")
    assert "through ' 9'" in env.error("add_to_inbox", title="Day", text="a", source="t")


def test_ask_notes_tool_searches_like_the_dashboard(tmp_path, monkeypatch):
    from v4ult_hub import ask as ask_module
    from v4ult_hub import mcp_server

    seen = []
    monkeypatch.setattr(
        mcp_server,
        "ask",
        lambda core, q, d: (
            seen.append(d) or ask_module.Answer(text="", sources=[], used_model=False)
        ),
    )
    Env(tmp_path, agent_inbox=False, ask_model="").ok("ask_notes", question="ramen")
    assert seen == [ask_module.MAX_VEC_DISTANCE]


class TableReranker:
    """Scores by text fragment; anything else scores -5, under the 0.0 threshold."""

    def __init__(self, table):
        self.table = table

    def score(self, query, texts):
        return [next((v for k, v in self.table.items() if k in t), -5.0) for t in texts]

    def threshold(self):
        return 0.0


def _fact(entity, fact):
    return {**FACT, "entity": entity, "fact": fact}


def test_search_notes_returns_excerpts(tmp_path):
    env = Env(tmp_path)
    (env.vault / "Notes").mkdir(parents=True)
    (env.vault / "Notes/Long.md").write_text("filler " * 300 + "the Ideabase plan " + "x " * 50)
    env.core.indexer.sync()
    hits = env.ok("search_notes", query="Ideabase")["hits"]
    assert hits and all(len(hit["text"]) <= 300 for hit in hits)


def test_recall_lines(tmp_path):
    env = Env(tmp_path, agent_inbox=False)
    env.ok("write_memory", ops=[_fact("Mom", "Likes sushi"), _fact("Mom", "Likes ramen")])
    env.core.reranker = TableReranker({"ramen": 3.0, "sushi": 1.0})
    got = env.call("recall", question="what food does Mom like").content[0].text
    day = date.fromtimestamp(env.now).isoformat()
    assert got.splitlines() == [
        f"- Likes ramen (people/Mom.md, {day})",
        f"- Likes sushi (people/Mom.md, {day})",
    ]


def test_recall_nothing(tmp_path):
    env = Env(tmp_path, agent_inbox=False)
    env.ok("write_memory", ops=[FACT])
    env.core.reranker = TableReranker({})
    got = env.call("recall", question="what car do I drive").content[0].text
    assert got == "Nothing in the notes about that."


def test_recall_drops_repeats(tmp_path):
    env = Env(tmp_path)
    (env.vault / "me/me.md").write_text("# Me\n\n- I study at Taylor's\n", encoding="utf-8")
    (env.vault / "inbox").mkdir(exist_ok=True)
    (env.vault / "inbox/Import.md").write_text("- I study at  Taylor's.\n", encoding="utf-8")
    env.core.indexer.sync()
    env.core.reranker = TableReranker({"Taylor": 2.0})
    got = env.call("recall", question="where do I study").content[0].text
    assert got.splitlines() == ["- I study at Taylor's (me/me.md)"]


def test_recall_keeps_same_fact_about_two_people(tmp_path):
    env = Env(tmp_path, agent_inbox=False)
    env.ok("write_memory", ops=[_fact("Mom", "Likes ramen"), _fact("Dad", "Likes ramen")])
    env.core.reranker = TableReranker({"ramen": 2.0})
    lines = env.call("recall", question="who likes ramen").content[0].text.splitlines()
    day = date.fromtimestamp(env.now).isoformat()
    assert sorted(lines) == [
        f"- Likes ramen (people/Dad.md, {day})",
        f"- Likes ramen (people/Mom.md, {day})",
    ]


@pytest.mark.parametrize(
    ("head", "shown"),
    [
        ("updated: 2026-02-03\ncreated: 2025-01-01", ", 2026-02-03"),
        ("created: 2025-01-01T10:00:00", ", 2025-01-01"),
        ("updated: soon", ""),
        ("updated: '2026-99-99'", ""),
    ],
)
def test_recall_lines_carry_the_note_date(env, head, shown):
    (env.vault / "Notes").mkdir()
    (env.vault / "Notes/A.md").write_text(f"---\n{head}\n---\n- kiwi\n", encoding="utf-8")
    env.core.indexer.sync()
    env.core.reranker = TableReranker({"kiwi": 2.0})
    assert env.call("recall", question="kiwi").content[0].text == f"- kiwi (Notes/A.md{shown})"


# -- the access log


def logged(env):
    return [(row["kind"], row["tool"], row["paths"]) for row in env.core.access_log.since()]


def test_recall_is_logged_with_its_paths_and_without_its_question(env):
    (env.vault / "Notes").mkdir()
    # Parentheses in the text and in the name: neither may confuse the path, or leak text.
    (env.vault / "Notes/Fruit (old).md").write_text(
        "- kiwi (green) and (Notes/no.md) too\n", encoding="utf-8"
    )
    (env.vault / "Notes/B.md").write_text(
        "---\nupdated: 2026-02-03\n---\n- kiwi (small)\n", encoding="utf-8"
    )
    env.core.indexer.sync()
    env.core.reranker = TableReranker({"green": 2.0, "small": 1.5})
    env.call("recall", question=f"kiwi {MARK}")
    assert logged(env) == [("read", "recall", ["Notes/Fruit (old).md", "Notes/B.md"])]
    [row] = env.core.access_log.since()
    assert (row["client"], row["project"]) == ("", "")
    stored = b"".join(p.read_bytes() for p in env.core.settings.data_dir.glob("access.sqlite*"))
    assert b"Notes/B.md" in stored and MARK.encode() not in stored and b"green" not in stored


def test_every_read_and_write_is_logged_by_its_own_paths(tmp_path):
    env = Env(tmp_path, agent_inbox=False, ask_model="")
    (env.vault / "Notes").mkdir()
    # A note's frontmatter is data: its "path" keys are not the note's path.
    (env.vault / "Notes/A.md").write_text(
        "---\npath: Notes/Elsewhere.md\nnote_path: Notes/Elsewhere.md\n---\nkiwi [[B]]\n",
        encoding="utf-8",
    )
    (env.vault / "Notes/B.md").write_text("plum\n", encoding="utf-8")
    env.core.indexer.sync()
    a = "Notes/A.md"
    env.call("get_note", note_path=a)
    env.call("read_document", path=a)
    env.call("related_notes", note_path=a)
    env.call("get_profile")
    env.call("list_documents")
    env.call("search_notes", query="plum", k=1)
    env.call("ask_notes", question="plum")
    env.call("project_context")
    env.call("get_today")  # not a note tool
    env.call("read_document", path="Notes/missing.md")  # failed
    got = logged(env)
    assert got[:5] == [
        ("read", "get_note", [a]),
        ("read", "read_document", [a]),
        ("read", "related_notes", [a, "Notes/B.md"]),
        ("read", "get_profile", ["me/me.md"]),
        ("read", "list_documents", []),
    ]
    assert got[5][1] == "search_notes" and got[5][2] == ["Notes/B.md"]
    assert got[6][1] == "ask_notes" and "Notes/B.md" in got[6][2]
    assert got[7:] == [("read", "project_context", [])]


def test_project_context_logs_the_matched_page(env):
    (env.vault / "projects").mkdir()
    (env.vault / "projects/Alpha.md").write_text(
        "---\nstatus: active\nfolders: /a\n---\nMakes things.\n", encoding="utf-8"
    )
    env.call("project_context", folder="/a/b")
    assert logged(env) == [("read", "project_context", ["projects/Alpha.md"])]


def test_writes_and_deletes_are_logged_unless_nothing_changed(tmp_path):
    env = Env(tmp_path, agent_inbox=False)
    path = "Lists/Groceries.md"
    env.ok("create_document", **LIST)
    env.settle()
    env.ok("append_to_document", path=path, items=["Eggs"], source="t")
    env.settle()
    env.ok("check_item", path=path, item="Eggs", done=True, source="t")
    env.ok("check_item", path=path, item="Jam", done=True, source="t")  # skipped

    def replaced(version):
        args = {"path": path, "body": "x", "version": version, "source": "t"}
        return env.ok("replace_document", **args)["status"]

    assert replaced("stale") == "conflict"
    version = env.ok("read_document", path=path)["version"]
    env.core.indexer.record_change(path, external=True)  # the user just touched it
    assert replaced(version) == "busy"
    env.settle()
    assert replaced(version) == "applied"
    env.ok("add_to_inbox", title="Day", text="x", source="t")
    env.ok("write_memory", ops=[FACT])
    env.settle()
    env.ok("write_memory", ops=json.dumps([FACT | {"op": "delete", "old_fact": "Likes ramen"}]))
    env.ok("write_memory", ops=[FACT | {"type": "session"}])  # skipped
    env.ok("write_memory", ops=[])
    env.settle()
    env.ok("delete_document", path=path, source="t")
    got = [row for row in logged(env) if row[1] != "read_document"]
    inbox = f"inbox/{date.fromtimestamp(env.now - 60).isoformat()} Day.md"
    assert got[:4] == [
        ("write", "create_document", [path]),
        ("write", "append_to_document", [path]),
        ("write", "check_item", [path]),
        ("write", "replace_document", [path]),
    ]
    assert got[4][:2] == ("write", "add_to_inbox") and got[4][2][0].startswith("inbox/"), inbox
    assert got[5:] == [
        ("write", "write_memory", [f"people/{FACT['entity']}.md"]),
        ("delete", "write_memory", [f"people/{FACT['entity']}.md"]),
        ("delete", "delete_document", [path]),
    ]


def test_a_broken_access_log_does_not_stop_a_tool(tmp_path):
    (tmp_path / "data/access.sqlite").mkdir(parents=True)
    env = Env(tmp_path)
    assert env.ok("create_document", **LIST)["status"] == "applied"


def test_a_failure_while_logging_does_not_fail_the_call(env, monkeypatch):
    def boom(*_, **__):
        raise RuntimeError("bug")

    monkeypatch.setattr(env.core.access_log, "record", boom)
    assert env.ok("create_document", **LIST)["status"] == "applied"


def test_client_and_project_come_from_the_http_headers(env):
    call = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "get_profile", "arguments": {}},
    }
    headers = AUTH | {
        "User-Agent": f"{'agent' * 10}/1.0 (test)",
        "X-V4ULT-Project": "My app_1.0-x<script>;" + "z" * 80,
    }
    assert post(env, headers=headers, json=call).status_code == 200
    [row] = env.core.access_log.since()
    assert row["client"] == ("agent" * 10)[:40]
    assert row["project"] == ("My app_1.0-xscript" + "z" * 80)[:60]
