import os
import shutil
import threading
import time

import pytest
from watchdog.events import (
    DirCreatedEvent,
    DirDeletedEvent,
    DirModifiedEvent,
    FileClosedEvent,
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
    FileOpenedEvent,
)

from v4ult_hub.config import HubSettings
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer
from v4ult_hub.store import Store
from v4ult_hub.watcher import Debouncer, VaultEventHandler, is_ignored, run_watcher


@pytest.mark.parametrize(
    "path",
    [
        ".obsidian/app.json",
        "a/.syncthing.x.md.tmp",
        "a/~syncthing~x.md",
        "a/x.sync-conflict-20261129-1.md",
        "img.png",
        ".trash/x.md",
        ".obsidian/plugins/readme.md",
        ".stversions/x~20261129-120000.md",
        "a/.stversions/deep/x.md",
        ".stversions/x.sync-conflict-1.md",
        "Assistant/Changelog.md",
    ],
)
def test_ignored(path):
    assert is_ignored(path)


def test_not_ignored():
    assert not is_ignored("Assistant/Profile.md")


@pytest.mark.parametrize("path", ["Notes/Changelog.md", "Changelog.md", "x/Assistant/Changelog.md"])
def test_only_the_hub_changelog_is_ignored(path):
    assert not is_ignored(path)


def test_debounce_waits_2s():
    now = [0.0]
    d = Debouncer(2.0, lambda: now[0])
    d.notify("a.md")
    now[0] = 1.9
    assert d.due() == []
    now[0] = 2.0
    assert d.due() == ["a.md"]
    assert d.due() == []


def test_renotify_resets_timer():
    now = [0.0]
    d = Debouncer(2.0, lambda: now[0])
    d.notify("a.md")
    now[0] = 1.5
    d.notify("a.md")
    now[0] = 3.0
    assert d.due() == []
    now[0] = 3.5
    assert d.due() == ["a.md"]


