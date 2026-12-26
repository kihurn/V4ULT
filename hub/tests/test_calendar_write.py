"""Creating, changing and deleting events, over HTTP, against a fake iCloud that keeps ETags."""

import asyncio
import json
import sqlite3
from datetime import timedelta
from urllib.parse import urlparse
from xml.sax.saxutils import escape

import pytest
import requests
from fastapi.testclient import TestClient
from mcp.client import Client
from test_calendar import NOW, ics, vevent
from test_calendar_wiring import PASSWORD, USER, Apple, dashboard, multistatus, settings

from v4ult_hub import calendar as calendar_module
from v4ult_hub.api import create_app
from v4ult_hub.calendar import ICloudCalendar, icloud_fetch, icloud_send
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.mcp_server import build_mcp

EVENTS = "/app/v1/calendar/events"
PROPOSALS = "/app/v1/calendar/proposals"

RICH = "\r\n".join(  # noqa: FLY002 - one property a line
    [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//test//EN",
        "BEGIN:VTIMEZONE",
        "TZID:Europe/London",
        "BEGIN:STANDARD",
        "DTSTART:19701025T020000",
        "TZOFFSETFROM:+0100",
        "TZOFFSETTO:+0000",
        "END:STANDARD",
        "END:VTIMEZONE",
        "BEGIN:VEVENT",
        "UID:rich",
        "SUMMARY:Review",
        "DTSTART;TZID=Europe/London:20261203T060000",
        "DURATION:PT1H",
        "LOCATION:Room 1",
        "DESCRIPTION:Bring the café notes\\, and a very long line that the server folded b",
        " ecause it is long",
        "ATTENDEE;CN=Sam:mailto:sam@example.com",
        "X-APPLE-STRUCTURED-LOCATION;VALUE=URI:geo:1,2",
        "X-UNKNOWN;FOO=bar:keep me",
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "SUMMARY:alarm summary",
        "TRIGGER:-PT15M",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ]
)


class Cloud(Apple):
    """``Apple`` with objects that have ETags and take conditional writes."""

    def __init__(self):
        super().__init__()
        self.calendars = {"home": ("Events", "VEVENT"), "shared": ("Shared", "VEVENT")}
        self.read_only = {"shared"}
        self.objects = {}  # path -> (etag, text)
        self.writes = []  # (method, path, headers, body)
        self.fail = None  # for a write or a read of one object: a status or an exception
        self.lose = False  # a PUT arrives, its answer does not
        self.tagless = False  # PUT answers without an ETag
        self.during_report = None
        self.version = 0

    def put(self, path, text):
        self.version += 1
        self.objects[path] = (f'"{self.version}"', text)
        return self.objects[path][0]

    def add(self, text, folder="home", name="a"):
        path = f"/123/calendars/{folder}/{name}.ics"
        self.put(path, text)
        return path

    def text(self, path):
        return self.objects[path][1]

    def reply(self, method, url, kwargs):
        path = urlparse(url).path
        headers = kwargs.get("headers") or {}
        auth = kwargs.get("auth")
        if not auth or (auth.username, auth.password) != (USER, PASSWORD):
            return 401, "", {}
        folder = path.rstrip("/").rsplit("/", 1)[-1]
        if method == "PROPFIND" and b"current-user-privilege-set" in (kwargs.get("data") or b""):
            names = ["read"] if folder in self.read_only else ["read", "write"]
            granted = "".join(f"<d:privilege><d:{name}/></d:privilege>" for name in names)
            props = f"<d:current-user-privilege-set>{granted}</d:current-user-privilege-set>"
            return 207, multistatus((path, props)), {}
        if method == "REPORT":
            body = multistatus(
                *[
                    (
                        href,
                        (
                            f"<d:getetag>{escape(etag)}</d:getetag>"
                            f"<c:calendar-data>{escape(text)}</c:calendar-data>"
                        ),
                    )
                    for href, (etag, text) in self.objects.items()
                    if href.startswith(path)
                ]
            )
            if self.during_report:
                self.during_report, hook = None, self.during_report
                hook()
            return 207, body, {}
        if not path.endswith(".ics"):
            return (*self.answer(method, url, auth), {})
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            return self.fail, "", {}
        stored = self.objects.get(path)
        if method == "GET":
            return (200, stored[1], {"ETag": stored[0]}) if stored else (404, "", {})
        self.writes.append((method, path, headers, kwargs.get("data")))
        if headers.get("If-None-Match") == "*" and stored:
            return 412, "", {}
        if "If-Match" in headers and (not stored or stored[0] != headers["If-Match"]):
            return 412, "", {}
        if method == "DELETE":
            del self.objects[path]
            return 204, "", {}
        etag = self.put(path, kwargs["data"].decode())
        if self.lose:
            self.lose = False
            raise requests.ConnectionError("SECRET")
        return 201, "", {} if self.tagless else {"ETag": etag}


