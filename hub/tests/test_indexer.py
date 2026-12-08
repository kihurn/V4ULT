import os

import pytest

from v4ult_hub.config import HubSettings
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer
from v4ult_hub.notes import CHUNKER_VERSION, parse_note
from v4ult_hub.store import Store


class CountingEmbedder(HashEmbedder):
    def __init__(self, name="hash-64"):
        self.name = name
        self.calls = 0
        self.during = None  # runs once, in the middle of an embed

    def embed(self, texts):
        self.calls += 1
        if self.during:
            action, self.during = self.during, None
            action()
        return super().embed(texts)


@pytest.fixture
def settings(tmp_path):
    (tmp_path / "vault").mkdir()
    return HubSettings(vault_path=tmp_path / "vault", data_dir=tmp_path / "data", token="t")


def build(settings, embedder=None, **kwargs):
    embedder = embedder or CountingEmbedder()
    store = Store(settings.data_dir / "index.sqlite", embedder.dim, embedder.name)
    return Indexer(settings, store, embedder, **kwargs), store, embedder


def write(settings, rel, text, mtime=None):
    path = settings.vault_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def texts(store, query):
    return [c.text for c in store.get_chunks(store.fts_candidates(query, 10, None))]


def test_sync_indexes_new_and_removes_deleted(settings):
    indexer, store, embedder = build(settings)
    a = write(settings, "Notes/a.md", "apple", mtime=1000)
    write(settings, "Notes/b.md", "banana")
    write(settings, ".obsidian/x.md", "hidden")
    write(settings, ".trash/y.md", "trashed")
    write(settings, "img.png", "not markdown")
    assert indexer.sync() == 2
    assert set(store.note_mtimes()) == {"Notes/a.md", "Notes/b.md"}

    calls = embedder.calls
    assert indexer.sync() == 0 and embedder.calls == calls

    a.unlink()
    # Syncthing keeps the sender's mtime, so a change can be older than the indexed one.
    write(settings, "Notes/b.md", "blueberry", mtime=500)
    write(settings, "Notes/c.md", "cherry")
    assert indexer.sync() == 2
    assert set(store.note_mtimes()) == {"Notes/b.md", "Notes/c.md"}
    assert texts(store, "blueberry") == ["blueberry"] and texts(store, "apple") == []


def test_embed_model_change_triggers_full_reindex(settings, monkeypatch):
    indexer, _, _ = build(settings)
    write(settings, "a.md", "apple")
    write(settings, "b.md", "banana")
    indexer.sync()

    indexer, store, _ = build(settings, CountingEmbedder("other-model"))
    ran = []
    real = indexer.full_reindex
    monkeypatch.setattr(indexer, "full_reindex", lambda: ran.append(1) or real())
    assert indexer.sync() == 2 and ran == [1]
    assert store.stored_embed_model() == "other-model"
    assert indexer.sync() == 0 and ran == [1]


def test_full_reindex_reembeds_everything_and_drops_missing(settings):
    indexer, store, _ = build(settings)
    write(settings, "a.md", "apple")
    gone = write(settings, "b.md", "banana")
    indexer.sync()
    gone.unlink()
    assert indexer.full_reindex() == 1
    assert set(store.note_mtimes()) == {"a.md"}


def test_index_path_upserts_and_deletes(settings):
    indexer, store, _ = build(settings)
    path = write(settings, "People/Mom.md", "ramen")
    indexer.index_path("People/Mom.md")
    assert texts(store, "ramen") == ["ramen"]
    path.unlink()
    indexer.index_path("People/Mom.md")
    assert store.count_notes() == 0


def test_index_path_never_indexes_ignored(settings):
    indexer, store, _ = build(settings)
    write(settings, ".trash/x.md", "apple")
    indexer.index_path(".trash/x.md")
    assert store.count_notes() == 0


def test_bad_bytes_are_indexed(settings):
    indexer, store, _ = build(settings)
    (settings.vault_path / "a.md").write_bytes(b"caf\xff apple")
    indexer.index_path("a.md")
    assert store.count_notes() == 1


def test_one_unreadable_note_does_not_stop_sync(settings, monkeypatch):
    indexer, store, _ = build(settings)
    write(settings, "a.md", "boom")
    write(settings, "b.md", "banana")
    real = indexer.index_path

    def flaky(rel):
        if rel == "a.md":
            raise OSError("locked")
        real(rel)

    monkeypatch.setattr(indexer, "index_path", flaky)
    assert indexer.sync() == 1
    assert set(store.note_mtimes()) == {"b.md"}


def test_change_during_embed_wins(settings):
    indexer, store, embedder = build(settings)
    write(settings, "a.md", "old words", mtime=1000)
    embedder.during = lambda: write(settings, "a.md", "new words", mtime=2000)
    indexer.index_path("a.md")
    assert texts(store, "words") == ["new words"]
    assert store.note_mtimes() == {"a.md": 2000}


