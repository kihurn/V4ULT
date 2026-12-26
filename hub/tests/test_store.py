import threading
from datetime import date, datetime

import pytest

from v4ult_hub.embed import HashEmbedder
from v4ult_hub.notes import parse_note
from v4ult_hub.store import NoteMeta, Store

EMB = HashEmbedder()


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "data" / "index.sqlite", EMB.dim, EMB.name)


NOON_JUNE_2 = datetime(2026, 6, 2, 12).timestamp()  # local: the same day in any zone


def add(store, path, md, mtime=1.0):
    note = parse_note(path, md)
    store.upsert_note(note, mtime, EMB.embed([c.text for c in note.chunks]))


def vec(text):
    return EMB.embed([text])[0]


def paths(store, ids):
    return [c.note_path for c in store.get_chunks(ids)]


def test_upsert_then_fts_finds(store):
    add(store, "Inbox/home.md", "We live on Jalan Jasmin", mtime=5.0)
    [chunk] = store.get_chunks(store.fts_candidates("Jalan Jasmin", 5, None))
    assert (chunk.note_path, chunk.heading_path, chunk.type) == ("Inbox/home.md", "home", None)
    assert chunk.text == "We live on Jalan Jasmin" and chunk.frontmatter == {}
    assert paths(store, store.vec_candidates(vec("Jalan Jasmin"), 5, None)) == ["Inbox/home.md"]
    assert store.note_mtimes() == {"Inbox/home.md": 5.0}
    assert store.count_notes() == 1
    assert store.stored_embed_model() == EMB.name


def test_upsert_replaces_old_chunks(store):
    add(store, "a.md", "# One\napple\n# Two\nbanana\n")
    add(store, "a.md", "cherry [[Mom]]", mtime=2.0)
    assert store.fts_candidates("apple banana", 5, None) == []
    [chunk] = store.get_chunks(store.vec_candidates(vec("apple"), 5, None))
    assert chunk.text == "cherry [[Mom]]" and chunk.links == ["Mom"]
    assert store.note_mtimes() == {"a.md": 2.0} and store.count_notes() == 1


def test_failed_upsert_keeps_old_chunks(store):
    add(store, "a.md", "apple")
    with pytest.raises(ValueError):
        store.upsert_note(parse_note("a.md", "banana"), 2.0, [])
    assert paths(store, store.fts_candidates("apple", 5, None)) == ["a.md"]
    assert paths(store, store.vec_candidates(vec("apple"), 5, None)) == ["a.md"]
    assert store.note_mtimes() == {"a.md": 1.0}


def test_delete_removes_from_fts_and_vec(store):
    add(store, "a.md", "apple")
    store.delete_note("a.md")
    assert store.fts_candidates("apple", 5, None) == []
    assert store.vec_candidates(vec("apple"), 5, None) == []
    assert store.count_notes() == 0 and store.first_chunk("a.md") is None
    # The freed chunk id is reused: stale FTS rows would resurface here.
    add(store, "b.md", "banana")
    assert store.fts_candidates("apple", 5, None) == []
    assert paths(store, store.fts_candidates("banana", 5, None)) == ["b.md"]
    store.delete_note("missing.md")


def test_type_filter(store):
    for i in range(10):
        add(store, f"n{i}.md", "mom trip japan")
    add(store, "p.md", "---\ntype: person\n---\nramen recipe")
    assert paths(store, store.fts_candidates("mom ramen", 3, ["person"])) == ["p.md"]
    # p.md is the farthest vector: filtering after the KNN cut would lose it.
    assert paths(store, store.vec_candidates(vec("mom trip japan"), 3, ["person"])) == ["p.md"]
    assert store.fts_candidates("mom", 3, []) == []


def test_folder_filter(store):
    for i in range(10):
        add(store, f"Notes2/n{i}.md", "milk eggs")
    add(store, "notes/lower.md", "milk eggs")
    add(store, "Notes/sub/deep.md", "---\ntype: list\n---\nbread")
    found = ["Notes/sub/deep.md"]
    for folder in ("Notes", "Notes/"):
        assert paths(store, store.fts_candidates("milk bread", 3, None, folder)) == found
        assert paths(store, store.vec_candidates(vec("milk eggs"), 3, None, folder)) == found
    assert paths(store, store.vec_candidates(vec("milk"), 3, ["list"], "Notes")) == found
    assert store.vec_candidates(vec("milk"), 3, ["task"], "Notes") == []
    assert store.fts_candidates("milk", 3, None, "Note_") == []


