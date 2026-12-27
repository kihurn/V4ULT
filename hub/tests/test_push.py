import base64
import json
import runpy
import signal
import socket
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import requests
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from py_vapid import Vapid
from pywebpush import WebPushException

from v4ult_hub import push as push_module
from v4ult_hub import server
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.push import MAX_TRIES, Gone, Push, generate_keys, web_push_sender

SCRIPT = Path(__file__).parents[1] / "scripts" / "gen_vapid_keys.py"


def public_of_key(vapid):
    raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def public_of(private):
    return public_of_key(Vapid.from_string(private))


# -- keys


def test_generated_keys_are_a_pair():
    public, private = generate_keys()
    assert public_of(private) == public
    assert len(base64.urlsafe_b64decode(public + "=")) == 65


def test_script_prints_the_two_env_lines(capsys):
    runpy.run_path(str(SCRIPT), run_name="__main__")
    lines = capsys.readouterr().out.splitlines()
    names = [line.split("=", 1)[0] for line in lines]
    assert names == ["V4ULT_HUB_VAPID_PUBLIC_KEY", "V4ULT_HUB_VAPID_PRIVATE_KEY"]
    public, private = (line.split("=", 1)[1] for line in lines)
    assert public_of(private) == public


# -- the scheduler

KL = timezone(timedelta(hours=8))
AT = datetime(2026, 12, 1, 9, 0, tzinfo=KL).timestamp()
HOUR = 3600.0


def sub(name="phone"):
    return {"endpoint": f"https://web.push.apple.com/{name}", "keys": {"p256dh": "p", "auth": "a"}}


class Env:
    def __init__(self, root):
        self.vault, self.data = root / "vault", root / "data"
        (self.vault / "Tasks").mkdir(parents=True)
        self.now = AT
        self.sent = []  # (endpoint name, payload)
        self.errors = {}  # endpoint name -> the exception its sends raise
        self.push = self.new_push()

    def new_push(self):
        return Push(self.vault, self.data, "public", self.send, clock=lambda: self.now)

    def send(self, subscription, data):
        name = subscription["endpoint"].rsplit("/", 1)[-1]
        if name in self.errors:
            raise self.errors[name]
        self.sent.append((name, json.loads(data)))

    def task(self, name="Pay rent", remind="2026-12-01T09:00", status="todo", extra=""):
        text = (
            f"---\ntype: task\nstatus: {status}\ndue: 2026-12-02\n"
            f"remind: {remind}\n{extra}---\n- [ ] x\n"
        )
        path = self.vault / "Tasks" / f"{name}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def tick(self, after=0.0):
        self.now = AT + after
        self.push.tick()
        return [payload["title"] for _, payload in self.sent]


@pytest.fixture
def env(tmp_path):
    env = Env(tmp_path)
    env.push.subscribe(sub())
    return env


def test_sends_at_the_remind_time_with_the_payload(env):
    env.task()
    assert env.tick(-1) == []
    assert env.tick() == ["Pay rent"]
    assert env.sent[0][1] == {
        "title": "Pay rent",
        "path": "Tasks/Pay rent.md",
        "remind": "2026-12-01T09:00",
        "due": "2026-12-02",
    }


def test_sends_once(env):
    env.task()
    env.tick()
    assert env.tick(60) == ["Pay rent"]


@pytest.mark.parametrize("late, sent", [(6 * HOUR, 1), (6 * HOUR + 1, 0)])
def test_missed_ones_go_out_up_to_six_hours_late(env, late, sent):
    env.task()
    assert len(env.tick(late)) == sent


@pytest.mark.parametrize("status", ["done", "Done"])
def test_done_is_skipped(env, status):
    env.task(status=status)
    assert env.tick() == []


def test_other_statuses_are_open(env):
    env.task(status="in_progress")
    assert env.tick() == ["Pay rent"]


@pytest.mark.parametrize(
    "remind",
    [
        "2026-12-01T09:00:00",
        '"2026-12-01T09:00"',
        "2026-12-01 09:00:00",
        "2026-12-01T01:00:00Z",
    ],
)
def test_other_ways_to_write_the_time(env, remind):
    env.task(remind=remind)
    assert env.tick() == ["Pay rent"]
    assert env.sent[0][1]["remind"] == "2026-12-01T09:00"


@pytest.mark.parametrize(
    "remind", ["2026-12-01", '"2026-12-01"', "soon", "2026-13-01T09:00:00", "", "7", "[a]"]
)
def test_unusable_time_does_not_stop_the_others(env, remind):
    env.task("Bad", remind=remind)
    env.task("Good")
    assert env.tick() == ["Good"]


