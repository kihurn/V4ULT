"""The iCloud client against a fake server, the routes, and how the service runs it all."""

import asyncio
import itertools
import signal
import socket
import threading
from urllib.parse import urlparse
from xml.sax.saxutils import escape

import pytest
import requests
from caldav.lib.error import AuthorizationError
from fastapi.testclient import TestClient
from mcp.client import Client
from pydantic import SecretStr
from test_calendar import NOW, WINDOW, Env, ics, vevent

from v4ult_hub import calendar as calendar_module
from v4ult_hub import server
from v4ult_hub.api import create_app
from v4ult_hub.calendar import ICloudCalendar, icloud_fetch
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.mcp_server import build_mcp

USER, PASSWORD = "someone@example.com", "abcd-efgh-ijkl-mnop"
HOME = "https://p01-caldav.icloud.com:443/123/calendars/"
OWNER = "owner@example.com"


def multistatus(*responses):
    entries = "".join(
        f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
        "<d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>"
        for href, props in responses
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><d:multistatus xmlns:d="DAV:" '
        f'xmlns:c="urn:ietf:params:xml:ns:caldav">{entries}</d:multistatus>'
    )


def collection(name, component, tag=""):
    ctag = f'<cs:getctag xmlns:cs="http://calendarserver.org/ns/">{tag}</cs:getctag>' if tag else ""
    return (
        ctag + f"<d:displayname>{name}</d:displayname>"
        "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
        "<c:supported-calendar-component-set>"
        f'<c:comp name="{component}"/></c:supported-calendar-component-set>'
    )


class Apple:
    """What ``requests`` would send out, answered here."""

    def __init__(self):
        self.seen = []  # (method, url)
        self.refused = set()  # calendar folders whose REPORT fails
        self.home = HOME
        self.calendars = {"home": ("Home", "VEVENT"), "todo": ("Reminders", "VTODO")}
        self.events = {"home": [ics(vevent(summary="Essay due"))]}
        self.tags = {}  # calendar folder -> ctag

    def answer(self, method, url, auth):
        if not auth or (auth.username, auth.password) != (USER, PASSWORD):
            return 401, ""
        path = urlparse(url).path
        if method == "PROPFIND" and path == "/":
            href = "<d:current-user-principal><d:href>/123/principal/</d:href>"
            return 207, multistatus(("/", href + "</d:current-user-principal>"))
        if method == "PROPFIND" and path == "/123/principal/":
            home = f"<c:calendar-home-set><d:href>{self.home}</d:href></c:calendar-home-set>"
            return 207, multistatus((path, home))
        if method == "PROPFIND" and path == "/123/calendars/":
            return 207, multistatus(
                *[(f"{path}{key}/", collection(*value)) for key, value in self.calendars.items()]
            )
        folder = path.rstrip("/").rsplit("/", 1)[-1]
        if method == "PROPFIND" and folder in self.calendars:
            return 207, multistatus(
                (path, collection(*self.calendars[folder], self.tags.get(folder, "")))
            )
        if method == "REPORT" and folder in self.calendars:
            if folder in self.refused:
                return 500, ""
            return 207, multistatus(
                *[
                    (
                        f"{path}{number}.ics",
                        f"<c:calendar-data>{escape(text)}</c:calendar-data>",
                    )
                    for number, text in enumerate(self.events.get(folder, []))
                ]
            )
        return 404, ""


@pytest.fixture
def apple(monkeypatch):
    fake = Apple()

    def request(session, method, url, **kwargs):
        url = str(url)
        fake.seen.append((method, url))
        assert kwargs["allow_redirects"] is False and kwargs["timeout"]
        status, body = fake.answer(method, url, kwargs.get("auth"))
        response = requests.Response()
        response.status_code, response.url = status, url
        response._content = body.encode()
        response.headers["Content-Type"] = "text/xml; charset=utf-8"
        if status == 401:
            response.headers["WWW-Authenticate"] = 'Basic realm="MMCalDav"'
        if status in (301, 302, 307, 308):
            response.headers["Location"] = body
        return response

    monkeypatch.setattr(requests.Session, "request", request)
    return fake


# -- the client


def test_fetches_the_event_calendars_from_the_accounts_own_host(apple):
    (found,) = icloud_fetch(USER, PASSWORD)(*WINDOW)
    assert (found.name, found.id) == ("Home", "/123/calendars/home/")
    assert "SUMMARY:Essay due" in found.objects[0]
    hosts = {urlparse(url).hostname for _, url in apple.seen}
    assert hosts == {"caldav.icloud.com", "p01-caldav.icloud.com"}
    assert {method for method, _ in apple.seen} <= {"PROPFIND", "REPORT"}
    assert not any(PASSWORD in url or "someone" in url for _, url in apple.seen)


def test_a_wrong_password(apple, tmp_path, caplog):
    with pytest.raises(AuthorizationError):
        icloud_fetch(USER, "wrong-SECRET")(*WINDOW)
    calendar = ICloudCalendar(tmp_path / "c.sqlite", icloud_fetch(USER, "wrong-SECRET"))
    calendar.sync()
    assert calendar.listing()["error"].startswith("sign-in failed")
    assert "wrong-SECRET" not in caplog.text and USER not in caplog.text


