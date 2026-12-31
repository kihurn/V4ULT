"""Organise with the hosted model: what leaves the machine, and what happens when it fails.

A fake server on localhost stands in for the hosted API. Every name and number here is made up.
"""

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from v4ult_hub import organise, plan
from v4ult_hub.cloud import CloudPlanner, Hider
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import cloud_for, create_dashboard_app
from v4ult_hub.embed import HashEmbedder

KEY = "test-key-not-real"
OWNER = "owner@example.com"

NOTE = """network lecture notes

the router sends the packet on
a switch learns mac addresses
"""


def sec(id_, heading, from_=None):
    return {"id": id_, "heading": heading, "from": from_}


def plan_for(user: str, heading: str = "Forwarding") -> dict:
    """Every line of the message under one heading."""
    ids = [row.split("|")[0] for row in user.split("\n") if row.startswith("b")]
    return {
        "sections": [sec("s1", heading)],
        "blocks": [{"id": i, "section": "s1", "parent": None, "task": False} for i in ids],
    }


def reply(content: object, finish: str = "stop") -> bytes:
    text = content if isinstance(content, str) else json.dumps(content)
    return json.dumps(
        {"choices": [{"finish_reason": finish, "message": {"content": text}}]}
    ).encode()


class Server:
    def __init__(self):
        self.bodies: list[bytes] = []
        self.headers: list[str] = []
        self.status, self.raw, self.delay, self.heading = 200, None, 0.0, "Forwarding"
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                fake.bodies.append(body)
                fake.headers.append(self.headers.get("Authorization"))
                time.sleep(fake.delay)
                user = json.loads(body)["messages"][1]["content"]
                answer = fake.raw if fake.raw is not None else reply(plan_for(user, fake.heading))
                self.send_response(fake.status)
                if fake.status == 302:
                    self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.handle_error = lambda *args: None  # the timeout test hangs up early
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    @property
    def sent(self) -> str:
        return b"\n".join(self.bodies).decode()


@pytest.fixture
def server():
    fake = Server()
    yield fake
    fake.httpd.shutdown()
    fake.httpd.server_close()


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "people").mkdir(parents=True)
    (root / "me").mkdir()
    (root / "people" / "Zorblat Quenby.md").write_text(
        "---\naliases: [Zee-Q, Professor Vimbly]\n---\n", encoding="utf-8"
    )
    (root / "me" / "me.md").write_text(
        "- My name is Fenwick Adder.\n"
        "- My full name is Fenwick Obadiah Adder.\n"
        "- My GitHub username is fakefen99.\n"
        "- I live at No. 7, Jalan Pretend 3, Taman Nowhere, 00000 Faketown.\n",
        encoding="utf-8",
    )
    return root


def settings(tmp_path, vault, **more):
    return HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t", **more)


class Local:
    """The local model: the same plan, under a heading that says who made it."""

    def __init__(self):
        self.asked: list[str] = []
        self.budgets: list[float] = []

    def deadline(self, budget_s: float = 150.0) -> float:
        self.budgets.append(budget_s)
        return float("inf")

    def ask_json(self, version, system, user, schema, *, num_ctx, num_predict, deadline):
        self.asked.append(user)
        return plan_for(user, "Local heading")


def client(tmp_path, vault, server, local=None, **more):
    s = settings(tmp_path, vault, cloud_key=KEY, cloud_url=server.url, **more)
    app = FastAPI()
    app.include_router(
        organise.organise_router(
            APIRoute, local or Local(), mode="plan", cloud=cloud_for(s), cloud_budget_s=5
        )
    )
    return TestClient(app)


def post(api, text=NOTE, path="Study/net.md", route="/organise"):
    answer = api.post(route, json={"path": path, "text": text})
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.mark.parametrize("key", [None, "", "  "])
def test_no_key_means_no_cloud(tmp_path, vault, key):
    assert cloud_for(settings(tmp_path, vault, cloud_key=key)) is None