def test_bad_notes_do_not_stop_the_others(env):
    tasks = env.vault / "Tasks"
    (tasks / "Latin.md").write_bytes(b"\xff\xfe")
    (tasks / "Yaml.md").write_text("---\nremind: [\n---\n", encoding="utf-8")
    (tasks / "Plain.md").write_text("no frontmatter", encoding="utf-8")
    (tasks / "Folder.md").mkdir()
    env.task("Good")
    assert env.tick() == ["Good"]


def test_only_real_notes_in_tasks(env):
    env.task("Rent.sync-conflict-20261201-090000-ABC")
    env.task("../Notes/Elsewhere")
    env.task(".trash/Old")
    env.task("Sub/Nested")
    assert env.tick() == ["Nested"]


def test_a_changed_time_is_a_new_reminder(env):
    env.task()
    env.tick()
    env.task(remind="2026-12-01T10:00")
    assert env.tick(HOUR - 60) == ["Pay rent"]
    assert env.tick(HOUR) == ["Pay rent", "Pay rent"]


def test_other_edits_do_not_send_again(env):
    env.task()
    env.tick()
    env.task(remind="2026-12-01T09:00:00", extra="tags: [home]\n")
    assert env.tick(60) == ["Pay rent"]


def test_no_repeat_after_a_restart(env):
    env.task()
    env.tick()
    env.push = env.new_push()
    assert env.tick(60) == ["Pay rent"]


def test_old_records_are_dropped(env):
    env.task()
    env.tick()
    env.task("Next", remind="2026-12-09T09:00")
    env.tick(8 * 24 * HOUR)
    assert len(json.loads((env.data / "push" / "sent.json").read_text())) == 1


def test_gone_subscription_is_removed(env):
    env.push.subscribe(sub("old"))
    env.errors["old"] = Gone()
    env.task()
    assert env.tick() == ["Pay rent"]
    assert env.push.subscriptions() == [sub()]


def test_with_only_gone_subscriptions_a_new_one_still_gets_it(env):
    env.errors["phone"] = Gone()
    env.task()
    env.tick()
    env.push.subscribe(sub("new"))
    assert env.tick(60) == ["Pay rent"]


def test_no_subscription_marks_nothing(env):
    env.push.unsubscribe(sub()["endpoint"])
    env.task()
    env.tick()
    env.push.subscribe(sub())
    assert env.tick(60) == ["Pay rent"]


def test_failure_is_retried_next_minute(env):
    env.errors["phone"] = requests.ConnectionError()
    env.task()
    assert env.tick() == []
    env.errors.clear()
    assert env.tick(60) == ["Pay rent"]
    assert env.tick(120) == ["Pay rent"]


def test_retries_are_capped_across_restarts(env):
    env.errors["phone"] = RuntimeError()
    env.task()
    for minute in range(MAX_TRIES):
        env.push = env.new_push()
        env.tick(60 * minute)
    env.errors.clear()
    assert env.tick(60 * MAX_TRIES) == []


def test_one_delivery_is_enough(env):
    env.push.subscribe(sub("laptop"))
    env.errors["laptop"] = RuntimeError()
    env.task()
    env.tick()
    env.errors.clear()
    assert env.tick(60) == ["Pay rent"]


def test_marked_before_sending(env):
    env.errors["phone"] = KeyboardInterrupt()  # stands for the process dying mid-send
    env.task()
    with pytest.raises(KeyboardInterrupt):
        env.tick()
    env.errors.clear()
    env.push = env.new_push()
    assert env.tick(60) == []


def test_nothing_sent_if_the_mark_cannot_be_saved(env, monkeypatch):
    def full(*_):
        raise OSError("disk full")

    env.task()
    monkeypatch.setattr(push_module, "_save", full)
    with pytest.raises(OSError):
        env.tick()
    assert env.sent == []


def test_subscribing_again_replaces(env):
    newer = sub() | {"keys": {"p256dh": "p2", "auth": "a2"}}
    env.push.subscribe(newer)
    assert env.new_push().subscriptions() == [newer]


def test_failures_are_logged_without_the_endpoint_or_the_error_text(env, caplog):
    env.errors["phone"] = RuntimeError("https://web.push.apple.com/phone secret")
    env.task()
    env.tick()
    assert "RuntimeError" in caplog.text
    assert "web.push.apple.com" not in caplog.text and "secret" not in caplog.text