def test_one_calendar_failing_leaves_the_others(apple):
    apple.calendars["uni"] = ("Uni", "VEVENT")
    apple.refused.add("uni")
    found = {item.name: item.objects for item in icloud_fetch(USER, PASSWORD)(*WINDOW)}
    assert found["Uni"] is None and len(found["Home"]) == 1


@pytest.mark.parametrize(
    "home",
    [
        "https://evil.example/123/calendars/",
        "https://evil-icloud.com/123/calendars/",
        "http://p01-caldav.icloud.com/123/calendars/",
        "https://p01-caldav.icloud.com:8443/123/calendars/",
    ],
)
def test_the_password_only_goes_to_icloud_over_https(apple, home):
    apple.home = home
    with pytest.raises(Exception):  # noqa: B017 - whatever refuses it
        icloud_fetch(USER, PASSWORD)(*WINDOW)
    hosts = {urlparse(url).netloc.removesuffix(":443") for _, url in apple.seen}
    assert hosts <= {"caldav.icloud.com"}


def test_the_session_refuses_writes():
    for method in ("PUT", "DELETE", "POST", "MKCALENDAR", "PROPPATCH"):
        with pytest.raises(ValueError):
            calendar_module._AppleReadOnly().request(method, "https://caldav.icloud.com/x")


# -- settings


def settings(root, **given):
    return HubSettings(vault_path=root / "vault", data_dir=root / "data", token="t", **given)


def test_off_without_both_credentials(tmp_path, caplog):
    assert not ICloudCalendar.from_settings(settings(tmp_path)).enabled
    assert caplog.text == ""
    half = settings(tmp_path, icloud_user=USER)
    assert not ICloudCalendar.from_settings(half).enabled
    assert "only one" in caplog.text and USER not in caplog.text
    blank = settings(tmp_path, icloud_user="", icloud_app_password=" ")
    assert not ICloudCalendar.from_settings(blank).enabled


def test_credentials_come_from_the_environment_and_stay_hidden(tmp_path, monkeypatch):
    monkeypatch.setenv("V4ULT_HUB_ICLOUD_USER", USER)
    monkeypatch.setenv("V4ULT_HUB_ICLOUD_APP_PASSWORD", PASSWORD)
    given = settings(tmp_path)
    assert isinstance(given.icloud_app_password, SecretStr)
    assert PASSWORD not in repr(given) and USER not in repr(given)
    assert ICloudCalendar.from_settings(given).enabled
    assert (tmp_path / "data" / "calendar.sqlite").exists()


# -- routes


@pytest.fixture
def hub(tmp_path):
    core = HubCore.build(settings(tmp_path), HashEmbedder())
    env = Env(tmp_path)
    env.add(vevent(summary="Essay due", start="20261203T140000"))
    env.sync()
    core.calendar = env.calendar
    return core


def dashboard(core):
    app = create_dashboard_app(core, OWNER, None)
    headers = {"Tailscale-User-Login": OWNER}
    return TestClient(app, client=("127.0.0.1", 50000), headers=headers)


def test_dashboard_lists_and_changes(hub):
    client = dashboard(hub)
    body = client.get("/app/v1/calendar?start=2026-12-01&end=2026-12-31").json()
    (event,) = body["events"]
    assert body["error"] is None and body["synced_at"] and event["category"] == "deadline"
    url = f"/app/v1/calendar/{event['key']}"
    changed = client.patch(url, json={"completed": True, "category": "event"})
    assert changed.status_code == 200
    assert (changed.json()["completed"], changed.json()["category"]) == (True, "event")
    assert client.get("/app/v1/calendar").json()["events"] == [changed.json()]


def test_dashboard_refusals(hub):
    client = dashboard(hub)
    assert client.get("/app/v1/calendar?start=soon").status_code == 400
    assert client.patch("/app/v1/calendar/nope", json={"notify": True}).status_code == 404
    assert client.patch("/app/v1/calendar/nope", json={"category": "x"}).status_code == 422
    assert client.patch("/app/v1/calendar/nope", json={"title": "x"}).status_code == 422
    stranger = TestClient(create_dashboard_app(hub, OWNER, None), client=("127.0.0.1", 1))
    assert stranger.get("/app/v1/calendar").status_code == 403


def test_dashboard_resets_a_choice(hub):
    client = dashboard(hub)
    url = f"/app/v1/calendar/{hub.calendar.listing()['events'][0]['key']}"
    client.patch(url, json={"category": "event", "notify": True})
    reset = client.patch(url, json={"category": "auto", "notify": "auto"})
    assert reset.status_code == 200
    assert (reset.json()["category"], reset.json()["notify"]) == ("deadline", True)
    assert client.patch(url, json={"notify": "off"}).status_code == 422
    assert client.patch(url, json={"completed": "auto"}).status_code == 422