@pytest.mark.parametrize("route", ["/organise", "/organise/body"])
def test_a_study_note_uses_the_cloud(tmp_path, vault, server, route):
    local = Local()
    out = post(client(tmp_path, vault, server, local), route=route)
    assert (out["engine"], out["planned"], local.asked) == ("nvidia", True, [])
    assert "## Forwarding" in out["text"]
    assert server.headers == [f"Bearer {KEY}"]
    body = json.loads(server.bodies[0])
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["json_schema"]["strict"] is True
    assert (body["stream"], body["temperature"], body["seed"]) == (False, 0, 1)


@pytest.mark.parametrize(
    "path",
    [
        "people/x.md",
        "me/me.md",
        "events/x.md",
        "a new folder/x.md",
        "Study/../people/x.md",
        "people/Study/x.md",
        "Notes/Me.md",
        "Notes/zorblat ideas.md",
        "projects/Dinner with Vimbly.md",
        "study/x.md",
        "Study",
        "Study-old/x.md",
        "/Study/x.md",
        "Study\\x.md",
        "",
    ],
)
def test_other_notes_never_reach_the_cloud(tmp_path, vault, server, path):
    out = post(client(tmp_path, vault, server), path=path)
    assert (out["engine"], out["private"], server.bodies) == ("local", True, [])


@pytest.mark.parametrize("path", ["Notes/net.md", "projects/Meow.md", "Tasks/a/b.md"])
def test_notes_that_are_not_about_people_use_the_cloud(tmp_path, vault, server, path):
    out = post(client(tmp_path, vault, server), path=path)
    assert (out["engine"], out["private"]) == ("nvidia", False)


@pytest.mark.parametrize(
    "head", ["private: true", "private: yes", "Private: x\nprivate: 'true'", "private: true\n: ["]
)
def test_a_note_marked_private_stays_here(tmp_path, vault, server, head):
    (vault / "Notes").mkdir()
    (vault / "Notes/net.md").write_text(f"---\n{head}\n---\n{NOTE}", encoding="utf-8")
    # The editor sends the body alone: the mark is in the saved note.
    out = post(client(tmp_path, vault, server), path="Notes/net.md", route="/organise/body")
    assert (out["private"], server.bodies) == (True, [])
    (vault / "Notes/net.md").write_bytes(b"\xff\xfe")
    assert post(client(tmp_path, vault, server), path="Notes/net.md")["private"]
    new = f"---\n{head}\n---\n{NOTE}"  # not saved yet
    assert post(client(tmp_path, vault, server), text=new, path="Notes/new.md")["private"]
    assert server.bodies == []


def test_a_link_out_of_an_open_folder_is_private(tmp_path, vault):
    (vault / "Notes").mkdir()
    try:
        (vault / "Notes/x.md").symlink_to(vault / "me/me.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted")
    assert not Hider(vault).allows("Notes/x.md")