@pytest.fixture
def rig(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    settings = HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t", debounce_s=0.2)
    embedder = HashEmbedder()
    store = Store(settings.data_dir / "index.sqlite", embedder.dim, embedder.name)
    sink = []
    indexer = Indexer(settings, store, embedder, on_conflict=sink.append)
    now = [0.0]
    debouncer = Debouncer(2.0, lambda: now[0])
    handler = VaultEventHandler(vault, indexer, debouncer)

    class Rig:
        pass

    r = Rig()
    r.vault, r.settings, r.store, r.indexer, r.sink = vault, settings, store, indexer, sink

    def send(event_type, *rels):
        handler.dispatch(event_type(*[str(vault / rel) for rel in rels]))

    def due():
        now[0] += 10
        return sorted(debouncer.due())

    def write(rel, text="text", mtime=None):
        path = vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    r.send, r.due, r.write, r.handler = send, due, write, handler
    return r


@pytest.mark.parametrize("event_type", [FileCreatedEvent, FileModifiedEvent, FileDeletedEvent])
def test_file_events_record_arrival_and_notify(rig, event_type):
    rig.write("Notes/a.md")
    rig.send(event_type, "Notes/a.md")
    assert rig.indexer.last_external_change("Notes/a.md") is not None
    assert rig.due() == ["Notes/a.md"]


def test_syncthing_rename_into_place_is_an_arrival(rig):
    rig.write("People/Mom.md", mtime=time.time() - 60)
    before = time.time()
    rig.send(FileMovedEvent, "People/.syncthing.Mom.md.tmp", "People/Mom.md")
    assert rig.indexer.last_external_change("People/Mom.md") >= before
    assert rig.indexer.last_external_change("People/.syncthing.Mom.md.tmp") is None
    assert rig.due() == ["People/Mom.md"]


@pytest.mark.parametrize("temp", [".syncthing.Mom.md.tmp", "~syncthing~Mom.md.tmp"])
def test_syncthing_delivery_external_even_if_hub_wrote_first(rig, temp):
    # The hub replaced the file before the observer reached the delivery event.
    rig.write("People/Mom.md", mtime=1000)
    rig.indexer.mark_own_write("People/Mom.md", 1000)
    rig.send(FileMovedEvent, f"People/{temp}", "People/Mom.md")
    rig.send(FileModifiedEvent, "People/Mom.md")  # the hub's own replace, same mtime
    assert rig.indexer.last_external_change("People/Mom.md") is not None


def test_hub_rename_into_place_stays_own(rig):
    rig.write("a.md", mtime=1000)
    rig.indexer.mark_own_write("a.md", 1000)
    rig.send(FileMovedEvent, "tmp1234.tmp", "a.md")
    assert rig.indexer.last_external_change("a.md") is None


def test_rename_notifies_old_and_new(rig):
    rig.write("b.md")
    rig.send(FileMovedEvent, "a.md", "b.md")
    assert rig.due() == ["a.md", "b.md"]


def test_move_to_trash_notifies_source_only(rig):
    rig.send(FileMovedEvent, "a.md", ".trash/a.md")
    assert rig.due() == ["a.md"]


def test_reading_a_file_is_not_a_change(rig):
    # The indexer's own reads raise these on Linux; reacting would loop forever.
    rig.write("a.md")
    rig.send(FileOpenedEvent, "a.md")
    rig.send(FileClosedEvent, "a.md")
    assert rig.indexer.last_external_change("a.md") is None and rig.due() == []


def test_ignored_event_does_nothing(rig):
    rig.write(".obsidian/x.md")
    rig.send(FileModifiedEvent, ".obsidian/x.md")
    assert rig.indexer.last_external_change(".obsidian/x.md") is None and rig.due() == []


def test_conflict_arriving_by_rename_then_deleted(rig):
    rel = "a.sync-conflict-20261129-1.md"
    path = rig.write(rel)
    rig.send(FileMovedEvent, ".syncthing.a.sync-conflict-20261129-1.md.tmp", rel)
    rig.send(FileModifiedEvent, rel)
    assert rig.sink == []  # the observer thread never runs the sink
    assert rig.indexer.conflicts() == [rel] and rig.due() == []
    rig.indexer.report_conflicts()
    assert rig.sink == [rel]
    path.unlink()
    rig.send(FileDeletedEvent, rel)
    assert rig.indexer.conflicts() == []


def test_directory_removed_without_file_events(rig):
    rig.write("Old/a.md")
    rig.write("Old/b.sync-conflict-1.md")
    rig.write("Older/c.md")
    rig.indexer.sync()
    shutil.rmtree(rig.vault / "Old")
    rig.send(DirDeletedEvent, "Old")
    assert rig.due() == ["Old/a.md"] and rig.indexer.conflicts() == []


def test_directory_removal_reported_as_a_file_event(rig):
    rig.write("Old/a.md")
    rig.indexer.sync()
    shutil.rmtree(rig.vault / "Old")
    rig.send(FileDeletedEvent, "Old")  # what Windows reports for a folder
    assert rig.due() == ["Old/a.md"]


def test_directory_added_without_file_events(rig):
    rig.write("New/deep/a.md")
    rig.send(DirCreatedEvent, "New")
    rig.send(DirModifiedEvent, "New")
    assert rig.due() == ["New/deep/a.md"]


def test_old_versions_are_not_conflicts(rig):
    rel = ".stversions/x.sync-conflict-1.md"
    rig.write(rel)
    rig.send(FileCreatedEvent, rel)
    assert rig.indexer.conflicts() == [] and rig.due() == []


def test_arrival_is_the_time_the_event_was_received(rig, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(rig.indexer, "_clock", lambda: now[0])
    real = rig.indexer.paths_under

    def slow(rel):
        now[0] += 30
        return real(rel)

    monkeypatch.setattr(rig.indexer, "paths_under", slow)
    rig.write("New/a.md")
    rig.send(DirCreatedEvent, "New")
    assert rig.indexer.last_external_change("New/a.md") == 100.0


def test_handler_error_does_not_escape(rig, monkeypatch):
    def boom(*_):
        raise OSError("locked")

    monkeypatch.setattr(rig.indexer, "record_change", boom)
    rig.send(FileModifiedEvent, "a.md")  # would otherwise kill the observer thread


def wait_for(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.05)


def test_real_watcher_follows_the_vault(rig, tmp_path):
    for rel in ("a.md", "b.md", "Dir/c.md", "Gone/d.md"):
        rig.write(rel, "apple")
    rig.indexer.sync()
    indexed = lambda: set(rig.store.note_mtimes())
    stop, ready = threading.Event(), threading.Event()
    thread = threading.Thread(
        target=run_watcher, args=(rig.settings, rig.indexer, stop, ready), daemon=True
    )
    thread.start()
    try:
        assert ready.wait(5)
        (rig.vault / "a.md").rename(rig.vault / "renamed.md")
        (rig.vault / "b.md").unlink()
        (rig.vault / "Dir").rename(rig.vault / "Moved")
        (rig.vault / "Gone").rename(tmp_path / "outside")
        wait_for(lambda: indexed() == {"renamed.md", "Moved/c.md"})

        rig.write("New/e.md", "pear")
        (tmp_path / "outside").rename(rig.vault / "Back")
        wait_for(lambda: {"New/e.md", "Back/d.md"} <= indexed())
        assert rig.indexer.last_external_change("New/e.md") is not None

        rig.write("x.sync-conflict-1.md")
        wait_for(lambda: rig.sink == ["x.sync-conflict-1.md"])

        # Indexing reads files; that must not count as a change and re-queue them.
        time.sleep(1.5)
        seen = rig.indexer.last_external_change("New/e.md")
        time.sleep(1.0)
        assert rig.indexer.last_external_change("New/e.md") == seen
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive()


def test_watcher_survives_an_indexing_error(rig, monkeypatch):
    real, failed = rig.indexer.index_path, []

    def flaky(rel):
        if rel == "bad.md":
            failed.append(rel)
            raise OSError("locked")
        real(rel)

    monkeypatch.setattr(rig.indexer, "index_path", flaky)
    stop, ready = threading.Event(), threading.Event()
    thread = threading.Thread(
        target=run_watcher, args=(rig.settings, rig.indexer, stop, ready), daemon=True
    )
    thread.start()
    try:
        assert ready.wait(5)
        rig.write("bad.md")
        wait_for(lambda: failed)
        rig.write("good.md")
        wait_for(lambda: "good.md" in rig.store.note_mtimes())
    finally:
        stop.set()
        thread.join(5)
    assert not thread.is_alive()


def test_watcher_loop_reports_conflicts_and_retries(rig, monkeypatch):
    calls = []

    def sink(rel):
        calls.append(threading.current_thread())
        if len(calls) == 1:
            raise OSError("changelog busy")

    monkeypatch.setattr(rig.indexer, "_on_conflict", sink)
    stop, ready = threading.Event(), threading.Event()
    thread = threading.Thread(
        target=run_watcher, args=(rig.settings, rig.indexer, stop, ready), daemon=True
    )
    thread.start()
    try:
        assert ready.wait(5)
        rig.write("x.sync-conflict-1.md")
        wait_for(lambda: len(calls) == 2)
        time.sleep(0.6)
    finally:
        stop.set()
        thread.join(5)
    assert calls == [thread, thread]
