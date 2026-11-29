import json
import signal
import threading
import time

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from served_routes import served_routes
from va_contracts.hub import (
    ENDPOINTS,
    HealthResponse,
    LexiconResponse,
    NoteResponse,
    ProfileResponse,
    SearchResponse,
    WriteMemoryResponse,
)
from va_contracts.session import SessionIngestResponse

from v4ult_hub import server
from v4ult_hub.access import AccessMiddleware
from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.retry import run_retry_loop

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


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


def upsert(fact="Likes ramen", entity="Mom"):
    return {"op": "upsert", "type": "person", "entity": entity, "fact": fact, "source": "t/1"}


def session(session_id="s-1", **changes):
    return {
        "session_id": session_id,
        "started_at": "2026-06-15T10:00:00",
        "ended_at": "2026-06-15T10:05:00",
        "turns": [{"turn_id": 1, "role": "user", "text": "hi", "t_start": 0, "t_end": 1}],
        "summary": "Talked about Mom.",
        "facts": [upsert()],
    } | changes


def test_routes_match_contract(env):
    served = {
        f"{method} {path.replace(':path}', '}')}"
        for method, path in served_routes(env.app.routes)
        # Only /v1/ is Kira's contract; the hub's own /vault/v1 is in test_vault_api.py.
        if path.startswith("/v1/")
    }
    assert served == set(ENDPOINTS.values())
    # Nothing else at the top: contract routes and the one vault router, no docs or schema.
    routers = [route for route in env.app.routes if not isinstance(route, APIRoute)]
    assert [route.original_router.prefix for route in routers] == ["/vault/v1"]
    assert all(r.path.startswith("/v1/") for r in env.app.routes if isinstance(r, APIRoute))


def test_health_no_auth(env):
    res = env.client(headers={}).get("/v1/health")
    assert res.status_code == 200
    health = HealthResponse.model_validate(res.json())
    assert (health.status, health.embed_model) == ("ok", "hash-64")


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong"},
        {"Authorization": TOKEN},
        {"Authorization": f"Basic {TOKEN}"},
        {"Authorization": "Bearer "},
        {"Authorization": "Bearer caf\xe9".encode("latin-1")},
    ],
)
def test_search_requires_token(env, headers):
    res = env.client(headers=headers).post("/v1/search", json={"query": "mom"})
    assert res.status_code == 401


def test_search_ok(env, client):
    assert client.post("/v1/memory", json={"ops": [upsert()]}).status_code == 200
    res = client.post("/v1/search", json={"query": "ramen", "types": ["person"]})
    assert res.status_code == 200
    hits = SearchResponse.model_validate(res.json()).hits
    assert hits[0].note_path == "Assistant/Memory/People/Mom.md"
    assert client.get("/v1/health").json()["notes_indexed"] >= 1


@pytest.mark.parametrize(
    "path",
    [
        "..%2F..%2Fetc%2Fpasswd",
        "%2E%2E%2Fx.md",
        "%2Fetc%2Fpasswd",
        "C:/x.md",
        "a%5Cb.md",
        "a%00.md",
    ],
)
def test_note_traversal_400(client, path):
    assert client.get(f"/v1/notes/{path}").status_code == 400


def test_get_note(env, client):
    res = client.get("/v1/notes/Assistant/Changelog.md")  # not indexed: read from disk
    assert res.status_code == 200
    assert NoteResponse.model_validate(res.json()).body.startswith("# Changelog")
    (env.vault / ".trash").mkdir()
    (env.vault / ".trash/x.md").write_text("gone")
    for missing in ("Notes/None.md", ".trash/x.md", "Assistant", "x" * 300 + ".md"):
        assert client.get(f"/v1/notes/{missing}").status_code == 404, missing
    messy = client.get("/v1/notes/Assistant%2F%2F.%2FChangelog.md")
    assert messy.json()["note_path"] == "Assistant/Changelog.md"


def test_profile_on_fresh_vault(env):
    res = env.client().get("/v1/profile")
    assert res.status_code == 200
    profile = ProfileResponse.model_validate(res.json())
    assert profile.markdown.strip() == "# Profile"
    assert profile.updated_at.tzinfo is not None