PRIVATE = {
    "a person from people/": ("Zorblat Quenby said so", ["Zorblat", "Quenby"]),
    "one word of a name": ("ask QUENBY about it", ["QUENBY"]),
    "an alias": ("Vimbly and Zee-Q agreed", ["Vimbly", "Zee-Q"]),
    "the user's names": ("Fenwick wrote it, Obadiah too", ["Fenwick", "Obadiah"]),
    "the user's account": ("push to fakefen99 later", ["fakefen99"]),
    "the user's address": ("parcel to taman nowhere please", ["taman nowhere"]),
    "an email": ("mail someone.else@example.test today", ["someone.else", "example.test"]),
    "a mobile number": ("ring +60 12-345 6789 now", ["345 6789"]),
    "a landline": ("ring (012) 345-6789 now", ["345-6789"]),
    "a dotted number": ("ring 012.345.6789 now", ["345.6789"]),
    "an IC number": ("IC 900101-14-5678 attached", ["900101", "5678"]),
    "an IC without dashes": ("IC 900101145678 attached", ["900101145678"]),
    "a card number": ("card 4000 1111 2222 3333 expires", ["1111 2222"]),
    "a password": ("password: correct horse battery", ["correct horse", "battery"]),
    "a password with is": ("the wifi password is hunter2zz.", ["hunter2zz"]),
    "an underscored secret": ("DB_PASSWORD=sw0rdfish", ["sw0rdfish"]),
    "a password with is and a colon": ("The password is: hunter9zz", ["hunter9zz"]),
    "a password after a dash": ("password - hunter7zz", ["hunter7zz"]),
    "a street number without a comma": ("at No 4471 Jalan Invented", ["4471"]),
    "a password away from its word": ("password keeper, Zorblat@4471 it is", ["Zorblat", "4471"]),
    "a password with no word for it": ("wifi then hunter#22", ["hunter", "22"]),
    "a PIN": ("PIN: 4821", ["4821"]),
    "an api key": ("API key = zzzz-yyyy", ["zzzz-yyyy"]),
    "a long token": ("use a1b2c3d4e5f6g7h8i9j0k1l2 here", ["a1b2c3d4e5f6"]),
    "a known prefix": ("nvapi-FAKEfake and ghp_fakeFAKE", ["nvapi-FAKE", "ghp_fake"]),
    "a login in a URL": ("see ftp://bob:letmein@host/x", ["letmein"]),
    "a labelled name": ("**Lecturer:** Dr Imaginary Person", ["Imaginary"]),
    "a labelled name, bold outside": ("**Tutor**: Madeup Tutorson", ["Madeup"]),
    "a table label": ("| Student name | Nobody Atall |", ["Nobody", "Atall"]),
    "a labelled id": ("Student ID - XY12345", ["XY12345"]),
    "a street": ("meet at No. 12, Jalan Invented 5/1, later", ["Invented"]),
    "a lorong": ("Lorong Fiction 2 is closed", ["Fiction"]),
    "an english street": ("moved to 42, Imaginary Gardens Road today", ["Imaginary Gardens"]),
}


@pytest.mark.parametrize("line,gone", PRIVATE.values(), ids=PRIVATE.keys())
def test_private_details_never_leave(tmp_path, vault, server, line, gone):
    text = f"{line}\n\nthe router sends the packet on\n{line}\na switch learns mac addresses\n"
    out = post(client(tmp_path, vault, server), text=text)
    assert len(server.bodies) == 1
    for secret in gone:
        assert secret.casefold() not in server.sent.casefold()
    if not any(unit.kind == "kept" for unit in organise._units(text.split("\n"))):
        assert re_placeholder(server.sent)  # such a line is otherwise not sent at all
    assert out["engine"] == "nvidia"
    assert gone[0] in out["text"]  # the note itself keeps its words
    assert not re_placeholder(out["text"])
    cache = (tmp_path / "data" / "format" / "cloud-plans.json").read_text(encoding="utf-8")
    for secret in gone:
        assert secret.casefold() not in cache.casefold()


def re_placeholder(text):
    return [
        k for k in ("person", "email", "phone", "number", "address", "secret") if f"[{k} " in text
    ]


@pytest.mark.parametrize("line,gone", PRIVATE.values(), ids=PRIVATE.keys())
def test_the_client_hides_by_itself(tmp_path, vault, server, line, gone):
    planner = CloudPlanner(server.url, KEY, "m", Hider(vault), tmp_path / "data")
    planner.ask_json(
        "v",
        "s",
        f"TITLE: x\nLINES:\nb1| {line}\nb2| ok",
        {},
        num_ctx=1,
        num_predict=9,
        deadline=planner.deadline(5),
    )
    sent = json.loads(server.bodies[0])["messages"][1]["content"]
    for secret in gone:
        assert secret.casefold() not in sent.casefold()
    assert [row[:3] for row in sent.split("\n")[2:]] == ["b1|", "b2|"]


@pytest.mark.parametrize(
    "line",
    [
        "host 192.168.100.200 255.255.255.0 gateway 10.0.0.1/24",
        "due 2026-12-31 or 31-12-2026, taught 2025-2026",
        "vlan 10 port 8080 took 3000 ms in 2026",
        "fe80::1 and 00:1A:2B:3C:4D:5E",
    ],
)
def test_ordinary_numbers_survive(vault, line):
    assert Hider(vault).hide(line) == line