def test_resolve_link_case_insensitive(store):
    add(store, "B/Mom.md", "x")
    add(store, "A/Mom.md", "x")
    add(store, "Japan Trip.md", "x")
    assert store.resolve_link("japan trip") == "Japan Trip.md"
    assert store.resolve_link("MOM") == "A/Mom.md"
    assert store.resolve_link("Dad") is None


def test_fts_query_with_special_chars_does_not_raise(store):
    add(store, "a.md", "mom's trip in 2026")
    assert paths(store, store.fts_candidates('mom\'s "trip" -2026:', 5, None)) == ["a.md"]
    for query in ("", '"-:*', "NEAR( AND OR", "a\x00b"):
        store.fts_candidates(query, 5, None)


def test_get_chunks_keeps_order_and_first_chunk(store):
    add(store, "a.md", "intro\n# H\nbody")
    first = store.first_chunk("a.md")
    ids = store.fts_candidates("intro body", 5, None)
    assert len(ids) == 2
    assert [c.id for c in store.get_chunks(ids[::-1] + [999])] == ids[::-1]
    assert first.text == "intro" and store.get_chunks([]) == []


def test_frontmatter_with_dates_is_json_safe(store):
    add(store, "a.md", "---\ndue: 2026-12-01\n2026: x\n2026-01-02: [2026-01-03]\n---\nbody")
    assert store.first_chunk("a.md").frontmatter == {
        "due": "2026-12-01",
        "2026": "x",
        "2026-01-02": ["2026-01-03"],
    }


def test_resolve_entity_case_and_alias(store):
    folder = "people"
    add(store, f"{folder}/Mom.md", "---\naliases: [Mother, Straße]\n---\n# Mom")
    add(store, f"{folder}/Mama.md", "---\naliases: [Mom]\n---\n# Mama")
    add(store, "Notes/Dad.md", "x")
    assert store.resolve_entity(folder, "mom") == f"{folder}/Mom.md"
    assert store.resolve_entity(folder, "MOTHER") == f"{folder}/Mom.md"
    assert store.resolve_entity(folder + "/", "STRASSE") == f"{folder}/Mom.md"
    assert store.resolve_entity(folder, "Dad") is None
    assert store.resolve_entity("places", "Mom") is None


def test_resolve_entity_prefers_the_exact_name(store):
    # Names that differ only in an invisible character count as one, the typed one first.
    for stem in ("a\u200db", "ab"):
        add(store, f"P/{stem}.md", "x")
    assert store.resolve_entity("P", "AB") == "P/ab.md"
    assert store.resolve_entity("P", "a\u200db") == "P/a\u200db.md"
    assert store.resolve_entity("P", "a\u200bb") == "P/ab.md"


def test_list_notes_filters_and_order(store):
    add(store, "Lists/Old.md", "---\ntype: list\ncreated: 2026-01-01\nupdated: 2026-01-05\n---\nx")
    add(store, "Lists/New.md", "---\ntype: list\nupdated: 2026-11-29T10:00:00\n---\n# Groceries")
    add(store, "Tasks/Mid.md", "---\ntype: task\nupdated: '2026-06-01'\n---\nx")
    add(store, "Notes/Hand.md", "---\nupdated: someday\n---\nx")

    def listed(folder=None, type=None, since=None, until=None, limit=10):
        return [n.path for n in store.list_notes(folder, type, since, until, limit)]

    new, mid, old, hand = "Lists/New.md", "Tasks/Mid.md", "Lists/Old.md", "Notes/Hand.md"
    assert listed() == [new, mid, old, hand]
    assert listed(folder="Lists") == [new, old]
    assert listed(type="task") == [mid]
    assert listed(since="2026-06-01") == [new, mid]
    # Hand.md has no usable date, so its mtime (1970) counts.
    assert listed(until="2026-11-29") == [new, mid, old, hand]
    assert listed(since="2026-01-05", until="2026-01-05") == [old]
    assert listed(limit=1) == [new]
    assert store.list_notes("Lists", None, None, None, 10) == [
        NoteMeta(new, "Groceries", "list", None, "2026-11-29T10:00:00"),
        NoteMeta(old, "Old", "list", "2026-01-01", "2026-01-05"),
    ]


