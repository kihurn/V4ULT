import threading
import time

import pytest
from fastapi.testclient import TestClient
from va_contracts.hub import MemoryOp

from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder

OWNER = "owner@example.com"


@pytest.fixture
def hub(tmp_path):
    settings = HubSettings(vault_path=tmp_path / "vault", data_dir=tmp_path / "data", token="t")
    return HubCore.build(settings, HashEmbedder())


@pytest.fixture
def ask(hub):
    app = create_dashboard_app(hub, OWNER, None)
    client = TestClient(app, client=("127.0.0.1", 50000), headers={"Tailscale-User-Login": OWNER})

    def get(**params):
        reply = client.get("/app/v1/map", params=params)
        assert reply.status_code == 200, reply.text
        return reply.json()

    return get


def put(hub, path, text):
    file = hub.settings.vault_path / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    hub.indexer.sync()


def named(got):
    ours = {frozenset((got["notes"][a], got["notes"][b])) for a, b in got["links"]}
    return {link for link in ours if all(path.startswith("Notes/") for path in link)}


def test_links_are_the_notes_they_resolve_to_once_each(hub, ask):
    put(hub, "Notes/A.md", "[[B]] and [[Notes/B|again]], [[A]], [[Nowhere]]")
    put(hub, "Notes/B.md", "[[a]]")
    put(hub, "Notes/C.md", "alone")
    got = ask()
    assert {"Notes/A.md", "Notes/B.md", "Notes/C.md"} <= set(got["notes"])
    assert named(got) == {frozenset(("Notes/A.md", "Notes/B.md"))}
    assert len(got["links"]) == len({tuple(sorted(pair)) for pair in got["links"]})


def test_the_version_changes_with_notes_and_links_but_not_with_words(hub, ask):
    put(hub, "Notes/A.md", "one")
    put(hub, "Notes/B.md", "two")
    first = ask()
    same = ask(version=first["version"])
    assert (same["version"], same["notes"], same["links"]) == (first["version"], None, None)
    put(hub, "Notes/A.md", "one, reworded")
    assert ask()["version"] == first["version"]
    put(hub, "Notes/A.md", "one [[B]]")
    linked = ask(version=first["version"])
    assert named(linked) == {frozenset(("Notes/A.md", "Notes/B.md"))}
    (hub.settings.vault_path / "Notes/B.md").unlink()
    hub.indexer.sync()
    gone = ask(version=linked["version"])
    assert "Notes/B.md" not in gone["notes"] and named(gone) == set()


def test_access_rows_follow_the_id_and_the_first_answer_has_the_newest(hub, ask):
    assert (ask()["last"], ask()["access"]) == (0, [])
    for n in range(40):
        hub.access_log.record("read", "recall", "agent", "alpha", [f"Notes/{n}.md"])
    first = ask()
    assert [row["id"] for row in first["access"]] == list(range(11, 41))
    assert first["last"] == 40
    assert ask(after=40)["access"] == []
    behind = ask(after=2)
    assert (behind["access"][0]["id"], behind["last"]) == (3, 32)  # the rest comes next time
    assert ask(after=900)["last"] == 40  # a log started again


@pytest.mark.parametrize("change", ["note", "access"])
def test_a_held_request_answers_as_soon_as_something_changes(hub, ask, change):
    first = ask()

    def later():
        time.sleep(0.3)
        if change == "note":
            put(hub, "Notes/New.md", "hello")
        else:
            hub.access_log.record("write", "write_memory", "agent", "", [])

    thread = threading.Thread(target=later)
    thread.start()
    began = time.monotonic()
    got = ask(version=first["version"], after=first["last"], wait=15)
    thread.join()
    assert time.monotonic() - began < 5
    assert bool(got["notes"]) == (change == "note") and bool(got["access"]) == (change == "access")


def test_a_held_request_ends_after_its_wait_and_when_the_hub_stops(hub, ask):
    first = ask()
    same = {"version": first["version"], "after": first["last"]}
    began = time.monotonic()
    assert ask(**same, wait=0.6)["notes"] is None
    assert 0.5 < time.monotonic() - began < 5
    hub.planner.closing = lambda: True
    began = time.monotonic()
    ask(**same, wait=20)
    ask(**same, wait="nan")
    assert time.monotonic() - began < 5


def test_the_map_is_the_owners_alone(hub):
    client = TestClient(create_dashboard_app(hub, OWNER, None), client=("127.0.0.1", 50000))
    assert client.get("/app/v1/map").status_code == 403


def test_note_of_names_the_note_a_fact_went_into(hub):
    op = MemoryOp(
        op="upsert", type="person", entity="Zorblat Quenby", fact="Likes tea.", source="t"
    )
    assert hub.memory.note_of(op) is None  # not made yet
    hub.memory.apply([op])
    assert hub.memory.note_of(op) == "people/Zorblat Quenby.md"