@pytest.fixture
def cloud(monkeypatch):
    fake = Cloud()

    def request(session, method, url, **kwargs):
        url = str(url)
        fake.seen.append((method, url))
        assert kwargs["allow_redirects"] is False and kwargs["timeout"]
        status, body, headers = fake.reply(method, url, kwargs)
        response = requests.Response()
        response.status_code, response.url = status, url
        response._content = body.encode()
        response.headers["Content-Type"] = "text/xml; charset=utf-8"
        response.headers.update(headers)
        if status == 401:
            response.headers["WWW-Authenticate"] = 'Basic realm="MMCalDav"'
        return response

    monkeypatch.setattr(requests.Session, "request", request)
    return fake


class Hub:
    def __init__(self, root, cloud):
        self.root, self.cloud = root, cloud
        self.core = HubCore.build(settings(root), HashEmbedder())
        self.calendar = self.core.calendar = self.new()
        self.client = dashboard(self.core)

    def new(self, password=PASSWORD):
        return ICloudCalendar(
            self.root / "data" / "calendar.sqlite",
            icloud_fetch(USER, password),
            lambda: NOW.timestamp(),
            icloud_send(USER, password),
        )

    def sync(self):
        self.calendar.sync()
        return self.events()

    def events(self):
        return self.client.get("/app/v1/calendar").json()["events"]

    def one(self, title):
        (event,) = [e for e in self.events() if e["title"] == title]
        return event


@pytest.fixture
def hub(tmp_path, cloud):
    return Hub(tmp_path, cloud)


def body(**changes):
    return {"title": "Dentist", "start": "2026-12-04T10:00"} | changes


def refused(response, status, detail):
    assert (response.status_code, response.json()) == (status, {"detail": detail})


# -- reading


def test_calendars_and_what_is_editable(hub, cloud):
    cloud.add(ics(vevent(summary="plain")))
    cloud.add(ics(vevent(uid="w", summary="weekly", extra="RRULE:FREQ=WEEKLY;COUNT=2")), name="b")
    cloud.add(ics(vevent(uid="s", summary="theirs")), folder="shared")
    events = hub.sync()
    assert {e["title"]: e["editable"] for e in events} == {
        "plain": True,
        "weekly": False,
        "theirs": False,
    }
    listed = hub.client.get("/app/v1/calendar/calendars")
    assert listed.json() == [{"name": "Events", "default": True}]


def test_the_default_calendar_falls_back_to_the_first_writable(hub, cloud):
    cloud.calendars = {"z": ("Zed", "VEVENT"), "a": ("Alpha", "VEVENT")}
    hub.sync()
    listed = hub.client.get("/app/v1/calendar/calendars").json()
    assert listed == [{"name": "Alpha", "default": True}, {"name": "Zed", "default": False}]


# -- create


def test_create_is_conditional_shown_at_once_and_survives_a_sync(hub, cloud):
    hub.sync()
    response = hub.client.post(EVENTS, json=body(location="Bangsar"))
    assert response.status_code == 201, response.text
    event = response.json()
    assert (event["start"], event["end"]) == (
        "2026-12-04T10:00:00+08:00",
        "2026-12-04T11:00:00+08:00",
    )
    assert (event["calendar"], event["location"], event["editable"]) == ("Events", "Bangsar", True)
    ((method, path, headers, sent),) = cloud.writes
    assert method == "PUT" and path.startswith("/123/calendars/home/") and path.endswith(".ics")
    assert headers["If-None-Match"] == "*" and "If-Match" not in headers
    assert b"DTSTART:20261204T020000Z" in sent
    assert hub.events() == [event]
    assert hub.sync() == [event]