def test_delete_during_embed_is_not_resurrected(settings):
    indexer, store, embedder = build(settings)
    path = write(settings, "a.md", "apple")
    embedder.during = path.unlink
    indexer.index_path("a.md")
    assert store.count_notes() == 0


def test_arrival_time_recorded_for_external_change(settings):
    now = [50_000.0]
    indexer, _, _ = build(settings, clock=lambda: now[0])
    write(settings, "a.md", "from the desktop", mtime=1000)
    assert indexer.last_external_change("a.md") is None
    indexer.record_change("a.md")
    assert indexer.last_external_change("a.md") == 50_000.0
    now[0] += 7
    (settings.vault_path / "a.md").unlink()
    indexer.record_change("a.md")
    assert indexer.last_external_change("a.md") == 50_007.0


def test_own_write_not_counted_as_external(settings):
    indexer, _, _ = build(settings)
    path = write(settings, "a.md", "hub text", mtime=1000)
    indexer.mark_own_write("a.md", path.stat().st_mtime)
    indexer.record_change("a.md")
    indexer.record_change("a.md")  # one write fires several events
    assert indexer.last_external_change("a.md") is None
    assert indexer.is_own_write("a.md", 1000) and not indexer.is_own_write("a.md", 1001)

    write(settings, "a.md", "human text", mtime=1001)  # right after the hub write
    indexer.record_change("a.md")
    assert indexer.last_external_change("a.md") is not None


def test_own_write_marked_after_the_event(settings):
    indexer, _, _ = build(settings)
    path = write(settings, "a.md", "hub text")
    indexer.record_change("a.md")  # the watcher thread got there first
    indexer.mark_own_write("a.md", path.stat().st_mtime)
    assert indexer.last_external_change("a.md") is None


def test_earlier_own_write_still_own_before_next_event(settings):
    indexer, _, _ = build(settings)
    write(settings, "a.md", "first", mtime=1000)
    indexer.mark_own_write("a.md", 1000)
    indexer.record_change("a.md")
    indexer.mark_own_write("a.md", 2000)  # second hub write, its event not seen yet
    assert indexer.last_external_change("a.md") is None


def test_external_change_survives_later_own_write(settings):
    now = [50_000.0]
    indexer, _, _ = build(settings, clock=lambda: now[0])
    write(settings, "a.md", "human text", mtime=1000)
    indexer.record_change("a.md")
    now[0] += 1
    write(settings, "a.md", "hub text", mtime=2000)
    indexer.mark_own_write("a.md", 2000)
    indexer.record_change("a.md")
    assert indexer.last_external_change("a.md") == 50_000.0


def test_tracking_maps_bounded(settings):
    now = [50_000.0]
    indexer, _, _ = build(settings, clock=lambda: now[0])
    for i in range(5000):
        indexer.mark_own_write(f"marked/{i}.md", float(i))
        indexer.record_change(f"gone/{i}.md")
    now[0] += 61
    indexer.record_change("last.md")
    assert list(indexer._seen) == ["last.md"] and indexer._own == {}


def test_own_marks_outlive_the_grace(settings):
    now = [50_000.0]
    indexer, _, _ = build(settings, clock=lambda: now[0])
    indexer.mark_own_write("a.md", 1000)
    now[0] += 59
    indexer.record_change("b.md")
    assert indexer.is_own_write("a.md", 1000)


def test_delete_drops_history_but_keeps_the_arrival(settings):
    now = [50_000.0]
    indexer, _, _ = build(settings, clock=lambda: now[0])
    path = write(settings, "a.md", "text", mtime=1000)
    indexer.record_change("a.md")
    indexer.mark_own_write("a.md", 2000)
    path.unlink()
    now[0] += 1
    indexer.record_change("a.md")
    assert "a.md" not in indexer._own and len(indexer._seen["a.md"]) == 1
    assert indexer.last_external_change("a.md") == 50_001.0


def test_own_write_burst_not_external(settings):
    indexer, _, _ = build(settings)
    for i in range(1, 11):
        write(settings, "a.md", f"hub {i}", mtime=1000 + i)
        indexer.mark_own_write("a.md", 1000 + i)
        if i == 2:
            indexer.record_change("a.md")
    assert indexer.last_external_change("a.md") is None


def test_sync_records_arrival_for_changed_notes(settings):
    now = [50_000.0]
    indexer, _, _ = build(settings, clock=lambda: now[0])
    write(settings, "same.md", "same", mtime=1000)
    write(settings, "edited.md", "old", mtime=1000)
    gone = write(settings, "gone.md", "bye", mtime=1000)
    indexer.sync()
    now[0] += 100
    write(settings, "edited.md", "new", mtime=900)
    write(settings, "added.md", "hi", mtime=900)
    gone.unlink()
    indexer.sync()
    for rel in ("edited.md", "added.md", "gone.md"):
        assert indexer.last_external_change(rel) == 50_100.0, rel
    assert indexer.last_external_change("same.md") is None