def test_hiding_is_stable_and_reversible(vault):
    hider = Hider(vault)
    text = "Name: Some Body\nZorblat 012-3456789 Zorblat, Some Body again, password: [x] y"
    once = hider.hide(text)
    assert once.count("[person 2]") == 2 and once.count("[person 1]") >= 1
    assert "Some Body" not in once
    assert hider.hide(once) == once
    assert hider.restore(once) == text


def test_a_name_labelled_late_is_hidden_on_earlier_lines(tmp_path, vault, server):
    text = "Grumbold Fakeman spoke first\nthe router sends the packet on\nName: Grumbold Fakeman\n"
    post(client(tmp_path, vault, server), text=text)
    assert server.bodies and "Grumbold" not in server.sent


@pytest.mark.parametrize("value", ["+60 12-345 6789", "straddle.person@example.test"])
def test_a_value_across_the_line_cut_is_hidden_whole(tmp_path, vault, server, value):
    filler = ("word " * 60)[: plan._LINE_CHARS - 6]
    text = f"{filler}{value} end\na switch learns mac addresses\n"
    out = post(client(tmp_path, vault, server), text=text)
    assert out["engine"] == "nvidia" and value in out["text"]
    for part in (value[:5], "straddle", "345"):
        assert part not in server.sent


def test_placeholders_in_a_heading_are_restored(tmp_path, vault, server):
    server.heading = "Ask [person 1]"
    planner = CloudPlanner(server.url, KEY, "m", Hider(vault), tmp_path / "data")
    for _ in range(2):  # the second time from the cache
        found = planner.ask_json(
            "v", "s", "b1| Zorblat", {}, num_ctx=1, num_predict=9, deadline=planner.deadline(5)
        )
        assert found["sections"][0]["heading"] == "Ask Zorblat"
    assert len(server.bodies) == 1


@pytest.mark.parametrize("heading", ["About [person 9]", "About Person 1", "[secret 4]"])
def test_a_heading_with_a_leftover_placeholder_goes_to_the_local_model(
    tmp_path, vault, server, heading
):
    server.heading = heading
    out = post(client(tmp_path, vault, server), text=NOTE + "Zorblat agreed\n")
    assert out["engine"] == "local" and "## Local heading" in out["text"]
    assert "person" not in out["text"].casefold()


BROKEN = {
    "limit": {"status": 429},
    "payment": {"status": 402},
    "redirect": {"status": 302},
    "not json": {"raw": b"<html>"},
    "no choices": {"raw": b'{"choices": []}'},
    "content not json": {"raw": reply("sorry")},
    "content not an object": {"raw": reply("[1]")},
    "truncated": {"raw": reply({"sections": [], "blocks": []}, "length")},
    "a plan that loses lines": {"raw": reply({"sections": [sec("s1", "X")], "blocks": []})},
}


@pytest.mark.parametrize("broken", BROKEN.values(), ids=BROKEN.keys())
def test_a_failed_cloud_plan_falls_back_to_the_local_model(tmp_path, vault, server, broken):
    vars(server).update(broken)
    out = post(client(tmp_path, vault, server))
    assert (out["engine"], out["planned"]) == ("local", True)
    assert len(server.bodies) == 1  # no retry, no redirect followed


def test_a_cloud_plan_that_breaks_the_lock_goes_to_the_local_model(
    tmp_path, vault, server, monkeypatch
):
    real, calls = organise.lock_problem, []

    def lock(before, after, headings=frozenset()):
        calls.append(after)
        return "broken" if len(calls) == 1 else real(before, after, headings)

    monkeypatch.setattr(organise, "lock_problem", lock)
    out = post(client(tmp_path, vault, server))
    assert (out["engine"], len(server.bodies)) == ("local", 1)


def test_a_timeout_falls_back_and_the_local_budget_is_what_is_left(tmp_path, vault, server):
    server.delay = 2.0
    local = Local()
    s = settings(tmp_path, vault, cloud_key=KEY, cloud_url=server.url)
    out = organise.organise_text(
        NOTE, local, mode="plan", cloud=cloud_for(s)(), cloud_budget_s=1.5, budget_s=170
    )
    assert out.engine == "local"
    assert 160 < local.budgets[0] < 169