def test_sync_now(hub):
    woken = []
    hub.calendar.wake = lambda: woken.append(True)
    response = dashboard(hub).post("/app/v1/calendar/sync")
    assert (response.status_code, woken) == (202, [True])


def test_not_configured(tmp_path):
    client = dashboard(HubCore.build(settings(tmp_path), HashEmbedder()))
    expected = {"synced_at": None, "error": "not configured", "events": []}
    assert client.get("/app/v1/calendar").json() == expected
    for response in (
        client.post("/app/v1/calendar/sync"),
        client.patch("/app/v1/calendar/x", json={"completed": True}),
    ):
        assert (response.status_code, response.json()) == (503, {"detail": "not configured"})


def test_agents_read_it_over_rest_with_the_token(hub):
    client = TestClient(create_app(hub, "t"), client=("127.0.0.1", 50000))
    url = "/vault/v1/calendar?start=2026-12-01&end=2026-12-31&category=deadline"
    assert client.get(url).status_code == 401
    body = client.get(url, headers={"Authorization": "Bearer t"}).json()
    assert [event["title"] for event in body["events"]] == ["Essay due"]


def test_agents_read_it_over_mcp(hub):
    async def call(**arguments):
        async with Client(build_mcp(hub)) as client:
            return await client.call_tool("calendar_events", arguments)

    result = asyncio.run(call(start="2026-12-03", end="2026-12-03"))
    assert not result.is_error
    assert result.structured_content == {
        "synced_at": "2026-12-01T09:00:00+08:00",
        "error": None,
        "events": [
            {
                "title": "Essay due",
                "start": "2026-12-03T14:00:00+08:00",
                "end": "2026-12-03T14:00:00+08:00",
                "all_day": False,
                "location": "",
                "calendar": "Home",
                "category": "deadline",
                "completed": False,
                "notify": True,
            }
        ],
    }
    assert asyncio.run(call(start="soon", end="2026-12-03")).is_error


# -- the service


def test_run_syncs_at_once_again_when_woken_and_stops(tmp_path):
    done = threading.Semaphore(0)

    def fetch(start, end, known=None):
        done.release()
        return []

    later = itertools.count(NOW.timestamp(), 100)  # each look at the clock is later
    calendar = ICloudCalendar(tmp_path / "c.sqlite", fetch, clock=lambda: next(later))
    stop = threading.Event()
    thread = threading.Thread(target=calendar.run, args=(stop,))
    thread.start()
    try:
        assert done.acquire(timeout=5)
        calendar.wake()
        assert done.acquire(timeout=5)
    finally:
        stop.set()
        calendar.wake(force=True)
        thread.join(5)
    assert not thread.is_alive()


def test_main_runs_the_sync_and_hands_the_nags_to_push(tmp_path, monkeypatch):
    started = threading.Event()
    pushes = []

    def run(self, stop):
        started.set()
        stop.wait()

    def rest(self):  # stands in for REST only
        assert started.wait(5)
        signal.raise_signal(signal.SIGTERM)

    real = server.Push.from_settings

    def from_settings(given):
        pushes.append(real(given))
        return pushes[-1]

    monkeypatch.setattr(server.Push, "from_settings", from_settings)
    monkeypatch.setattr(ICloudCalendar, "run", run)
    monkeypatch.setattr("uvicorn.Server.run", rest)
    monkeypatch.setattr("v4ult_hub.core.FastEmbedder", lambda name: HashEmbedder())
    monkeypatch.setenv("V4ULT_HUB_TOKEN", "t")
    monkeypatch.setenv("V4ULT_HUB_ICLOUD_USER", USER)
    monkeypatch.setenv("V4ULT_HUB_ICLOUD_APP_PASSWORD", PASSWORD)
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
    assert [source.__name__ for source in pushes[0].sources] == ["due"]
    assert "calendar" not in {thread.name for thread in threading.enumerate()}


@pytest.mark.parametrize(("old", "new"), [("urgent", "deadline"), ("holiday", "event")])
def test_dashboard_takes_the_old_categories(hub, old, new):
    client = dashboard(hub)
    url = f"/app/v1/calendar/{hub.calendar.listing()['events'][0]['key']}"
    changed = client.patch(url, json={"category": old})
    assert (changed.status_code, changed.json()["category"]) == (200, new)
    (row,) = hub.calendar._rows("SELECT category FROM overrides")
    assert row["category"] == new


def test_a_calendar_at_the_known_ctag_is_not_fetched(apple):
    apple.tags["home"] = "42"
    (found,) = icloud_fetch(USER, PASSWORD)(*WINDOW)
    assert found.tag == "42" and found.objects
    apple.seen.clear()
    (again,) = icloud_fetch(USER, PASSWORD)(*WINDOW, {found.id: "42"})
    assert again.same and again.objects is None
    assert not [m for m, _ in apple.seen if m == "REPORT"]
    apple.tags["home"] = "43"
    (changed,) = icloud_fetch(USER, PASSWORD)(*WINDOW, {found.id: "42"})
    assert not changed.same and changed.tag == "43" and changed.objects
