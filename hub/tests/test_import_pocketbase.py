"""The PocketBase import. Every record here is made up: the repo is public."""

import importlib.util
import json
import re
import sys
import time
from datetime import timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from va_contracts.hub import NoteType

from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.writer import entity_note_path

SCRIPT = Path(__file__).parents[1] / "scripts" / "import_pocketbase.py"
TOKEN = "test-token-123"
SOURCE = "pocketbase-import"


@pytest.fixture(scope="module")
def pb():
    spec = importlib.util.spec_from_file_location("import_pocketbase", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["import_pocketbase"] = module
    spec.loader.exec_module(module)
    return module


class Hub:
    def __init__(self, root):
        self.vault = root / "vault"
        settings = HubSettings(vault_path=self.vault, data_dir=root / "data", token=TOKEN)
        self.now = time.time()
        self.core = HubCore.build(settings, HashEmbedder(), clock=lambda: self.now)
        self.core.indexer.sync()
        self.now += 60
        self.client = TestClient(create_app(self.core, TOKEN), client=("127.0.0.1", 50000))

    def read(self, path):
        return self.core.documents.read(path)

    def files(self):
        return {
            p.relative_to(self.vault).as_posix(): p.read_bytes()
            for p in self.vault.rglob("*")
            if p.is_file()
        }


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


def record(rid, title, created="2026-01-01 12:00:00.000Z", **fields):
    return {"id": rid, "title": title, "created": created, **fields}


def export(root, **collections):
    directory = root / "export"
    directory.mkdir(exist_ok=True)
    for name, records in collections.items():
        (directory / f"{name}.json").write_text(json.dumps(records), encoding="utf-8")
    return directory


def run(pb, hub, tmp_path, token=TOKEN, **collections):
    entries = pb.plan(pb.load(export(tmp_path, **collections))[0])
    return pb.send(hub.client, token, entries)


def outcomes(results):
    return [(r.entry.record_id, r.status) for r in results]


# ---------------------------------------------------------------- mapping


def test_maps_task_done_to_checked(pb, hub, tmp_path):
    tasks = [
        record("t1", "Pay rent", status="done", due_date="2026-02-03 00:00:00.000Z"),
        record("t2", "Call Mom", status="doing", due_date=""),
    ]
    results = run(pb, hub, tmp_path, tasks=tasks)
    assert outcomes(results) == [("t1", "imported"), ("t2", "imported")]

    done = hub.read("Tasks/Pay rent.md")
    assert [(i.text, i.done) for i in done.items] == [("Pay rent", True)]
    assert done.frontmatter["type"] == "task"
    assert done.frontmatter["source"] == SOURCE
    assert str(done.frontmatter["due"]) == "2026-02-03"
    assert done.frontmatter["status"] == "done"
    assert done.frontmatter["pocketbase_id"] == "t1"
    assert done.frontmatter["pocketbase_created"] == "2026-01-01 12:00:00.000Z"

    open_task = hub.read("Tasks/Call Mom.md")
    assert [(i.text, i.done) for i in open_task.items] == [("Call Mom", False)]
    assert open_task.frontmatter["status"] == "doing"
    assert "due" not in open_task.frontmatter


def test_maps_checklist_and_link_items(pb, hub, tmp_path):
    items = [
        record(
            "i1",
            "Packing",
            kind="checklist",
            content="For the trip",
            tags="travel, home ,,travel",
            data={
                "checklist": [
                    {"text": "passport", "done": True},
                    {"text": "charger\nand cable", "done": False},
                    {"text": "  ", "done": False},
                ]
            },
        ),
        record(
            "i2",
            "Bank",
            kind="link",
            content="Keep a<b and <T> as typed",
            data={
                "url": "https://example.com/a",
                "fields": [{"key": "Branch", "value": "Cheras"}, {"key": "", "value": ""}],
            },
        ),
    ]
    results = run(pb, hub, tmp_path, items=items)
    assert [r.status for r in results] == ["imported", "imported"]

    packing = hub.read("Lists/Packing.md")
    assert [(i.text, i.done) for i in packing.items] == [
        ("passport", True),
        ("charger and cable", False),
    ]
    assert "For the trip" in packing.body
    assert packing.frontmatter["type"] == "list"
    assert packing.frontmatter["tags"] == ["travel", "home"]

    bank = hub.read("Notes/Bank.md")
    assert "Keep a&lt;b and &lt;T> as typed" in bank.body  # text, never live HTML
    assert "https://example.com/a" in bank.body
    assert "- Branch: Cheras" in bank.body
    assert bank.frontmatter["type"] == "note"


def test_maps_event_item_to_memory_ops(pb, hub, tmp_path):
    event = record(
        "e1",
        "Kenduri",
        kind="event",
        starts_at="2026-03-05 12:00:00.000Z",
        content="Bring kuih\n\n- At Kampung Baru\n2. Wear batik\n",
        data={"fields": [], "checklist": [], "url": ""},
    )
    [entry] = pb.plan({"items": [event]})
    assert entry.kind == "event"
    ops = entry.request.ops
    assert {(op.op, op.type.value, op.entity, op.source) for op in ops} == {
        ("upsert", "event", "Kenduri", SOURCE)
    }
    assert [op.fact for op in ops] == [
        "Starts 2026-03-05",
        "Bring kuih",
        "At Kampung Baru",
        "Wear batik",
    ]
    assert pb.send(hub.client, TOKEN, [entry])[0].status == "merged"
    note = hub.read("Assistant/Memory/Events/Kenduri.md")
    assert "- Starts 2026-03-05\n- Bring kuih\n- At Kampung Baru\n- Wear batik\n" in note.body


def test_event_date_is_local_and_due_date_is_not_converted(pb):
    malaysia = timezone(timedelta(hours=8))
    # 07:00 on the 5th in Malaysia is stored as the evening of the 4th in UTC.
    assert pb.local_date("2026-03-04 23:00:00.000Z", malaysia) == "2026-03-05"
    [task] = pb.plan({"tasks": [record("t", "x", due_date="2026-03-05 00:00:00.000Z")]})
    assert task.request.frontmatter["due"] == "2026-03-05"


def test_unreadable_dates_are_kept_as_text(pb):
    [task] = pb.plan({"tasks": [record("t", "x", due_date="next week")]})
    assert task.request.frontmatter["due"] == "next week"
    [event] = pb.plan({"items": [record("e", "y", kind="event", starts_at="someday")]})
    assert [op.fact for op in event.request.ops] == ["Starts someday"]


def test_note_html_stripped(pb, hub, tmp_path):
    html = (
        '<h2>Plan</h2><p>Visit <a href="https://example.com/m">the market</a> &amp; eat.</p>\n'
        "<ul>\n  <li>nasi&nbsp;lemak</li>\n  <li><p>teh <strong>tarik</strong></p></li>\n</ul>"
        "<script>alert('x')</script><style>p{}</style><p>line<br>break</p><p>&lt;p&gt; stays</p>"
    )
    note = record("n1", "Weekend", content=html, tags="food,weekend")
    assert run(pb, hub, tmp_path, notes=[note])[0].status == "imported"
    saved = hub.read("Notes/Weekend.md")
    body = saved.body
    assert "Visit the market (https://example.com/m) & eat." in body
    assert "- nasi lemak\n" in body and "- teh tarik" in body
    assert "line\nbreak" in body
    assert "&lt;p> stays" in body  # an escaped tag stays text, never markup
    assert "alert" not in body and "p{}" not in body
    assert "<ul>" not in body and "<strong>" not in body and "\n\n\n" not in body
    assert saved.frontmatter["tags"] == ["food", "weekend"]


@pytest.mark.parametrize(
    "text",
    [
        "a < b and c > d",
        "List<String> and Vec<T>",
        "see <https://example.com>",
        "unfinished <div",
        "unfinished <!-- comment",
        "  indented\n    code",
    ],
)
def test_plain_text_in_a_note_survives(pb, text):
    assert pb.plain_text(text) == text.rstrip()


# ---------------------------------------------------------------- running


def sample():
    return {
        "tasks": [record("t1", "Groceries", status="todo")],
        "notes": [record("n1", "Ideas", content="<p>one</p>")],
        "items": [record("i1", "Trip", kind="event", starts_at="2026-03-05 12:00:00.000Z")],
    }


def test_dry_run_writes_nothing(pb, tmp_path, monkeypatch, capsys):
    def no_client(*args, **kwargs):
        raise AssertionError("a dry run must send nothing")

    monkeypatch.setattr(pb.httpx, "Client", no_client)
    directory = export(tmp_path, **sample())
    before = {p.name: p.read_bytes() for p in directory.iterdir()}
    args = ["--export", str(directory), "--url", "http://127.0.0.1:9", "--token", TOKEN]
    assert pb.main([*args, "--dry-run"]) == 0
    assert {p.name: p.read_bytes() for p in directory.iterdir()} == before
    out = capsys.readouterr().out
    for line in ("task: would import 1", "note: would import 1", "event: would import 1"):
        assert line in out
    with pytest.raises(AssertionError):  # the real run does connect
        pb.main(args)


def test_rerun_skips_existing(pb, hub, tmp_path):
    first = run(pb, hub, tmp_path, **sample())
    assert [r.status for r in first] == ["imported", "imported", "merged"]
    before = hub.files()
    hub.now += 60
    again = run(pb, hub, tmp_path, **sample())
    # An event is merged fact by fact: the hub reports a repeat as applied.
    assert outcomes(again) == [("t1", "skipped"), ("n1", "skipped"), ("i1", "merged")]
    assert hub.files() == before  # the Changelog included


def test_duplicate_titles_all_import(pb, hub, tmp_path):
    long = "x" * 150
    collections = {
        "tasks": [
            record("t2", "groceries", created="2026-01-02 12:00:00.000Z"),
            record("t1", "Groceries"),
            record("t3", "Groceries (2)", created="2026-01-03 12:00:00.000Z"),
            record("t4", long + "a"),
            record("t5", long + "b"),
        ],
        "notes": [record("n1", "Bank/Card")],
        "items": [
            record("i1", "bank-card", kind="information", created="2026-01-02 12:00:00.000Z")
        ],
    }
    results = run(pb, hub, tmp_path, **collections)
    assert [r.status for r in results] == ["imported"] * 7
    written = hub.files()
    paths = {r.entry.record_id: r.path for r in results}
    assert len({p.casefold() for p in paths.values()}) == 7
    assert paths["t1"] == "Tasks/Groceries.md"  # the oldest keeps the plain title
    assert paths["t2"] == "Tasks/groceries (2).md"
    assert paths["t3"] == "Tasks/Groceries (2) (2).md"
    assert paths["n1"] == "Notes/Bank-Card.md"
    assert paths["i1"] == "Notes/bank-card (2).md"
    assert paths["t5"].endswith(" (2).md")
    hub.now += 60
    assert [r.status for r in run(pb, hub, tmp_path, **collections)] == ["skipped"] * 7
    assert hub.files() == written


def test_bad_records_are_reported_and_the_rest_import(pb, hub, tmp_path, capsys):
    collections = {
        "tasks": [
            record("t1", ""),
            {"id": "t2"},
            "not a record",
            record("t3", "..."),
            record("t4", 7),
            record("t5", "Fine", status=None, due_date=None, created=None),
        ],
        "notes": [
            record("n1", "Empty", content=None, tags=None),
            record("n2", "Odd", content="<p><<b>></p></div><br/ ><img src='x.png' alt=cat>"),
            record("n3", "Number", content=5),
            record("n4", "Bad \ud800 text"),
        ],
        "items": [
            record("i1", "No kind"),
            record("i2", "Strange", kind="spaceship"),
            record("i3", "Null data", kind="checklist", data=None),
            record("i4", "Odd data", kind="checklist", data={"checklist": "milk"}),
            record("i5", "Odd row", kind="link", data={"fields": ["x"]}),
            record("i6", "Empty event", kind="event", starts_at="", content="\n \n"),
            record("i7", "Keyless", kind="checklist", data={"checklist": [{}, {"text": "milk"}]}),
        ],
    }
    results = run(pb, hub, tmp_path, **collections)
    status = {r.entry.record_id: r.status for r in results}
    assert {k for k, v in status.items() if v == "imported"} == {"t5", "n1", "n2", "i3", "i7"}
    assert {v for v in status.values()} == {"imported", "failed"}
    assert len(results) == 17
    assert "cat" in hub.read("Notes/Odd.md").body
    assert [i.text for i in hub.read("Lists/Keyless.md").items] == ["milk"]
    assert pb.report(results, dry_run=False) == 1
    out = capsys.readouterr().out
    out.encode("ascii")  # a Windows console must be able to print it
    assert "FAILED tasks t1: no title" in out
    assert "FAILED tasks #3: not a record" in out
    assert "task: imported 1, skipped 0, conflict 0, deferred 0, failed 5" in out


def test_a_repeat_of_the_same_record_is_skipped(pb, hub, tmp_path, capsys):
    run(pb, hub, tmp_path, tasks=[record("old", "Taxes")])
    results = run(pb, hub, tmp_path, tasks=[record("old", "Taxes")])
    assert pb.report(results, dry_run=False) == 0
    assert "SKIPPED tasks old 'Taxes': already imported" in capsys.readouterr().out


def test_another_record_with_a_taken_title_is_a_conflict(pb, hub, tmp_path, capsys):
    run(pb, hub, tmp_path, tasks=[record("old", "Taxes")])
    results = run(pb, hub, tmp_path, tasks=[record("new", "Taxes")])
    assert pb.report(results, dry_run=False) == 1
    out = capsys.readouterr().out
    assert "CONFLICT tasks new 'Taxes': not imported: another note holds this title" in out
    assert "task: imported 0, skipped 0, conflict 1, deferred 0, failed 0" in out


@pytest.mark.parametrize("name", ["Groceries.md", "groceries.md"])
def test_a_hand_written_note_is_a_conflict_and_stays(pb, hub, tmp_path, name):
    note = hub.vault / "Lists" / name
    note.parent.mkdir(exist_ok=True)
    note.write_bytes(b"- [ ] my own list\n")
    items = [record("i1", "Groceries", kind="checklist")]
    assert run(pb, hub, tmp_path, items=items)[0].status == "conflict"
    assert [p.name for p in note.parent.iterdir()] == [name]
    assert note.read_bytes() == b"- [ ] my own list\n"


def test_deferred_is_counted(pb, hub, tmp_path):
    run(pb, hub, tmp_path, items=[record("e", "Trip", kind="event", content="first")])
    note = hub.vault / "Assistant/Memory/Events/Trip.md"
    note.write_bytes(note.read_bytes() + b"typed by hand\n")  # just now: the hub waits
    hub.now = time.time()
    again = [record("e", "Trip", kind="event", content="second")]
    assert run(pb, hub, tmp_path, items=again)[0].status == "deferred"


def test_export_shapes(pb, tmp_path):
    directory = export(tmp_path, notes={"items": [record("n", "A")], "totalItems": 1})
    collections, notes = pb.load(directory)
    assert [r["id"] for r in collections["notes"]] == ["n"]
    assert collections["tasks"] == [] and any("tasks.json" in note for note in notes)
    (directory / "tasks.json").write_bytes(b"\xef\xbb\xbf[]")  # a BOM is fine
    assert pb.load(directory)[0]["tasks"] == []


@pytest.mark.parametrize(
    "content",
    [
        '{"items": [], "totalItems": 40}',  # one page of an API response
        '{"id": "x"}',
        "not json",
    ],
)
def test_unusable_export_stops_before_any_request(pb, tmp_path, monkeypatch, content):
    directory = export(tmp_path, **sample())
    (directory / "items.json").write_text(content, encoding="utf-8")
    monkeypatch.setattr(pb.httpx, "Client", None)
    with pytest.raises(SystemExit) as stop:
        pb.main(["--export", str(directory), "--url", "http://hub", "--token", TOKEN])
    assert stop.value.code == 2


def test_empty_export_directory_is_refused(pb, tmp_path):
    with pytest.raises(SystemExit) as stop:
        pb.main(["--export", str(tmp_path), "--url", "http://hub", "--token", TOKEN])
    assert stop.value.code == 2


def mocked(pb, monkeypatch, handler):
    real = pb.httpx.Client

    def client(**kwargs):
        return real(transport=pb.httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(pb.httpx, "Client", client)


def cli(pb, tmp_path, token=TOKEN, *extra):
    directory = export(tmp_path, **sample())
    return pb.main(["--export", str(directory), "--url", "http://hub", "--token", token, *extra])


def test_wrong_token_stops_the_run(pb, tmp_path, monkeypatch, capsys):
    seen = []

    def handler(request):
        seen.append(request.method)
        return pb.httpx.Response(401, text=request.headers["authorization"])

    mocked(pb, monkeypatch, handler)
    assert cli(pb, tmp_path) == 2
    assert seen == ["GET"]  # nothing was written
    printed = "".join(capsys.readouterr())
    assert "401" in printed and TOKEN not in printed


def test_unreachable_hub_stops_and_hides_the_error_text(pb, tmp_path, monkeypatch, capsys):
    calls = []

    def handler(request):
        calls.append(request.method)
        if request.method == "GET":
            return pb.httpx.Response(200, json={"documents": []})
        raise pb.httpx.ConnectError(f"refused {request.headers['authorization']}")

    mocked(pb, monkeypatch, handler)
    assert cli(pb, tmp_path) == 1
    assert calls == ["GET", "POST"]
    printed = "".join(capsys.readouterr())
    assert "ConnectError" in printed and TOKEN not in printed
    assert "not sent" in printed


def test_a_server_error_does_not_stop_the_run_or_echo_the_body(pb, tmp_path, monkeypatch, capsys):
    def handler(request):
        if request.method == "GET":
            return pb.httpx.Response(200, json={"documents": []})
        return pb.httpx.Response(503, text=request.headers["authorization"])

    mocked(pb, monkeypatch, handler)
    assert cli(pb, tmp_path) == 1
    printed = "".join(capsys.readouterr())
    assert printed.count("status 503") == 3 and TOKEN not in printed


@pytest.mark.parametrize("token", ["secret\nvalue", "secret value", "sécret", ""])
def test_unusable_token_is_not_echoed(pb, tmp_path, monkeypatch, capsys, token):
    monkeypatch.setattr(pb.httpx, "Client", None)
    with pytest.raises(SystemExit) as stop:
        cli(pb, tmp_path, token)
    assert stop.value.code == 2
    printed = "".join(capsys.readouterr())
    assert "secret" not in printed and "sécret" not in printed


def test_stray_argument_is_not_echoed(pb, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pb.httpx, "Client", None)
    with pytest.raises(SystemExit) as stop:
        cli(pb, tmp_path, TOKEN, "stray-secret")
    assert stop.value.code == 2
    assert "stray-secret" not in "".join(capsys.readouterr())


@pytest.mark.parametrize(
    ("reason", "found", "status"),
    [
        ("cannot write note", None, "failed"),
        ("title already exists: Tasks/Groceries.md", "t1", "skipped"),
        ("title already exists: Tasks/Groceries.md", "else", "conflict"),
    ],
)
def test_a_write_the_hub_skips(pb, reason, found, status):
    def handler(request):
        if request.method == "GET":
            return pb.httpx.Response(
                200,
                json={
                    "path": "Tasks/Groceries.md",
                    "body": "",
                    "items": [],
                    "frontmatter": {"pocketbase_id": found},
                },
            )
        answer = {"path": "Tasks/Groceries.md", "status": "skipped", "reason": reason}
        return pb.httpx.Response(201, json=answer)

    client = pb.httpx.Client(transport=pb.httpx.MockTransport(handler), base_url="http://hub")
    [result] = pb.send(client, TOKEN, pb.plan({"tasks": [record("t1", "Groceries")]}))
    assert result.status == status


# ---------------------------------------------------------------- where the token comes from


@pytest.mark.parametrize(
    ("env", "argv", "expected"),
    [
        ("from-env", [], "from-env"),
        ("  from-env\r\n", [], "from-env"),
        ("from-env", ["--token", "from-flag"], "from-flag"),
        (None, ["--token", " from-flag\n"], "from-flag"),
        ("from-env", ["--token", ""], "from-env"),
    ],
)
def test_token_from_flag_or_environment(pb, tmp_path, monkeypatch, env, argv, expected):
    monkeypatch.delenv("V4ULT_HUB_TOKEN", raising=False)
    if env is not None:
        monkeypatch.setenv("V4ULT_HUB_TOKEN", env)
    used = []

    def handler(request):
        used.append(request.headers["authorization"])
        return pb.httpx.Response(401)

    mocked(pb, monkeypatch, handler)
    directory = export(tmp_path, **sample())
    assert pb.main(["--export", str(directory), "--url", "http://hub", *argv]) == 2
    assert used == [f"Bearer {expected}"]


@pytest.mark.parametrize("env", [None, "", "  \n"])
def test_without_a_token_nothing_connects(pb, tmp_path, monkeypatch, capsys, env):
    monkeypatch.delenv("V4ULT_HUB_TOKEN", raising=False)
    if env is not None:
        monkeypatch.setenv("V4ULT_HUB_TOKEN", env)
    monkeypatch.setattr(pb.httpx, "Client", None)
    directory = export(tmp_path, **sample())
    with pytest.raises(SystemExit) as stop:
        pb.main(["--export", str(directory), "--url", "http://PRIVMARK"])
    assert stop.value.code == 2
    output = capsys.readouterr()
    assert "no token: set V4ULT_HUB_TOKEN" in output.err
    assert "PRIVMARK" not in output.err + output.out


def test_unusable_token_from_the_environment_is_not_echoed(pb, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("V4ULT_HUB_TOKEN", "secret value")
    monkeypatch.setattr(pb.httpx, "Client", None)
    directory = export(tmp_path, **sample())
    with pytest.raises(SystemExit) as stop:
        pb.main(["--export", str(directory), "--url", "http://hub"])
    assert stop.value.code == 2
    assert "secret" not in "".join(capsys.readouterr())


# ---------------------------------------------------------------- review fixes


def test_rerun_into_a_folder_of_another_case_skips_everything(pb, hub, tmp_path, capsys):
    (hub.vault / "tasks").mkdir()
    tasks = [record("t1", "One"), record("t2", "Two")]
    first = run(pb, hub, tmp_path, tasks=tasks)
    assert [r.status for r in first] == ["imported", "imported"]
    assert sorted(p.name for p in (hub.vault / "tasks").iterdir()) == ["One.md", "Two.md"]
    again = run(pb, hub, tmp_path, tasks=tasks)
    assert [r.status for r in again] == ["skipped", "skipped"]
    assert pb.report(again, dry_run=False) == 0
    assert "task: imported 0, skipped 2, conflict 0" in capsys.readouterr().out


def test_events_are_counted_as_merged_and_say_so(pb, hub, tmp_path, capsys):
    events = [record(n, n, kind="event", content="fact") for n in ("a", "b")]
    for _ in range(2):
        results = run(pb, hub, tmp_path, items=events)
        assert pb.report(results, dry_run=False) == 0
        out = capsys.readouterr().out
        assert "event: merged 2, deferred 0, failed 0" in out
        assert "MERGED" not in out  # nothing to check record by record
        assert out.count("a re-run may restore facts you deleted") == 1


@pytest.mark.parametrize("dry_run", [True, False])
def test_no_event_note_without_events(pb, hub, tmp_path, capsys, dry_run):
    results = run(pb, hub, tmp_path, tasks=[record("t", "x")])
    pb.report(results, dry_run=dry_run)
    assert "restore facts" not in capsys.readouterr().out


LIVE = re.compile(r"<(?=[A-Za-z/!])")


@pytest.mark.parametrize(
    "content",
    [
        "<p>x</p><iframe src=x></iframe>",
        "<iframe src=x></iframe>",
        "<p>x</p><svg onload=x>",
        "<svg onload=x>",
        "<p>x</p><script>steal()",
        "<script>steal()",
        "<p>&lt;iframe src=x&gt;&lt;/iframe&gt;</p>",
        "&lt;iframe src=x&gt;",
        "<p>x</p><!-- unclosed",
    ],
)
def test_no_live_html_reaches_the_vault(pb, hub, tmp_path, content):
    collections = {
        "notes": [record("n", "Note", content=content)],
        "items": [
            record(
                "i",
                "Item",
                kind="checklist",
                content=content,
                data={
                    "url": "<iframe>",
                    "fields": [{"key": "<svg onload=x>", "value": "<b>"}],
                    "checklist": [{"text": "<iframe src=y>"}],
                },
            ),
            record("e", "Event", kind="event", content=content),
        ],
    }
    results = run(pb, hub, tmp_path, **collections)
    assert [r.status for r in results] == ["imported", "imported", "merged"]
    for path in ("Notes/Note.md", "Lists/Item.md", "Assistant/Memory/Events/Event.md"):
        body = hub.read(path).body
        assert not LIVE.search(body), body


def test_escaping_keeps_the_text(pb):
    [note] = pb.plan({"notes": [record("n", "x", content="<p>&lt;iframe&gt; a < b</p>")]})
    assert note.request.body == "&lt;iframe> a < b"


@pytest.mark.parametrize(
    "content",
    [
        "<script>" * 13_000,
        "<style>" * 13_000,
        "<a href=x>" * 10_000,
        "<!--" * 25_000,
    ],
)
def test_unclosed_tags_do_not_take_quadratic_time(pb, content):
    start = time.perf_counter()
    pb.plain_text("<p>x</p>" + content)
    assert time.perf_counter() - start < 1.0  # was 4 to 10 s


@pytest.mark.parametrize(
    ("content", "text"),
    [
        ("<p>a<!-- x -->b<script>y</script>c<style>z</STYLE >d</p>", "abcd"),
        ("<p>a</p><script><!--</script><p>b --> c</p>", "a\n\nb --> c"),
        ("<p>a<!-- <script> -->b</p><script>y</script>", "ab"),
        ("<p>a<script>kept</p><!-- gone -->", "a<script>kept"),
        ('<p><a href="u">one</a> <a href="v">two</p>', "one (u) two"),
    ],
)
def test_hidden_parts_and_links_are_matched_left_to_right(pb, content, text):
    assert pb.plain_text(content) == text


@pytest.mark.parametrize("title", ["<iframe src=x>", "a <svg onload=x> b", "<!-- hidden"])
def test_no_live_html_in_a_title(pb, hub, tmp_path, title):
    collections = {
        "tasks": [record("t", title)],
        "notes": [record("n", title, content="text")],
        "items": [record("e", title, kind="event", content="fact")],
    }
    results = run(pb, hub, tmp_path, **collections)
    assert [r.status for r in results] == ["imported", "imported", "merged"]
    event = entity_note_path(NoteType.event, results[2].entry.title)
    for path in (results[0].path, results[1].path, event):
        body = hub.read(path).body
        assert not LIVE.search(body), body
        assert "&lt;" in body
    again = run(pb, hub, tmp_path, **collections)
    assert [r.status for r in again] == ["skipped", "skipped", "merged"]
