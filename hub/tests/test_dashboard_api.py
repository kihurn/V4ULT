import asyncio
import signal
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from v4ult_hub import server
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_access import OwnerMiddleware
from v4ult_hub.dashboard_api import create_dashboard_app, organiser_for
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.labels import _HEADING

TOKEN = "test-token"
OWNER = "owner@example.com"
AUTH = {"Tailscale-User-Login": OWNER}


class Env:
    def __init__(self, root):
        self.vault = root / "vault"
        self.settings = HubSettings(vault_path=self.vault, data_dir=root / "data", token=TOKEN)
        self.now = time.time()
        self.core = HubCore.build(self.settings, HashEmbedder(), clock=lambda: self.now)

    def client(self, headers=None, host="127.0.0.1", static=None):
        app = create_dashboard_app(self.core, OWNER, static)
        return TestClient(app, client=(host, 50000), headers=headers)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


@pytest.fixture
def dash(env):
    return env.client()


# -- who may talk to it


def test_no_header_is_403(dash):
    assert dash.get("/app/v1/health").status_code == 403


@pytest.mark.parametrize("login", ["eve@x", OWNER.upper(), f"{OWNER} x", ""])
def test_wrong_owner_is_403(dash, login):
    res = dash.get("/app/v1/health", headers={"Tailscale-User-Login": login})
    assert (res.status_code, res.text) == (403, "not allowed")


def test_repeated_header_is_403(dash):
    twice = [("Tailscale-User-Login", "eve@x"), ("Tailscale-User-Login", OWNER)]
    assert dash.get("/app/v1/health", headers=twice).status_code == 403


def test_owner_gets_health(dash):
    r = dash.get("/app/v1/health", headers=AUTH)
    assert r.status_code == 200 and r.json() == {"status": "ok"}


@pytest.mark.parametrize("host", ["10.10.10.1", "100.69.43.84", "::1"])
def test_only_the_local_proxy_is_trusted(env, host):
    assert env.client(AUTH, host=host).get("/app/v1/health").status_code == 403


def test_agent_token_not_accepted_without_owner(dash):
    res = dash.get("/app/v1/health", headers={"Authorization": f"Bearer {TOKEN}"})
    assert res.status_code == 403


def test_empty_owner_is_refused():
    with pytest.raises(ValueError):
        OwnerMiddleware(None, "")


@pytest.mark.parametrize("url", ["/docs", "/redoc", "/openapi.json"])
def test_no_docs_or_schema_routes(dash, url):
    assert dash.get(url, headers=AUTH).status_code == 404


# -- documents

DOCS = "/app/v1/documents"


@pytest.fixture
def owner(env):
    return env.client(AUTH)


def test_create_edit_list_move_tick_delete(owner):
    url = f"{DOCS}/Tasks/Buy milk.md"
    text = "---\ntype: task\nstatus: todo\n---\n- [ ] milk\n"
    made = owner.put(url, json={"text": text, "base_version": None})
    assert made.status_code == 201 and made.json()["path"] == "Tasks/Buy milk.md"
    again = owner.put(url, json={"text": text, "base_version": None})
    assert again.status_code == 200 and again.json() == made.json()
    assert owner.get(url).json() == made.json()
    listed = {d["path"]: d for d in owner.get(DOCS).json()}
    assert listed["Tasks/Buy milk.md"]["version"] == made.json()["version"]
    base = made.json()["version"]
    edited = owner.put(url, json={"text": text + "eggs\n", "base_version": base})
    assert edited.status_code == 200
    body = {"done": True, "base_version": edited.json()["version"]}
    ticked = owner.post(f"{url}/tick", json=body)
    assert ticked.status_code == 200 and "status: done" in ticked.json()["text"]
    base = ticked.json()["version"]
    moved = owner.post(f"{url}/move", json={"to": "Tasks/Milk.md", "base_version": base})
    assert moved.status_code == 200 and moved.json()["path"] == "Tasks/Milk.md"
    gone = owner.post(f"{DOCS}/Tasks/Milk.md/delete", json={"base_version": base})
    assert (gone.status_code, gone.content) == (200, b"null")
    assert owner.get(f"{DOCS}/Tasks/Milk.md").status_code == 404