def test_without_a_local_model_the_rules_are_next(tmp_path, vault, server):
    server.status = 500
    s = settings(tmp_path, vault, cloud_key=KEY, cloud_url=server.url)
    out = organise.organise_text(NOTE, None, mode="plan", cloud=cloud_for(s)())
    assert (out.engine, out.planned) == ("rules", False)


def test_unreadable_names_mean_no_request(tmp_path, vault, server):
    (vault / "people" / "broken.md").write_bytes(b"\xff\xfe\x00bad")
    out = post(client(tmp_path, vault, server))
    assert (out["engine"], server.bodies) == ("local", [])


@pytest.mark.parametrize(
    "line", ["#" * 200, "-*#" * 2000, "password: " + "*" * 20000, "a." * 20000, "- " * 2000]
)
def test_a_banner_line_does_not_stall_the_hider(vault, line):
    hider, started = Hider(vault), time.monotonic()
    hider.hide(line)
    assert time.monotonic() - started < 5


@pytest.mark.parametrize("front", ["---\naliases: [Zee-Q\n---\n", "---\naliases: [Zee-Q]\n"])
def test_broken_frontmatter_means_no_request(tmp_path, vault, server, front):
    (vault / "people" / "Broken.md").write_text(front, encoding="utf-8")
    out = post(client(tmp_path, vault, server))
    assert (out["engine"], server.bodies) == ("local", [])


@pytest.mark.parametrize("line", ["[phone 0123456789]", "[number 900101145678]"])
def test_a_note_cannot_fake_a_placeholder(tmp_path, vault, server, line):
    planner = CloudPlanner(server.url, KEY, "m", Hider(vault), tmp_path / "data")
    planner.ask_json(
        "v", "s", f"b1| {line}", {}, num_ctx=1, num_predict=9, deadline=planner.deadline(5)
    )
    assert line.split()[1][:-1] not in server.sent


def app_for(tmp_path, vault, server, **more):
    s = settings(tmp_path, vault, cloud_key=KEY, cloud_url=server.url, format_model="", **more)
    core = HubCore.build(s, HashEmbedder())
    app = create_dashboard_app(core, OWNER, None)
    return core, TestClient(
        app, client=("127.0.0.1", 50000), headers={"Tailscale-User-Login": OWNER}
    )


def test_the_dashboard_app_wires_the_cloud_in(tmp_path, vault, server):
    # With a key the desktop's model is not made at all.
    core, api = app_for(tmp_path, vault, server, organise_model="big", organise_url="http://x")
    assert (core.organiser, core.asker) == (None, None)
    out = post(api, path="people/net.md", route="/app/v1/organise")
    assert (out["engine"], out["private"], server.bodies) == ("rules", True, [])
    assert post(api, route="/app/v1/organise")["engine"] == "nvidia"
    assert len(server.bodies) == 1


def test_ask_sends_only_open_notes_and_names_the_others(tmp_path, vault, server):
    core, api = app_for(tmp_path, vault, server)
    files = {
        "README.md": "oolong tea: how this vault works\n",
        "Notes/Tea.md": "oolong tea is what Zorblat likes, ring 012-345 6789\n",
        "people/Zorblat Quenby.md": "- oolong tea secret-fact\n",
        "Notes/Mine.md": "---\nprivate: true\n---\noolong tea hidden-fact\n",
    }
    for rel, text in files.items():
        (vault / rel).parent.mkdir(exist_ok=True)
        (vault / rel).write_text(text, encoding="utf-8")
    core.indexer.sync()

    def ask(question):
        return api.post("/app/v1/ask", json={"question": question}).json()

    server.raw = reply({"answer": "[person 1], person 1 and person 44 like it.", "sources": [0]})
    got = ask("does Zorblat like oolong tea")
    assert (got["used_model"], got["engine"]) == (True, "nvidia")
    assert got["sources"] == ["Notes/Tea.md"]
    assert set(got["private"]) == {"people/Zorblat Quenby.md", "Notes/Mine.md"}
    assert "oolong tea is what" in server.sent
    for secret in ("Zorblat", "345 6789", "secret-fact", "hidden-fact"):
        assert secret not in server.sent
    assert got["text"] == "Zorblat, Zorblat and person 44 like it."

    (vault / "Notes/Tea.md").unlink()
    core.indexer.sync()
    sent = len(server.bodies)
    got = ask("oolong tea")
    assert (got["used_model"], got["sources"], len(server.bodies)) == (False, [], sent)
    assert got["private"] and "never sent" in got["text"]