def test_profile_missing_404(env, client):
    (env.vault / "Assistant/Profile.md").unlink()
    assert client.get("/v1/profile").status_code == 404


def test_memory_then_search_finds_fact(client):
    res = client.post("/v1/memory", json={"ops": [upsert("Allergic to peanuts")]})
    assert WriteMemoryResponse.model_validate(res.json()).applied == 1
    hits = client.post("/v1/search", json={"query": "peanuts"}).json()["hits"]
    assert any("Allergic to peanuts" in hit["text"] for hit in hits)


def test_session_ingest_201(env, client):
    res = client.post("/v1/sessions", json=session())
    assert res.status_code == 201
    body = SessionIngestResponse.model_validate(res.json())
    assert body.facts_applied == 1
    assert (env.vault / body.session_note_path).is_file()


@pytest.mark.parametrize("session_id", ["x.sync-conflict-1", "..", ""])
def test_bad_session_id_400(env, client, session_id):
    res = client.post("/v1/sessions", json=session(session_id))
    assert res.status_code == 400
    assert not (env.vault / "Assistant/Sessions").exists()


def post_raw(client, route, body):
    headers = {"Content-Type": "application/json"}
    # json.dumps escapes a lone surrogate; httpx's own encoder would refuse it.
    return client.post(route, content=json.dumps(body), headers=headers)


MARK = "PRIVMARK"


def files(root):
    return {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    "route, body",
    [
        ("/v1/lexicon", {"entries": [{"term": f"{MARK}\ud800"}]}),
        ("/v1/lexicon", {"entries": [{"term": MARK, "respelling": "\udfff"}]}),
        ("/v1/memory", {"ops": [upsert(MARK) | {"source": "\ud800"}]}),
        ("/v1/memory", {"ops": [upsert(MARK, entity="\ud800")]}),
        ("/v1/memory", {"ops": [], "\ud800": MARK}),
        ("/v1/sessions", session(f"{MARK}\ud800")),
        ("/v1/sessions", session(summary=f"{MARK}\ud800")),
        ("/v1/search", {"query": f"{MARK}\ud800", "k": "not a number"}),
    ],
)
def test_lone_surrogate_400(env, client, caplog, route, body):
    caplog.set_level("DEBUG", logger="v4ult_hub")
    before = files(env.vault)
    res = post_raw(client, route, body)
    assert res.status_code == 400
    assert MARK not in res.text and MARK not in caplog.text
    assert files(env.vault) == before
    assert not (env.settings.data_dir / "transcripts").exists()


def test_surrogate_pair_accepted(client):
    res = post_raw(client, "/v1/lexicon", {"entries": [{"term": "smile \U0001f600"}]})
    assert res.status_code == 200
    assert res.json()["entries"][0]["term"] == "smile \U0001f600"


def test_bad_request_never_logs_the_input(client, caplog):
    caplog.set_level("DEBUG", logger="v4ult_hub")
    res = client.post("/v1/sessions", json=session(f"{MARK}.sync-conflict-1"))
    assert res.status_code == 400
    assert "ValueError" in caplog.text and "/v1/sessions" in caplog.text
    assert MARK not in caplog.text


def test_lexicon_add_and_get(client):
    body = {"entries": [{"term": "Cheras", "respelling": "CHEH-rahs"}]}
    res = client.post("/v1/lexicon", json=body)
    assert res.status_code == 200
    added = LexiconResponse.model_validate(res.json())
    assert [entry.term for entry in added.entries] == ["Cheras"]
    assert client.get("/v1/lexicon").json() == res.json()


def test_lexicon_pending_logged(env, caplog):
    env.core.indexer.sync()  # the seeded lexicon is brand new, so the write waits
    caplog.set_level("INFO", logger="v4ult_hub.core")
    res = env.client().post("/v1/lexicon", json={"entries": [{"term": "Ipoh"}]})
    assert res.json() == {"entries": []}
    assert "1 lexicon term(s) pending" in caplog.text


@pytest.mark.parametrize("path", ["/v1/health", "/v1/search"])
def test_disallowed_client_403(env, path):
    client = TestClient(env.app, client=("192.168.100.41", 5000), headers=AUTH)
    method = client.get if path == "/v1/health" else client.post
    assert method(path).status_code == 403