def test_an_event_most_of_a_year_ahead_stays_after_a_sync(hub, cloud):
    hub.sync()
    start = (NOW + timedelta(days=360)).isoformat()
    made = hub.client.post(EVENTS, json=body(start=start, end=None)).json()
    assert hub.sync() == [made]


def test_an_event_the_user_adds_is_an_event_whatever_its_title(hub, cloud):
    hub.sync()
    made = hub.client.post(EVENTS, json=body(title="Final exam!")).json()
    assert (made["category"], made["nag"]) == ("event", False)
    renamed = body(title="Project report", start="2026-12-05T10:00", end=None)
    edited = hub.client.put(f"{EVENTS}/{made['key']}", json=renamed).json()
    assert edited["category"] == "event"
    assert hub.sync() == [edited]
    # The user can still make it a deadline, or hand it back to the rules.
    url = f"/app/v1/calendar/{edited['key']}"
    assert hub.client.patch(url, json={"category": "auto"}).json()["category"] == "deadline"


def test_create_all_day(hub, cloud):
    hub.sync()
    event = hub.client.post(EVENTS, json=body(start="2026-12-04", all_day=True)).json()
    assert (event["start"], event["end"], event["all_day"]) == ("2026-12-04", "2026-12-05", True)
    assert b"DTSTART;VALUE=DATE:20261204" in cloud.writes[0][3]


def test_an_offset_is_converted(hub, cloud):
    hub.sync()
    event = hub.client.post(EVENTS, json=body(start="2026-12-04T10:00:00Z")).json()
    assert event["start"] == "2026-12-04T18:00:00+08:00"


@pytest.mark.parametrize(
    "bad",
    [
        {"title": " "},
        {"title": "a\x00b"},
        {"start": "tomorrow"},
        {"start": "2026-12-04"},  # a date without all_day
        {"end": "2026-12-04T09:00"},
        {"start": "2026-12-04", "end": "2026-12-04", "all_day": True},
        {"start": "9999-12-31T23:59"},
        {"calendar": "Shared"},
        {"notes": "x"},
    ],
)
def test_a_bad_body_is_422_and_nothing_is_sent(hub, cloud, bad):
    hub.sync()
    assert hub.client.post(EVENTS, json=body(**bad)).status_code == 422
    assert cloud.writes == []


# -- update


def rich(hub, cloud):
    path = cloud.add(RICH)
    hub.sync()
    return path, hub.one("Review")


def same(event, **changes):
    """The body the dashboard sends back: the event as listed, with ``changes``."""
    names = ("title", "start", "end", "all_day", "location", "calendar")
    return {name: event[name] for name in names} | changes


def test_a_title_change_keeps_every_other_byte(hub, cloud):
    path, event = rich(hub, cloud)
    before = cloud.text(path)
    response = hub.client.put(f"{EVENTS}/{event['key']}", json=same(event, title="Retro; v2"))
    assert response.status_code == 200, response.text
    assert response.json()["key"] == event["key"]
    assert cloud.text(path) == before.replace("SUMMARY:Review", "SUMMARY:Retro\\; v2")
    ((_, sent_to, headers, _),) = cloud.writes
    assert sent_to == path and headers["If-Match"] == '"1"'


