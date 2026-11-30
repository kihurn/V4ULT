import signal
import socket
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from v4ult_hub import server
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_access import OwnerMiddleware
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder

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