def test_middleware_without_client_or_token():
    async def app(scope, receive, send):
        raise AssertionError("must not be reached")

    sent = []

    async def send(message):
        sent.append(message)

    guard = AccessMiddleware(app, ["127.0.0.1"], TOKEN, open_paths=frozenset())
    for scope in (
        {"type": "http", "path": "/mcp", "headers": [], "client": None},
        {"type": "websocket", "path": "/mcp", "headers": [], "client": ("127.0.0.1", 1)},
    ):
        with pytest.raises(StopIteration):
            guard(scope, None, send).send(None)
    assert [m.get("status", m.get("code")) for m in sent] == [403, None, 1008]
    with pytest.raises(ValueError):
        AccessMiddleware(app, ["127.0.0.1"], "")


@pytest.mark.parametrize(
    "allowed, host, ok",
    [
        (["10.10.10.1"], "::ffff:10.10.10.1", True),
        (["10.10.10.1"], "10.10.10.1", True),
        (["10.10.10.1"], "10.10.10.2", False),
        (["10.10.10.1"], "::ffff:10.10.10.2", False),
        (["10.10.10.0/24"], "10.10.10.77", True),
        (["10.10.10.0/24"], "10.10.11.1", False),
        (["::1"], "0:0:0:0:0:0:0:1", True),
        (["127.0.0.1"], "testclient", False),
    ],
)
def test_client_allowlist(env, allowed, host, ok):
    env.core.settings.allowed_clients = allowed
    res = TestClient(create_app(env.core, TOKEN), client=(host, 1)).get("/v1/health")
    assert res.status_code == (200 if ok else 403)


@pytest.mark.parametrize("entry", ["desktop", "10.10.10.1/24"])
def test_bad_allowlist_refused_at_startup(env, entry):
    env.core.settings.allowed_clients = [entry]
    with pytest.raises(ValueError):
        create_app(env.core, TOKEN)


def test_health_degraded_without_watcher(env, client):
    env.core.watcher_alive = lambda: False
    assert client.get("/v1/health").json()["status"] == "degraded"


def test_health_degraded_on_conflict(env, client):
    conflict = env.vault / "Notes/A.sync-conflict-20261130-1.md"
    conflict.parent.mkdir()
    conflict.write_text("x")
    env.core.indexer.sync()
    assert client.get("/v1/health").json()["status"] == "degraded"
    changelog = (env.vault / "Assistant/Changelog.md").read_text(encoding="utf-8")
    assert "conflict Notes/A.sync-conflict-20261130-1.md" in changelog
    conflict.unlink()
    env.core.indexer.sync()
    assert client.get("/v1/health").json()["status"] == "ok"


def test_empty_token_refused_at_startup(env):
    # Starlette builds middleware on the first request, too late to stop the server starting.
    with pytest.raises(ValueError, match="token"):
        create_app(env.core, "")


@pytest.mark.parametrize("data_dir", ["vault", "vault/data", "vault/x/../data"])
def test_data_dir_inside_vault_rejected(tmp_path, data_dir):
    settings = HubSettings(vault_path=tmp_path / "vault", data_dir=tmp_path / data_dir, token=TOKEN)
    with pytest.raises(ValueError, match="data_dir"):
        HubCore.build(settings, HashEmbedder())
    assert not (tmp_path / "vault").exists()  # refused before anything is written


def test_retry_loop_applies_memory_and_lexicon(env):
    env.core.indexer.sync()
    client = env.client()
    profile = {"op": "upsert", "type": "profile", "entity": "me", "fact": "Tall", "source": "t"}
    assert client.post("/v1/memory", json={"ops": [profile]}).json()["deferred"]
    assert env.core.add_lexicon(LexiconResponse(entries=[{"term": "Ipoh"}]).entries) == 0
    env.now += 60

    stop = threading.Event()
    stop.wait = lambda timeout: stop.set()  # one pass
    run_retry_loop(env.core, stop=stop)

    assert "- Tall" in (env.vault / "Assistant/Profile.md").read_text(encoding="utf-8")
    assert [entry.term for entry in env.core.lexicon().entries] == ["Ipoh"]