def test_new_times_keep_the_zone_and_alarms_and_carry_completion(hub, cloud):
    path, event = rich(hub, cloud)
    hub.client.patch(f"/app/v1/calendar/{event['key']}", json={"completed": True})
    moved = same(event, start="2026-12-05T15:00", end="2026-12-05T17:00", location="Room 2")
    changed = hub.client.put(f"{EVENTS}/{event['key']}", json=moved).json()
    assert changed["key"] != event["key"] and changed["completed"] is True
    assert (changed["start"], changed["end"]) == (
        "2026-12-05T15:00:00+08:00",
        "2026-12-05T17:00:00+08:00",
    )
    text = cloud.text(path)
    assert "DTSTART;TZID=Europe/London:20261205T070000\r\n" in text
    assert "DTEND;TZID=Europe/London:20261205T090000\r\n" in text
    assert "DURATION" not in text and "X-APPLE-STRUCTURED" not in text
    assert "LOCATION:Room 2\r\n" in text
    for kept in ("UID:rich", "ATTENDEE;CN=Sam", "X-UNKNOWN;FOO=bar:keep me", " ecause it is long"):
        assert kept in text
    assert "BEGIN:VALARM\r\nACTION:DISPLAY\r\nSUMMARY:alarm summary" in text
    assert "TRIGGER:-PT15M\r\nEND:VALARM\r\n" in text
    assert hub.events() == [changed] == hub.sync()


def test_timed_to_all_day(hub, cloud):
    path, event = rich(hub, cloud)
    changed = hub.client.put(
        f"{EVENTS}/{event['key']}", json=body(title="Review", start="2026-12-04", all_day=True)
    ).json()
    assert (changed["start"], changed["end"], changed["location"]) == (
        "2026-12-04",
        "2026-12-05",
        "",
    )
    assert "DTSTART;VALUE=DATE:20261204" in cloud.text(path)
    assert "LOCATION:Room" not in cloud.text(path)  # omitted: cleared


def test_the_calendar_may_be_named_or_left_out_but_not_changed(hub, cloud):
    path = cloud.add(ics(vevent(summary="x")), folder="home")
    hub.sync()
    event = hub.one("x")
    url = f"{EVENTS}/{event['key']}"
    moved = hub.client.put(url, json=same(event, calendar="Shared"))
    refused(moved, 422, "an event cannot move to another calendar")
    assert cloud.writes == []
    assert hub.client.put(url, json=same(event, title="y", calendar="Events")).status_code == 200
    without = same(hub.one("y"), title="z")
    del without["calendar"]
    assert hub.client.put(url, json=without).json()["calendar"] == "Events"
    assert [write[1] for write in cloud.writes] == [path, path]


def test_leaving_the_calendar_out_does_not_mean_the_default(hub, cloud):
    cloud.calendars = {"home": ("Events", "VEVENT"), "uni": ("Uni", "VEVENT")}
    path = cloud.add(ics(vevent(summary="x")), folder="uni")
    hub.sync()
    event = hub.one("x")
    changed = hub.client.put(f"{EVENTS}/{event['key']}", json=body(title="y")).json()
    assert changed["calendar"] == "Uni" and list(cloud.objects) == [path]


def test_without_an_etag_in_the_reply_the_object_is_read_back(hub, cloud):
    path, event = rich(hub, cloud)
    cloud.tagless = True
    url = f"{EVENTS}/{event['key']}"
    assert hub.client.put(url, json=same(event, title="one")).status_code == 200
    assert hub.client.put(url, json=same(event, title="two")).status_code == 200
    assert cloud.writes[1][2]["If-Match"] == cloud.objects[path][0].replace('"3"', '"2"')


@pytest.mark.parametrize(
    ("lines", "changes", "expected"),
    [
        (
            "DTSTART;VALUE=DATE:20261203",
            {"start": "2026-12-02", "end": "2026-12-04"},
            ("2026-12-02", "2026-12-04"),
        ),
        (
            "DTSTART:20261203T060000Z",
            {"start": "2026-12-03T13:00", "end": "2026-12-03T14:00"},
            ("2026-12-03T13:00:00+08:00", "2026-12-03T14:00:00+08:00"),
        ),
    ],
)
def test_an_implied_end_does_not_move_with_the_start(hub, cloud, lines, changes, expected):
    cloud.add(ics(f"BEGIN:VEVENT\r\nUID:a\r\nSUMMARY:x\r\n{lines}\r\nEND:VEVENT"))
    event = hub.sync()[0]
    changed = hub.client.put(f"{EVENTS}/{event['key']}", json=same(event, **changes)).json()
    assert (changed["start"], changed["end"]) == expected
    assert hub.sync() == [changed]


