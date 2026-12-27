"""The timer routes on both listeners, the MCP tools, the push and how the service runs it."""

import asyncio
import json
import logging
import signal
import socket
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.client import Client
from test_push import Env as PushEnv

from v4ult_hub import server
from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.mcp_server import build_mcp
from v4ult_hub.planner import push_payload

TOKEN = "test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
OWNER = "owner@example.com"


@pytest.fixture
def core(tmp_path):
    settings = HubSettings(vault_path=tmp_path / "vault", data_dir=tmp_path / "data", token=TOKEN)
    return HubCore.build(settings, HashEmbedder())


def agents(core):
    return TestClient(create_app(core, TOKEN), client=("127.0.0.1", 50000), headers=AUTH)


def dashboard(core):
    app = create_dashboard_app(core, OWNER, None)
    headers = {"Tailscale-User-Login": OWNER}
    return TestClient(app, client=("127.0.0.1", 50000), headers=headers)


@pytest.fixture(params=[(agents, "/vault/v1"), (dashboard, "/app/v1")], ids=["vault", "app"])
def api(request, core):
    make, prefix = request.param
    client = make(core)
    client.prefix = prefix
    return client


def test_the_routes(api):
    url = f"{api.prefix}/timers"
    made = api.post(url, json={"text": "10m pasta", "source": "t"})
    assert made.status_code == 201 and not made.json()["existing"]
    timer = made.json()["timer"]
    again = api.post(url, json={"duration": "10m", "label": "pasta"})
    assert again.status_code == 201 and again.json()["existing"]

    listing = api.get(url, params={"after": 99, "wait": 20}).json()
    assert listing["timers"] == [timer] and listing["version"] == 1

    cancelled = api.post(f"{url}/cancel", json={"which": None}).json()
    assert cancelled["cancelled"] == timer
    said = api.post(f"{api.prefix}/undo", json={"change": cancelled["change"]})
    assert said.status_code == 200 and said.json()["say"].startswith("Undone")
    assert api.post(f"{url}/{timer['id']}/dismiss").status_code == 204
    assert api.post(f"{url}/nope/dismiss").status_code == 404


@pytest.mark.parametrize(
    ("path", "body", "status", "detail"),
    [
        ("timers", {"duration": "10"}, 422, "say a unit, such as 30s, 10m or 1h 30m"),
        ("timers", {}, 422, "send text or duration, one of the two"),
        ("timers", {"text": "PRIVMARK" * 99}, 422, "that is too long"),
        ("timers", {"text": "1m", "source": "a\u202eb"}, 422, "invalid source"),
        ("timers", {"text": "1m", "source": "s" * 101}, 422, "invalid source"),
        ("timers/cancel", {"which": "PRIVMARK"}, 404, "no timer is running"),
        ("undo", {"change": "PRIVMARK"}, 404, "no such change"),
    ],
)
def test_refusals_are_fixed_text(api, caplog, path, body, status, detail):
    res = api.post(f"{api.prefix}/{path}", json=body)
    assert (res.status_code, res.json()) == (status, {"detail": detail})
    assert "PRIVMARK" not in caplog.text


def test_the_limit_and_a_conflict(api):
    url = f"{api.prefix}/timers"
    change = api.post(url, json={"text": "1h"}).json()["change"]
    for _ in range(49):
        api.post(url, json={"text": "1h", "another": True})
    assert api.post(url, json={"text": "1h", "another": True}).status_code == 429
    api.post(f"{api.prefix}/undo", json={"change": change})
    res = api.post(f"{api.prefix}/undo", json={"change": change})
    assert (res.status_code, res.json()) == (409, {"detail": "that changed since"})


def test_only_the_agents_listener_takes_the_helper(core):
    assert not dashboard(core).get("/app/v1/timers?helper=1").json()["helper"]
    client = agents(core)
    assert not client.get("/vault/v1/timers").json()["helper"]
    assert client.get("/vault/v1/timers?helper=1").json()["helper"]
    assert dashboard(core).get("/app/v1/timers").json()["helper"]


def test_waiting_requests_hold_no_thread(core):
    """45 is more than the 40 worker threads a sync route would share with the start."""
    app = create_app(core, TOKEN)

    async def run():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://hub", headers=AUTH, timeout=30
        ) as client:
            url = "/vault/v1/timers"
            waiters = [
                asyncio.create_task(client.get(url, params={"after": 0, "wait": 20}))
                for _ in range(45)
            ]
            await asyncio.sleep(0.5)
            assert not any(task.done() for task in waiters)
            began = time.monotonic()
            made = await client.post(url, json={"text": "10m"})
            assert made.status_code == 201 and time.monotonic() - began < 1
            replies = await asyncio.gather(*waiters)
            assert time.monotonic() - began < 2
        assert {reply.json()["version"] for reply in replies} == {1}

    asyncio.run(run())


def call(core, name, **arguments):
    async def run():
        async with Client(build_mcp(core)) as client:
            return await client.call_tool(name, arguments)

    return asyncio.run(run())