def test_reopen_keeps_index_until_model_or_dim_changes(tmp_path):
    db = tmp_path / "index.sqlite"
    assert Store(db, EMB.dim, EMB.name).stored_embed_model() is None
    add(Store(db, EMB.dim, EMB.name), "a.md", "apple")
    assert Store(db, EMB.dim, EMB.name).count_notes() == 1

    changed = Store(db, 8, "other")
    assert changed.stored_embed_model() == EMB.name
    assert changed.count_notes() == 0 and changed.fts_candidates("apple", 5, None) == []
    changed.upsert_note(parse_note("a.md", "apple"), 1.0, [[1.0] * 8])
    assert changed.stored_embed_model() == "other"
    assert len(changed.vec_candidates([1.0] * 8, 5, None)) == 1


def test_usable_from_other_thread(store):
    thread = threading.Thread(target=add, args=(store, "a.md", "apple"))
    thread.start()
    thread.join()
    assert store.count_notes() == 1


def test_vec_dim_follows_table_without_upsert(tmp_path):
    db = tmp_path / "index.sqlite"
    add(Store(db, EMB.dim, EMB.name), "a.md", "apple")
    Store(db, 8, "other")
    back = Store(db, EMB.dim, EMB.name)
    add(back, "a.md", "apple")
    assert paths(back, back.vec_candidates(vec("apple"), 5, None)) == ["a.md"]


def test_list_notes_since_with_time_component(store):
    add(store, "a.md", "---\nupdated: 2026-06-01T08:00:00\n---\nx")

    def listed(since=None, until=None):
        return [n.path for n in store.list_notes(None, None, since, until, 10)]

    assert listed(since="2026-06-01T23:00:00") == ["a.md"]
    assert listed(until="2026-06-01T00:00:00") == ["a.md"]
    assert listed(since="2026-06-02T00:00:00") == []
    assert listed(until="2026-05-31T23:59:59") == []


def test_list_notes_without_updated_uses_mtime(store):
    add(store, "b.md", "x", mtime=NOON_JUNE_2)
    add(store, "c.md", "---\nupdated: 2026-06-03\n---\nx")
    add(store, "d.md", "---\nupdated: 2026-06-01T23:00:00\n---\nx")
    # Same effective date as b.md, but an older mtime: b.md comes first.
    add(store, "a.md", "---\nupdated: 2026-06-02T01:00:00\n---\nx")

    def listed(since=None, until=None):
        return [n.path for n in store.list_notes(None, None, since, until, 10)]

    assert listed() == ["c.md", "b.md", "a.md", "d.md"]
    assert listed(since="2026-06-02", until="2026-06-02") == ["b.md", "a.md"]
    assert store.list_notes(None, None, None, None, 10)[1].updated == "2026-06-02"


def test_list_notes_sees_an_edit_that_left_updated_alone(store):
    add(store, "Notes/Ideas.md", "---\nupdated: 2026-01-01\n---\nx", mtime=NOON_JUNE_2)
    add(store, "Notes/Other.md", "---\nupdated: 2026-05-01T08:00:00\n---\nx")
    listed = store.list_notes(None, None, None, None, 10)
    assert [(n.path, n.updated) for n in listed] == [
        ("Notes/Ideas.md", "2026-06-02"),
        ("Notes/Other.md", "2026-05-01T08:00:00"),
    ]
    assert store.list_notes(None, None, "2026-06-01", None, 10) == listed[:1]


def test_list_notes_mtime_date_is_local(store):
    # One each side of UTC midnight: any non-zero offset moves one of them to another day.
    stamps = {"late.md": 1780443000.0, "early.md": 1780360200.0}  # 06-02 23:30Z, 00:30Z
    for path, mtime in stamps.items():
        add(store, path, "x", mtime=mtime)
        day = date.fromtimestamp(mtime).isoformat()
        assert path in [n.path for n in store.list_notes(None, None, day, day, 10)]