# -- refusals


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
def test_an_event_changed_in_apple_calendar_is_left_alone(hub, cloud, method):
    path, event = rich(hub, cloud)
    cloud.put(path, RICH.replace("Room 1", "Room 9"))
    response = hub.client.request(
        method, f"{EVENTS}/{event['key']}", json=same(event, title="mine")
    )
    refused(response, 409, "changed in Apple Calendar")
    assert "Room 9" in cloud.text(path) and "SUMMARY:Review" in cloud.text(path)
    assert hub.events() == [event]  # nothing stored


@pytest.mark.parametrize("method", ["PUT", "DELETE"])
@pytest.mark.parametrize(
    "extra",
    ["RRULE:FREQ=WEEKLY;COUNT=2", "RDATE:20261210T140000", "RECURRENCE-ID:20261203T140000"],
)
def test_a_repeating_event_is_never_written(hub, cloud, method, extra):
    cloud.add(ics(vevent(extra=extra)))
    event = hub.sync()[0]
    response = hub.client.request(method, f"{EVENTS}/{event['key']}", json=same(event))
    refused(response, 409, "repeating event")
    assert cloud.writes == []


def test_a_read_only_calendar(hub, cloud):
    cloud.add(ics(vevent()), folder="shared")
    event = hub.sync()[0]
    refused(hub.client.delete(f"{EVENTS}/{event['key']}"), 502, "read-only calendar")
    assert cloud.writes == []


def test_unknown_key(hub):
    hub.sync()
    refused(hub.client.delete(f"{EVENTS}/nope"), 404, "no such event")
    refused(hub.client.put(f"{EVENTS}/nope", json=body()), 404, "no such event")


def test_delete_removes_that_event_only(hub, cloud):
    gone = cloud.add(ics(vevent(summary="gone")))
    kept = cloud.add(ics(vevent(uid="k", summary="kept")), name="b")
    hub.sync()
    response = hub.client.delete(f"{EVENTS}/{hub.one('gone')['key']}")
    assert response.status_code == 204
    ((method, path, headers, _),) = cloud.writes
    assert (method, path, headers["If-Match"]) == ("DELETE", gone, '"1"')
    assert list(cloud.objects) == [kept]
    assert [e["title"] for e in hub.events()] == ["kept"]


@pytest.mark.parametrize(
    ("fail", "detail"),
    [
        (401, "iCloud refused the change"),
        (500, "iCloud refused the change"),
        (302, "iCloud refused the change"),
        (requests.ConnectionError("SECRET"), "iCloud could not be reached"),
    ],
)
def test_a_failed_write_stores_nothing_and_says_nothing(hub, cloud, caplog, fail, detail):
    cloud.add(ics(vevent(summary="SECRET title")))
    before = hub.sync()
    cloud.fail = fail
    refused(hub.client.post(EVENTS, json=body(title="SECRET")), 502, detail)
    refused(hub.client.delete(f"{EVENTS}/{before[0]['key']}"), 502, detail)
    assert hub.events() == before
    assert "SECRET" not in caplog.text and "icloud.com" not in caplog.text


def test_a_refused_sign_in_stops_further_tries(hub, cloud):
    cloud.add(ics(vevent()))
    event = hub.sync()[0]
    hub.calendar._refusals = 1
    cloud.seen.clear()
    refused(hub.client.delete(f"{EVENTS}/{event['key']}"), 502, "iCloud refused the sign-in")
    assert cloud.seen == []


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example/a.ics",
        "http://p01-caldav.icloud.com/a.ics",
        "https://user@p01-caldav.icloud.com/a.ics",
        "https://p01-caldav.icloud.com/123/calendars/home/",
    ],
)
def test_writes_go_only_to_an_event_in_icloud(cloud, url):
    send = icloud_send(USER, PASSWORD)
    with pytest.raises(ValueError):
        send("DELETE", url, {"If-Match": '"1"'}, None)
    assert cloud.seen == []