def test_conflict_response_shape(owner):
    url = f"{DOCS}/Notes/x.md"
    first = owner.put(url, json={"text": "theirs", "base_version": None}).json()
    res = owner.put(url, json={"text": "mine", "base_version": "0" * 64})
    assert res.status_code == 409
    assert res.json() == {"detail": "changed", "current": first}
    res = owner.post(f"{url}/delete", json={"base_version": "0" * 64})
    assert res.status_code == 409 and res.json()["current"] == first
    res = owner.put(f"{DOCS}/Notes/gone.md", json={"text": "m", "base_version": "0" * 64})
    assert res.json() == {"detail": "changed", "current": None}


def test_put_too_large(env, owner):
    limit = 5 * 1024 * 1024
    url = f"{DOCS}/Notes/big.md"
    over = "é" * (limit // 2) + "a"  # counted in bytes, not characters
    res = owner.put(url, json={"text": over, "base_version": None})
    assert res.status_code == 413 and not (env.vault / "Notes/big.md").exists()

    def body(size):  # a request body of exactly ``size`` bytes
        frame = '{"text": "%s", "base_version": null}'
        return (frame % ("a" * (size - len(frame % "")))).encode()

    headers = {"Content-Type": "application/json"}
    assert owner.put(url, content=body(limit + 1), headers=headers).status_code == 413
    assert owner.put(url, content=body(limit), headers=headers).status_code == 201


def test_put_too_large_without_a_length(env, owner):
    def chunks():
        yield b'{"base_version": null, "text": "'
        yield b"a" * (5 * 1024 * 1024 + 1)
        yield b'"}'

    headers = {"Content-Type": "application/json"}
    res = owner.put(f"{DOCS}/Notes/big.md", content=chunks(), headers=headers)
    assert "content-length" not in res.request.headers
    assert res.status_code == 413 and not (env.vault / "Notes/big.md").exists()


def test_declared_size_is_refused_before_the_body_is_read(env):
    app = create_dashboard_app(env.core, OWNER, None)
    scope = {
        "type": "http",
        "method": "PUT",
        "path": f"{DOCS}/Notes/big.md",
        "raw_path": b"",
        "query_string": b"",
        "client": ("127.0.0.1", 5000),
        "headers": [
            (b"tailscale-user-login", OWNER.encode()),
            (b"content-type", b"application/json"),
            (b"content-length", b"%d" % (5 * 1024 * 1024 + 1)),
        ],
    }
    sent = []

    async def receive():
        raise AssertionError("the body was read")

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 413 and b"note too large" in sent[1]["body"]
    scope["headers"] = scope["headers"][1:]  # a stranger learns nothing about sizes
    sent.clear()
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 403


def test_refusals_have_fixed_bodies(env, owner):
    body = {"text": "PRIVMARK", "base_version": None}
    res = owner.put(f"{DOCS}/Assistant/x.md", json=body)
    assert (res.status_code, res.json()) == (403, {"detail": "not allowed there"})
    assert owner.put(f"{DOCS}/Notes/%2E%2E/%2E%2E/x.md", json=body).status_code == 403
    assert owner.get(f"{DOCS}/Notes/PRIVMARK.md").status_code == 404
    res = owner.put(f"{DOCS}/Notes/x.md", json={"text": "PRIVMARK"})  # base_version is required
    assert res.status_code == 422 and "PRIVMARK" not in res.text
    lone = b'{"text": "PRIVMARK\\ud800", "base_version": null}'
    headers = {"Content-Type": "application/json"}
    res = owner.put(f"{DOCS}/Notes/x.md", content=lone, headers=headers)
    assert res.status_code == 422 and "PRIVMARK" not in res.text
    (env.vault / "Notes").mkdir(exist_ok=True)
    (env.vault / "Notes/latin1.md").write_bytes(b"caf\xe9")
    assert owner.get(f"{DOCS}/Notes/latin1.md").status_code == 422
    assert not (env.vault / "Notes/x.md").exists()


@pytest.mark.parametrize("kind", [None, "text/plain", "application/x-www-form-urlencoded"])
def test_only_json_bodies_are_taken(env, owner, kind):
    # Another site can send these through the user's browser without asking first, and
    # tailscale serve would put the owner's name on the request.
    headers = {"Content-Type": kind} if kind else {}
    body = b'{"text": "planted", "base_version": null}'
    res = owner.put(f"{DOCS}/Notes/x.md", content=body, headers=headers)
    assert res.status_code == 422 and not (env.vault / "Notes/x.md").exists()


def test_documents_need_the_owner(dash):
    body = {"text": "x", "base_version": None}
    assert dash.put(f"{DOCS}/Notes/x.md", json=body).status_code == 403
    assert dash.get(DOCS).status_code == 403
    assert dash.post("/app/v1/search", json={"query": "x"}).status_code == 403


def test_search_route(owner):
    owner.put(f"{DOCS}/Notes/Ramen.md", json={"text": "tonkotsu broth", "base_version": None})
    res = owner.post("/app/v1/search", json={"query": "tonkotsu"})
    assert res.status_code == 200
    assert res.json()["hits"][0]["note_path"] == "Notes/Ramen.md"
    res = owner.post("/app/v1/search", json={"query": "tonkotsu", "folder": "Tasks"})
    assert res.json()["hits"] == []
    assert owner.post("/app/v1/search", json={"query": ""}).status_code == 422


# -- the front end


def test_spa_fallback(env, tmp_path):
    site = tmp_path / "site"
    (site / "assets").mkdir(parents=True)
    (site / "index.html").write_text("<title>shell</title>")
    (site / "assets/app.js").write_text("js")
    (tmp_path / "secret.txt").write_text("secret")
    web = env.client(AUTH, static=site)
    for url in ("/", "/notes/x", "/notes/Some%20Note.md", "/application"):
        res = web.get(url)
        assert (res.status_code, res.text) == (200, "<title>shell</title>"), url
    assert web.get("/assets/app.js").text == "js"
    for url in ("/app", "/app/v1/nope", "/app/v1/search", "/app/nope"):
        assert web.get(url).status_code == 404, url
    assert web.get("/app/v1/health").json() == {"status": "ok"}
    assert "secret" not in web.get("/%2E%2E/secret.txt").text
    assert web.post("/notes/x").status_code == 405
    stranger = env.client(static=site)
    assert [stranger.get(url).status_code for url in ("/", "/assets/app.js")] == [403, 403]


def test_cache_headers(env, tmp_path):
    site = tmp_path / "site"
    (site / "assets").mkdir(parents=True)
    for name in ("index.html", "sw.js", "registerSW.js", "manifest.webmanifest", "icon-192.png"):
        (site / name).write_text(name)
    (site / "assets/index-abc123.js").write_text("js")
    web = env.client(AUTH, static=site)
    for url in (
        "/",
        "/index.html",
        "/notes/x",
        "/sw.js",
        "/registerSW.js",
        "/manifest.webmanifest",
    ):
        assert web.get(url).headers["cache-control"] == "no-cache", url
    assert (
        web.get("/assets/index-abc123.js").headers["cache-control"]
        == "public, max-age=31536000, immutable"
    )
    gone = web.get("/assets/gone.js")  # a build that replaced it: the shell, which must not be kept
    assert (gone.status_code, gone.text, gone.headers["cache-control"]) == (
        200,
        "index.html",
        "no-cache",
    )
    assert "cache-control" not in web.get("/icon-192.png").headers
    assert "cache-control" not in web.get("/app/v1/nope").headers


# -- the service


@pytest.mark.parametrize("owner", [None, ""])
def test_listener_absent_without_owner(env, monkeypatch, owner):
    monkeypatch.delenv("V4ULT_HUB_DASHBOARD_OWNER", raising=False)
    settings = env.settings.model_copy(update={"dashboard_owner": owner})
    assert server._dashboard_server(settings, env.core) is None


def test_listener_binds_loopback_without_proxy_headers(env):
    settings = env.settings.model_copy(update={"dashboard_owner": OWNER})
    config = server._dashboard_server(settings, env.core).config
    assert (config.host, config.port, config.proxy_headers) == ("127.0.0.1", 8767, False)


def test_empty_static_setting_is_unset(env, monkeypatch):
    monkeypatch.setenv("V4ULT_HUB_DASHBOARD_STATIC", "")
    settings = HubSettings(vault_path=env.vault, data_dir=env.settings.data_dir, token=TOKEN)
    assert settings.dashboard_static is None  # not the working directory


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_main_serves_the_dashboard_and_stops_it(tmp_path, monkeypatch):
    port = free_port()
    monkeypatch.setenv("V4ULT_HUB_TOKEN", TOKEN)
    monkeypatch.setenv("V4ULT_HUB_DASHBOARD_OWNER", OWNER)
    monkeypatch.setenv("V4ULT_HUB_DASHBOARD_PORT", str(port))
    monkeypatch.setattr("v4ult_hub.core.FastEmbedder", lambda name: HashEmbedder())
    seen = []

    def run(self):  # stands in for REST only: the others run in their threads
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                url = f"http://127.0.0.1:{port}/app/v1/health"
                seen.append(httpx.get(url, headers=AUTH, trust_env=False).status_code)
                break
            except httpx.TransportError:
                time.sleep(0.05)
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr("uvicorn.Server.run", run)
    before = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(SystemExit) as stopped:
            server.main(
                ["--vault", str(tmp_path / "v"), "--data-dir", str(tmp_path / "d")]
                + ["--mcp-port", str(free_port())]
            )
    finally:
        signal.signal(signal.SIGTERM, before)
    assert (stopped.value.code, seen) == (0, [200])
    assert "dashboard" not in {t.name for t in threading.enumerate()}


def test_organiser_uses_its_own_url(tmp_path):
    s = HubSettings(
        vault_path=tmp_path,
        data_dir=tmp_path / "data",
        token=TOKEN,
        organise_url="http://10.10.10.1:11434",
        organise_model="m",
        organise_num_gpu=99,
    )
    labeller = organiser_for(s)
    assert (labeller._url, labeller.model, labeller._num_gpu) == (
        "http://10.10.10.1:11434/api/chat",
        "m",
        99,
    )


def test_organiser_defaults_to_clean_up_labeller(tmp_path):
    s = HubSettings(vault_path=tmp_path, data_dir=tmp_path / "data", token=TOKEN)
    assert organiser_for(s) is None  # None: share the Clean up labeller


@pytest.mark.parametrize("key", ["c0re_test", None])
def test_organiser_sends_its_key(tmp_path, key):
    seen = []

    class Gateway(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append(self.headers.get("Authorization"))
            answer = b'{"message": {"content": "{\\"answers\\": [\\"heading\\"]}"}}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        s = HubSettings(
            vault_path=tmp_path,
            data_dir=tmp_path / "data",
            token=TOKEN,
            organise_url=f"http://127.0.0.1:{server.server_port}",
            organise_key=key,
        )
        labeller = organiser_for(s)
        plan = labeller.ask_json(
            "v", "s", "u", {}, num_ctx=4096, num_predict=9, deadline=labeller.deadline(10)
        )
        lines = labeller.answers([(_HEADING, ["LINE: x"])], labeller.deadline(10))
    finally:
        server.shutdown()
        server.server_close()
    assert (plan, lines) == ({"answers": ["heading"]}, [["heading"]])
    assert seen == [key and f"Bearer {key}"] * 2
    assert "c0re_test" not in repr(s)


def test_access_log_is_for_the_owner_only(env):
    env.core.access_log.record("read", "recall", "agent", "", ["Notes/a.md"])
    env.core.access_log.record("read", "get_note", "agent", "", ["Notes/b.md"])
    assert env.client().get("/app/v1/access").status_code == 403
    agent = env.client({"Authorization": f"Bearer {TOKEN}"})
    assert agent.get("/app/v1/access").status_code == 403
    owner = env.client(AUTH)
    assert [row["tool"] for row in owner.get("/app/v1/access").json()] == ["recall", "get_note"]
    assert [row["id"] for row in owner.get("/app/v1/access?after=1&limit=1").json()] == [2]
    for query in ("limit=0", "limit=501", "after=-1", f"after={2**70}"):
        assert owner.get(f"/app/v1/access?{query}").status_code == 422