def test_run_survives_a_failing_tick_and_stops(env, monkeypatch):
    stop, ticks = threading.Event(), []

    def tick():
        ticks.append(1)
        if len(ticks) == 2:
            stop.set()
        raise RuntimeError("boom")

    monkeypatch.setattr(env.push, "tick", tick)
    monkeypatch.setattr(push_module, "_EVERY_S", 0.01)
    thread = threading.Thread(target=env.push.run, args=(stop,), daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive() and len(ticks) == 2


# -- the real sender and settings


class Response:
    def __init__(self, status):
        self.status_code, self.text, self.reason = status, "", ""
        self.headers = {}


def test_sender_call(monkeypatch):
    calls = []

    def fake(subscription, data, **given):
        calls.append((subscription, data, dict(given), dict(given["vapid_claims"])))
        given["vapid_claims"]["aud"] = "set by the library"

    monkeypatch.setattr(push_module, "webpush", fake)
    send = web_push_sender("key", "mailto:hub@example.com")
    send(sub(), "one")
    send(sub(), "two")
    subscription, data, given, claims = calls[1]
    assert (subscription, data, given["vapid_private_key"]) == (sub(), "two", "key")
    assert given["ttl"] == 6 * HOUR and given["timeout"] == 10
    assert given["headers"] == {"Urgency": "high"}
    # A fresh dict each time: the library writes the audience and expiry into it.
    assert claims == {"sub": "mailto:hub@example.com"}
    send(sub(), "timer", ttl=120)
    assert calls[-1][2]["ttl"] == 120


@pytest.mark.parametrize(
    "status, raised",
    [(404, Gone), (410, Gone), (429, WebPushException), (403, WebPushException)],
)
def test_sender_errors(monkeypatch, status, raised):
    def fake(*_, **__):
        raise WebPushException("no", response=Response(status))

    monkeypatch.setattr(push_module, "webpush", fake)
    with pytest.raises(raised):
        web_push_sender("key", "mailto:hub@example.com")(sub(), "x")


def test_real_library_builds_a_request(monkeypatch):
    """The whole path through pywebpush, stopped at the network."""
    posted = []

    def post(url, **given):
        posted.append((url, given))
        return Response(201)

    monkeypatch.setattr(requests.Session, "post", lambda self, url, **given: post(url, **given))
    browser = Vapid()
    browser.generate_keys()
    keys = {"p256dh": public_of_key(browser), "auth": base64.urlsafe_b64encode(bytes(16)).decode()}
    public, private = generate_keys()
    send = web_push_sender(Vapid.from_string(private), "mailto:hub@example.com")
    send({"endpoint": "https://push.invalid/x", "keys": keys}, "hello")
    url, given = posted[0]
    headers = {name.lower(): value for name, value in given["headers"].items()}
    assert url == "https://push.invalid/x" and headers["ttl"] == "21600"
    assert given["allow_redirects"] is False
    assert public in headers["authorization"]


def settings(tmp_path, public=None, private=None):
    return HubSettings(
        vault_path=tmp_path / "vault",
        data_dir=tmp_path / "data",
        token="t",
        vapid_public_key=public,
        vapid_private_key=private,
    )


def test_enabled_with_a_pair(tmp_path):
    public, private = generate_keys()
    push = Push.from_settings(settings(tmp_path, public, private))
    assert push.enabled and push.public_key == public
    assert private not in repr(settings(tmp_path, public, private))


@pytest.mark.parametrize("case", ["neither", "blank", "public only", "mismatched", "garbage"])
def test_disabled_without_a_working_pair(tmp_path, case, caplog):
    public, private = generate_keys()
    given = {
        "neither": (None, None),
        "blank": ("", ""),
        "public only": (public, None),
        "mismatched": (generate_keys()[0], private),
        "garbage": (public, "not a key"),
    }[case]
    assert not Push.from_settings(settings(tmp_path, *given)).enabled
    assert private not in caplog.text


# -- routes

OWNER = "owner@example.com"
BASE = "/app/v1/push"
ROUTES = [("GET", "key"), ("POST", "subscribe"), ("DELETE", "subscribe"), ("POST", "test")]


def dashboard(env, push, headers=None):
    core = HubCore.build(settings(env.vault.parent), HashEmbedder())
    app = create_dashboard_app(core, OWNER, None, push)
    headers = {"Tailscale-User-Login": OWNER} if headers is None else headers
    return TestClient(app, client=("127.0.0.1", 50000), headers=headers)


@pytest.fixture
def api(tmp_path):
    env = Env(tmp_path)
    return env, dashboard(env, env.push)


def test_key_route(api):
    _, client = api
    res = client.get(f"{BASE}/key")
    assert (res.status_code, res.json()) == (200, {"key": "public"})


def test_subscribe_and_unsubscribe(api):
    env, client = api
    from_browser = sub() | {"expirationTime": None}
    res = client.post(f"{BASE}/subscribe", json=from_browser)
    assert (res.status_code, res.content) == (204, b"")
    assert env.push.subscriptions() == [sub()]
    for _ in range(2):  # unknown the second time: still fine
        res = client.request("DELETE", f"{BASE}/subscribe", json=from_browser)
        assert (res.status_code, res.content) == (204, b"")
    assert env.push.subscriptions() == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        sub() | {"endpoint": "http://web.push.apple.com/x"},
        sub() | {"endpoint": "https://" + "x" * 3000},
        sub() | {"keys": {"p256dh": "p"}},
        sub() | {"keys": {"p256dh": "", "auth": "a"}},
    ],
)
def test_bad_subscription_is_422(api, body):
    env, client = api
    assert client.post(f"{BASE}/subscribe", json=body).status_code == 422
    assert env.push.subscriptions() == []