def test_the_tools(core):
    made = call(core, "start_timer", duration="10m", label="pasta").structured_content
    assert made["say"].startswith("Timer for 10 min (pasta), ends ")
    day = call(core, "get_today").structured_content
    assert [t["label"] for t in day["timers"]] == ["pasta"]
    assert day["calendar_error"] == "not configured"
    cancelled = call(core, "cancel_timer", which="pasta").structured_content
    assert cancelled["cancelled"]["id"] == made["timer"]["id"]
    assert call(core, "undo", change=cancelled["change"]).structured_content["say"]
    assert call(core, "cancel_timer").structured_content["cancelled"]["label"] == "pasta"


@pytest.mark.parametrize(
    ("tool", "arguments", "text"),
    [
        ("start_timer", {"duration": "10"}, "say a unit, such as 30s, 10m or 1h 30m"),
        ("start_timer", {"duration": "1m", "source": "a\nb"}, "invalid source"),
        ("cancel_timer", {"which": "PRIVMARK"}, "no timer is running"),
        ("cancel_timer", {"source": "a\nb"}, "invalid source"),
        ("undo", {"change": "PRIVMARK"}, "no such change"),
        ("get_today", {"day": "PRIVMARK"}, "day is today, tomorrow"),
    ],
)
def test_tool_errors(core, caplog, tool, arguments, text):
    result = call(core, tool, **arguments)
    assert result.is_error
    assert result.content[0].text.startswith(f"{tool}: {text}")
    assert "PRIVMARK" not in result.content[0].text + caplog.text


def test_deliver_takes_a_ttl_and_skips(tmp_path):
    env = PushEnv(tmp_path)
    for name, host in (("phone", "web.push.apple.com"), ("pc", "fcm.googleapis.com")):
        env.push.subscribe({"endpoint": f"https://{host}/{name}", "keys": {}})
    given = []
    env.push._sender = lambda subscription, data, **options: given.append(
        (subscription["endpoint"].rsplit("/", 1)[-1], json.loads(data)["title"], options)
    )
    count = env.push.deliver({"title": "tea"}, ttl=120, skip=lambda s: "apple" not in s["endpoint"])
    assert count == {"sent": 1, "removed": 0, "failed": 0}
    assert given == [("phone", "tea", {"ttl": 120})]
    given.clear()
    env.push.deliver({"title": "tea"})
    assert [options for _, _, options in given] == [{}, {}]


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_the_service_rings_releases_waiters_and_hides_polls(tmp_path, monkeypatch, caplog):
    """``server.main`` for real, on free ports: a timer rings through the push, a successful
    poll leaves no access line, and shutting down ends a held request.
    """
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("V4ULT_HUB_TOKEN", TOKEN)
    monkeypatch.setenv("V4ULT_HUB_HOST", "127.0.0.1")
    monkeypatch.setattr("v4ult_hub.core.FastEmbedder", lambda name: HashEmbedder())
    pushed = []

    class Fake:
        enabled = True

        def __init__(self):
            self.sources = []

        def run(self, stop):
            stop.wait()

        def deliver(self, payload, ttl=None, skip=None):
            pushed.append((payload, ttl))

    monkeypatch.setattr(server.Push, "from_settings", lambda settings: Fake())
    port, mcp_port = free_port(), free_port()
    url = f"http://127.0.0.1:{port}/vault/v1/timers"
    seen = {}

    access = logging.getLogger("uvicorn.access")  # does not reach the root, where caplog is

    def talk():
        access.addHandler(caplog.handler)  # here: uvicorn has set its logging up by now
        try:
            with httpx.Client(headers=AUTH, timeout=30, trust_env=False) as client:
                deadline = time.monotonic() + 15
                while True:
                    try:
                        client.get(url)
                        break
                    except httpx.TransportError:
                        assert time.monotonic() < deadline
                        time.sleep(0.05)
                seen["timer"] = client.post(url, json={"duration": "5s"}).json()["timer"]
                while not pushed and time.monotonic() < deadline:
                    time.sleep(0.05)
                client.get(url, params={"after": -1})
                client.get(url, headers={"Authorization": "Bearer wrong"})
                version = client.get(url).json()["version"]
                held = threading.Timer(0.5, signal_stop)
                held.start()
                began = time.monotonic()
                client.get(url, params={"after": version, "wait": 20})
                seen["held_for"] = time.monotonic() - began
        finally:
            signal_stop()

    servers = []

    def signal_stop():
        servers[0].should_exit = True

    real_run = server.uvicorn.Server.run

    def run(self):
        servers.append(self)
        talker = threading.Thread(target=talk, daemon=True)
        talker.start()
        real_run(self)
        talker.join(30)

    monkeypatch.setattr("uvicorn.Server.run", run)
    before = signal.getsignal(signal.SIGTERM)
    try:
        server.main(
            ["--vault", str(tmp_path / "v"), "--data-dir", str(tmp_path / "d")]
            + ["--rest-port", str(port), "--mcp-port", str(mcp_port)]
        )
    finally:
        signal.signal(signal.SIGTERM, before)
        access.removeFilter(server._quiet_polling)
        access.removeHandler(caplog.handler)

    assert pushed == [(push_payload(seen["timer"]), 120)]
    assert seen["held_for"] < 5
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"]
    assert not [line for line in lines if '"GET /vault/v1/timers' in line and " 200" in line]
    assert [line for line in lines if " 401" in line]
    assert [line for line in lines if '"POST /vault/v1/timers' in line]
    assert "timers" not in {thread.name for thread in threading.enumerate()}