@pytest.mark.parametrize(
    ("method", "headers"),
    [("PUT", {}), ("DELETE", {}), ("DELETE", {"If-Match": "*"}), ("POST", {"If-Match": '"1"'})],
)
def test_no_blind_write(cloud, method, headers):
    with pytest.raises(ValueError):
        calendar_module._AppleWrite().request(
            method, "https://caldav.icloud.com/a.ics", headers=headers
        )
    assert cloud.seen == []


def test_a_stored_foreign_url_is_refused_without_a_request(hub, cloud):
    cloud.add(ics(vevent()))
    event = hub.sync()[0]
    with hub.calendar._db:
        hub.calendar._db.execute("UPDATE events SET href = 'https://evil.example/a.ics'")
    cloud.seen.clear()
    response = hub.client.delete(f"{EVENTS}/{event['key']}")
    refused(response, 502, "iCloud could not be reached")
    assert cloud.seen == []


def test_not_configured(tmp_path):
    client = dashboard(HubCore.build(settings(tmp_path), HashEmbedder()))
    for response in (
        client.post(EVENTS, json=body()),
        client.put(f"{EVENTS}/x", json=body()),
        client.delete(f"{EVENTS}/x"),
        client.get("/app/v1/calendar/calendars"),
    ):
        refused(response, 503, "not configured")
    assert client.get(PROPOSALS).json() == []


# -- a sync that overlaps a write


@pytest.mark.parametrize("change", ["create", "delete"])
def test_a_sync_that_began_before_a_write_does_not_undo_it(hub, cloud, change):
    cloud.add(ics(vevent(summary="old")))
    (old,) = hub.sync()

    def write():
        if change == "create":
            assert hub.client.post(EVENTS, json=body(title="new")).status_code == 201
        else:
            assert hub.client.delete(f"{EVENTS}/{old['key']}").status_code == 204

    cloud.during_report = write  # after the server has answered with the old state
    hub.sync()
    expected = ["old", "new"] if change == "create" else []
    assert [e["title"] for e in hub.events()] == expected
    assert [e["title"] for e in hub.sync()] == expected


def test_an_older_database_is_migrated_and_keeps_the_choices(tmp_path, cloud):
    path = tmp_path / "data" / "calendar.sqlite"
    path.parent.mkdir()
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE events(key TEXT PRIMARY KEY, uid TEXT, source TEXT, calendar TEXT, "
        'title TEXT, location TEXT, start TEXT, "end" TEXT, starts REAL, ends REAL, '
        "all_day INTEGER);"
        "CREATE TABLE overrides(uid TEXT PRIMARY KEY, category TEXT, notify INTEGER);"
        "CREATE TABLE completed(key TEXT PRIMARY KEY);"
        "INSERT INTO events VALUES ('k','a','/123/calendars/home/','Events','Lunch','',"
        "'2026-12-03T14:00:00+08:00','2026-12-03T14:00:00+08:00',0,0,0);"
        "INSERT INTO overrides VALUES ('a','deadline',0);"
    )
    db.commit()
    db.close()
    hub = Hub(tmp_path, cloud)
    (event,) = hub.events()
    assert (event["editable"], event["category"]) == (False, "deadline")
    cloud.add(ics(vevent()))
    (event,) = hub.sync()
    assert (event["editable"], event["category"], event["notify"]) == (True, "deadline", False)


# -- proposals


def agent(core):
    return TestClient(
        create_app(core, "t"),
        client=("127.0.0.1", 50000),
        headers={"Authorization": "Bearer t"},
    )


def propose(core, *events, source="otto"):
    payload = {"events": list(events), "source": source}
    return agent(core).post("/vault/v1/calendar/proposals", json=payload)


def test_a_proposal_waits_and_is_one_however_often_sent(hub, cloud):
    cloud.add(ics(vevent(summary="Essay")))
    hub.sync()
    first = propose(hub.core, body(), body(title="essay", start="2026-12-03T14:00")).json()
    same_one = body(start="2026-12-04T10:00:00+08:00", calendar="events")
    again = propose(hub.core, same_one, source="other").json()
    assert first["duplicates"] == ["essay"] and "approve" in first["message"]
    assert again["staged"] == first["staged"][:1]
    listed = hub.new().proposals.pending()  # kept across a restart
    assert [(p["title"], p["duplicate"], p["calendar"], p["source"]) for p in listed] == [
        ("Dentist", False, "Events", "otto"),
        ("essay", True, "Events", "otto"),
    ]
    assert hub.client.get(PROPOSALS).json() == listed
    assert cloud.writes == [] and len(hub.events()) == 1