@pytest.mark.parametrize(
    "host",
    [
        "web.push.apple.com",
        "WEB.PUSH.APPLE.COM",
        "web.push.apple.com:443",
        "fcm.googleapis.com",
        "updates.push.services.mozilla.com",
        "eu.push.services.mozilla.com",
        "wns2-am3p.notify.windows.com",
    ],
)
def test_push_service_hosts_are_accepted(api, host):
    _, client = api
    body = sub() | {"endpoint": f"https://{host}/x"}
    assert client.post(f"{BASE}/subscribe", json=body).status_code == 204


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://example.com/x",
        "https://127.0.0.1/x",
        "https://localhost:8765/x",
        "https://web.push.apple.com.evil.example/x",
        "https://evilpush.services.mozilla.com/x",
        "https://notify.windows.com/x",
        "https://evil.example/web.push.apple.com",
        "https://web.push.apple.com@evil.example/x",
        "https://evil.example@web.push.apple.com/x",
        # urlparse and the HTTP library disagree about where this host ends.
        "https://evil.example\\@web.push.apple.com/x",
        "https://evil.example\\.notify.windows.com/x",
        "https://evil.example%2f.notify.windows.com/x",
        "https://web.push.apple.com:8765/x",
        "https://[web.push.apple.com/x",
    ],
)
def test_other_hosts_are_422(api, endpoint):
    env, client = api
    body = sub() | {"endpoint": endpoint}
    assert client.post(f"{BASE}/subscribe", json=body).status_code == 422
    assert env.push.subscriptions() == []


def test_test_route(api):
    env, client = api
    none = {"sent": 0, "removed": 0, "failed": 0}
    assert client.post(f"{BASE}/test").json() == none
    for name in ("phone", "old", "down"):
        client.post(f"{BASE}/subscribe", json=sub(name))
    env.errors = {"old": Gone(), "down": RuntimeError()}
    res = client.post(f"{BASE}/test")
    assert res.json() == {"sent": 1, "removed": 1, "failed": 1}
    assert env.sent == [
        ("phone", {"title": "Test notification", "path": "", "remind": "", "due": ""})
    ]


@pytest.mark.parametrize("method, route", ROUTES)
def test_503_without_keys(tmp_path, method, route):
    client = dashboard(Env(tmp_path), None)  # built from settings that have no keys
    res = client.request(method, f"{BASE}/{route}", json=sub())
    assert (res.status_code, res.json()) == (503, {"detail": "push is not configured"})
    assert client.get("/app/v1/health").status_code == 200


@pytest.mark.parametrize("method, route", ROUTES)
def test_routes_need_the_owner(tmp_path, method, route):
    env = Env(tmp_path)
    client = dashboard(env, env.push, headers={})
    assert client.request(method, f"{BASE}/{route}", json=sub()).status_code == 403


# -- the service


@pytest.mark.parametrize("keys", [True, False])
def test_main_runs_the_scheduler_only_with_keys(tmp_path, monkeypatch, keys):
    ticked = threading.Event()
    monkeypatch.setenv("V4ULT_HUB_TOKEN", "t")
    monkeypatch.setattr("v4ult_hub.core.FastEmbedder", lambda name: HashEmbedder())
    monkeypatch.setattr(Push, "tick", lambda self: ticked.set())
    names = ("V4ULT_HUB_VAPID_PUBLIC_KEY", "V4ULT_HUB_VAPID_PRIVATE_KEY")
    for name, value in zip(names, generate_keys() if keys else ("", ""), strict=True):
        monkeypatch.setenv(name, value)
    seen = []

    def run(self):  # stands in for REST only
        seen.append(ticked.wait(2 if keys else 0.2))
        signal.raise_signal(signal.SIGTERM)

    monkeypatch.setattr("uvicorn.Server.run", run)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    before = signal.getsignal(signal.SIGTERM)
    try:
        with pytest.raises(SystemExit):
            server.main(
                ["--vault", str(tmp_path / "v"), "--data-dir", str(tmp_path / "d")]
                + ["--mcp-port", str(port)]
            )
    finally:
        signal.signal(signal.SIGTERM, before)
    assert seen == [keys]
    assert "push" not in {thread.name for thread in threading.enumerate()}