def test_retry_loop_survives_a_failing_path(env):
    calls, stop = [], threading.Event()

    def broken():
        raise RuntimeError("boom")

    env.core.memory.retry_deferred = broken
    env.core.lexicon_writer.retry_deferred = lambda: calls.append(1)
    stop.wait = lambda timeout: len(calls) == 2 and stop.set()
    run_retry_loop(env.core, stop=stop)
    assert calls == [1, 1]


@pytest.fixture
def run_main(tmp_path, monkeypatch):
    """``server.main`` with a fake embedder and the given uvicorn ``run``; the exit code."""
    monkeypatch.setenv("V4ULT_HUB_TOKEN", TOKEN)
    monkeypatch.setattr("v4ult_hub.core.FastEmbedder", lambda name: HashEmbedder())

    def start(run):
        monkeypatch.setattr("uvicorn.Server.run", run)
        before = signal.getsignal(signal.SIGTERM)
        try:
            with pytest.raises(SystemExit) as stopped:
                server.main(
                    ["--vault", str(tmp_path / "v"), "--data-dir", str(tmp_path / "d")]
                    + ["--rest-port", "8799", "--mcp-port", "8800"]
                )
        finally:
            signal.signal(signal.SIGTERM, before)
        assert not {"watcher", "retry"} & {t.name for t in threading.enumerate() if not t.daemon}
        return stopped.value.code

    return start


def test_main_runs_and_shuts_down(tmp_path, run_main):
    seen = {}

    def run(self):
        seen["port"], seen["host"] = self.config.port, self.config.host
        seen["threads"] = {t.name for t in threading.enumerate()}
        signal.raise_signal(signal.SIGTERM)  # as uvicorn does after its own shutdown

    assert run_main(run) == 0
    assert (seen["port"], seen["host"]) == (8799, "0.0.0.0")
    assert {"watcher", "retry"} <= seen["threads"]
    assert not {"watcher", "retry"} & {t.name for t in threading.enumerate()}
    assert (tmp_path / "v/Assistant/Profile.md").is_file()


def test_x_forwarded_for_ignored(run_main, monkeypatch):
    monkeypatch.setenv("V4ULT_HUB_ALLOWED_CLIENTS", '["10.10.10.1"]')
    seen = []

    def run(self):
        self.config.load()  # the app as uvicorn would serve it, its own wrappers included
        client = TestClient(self.config.loaded_app, client=("127.0.0.1", 5000))
        seen.append(client.get("/v1/health", headers={"X-Forwarded-For": "10.10.10.1"}))
        signal.raise_signal(signal.SIGTERM)

    run_main(run)
    assert [res.status_code for res in seen] == [403]


@pytest.mark.parametrize("fails", ["raises", "hangs"])
def test_watcher_not_ready_exits_nonzero(run_main, monkeypatch, caplog, fails):
    def watcher(settings, indexer, stop, ready):
        if fails == "raises":
            raise OSError("inotify limit reached")
        stop.wait()

    monkeypatch.setattr(server, "run_watcher", watcher)
    monkeypatch.setattr(server, "_WATCHER_READY_S", 0.2)
    served = []
    assert run_main(lambda self: served.append(self)) == 1
    assert not served
    assert any(r.levelname == "ERROR" and "watcher" in r.message for r in caplog.records)


@pytest.mark.parametrize("fails", [True, False])
def test_watcher_dying_later_exits_nonzero(run_main, monkeypatch, caplog, fails):
    die = threading.Event()
    seen = []

    def watcher(settings, indexer, stop, ready):
        ready.set()
        die.wait(5)
        if fails:
            raise RuntimeError("boom")

    def run(self):
        client = TestClient(self.config.app, client=("127.0.0.1", 5000))
        seen.append(client.get("/v1/health").json()["status"])
        die.set()
        deadline = time.monotonic() + 5
        while not self.should_exit and time.monotonic() < deadline:
            time.sleep(0.01)
        seen.append(self.should_exit)
        for thread in threading.enumerate():
            if thread.name == "watcher":
                thread.join(5)
        seen.append(client.get("/v1/health").json()["status"])

    monkeypatch.setattr(server, "run_watcher", watcher)
    assert run_main(run) == 1
    assert seen == ["ok", True, "degraded"]
    assert any(r.levelname == "ERROR" and "watcher" in r.message for r in caplog.records)