def test_failed_conflict_report_is_retried(settings):
    seen = []

    def sink(rel):
        seen.append(rel)
        if len(seen) == 1:
            raise OSError("changelog busy")

    indexer, _, _ = build(settings, on_conflict=sink)
    rel = "a.sync-conflict-1.md"
    write(settings, rel, "theirs")
    indexer.refresh_conflict(rel)
    for _ in range(3):
        indexer.report_conflicts()
    assert seen == [rel, rel] and indexer.conflicts() == [rel]


def test_changelog_is_not_indexed_but_its_conflicts_are_tracked(settings):
    seen = []
    indexer, store, _ = build(settings, on_conflict=seen.append)
    write(settings, "Assistant/Changelog.md", "- every fact")
    write(settings, "Notes/Changelog.md", "a user note")
    conflict = "Assistant/Changelog.sync-conflict-20261130-1.md"
    write(settings, conflict, "theirs")
    indexer.sync()
    indexer.index_path("Assistant/Changelog.md")
    assert set(store.note_mtimes()) == {"Notes/Changelog.md"}
    assert indexer.conflicts() == [conflict] and seen == [conflict]


@pytest.mark.parametrize("scan", ["sync", "full_reindex"])
def test_scan_drops_paths_that_are_now_ignored(settings, scan):
    indexer, store, _ = build(settings)
    write(settings, "keep.md", "keep")
    indexer.sync()
    for rel in ("Assistant/Changelog.md", ".stversions/old.md"):
        write(settings, rel, "stale")
        note = parse_note(rel, "stale")
        mtime = (settings.vault_path / rel).stat().st_mtime
        store.upsert_note(note, mtime, HashEmbedder().embed(["stale"]))
    getattr(indexer, scan)()
    assert set(store.note_mtimes()) == {"keep.md"}
    assert indexer.last_external_change("Assistant/Changelog.md") is None


def test_conflict_tracked_and_logged(settings):
    seen = []
    indexer, store, _ = build(settings, on_conflict=seen.append)
    rel = "Notes/a.sync-conflict-20261129-1.md"
    path = write(settings, rel, "theirs")
    indexer.refresh_conflict(rel)
    assert seen == []  # reporting is a separate step, off the watcher thread
    indexer.report_conflicts()
    indexer.refresh_conflict(rel)
    indexer.report_conflicts()
    assert seen == [rel] and indexer.conflicts() == [rel]
    assert store.count_notes() == 0
    path.unlink()
    indexer.refresh_conflict(rel)
    indexer.report_conflicts()
    assert indexer.conflicts() == [] and seen == [rel]
    write(settings, rel, "again")  # a new conflict at the same path is reported again
    indexer.refresh_conflict(rel)
    indexer.report_conflicts()
    assert seen == [rel, rel]


def test_sync_finds_conflicts_on_disk(settings):
    seen = []
    indexer, store, _ = build(settings, on_conflict=seen.append)
    rel = "a.sync-conflict-20261129-1.md"
    path = write(settings, rel, "theirs")
    write(settings, ".trash/old.sync-conflict-1.md", "binned")
    indexer.sync()
    indexer.sync()
    assert indexer.conflicts() == [rel] and seen == [rel] and store.count_notes() == 0
    path.unlink()
    indexer.sync()
    assert indexer.conflicts() == []


def test_conflict_sink_may_index(settings):
    # Task 9's sink writes the Changelog, which re-enters the indexer.
    write(settings, "log.md", "log")
    indexer, store, _ = build(settings, on_conflict=lambda p: indexer.index_path("log.md"))
    write(settings, "a.sync-conflict-1.md", "theirs")
    indexer.refresh_conflict("a.sync-conflict-1.md")
    indexer.report_conflicts()
    assert store.count_notes() == 1


class RecordingEmbedder(HashEmbedder):
    def __init__(self):
        self.seen = []

    def embed(self, texts):
        self.seen.extend(texts)
        return super().embed(texts)


def test_embeds_embed_text(settings):
    indexer, _, _ = build(settings, RecordingEmbedder())
    write(settings, "people/Alex.md", "# Alex\n- likes tea\n")
    indexer.sync()
    assert "Alex: - likes tea" in indexer._embedder.seen


def test_chunker_change_forces_reindex(settings, monkeypatch):
    indexer, store, _ = build(settings)
    write(settings, "a.md", "apple")
    indexer.sync()
    assert store.stored_chunker() == CHUNKER_VERSION
    with store._db:  # an index from before chunker 2
        store._db.execute("DELETE FROM meta WHERE key = 'chunker'")

    indexer, store, _ = build(settings)
    ran = []
    real = indexer.full_reindex
    monkeypatch.setattr(indexer, "full_reindex", lambda: ran.append(1) or real())
    assert indexer.sync() == 1 and ran == [1]
    assert indexer.sync() == 0 and ran == [1]