def test_the_queue_is_bounded(hub, cloud):
    def many(first, count):
        return [body(title=f"e{n}") for n in range(first, first + count)]

    assert propose(hub.core, *many(0, 101)).status_code == 422
    assert propose(hub.core, *many(0, 100)).status_code == 200
    assert propose(hub.core, *many(100, 100)).status_code == 200
    assert propose(hub.core, *many(200, 1)).status_code == 429
    assert len(hub.client.get(PROPOSALS).json()) == 200


def test_accept_and_dismiss(hub, cloud):
    hub.sync()
    one, two = propose(hub.core, body(), body(title="two")).json()["staged"]
    edited = body(title="Dentist, moved", start="2026-12-07T09:00")
    response = hub.client.post(f"{PROPOSALS}/{one}/accept", json=edited)
    assert response.status_code == 201 and response.json()["title"] == "Dentist, moved"
    assert hub.client.delete(f"{PROPOSALS}/{two}").status_code == 204
    assert hub.client.get(PROPOSALS).json() == []
    refused(hub.client.post(f"{PROPOSALS}/{one}/accept"), 404, "no such proposal")
    refused(hub.client.delete(f"{PROPOSALS}/{two}"), 404, "no such proposal")


def test_an_edit_survives_a_lost_answer(hub, cloud):
    hub.sync()
    (proposal,) = propose(hub.core, body()).json()["staged"]
    url = f"{PROPOSALS}/{proposal}/accept"
    cloud.lose = True
    assert hub.client.post(url).status_code == 502
    response = hub.client.post(url, json=body(title="Dentist, later", start="2026-12-04T11:00"))
    assert response.status_code == 201 and response.json()["title"] == "Dentist, later"
    ((_, text),) = cloud.objects.values()
    assert "SUMMARY:Dentist\\, later" in text and "DTSTART:20261204T030000Z" in text


@pytest.mark.parametrize("lost", [False, True])
def test_a_failed_accept_keeps_the_proposal_and_a_retry_makes_one_event(hub, cloud, lost):
    hub.sync()
    (proposal,) = propose(hub.core, body()).json()["staged"]
    cloud.lose, cloud.fail = lost, None if lost else 500
    assert hub.client.post(f"{PROPOSALS}/{proposal}/accept").status_code == 502
    assert [p["id"] for p in hub.client.get(PROPOSALS).json()] == [proposal]
    assert hub.events() == []
    cloud.fail = None
    assert hub.client.post(f"{PROPOSALS}/{proposal}/accept").status_code == 201
    assert len(cloud.objects) == 1 and len(hub.events()) == 1


def call(core, **arguments):
    async def run():
        async with Client(build_mcp(core)) as client:
            return await client.call_tool("propose_calendar_events", arguments)

    return asyncio.run(run())


def test_an_agent_proposes_over_mcp_and_is_told_what_is_wrong(hub, cloud):
    hub.sync()
    result = call(hub.core, events=[body(end="")], source="otto")
    assert not result.is_error and len(result.structured_content["staged"]) == 1
    assert cloud.writes == []
    wrong = call(hub.core, events=[body(start="SECRET")], source="otto")
    text = json.dumps([part.text for part in wrong.content])
    assert wrong.is_error and "2026-12-31T14:00" in text and "SECRET" not in text


def test_agents_cannot_change_the_calendar(hub):
    client = agent(hub.core)
    for method, url in (
        ("POST", "/vault/v1/calendar/events"),
        ("PUT", "/vault/v1/calendar/events/x"),
        ("DELETE", "/vault/v1/calendar/events/x"),
        ("POST", "/app/v1/calendar/events"),
    ):
        assert client.request(method, url, json=body()).status_code in (404, 405)