def test_private_notes_do_not_crowd_out_the_ones_that_may_be_sent(tmp_path, vault, server):
    core, api = app_for(tmp_path, vault, server)
    (vault / "preferences").mkdir()
    (vault / "Notes").mkdir()
    for i in range(9):
        (vault / f"preferences/p{i}.md").write_text("oolong tea oolong tea\n", encoding="utf-8")
    (vault / "Notes/Day.md").write_text("bought " * 60 + "oolong tea\n", encoding="utf-8")
    core.indexer.sync()
    server.raw = reply({"answer": "Yes.", "sources": [0]})
    got = api.post("/app/v1/ask", json={"question": "oolong tea"}).json()
    assert (got["used_model"], got["sources"]) == (True, ["Notes/Day.md"])
    assert 0 < len(got["private"]) <= 5


def test_ask_without_nvidia_lists_the_notes(tmp_path, vault, server):
    core, api = app_for(tmp_path, vault, server)
    (vault / "Notes").mkdir()
    (vault / "Notes/Tea.md").write_text("oolong tea\n", encoding="utf-8")
    core.indexer.sync()
    server.status = 503
    got = api.post("/app/v1/ask", json={"question": "oolong tea"}).json()
    assert (got["used_model"], got["engine"], got["sources"]) == (False, None, ["Notes/Tea.md"])


RAW = (
    "# Net\n\nWhat the router of Zorblat does\n- packets move, ring 012-345 6789\n- it learns\n"
    "\nVolume, how much data there is\nmore\n"
)


def test_clean_up_asks_the_cloud_with_details_hidden(tmp_path, vault, server):
    _, api = app_for(tmp_path, vault, server)

    def clean(path):
        return api.post("/app/v1/format", json={"path": path, "text": RAW}).json()

    server.raw = reply({"answers": ["heading"]})
    assert clean("people/net.md")["engine"] == "rules" and server.bodies == []
    clean("Notes/net.md")
    assert "how much data" in server.sent
    assert "Zorblat" not in server.sent and "345 6789" not in server.sent
    server.status = 503
    assert clean("Notes/other.md")["changes"] is not None


def test_nothing_private_is_logged(tmp_path, vault, server, caplog):
    caplog.set_level(logging.DEBUG)
    text = NOTE + "Zorblat uses password: hunter2zz\n"
    for broken in ({}, {"status": 429}, {"status": 200, "raw": b"nope"}):
        vars(server).update(broken)
        post(client(tmp_path, vault, server), text=text + f"case {len(server.bodies)}\n")
    s = settings(tmp_path, vault, cloud_key="bad\nkey-secret", cloud_url=server.url)
    organise.organise_text(NOTE + "other\n", Local(), mode="plan", cloud=cloud_for(s)())
    server.raw, server.heading = None, "Zorblat left early"  # repeats a line: the lock fails
    post(client(tmp_path, vault, server), text=text + "Zorblat left early today ok then now so\n")
    for secret in (KEY, "key-secret", "Zorblat", "hunter2zz", "[person", "router sends"):
        assert secret not in caplog.text


@pytest.mark.parametrize(
    "label", ["Group members", "Lecturer name", "Tutor's name", "Full name", "Members"]
)
def test_one_part_of_a_labelled_name_is_hidden_wherever_it_stands(tmp_path, label):
    text = f"Zorblax did the slides\n{label}: Quill Zorblax, Vim Tandoor\nask Tandoor or Quill\n"
    hider = Hider(tmp_path)
    hidden = hider.hide(text)
    assert not any(name in hidden for name in ("Zorblax", "Quill", "Vim", "Tandoor"))
    assert hider.restore(hidden) == text