def test_resolve_link_path_and_extension(store):
    add(store, "People/Dad.md", "x")
    add(store, "v1.2 notes.md", "x")
    for target in ("People/Dad", "Dad.md", "people/DAD.MD", "Dad"):
        assert store.resolve_link(target) == "People/Dad.md"
    assert store.resolve_link("v1.2 notes") == "v1.2 notes.md"
    assert store.resolve_link("People/") is None


def test_resolve_link_prefers_exact_path(store):
    add(store, "A/Dad.md", "x")
    add(store, "People/Dad.md", "x")
    for target in ("People/Dad", "People/Dad.md"):
        assert store.resolve_link(target) == "People/Dad.md"
    for target in ("Dad", "Elsewhere/Dad"):
        assert store.resolve_link(target) == "A/Dad.md"


def test_resolve_link_path_case_insensitive(store):
    add(store, "A/Dad.md", "x")
    add(store, "People/Dad.md", "x")
    for target in ("people/dad", "PEOPLE/DAD.MD", "People/dad.md"):
        assert store.resolve_link(target) == "People/Dad.md"
    assert store.resolve_link("dad") == "A/Dad.md"


# -- backlinks


def test_backlinks_follow_resolve_link(store):
    add(store, "People/Mum.md", "Mum, and [[Mum]] herself")
    add(store, "z.md", "see [[mum|my mum]]")
    add(store, "a.md", "# One\n[[People/Mum]]\n## Two\n[[Mum]]\n")
    add(store, "other.md", "[[Dad]]")
    assert store.backlinks("People/Mum.md") == ["a.md", "z.md"]  # once each, never itself
    assert store.backlinks("People/Dad.md") == []


def test_backlinks_go_to_the_note_the_link_resolves_to(store):
    add(store, "A/Dad.md", "x")
    add(store, "B/Dad.md", "x")
    add(store, "bare.md", "[[Dad]]")
    add(store, "pathed.md", "[[B/Dad]]")
    assert store.backlinks("A/Dad.md") == ["bare.md"]
    assert store.backlinks("B/Dad.md") == ["pathed.md"]


def test_backlinks_follow_edits_and_deletes(store):
    add(store, "Mum.md", "x")
    add(store, "a.md", "[[Mum]]")
    add(store, "a.md", "no link now")
    assert store.backlinks("Mum.md") == []
    add(store, "a.md", "[[Mum]]")
    store.delete_note("a.md")
    assert store.backlinks("Mum.md") == []


@pytest.mark.parametrize("stale", ["DROP TABLE links", "DELETE FROM links"])
def test_backlinks_rebuilt_from_an_older_index(tmp_path, stale):
    path = tmp_path / "index.sqlite"
    old = Store(path, EMB.dim, EMB.name)
    add(old, "Mum.md", "x")
    add(old, "a.md", "[[Mum]]")
    with old._db:  # as the previous hub leaves it: chunks hold links, no usable table
        old._db.execute(stale)
        if "DELETE" in stale:  # rows older code never cleared
            old._db.execute("INSERT INTO links VALUES ('gone.md', 'mum', 'Mum')")
    old._db.close()
    new = Store(path, EMB.dim, EMB.name)
    assert new.backlinks("Mum.md") == ["a.md"] and new.count_notes() == 2


@pytest.mark.parametrize("bad", ["not json", "5", "[5]", None, '{"a": 1}'])
def test_a_bad_links_row_does_not_stop_the_store_opening(tmp_path, caplog, bad):
    path = tmp_path / "index.sqlite"
    old = Store(path, EMB.dim, EMB.name)
    add(old, "Mum.md", "x")
    add(old, "a.md", "[[Mum]]")
    add(old, "bad.md", "[[Mum]] too")
    with old._db:
        old._db.execute("UPDATE chunks SET links = ? WHERE path = 'bad.md'", (bad,))
    old.close()
    new = Store(path, EMB.dim, EMB.name)
    assert new.backlinks("Mum.md") == ["a.md"] and "bad.md" in caplog.text
