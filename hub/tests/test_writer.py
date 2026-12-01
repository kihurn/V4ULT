import errno
import json
import os
import threading
import time
import unicodedata
from datetime import date

import pytest
from va_contracts.hub import MemoryOp, NoteType

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer
from v4ult_hub.notes import parse_note
from v4ult_hub.store import Store
from v4ult_hub.writer import MemoryWriter, entity_note_path, normalize_fact

PEOPLE = "Assistant/Memory/People"
MOM = f"{PEOPLE}/Mom.md"


@pytest.fixture
def env(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    settings = HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t")
    embedder = HashEmbedder()
    store = Store(settings.data_dir / "index.sqlite", embedder.dim, embedder.name)
    now = [time.time()]

    class Env:
        pass

    e = Env()
    e.vault, e.store, e.now = vault, store, now
    e.indexer = Indexer(settings, store, embedder, clock=lambda: now[0])
    e.restart = lambda: MemoryWriter(settings, store, e.indexer, clock=lambda: now[0])
    e.writer = e.restart()
    e.queue_file = settings.data_dir / "deferred.jsonl"
    return e


def op(fact, entity="Mom", kind="upsert", type="person", old=None, source="otto/1"):
    return MemoryOp(op=kind, type=type, entity=entity, fact=fact, old_fact=old, source=source)


def read(env, rel=MOM):
    return (env.vault / rel).read_bytes().decode()


def bullets(env, rel=MOM):
    body = read(env, rel).split("---\n", 2)[-1]
    return [line for line in body.splitlines() if line.startswith("- ")]


def put(env, rel, text, age=60.0):
    path = env.vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    then = env.now[0] - age
    os.utime(path, (then, then))
    return path


def changelog(env):
    path = env.vault / "Assistant/Changelog.md"
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line[:2] == "- "]


@pytest.mark.parametrize(
    ("type", "rel"),
    [
        ("person", MOM),
        ("place", "Assistant/Memory/Places/Mom.md"),
        ("preference", "Assistant/Memory/Preferences/Mom.md"),
        ("event", "Assistant/Memory/Events/Mom.md"),
        ("profile", "Assistant/Profile.md"),
    ],
)
def test_entity_note_path(type, rel):
    assert entity_note_path(NoteType(type), "Mom") == rel


def test_normalize_fact():
    assert normalize_fact("  Likes RAMEN. ") == normalize_fact("likes ramen")


def test_upsert_creates_note_with_frontmatter(env):
    result = env.writer.apply([op("Likes [[Cheras]] food")])
    assert (result.applied, result.deferred, result.skipped) == (1, [], [])
    note = parse_note(MOM, read(env))
    assert note.type == "person" and note.title == "Mom"
    assert note.frontmatter["updated"] == date.fromtimestamp(env.now[0])
    assert note.frontmatter["sources"] == ["otto/1"]
    assert bullets(env) == ["- Likes [[Cheras]] food"]
    assert env.store.resolve_entity(PEOPLE, "mom") == MOM


def test_upsert_dedupes_case_and_period(env):
    env.writer.apply([op("Likes ramen.")])
    result = env.writer.apply([op("likes ramen", source="kira/2")])
    assert result.applied == 1 and result.skipped == []
    assert bullets(env) == ["- Likes ramen."]
    assert len(changelog(env)) == 1  # nothing changed, nothing logged


def test_consecutive_hub_writes_are_not_deferred(env):
    env.writer.apply([op("one")])
    env.indexer.record_change(MOM)  # the watcher reporting our own write
    result = env.writer.apply([op("two")])
    assert (result.applied, result.deferred) == (1, [])
    assert bullets(env) == ["- one", "- two"]


def test_replace_and_delete(env):
    env.writer.apply([op("Trip is nine days"), op("Likes ramen")])
    result = env.writer.apply(
        [
            op("Trip is ten days", kind="replace", old="trip is NINE days."),
            op("", kind="delete", old="likes ramen"),
        ]
    )
    assert result.applied == 2
    assert bullets(env) == ["- Trip is ten days"]
    assert changelog(env)[-1].endswith(" delete person/Mom: likes ramen (source: otto/1)")


def test_replace_never_leaves_the_fact_twice(env):
    env.writer.apply([op("old"), op("new")])
    env.writer.apply([op("New.", kind="replace", old="old")])
    assert bullets(env) == ["- new"]  # the existing line stands


def test_missing_old_fact_skipped(env):
    env.writer.apply([op("Likes ramen")])
    result = env.writer.apply(
        [op("x", kind="replace", old="nope"), op("", kind="delete", old="nope", entity="Dad")]
    )
    assert result.applied == 0
    assert result.skipped == [
        "person/Mom: old_fact not found",
        "person/Dad: old_fact not found",
    ]
    assert not (env.vault / PEOPLE / "Dad.md").exists()


def test_recent_human_edit_deferred_then_retried(env):
    path = put(env, MOM, "# Mom\n- human line\n", age=1)
    result = env.writer.apply([op("hub line")])
    assert (result.applied, result.deferred) == (0, ["person/Mom: hub line"])
    assert read(env) == "# Mom\n- human line\n" and changelog(env) == []
    assert env.writer.retry_deferred() == 0
    env.now[0] += 10
    assert env.writer.retry_deferred() == 1
    assert bullets(env) == ["- human line", "- hub line"] and path.exists()
    assert env.writer.retry_deferred() == 0


def test_grace_uses_arrival_time(env):
    put(env, MOM, "# Mom\n", age=60)
    env.indexer.record_change(MOM)
    env.now[0] += 1
    assert env.writer.apply([op("x")]).deferred == ["person/Mom: x"]
    env.now[0] += 5
    assert env.writer.retry_deferred() == 1


def test_hash_race_defers(env, monkeypatch):
    path = put(env, MOM, "# Mom\n")
    real = vaultio.is_human_recent

    def edit_meanwhile(*args, **kwargs):
        result = real(*args, **kwargs)
        path.write_bytes(b"# Mom\n- typed just now\n")
        return result

    monkeypatch.setattr(vaultio, "is_human_recent", edit_meanwhile)
    result = env.writer.apply([op("hub line")])
    assert result.deferred == ["person/Mom: hub line"]
    assert path.read_bytes() == b"# Mom\n- typed just now\n" and changelog(env) == []
    assert sorted(os.listdir(path.parent)) == ["Mom.md"]


def test_later_ops_on_a_deferred_note_wait_their_turn(env):
    put(env, MOM, "# Mom\n", age=1)
    first = env.writer.apply([op("X")])
    env.now[0] += 10  # now writable, but X is still queued
    second = env.writer.apply([op("Y", kind="replace", old="X"), op("hi", entity="Dad")])
    assert first.deferred and second.deferred == ["person/Mom: Y"] and second.applied == 1
    assert env.writer.retry_deferred() == 2
    assert bullets(env) == ["- Y"]


def test_changelog_line_appended(env):
    env.writer.apply([op("Likes ramen", source="voice-session/abc")])
    [line] = changelog(env)
    stamp = line.split(" ")[1]
    assert line == f"- {stamp} upsert person/Mom: Likes ramen (source: voice-session/abc)"


def test_changelog_failure_keeps_the_write(env):
    (env.vault / "Assistant/Changelog.md").mkdir(parents=True)
    assert env.writer.apply([op("x")]).applied == 1
    assert bullets(env) == ["- x"]


@pytest.mark.parametrize("entity", ["../../etc/x:y?", "..\\..\\x", "a/b"])
def test_sanitized_entity_stays_in_folder(env, entity):
    assert env.writer.apply([op("x", entity=entity)]).applied == 1
    [name] = os.listdir(env.vault / PEOPLE)
    assert name.endswith(".md")
    env.writer.apply([op("y", entity=entity)])  # and resolves back to the same note
    assert os.listdir(env.vault / PEOPLE) == [name]


def test_session_type_rejected(env):
    result = env.writer.apply([op("x", type="session")])
    assert result.skipped == ["session/Mom: session ops not allowed"]
    assert not (env.vault / "Assistant").exists()


@pytest.mark.parametrize(
    ("bad", "reason"),
    [
        ({"fact": " \n "}, "empty fact"),
        ({"fact": "x", "entity": "..."}, "invalid entity name"),
    ],
)
def test_bad_input_skipped(env, bad, reason):
    result = env.writer.apply([op(**bad)])
    assert result.applied == 0 and result.skipped[0].endswith(f": {reason}")


def test_newlines_cannot_inject_lines(env):
    env.writer.apply([op("a\n- b\r\n# c", entity="Mo\nm", source="s\n- forged")])
    assert bullets(env, f"{PEOPLE}/Mo m.md") == ["- a - b # c"]
    assert len(changelog(env)) == 1


def test_entity_case_and_alias_resolve_to_one_note(env):
    put(env, MOM, "---\naliases: [Mother]\n---\n# Mom\n")
    env.indexer.index_path(MOM)
    result = env.writer.apply([op("one", entity="mom"), op("two", entity="Mother")])
    assert result.applied == 2
    assert os.listdir(env.vault / PEOPLE) == ["Mom.md"]
    assert bullets(env) == ["- one", "- two"]


def test_unindexed_note_found_by_case(env):
    put(env, f"{PEOPLE}/mom.md", "# mom\n")  # delivered, not yet indexed
    env.writer.apply([op("x", entity="Mom")])
    assert os.listdir(env.vault / PEOPLE) == ["mom.md"]


def test_stale_index_entry_is_ignored(env):
    env.writer.apply([op("x", entity="Mom")])
    (env.vault / MOM).unlink()  # index not told yet
    env.writer.apply([op("y", entity="MOM")])
    assert os.listdir(env.vault / PEOPLE) == ["MOM.md"]


def test_human_formatting_survives(env):
    text = (
        "---\n"
        "zeta: 1  # my comment\n"
        "aliases:\n- Mother\n"
        "updated: 2020-01-01\n"
        "sources:\n  - hand\n"
        "type: person\n"
        "---\n"
        "# Mom\n\nSome prose.\n\n* starred fact\n  - nested\n\n```\n- old\n```\n"
    )
    put(env, MOM, text)
    env.writer.apply([op("new", kind="replace", old="Starred fact"), op("added")])
    today = date.fromtimestamp(env.now[0]).isoformat()
    assert read(env) == (
        "---\n"
        "zeta: 1  # my comment\n"
        "aliases:\n- Mother\n"
        f"updated: {today}\n"
        "sources: [hand, otto/1]\n"
        "type: person\n"
        "---\n"
        "# Mom\n\nSome prose.\n\n* new\n  - nested\n\n```\n- old\n```\n- added\n"
    )


def test_frontmatter_list_and_code_are_not_facts(env):
    put(env, MOM, "---\naliases:\n- Mother\n---\n```\n- Mother\n```\n")
    result = env.writer.apply([op("", kind="delete", old="Mother")])
    assert result.skipped == ["person/Mom: old_fact not found"]


def test_crlf_and_bom_preserved(env):
    put(env, MOM, "﻿---\r\ntype: person\r\n---\r\n# Mom\r\n- a")
    env.writer.apply([op("b")])
    text = read(env)
    assert text.startswith("﻿---\r\ntype: person\r\n")
    assert text.endswith("- a\r\n- b\r\n") and "\n" not in text.replace("\r\n", "")


def test_note_without_frontmatter_gains_it(env):
    put(env, MOM, "# Mom\nprose\n")
    env.writer.apply([op("x")])
    note = parse_note(MOM, read(env))
    assert note.type == "person" and note.frontmatter["sources"] == ["otto/1"]
    assert read(env).endswith("---\n# Mom\nprose\n- x\n")


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"---\na: b: [\n---\n# Mom\n", "frontmatter is not valid YAML"),
        (b"---\n- a\n---\n# Mom\n", "frontmatter is not valid YAML"),
        (b"# Mom\ncaf\xe9\n", "note is not valid UTF-8"),
    ],
)
def test_unreadable_note_is_left_alone(env, data, reason):
    path = put(env, MOM, "")
    path.write_bytes(data)
    os.utime(path, (env.now[0] - 60,) * 2)
    result = env.writer.apply([op("x")])
    assert result.skipped == [f"person/Mom: {reason}"] and path.read_bytes() == data


def test_io_error_defers_instead_of_losing_the_fact(env, monkeypatch):
    def boom(*_, **__):
        raise OSError(errno.ENOSPC, "disk full")

    real = vaultio.atomic_write
    monkeypatch.setattr(vaultio, "atomic_write", boom)
    assert env.writer.apply([op("x")]).deferred == ["person/Mom: x"]
    monkeypatch.setattr(vaultio, "atomic_write", real)
    assert env.writer.retry_deferred() == 1


def test_profile_op(env):
    vaultio.seed_vault(env.vault)
    env.now[0] += 10
    result = env.writer.apply([op("Vegetarian", type="profile", entity="me")])
    assert result.applied == 1
    assert read(env, "Assistant/Profile.md").endswith("# Profile\n- Vegetarian\n")
    assert changelog(env)[-1].endswith("upsert profile/Profile: Vegetarian (source: otto/1)")


def test_concurrent_applies_lose_nothing(env):
    results = []
    threads = [
        threading.Thread(target=lambda i=i: results.append(env.writer.apply([op(f"fact {i}")])))
        for i in range(8)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(r.applied for r in results) == 8
    assert len(bullets(env)) == 8


@pytest.mark.parametrize(
    "code", [errno.ENOSPC, errno.EIO, errno.EAGAIN, errno.EINTR, errno.EBUSY, errno.EROFS]
)
def test_transient_errors_defer(env, monkeypatch, code):
    def boom(*_, **__):
        raise OSError(code, "passing")

    monkeypatch.setattr(vaultio, "atomic_write", boom)
    assert env.writer.apply([op("x")]).deferred == ["person/Mom: x"]


@pytest.mark.parametrize(
    "code", [errno.EACCES, errno.EISDIR, errno.ENOTDIR, errno.ENAMETOOLONG, None]
)
def test_permanent_errors_skip(env, monkeypatch, code):
    def boom(*_, **__):
        raise OSError(code, "permanent")

    monkeypatch.setattr(vaultio, "atomic_write", boom)
    result = env.writer.apply([op("x")])
    assert result.skipped == ["person/Mom: cannot write note"] and result.deferred == []


def test_directory_in_the_way_is_skipped(env):
    (env.vault / PEOPLE / "Dad.md").mkdir(parents=True)
    result = env.writer.apply([op("x", entity="Dad"), op("y", entity="dad")])
    assert result.deferred == [] and len(result.skipped) == 2
    assert env.writer.retry_deferred() == 0


NFC, NFD = (unicodedata.normalize(form, "Ren\u00e9e") for form in ("NFC", "NFD"))


def test_unicode_forms_share_one_note(env):
    assert NFC != NFD
    env.writer.apply([op(f"{NFD} sings", entity=NFD)])
    result = env.writer.apply([op(f"{NFC} sings", entity=NFC)])
    assert result.applied == 1
    assert os.listdir(env.vault / PEOPLE) == [f"{NFC}.md"]
    assert bullets(env, f"{PEOPLE}/{NFC}.md") == [f"- {NFC} sings"]


@pytest.mark.parametrize("indexed", [True, False])
def test_decomposed_human_filename_is_found(env, indexed):
    put(env, f"{PEOPLE}/{NFD}.md", "# R\n")
    if indexed:
        env.indexer.index_path(f"{PEOPLE}/{NFD}.md")
    env.writer.apply([op("x", entity=NFC)])
    assert os.listdir(env.vault / PEOPLE) == [f"{NFD}.md"]


# A zero-width-joiner emoji, as typed by hand and with its format character dropped.
JOINED = "\U0001f469\u200d\U0001f4bb Ana"


@pytest.mark.parametrize("entity", [JOINED, JOINED.replace("\u200d", "")])
@pytest.mark.parametrize("indexed", [True, False])
def test_joined_emoji_filename_is_found(env, indexed, entity):
    put(env, f"{PEOPLE}/{JOINED}.md", "# A\n")
    if indexed:
        env.indexer.index_path(f"{PEOPLE}/{JOINED}.md")
    result = env.writer.apply([op("x", entity=entity)])
    assert result.applied == 1
    assert os.listdir(env.vault / PEOPLE) == [f"{JOINED}.md"]
    assert bullets(env, f"{PEOPLE}/{JOINED}.md") == ["- x"]


@pytest.mark.parametrize("typed", [JOINED, JOINED.replace("\u200d", "")])
@pytest.mark.parametrize("entity", [JOINED, JOINED.replace("\u200d", "")])
def test_joined_emoji_alias_resolves(env, typed, entity):
    put(env, f"{PEOPLE}/Ana.md", f"---\naliases: [{typed}]\n---\n# Ana\n")
    env.indexer.index_path(f"{PEOPLE}/Ana.md")
    result = env.writer.apply([op("x", entity=entity)])
    assert result.applied == 1
    assert os.listdir(env.vault / PEOPLE) == ["Ana.md"]


def test_nested_dates_in_frontmatter_survive_a_write(env):
    head = "aliases: [2026-01-02 10:00:00]\nlog:\n  2026-11-28: [2026-11-29 10:00:00]\n"
    put(env, MOM, f"---\n{head}---\n# Mom\n")
    env.indexer.index_path(MOM)
    result = env.writer.apply([op("x", entity="2026-01-02T10:00:00")])
    assert (result.applied, result.skipped) == (1, [])
    assert head in read(env) and bullets(env) == ["- x"]
    assert os.listdir(env.vault / PEOPLE) == ["Mom.md"]


def test_decomposed_alias_resolves(env):
    put(env, MOM, f"---\naliases: [{NFD}]\n---\n# Mom\n")
    env.indexer.index_path(MOM)
    env.writer.apply([op("x", entity=NFC)])
    assert os.listdir(env.vault / PEOPLE) == ["Mom.md"]


def test_reserved_windows_name(env):
    env.writer.apply([op("x", entity="Con")])
    env.writer.apply([op("y", entity="con")])
    assert os.listdir(env.vault / PEOPLE) == ["Con_.md"]


# -- the deferred queue survives a restart


def queued(env):
    return [json.loads(line)["op"]["fact"] for line in env.queue_file.read_text().splitlines()]


def test_deferred_op_retried_after_restart(env):
    put(env, MOM, "# Mom\n", age=1)
    env.writer.apply([op("one"), op("two", kind="replace", old="one")])
    assert queued(env) == ["one", "two"]
    env.now[0] += 10
    writer = env.restart()
    assert writer.retry_deferred() == 2
    assert bullets(env) == ["- two"] and queued(env) == []
    assert env.restart().retry_deferred() == 0


def test_restarted_queue_still_blocks_later_ops(env):
    put(env, MOM, "# Mom\n", age=1)
    env.writer.apply([op("one")])
    env.now[0] += 10
    assert env.restart().apply([op("two")]).deferred == ["person/Mom: two"]
    assert queued(env) == ["one", "two"]


def test_applied_and_skipped_ops_leave_the_file(env):
    put(env, MOM, "# Mom\n", age=1)
    put(env, f"{PEOPLE}/Dad.md", "# Dad\n", age=1)
    env.writer.apply([op("a"), op("b", entity="Dad")])
    env.now[0] += 10
    put(env, MOM, "---\n- broken\n---\n")  # a's note can no longer be updated
    put(env, f"{PEOPLE}/Dad.md", "# Dad\n", age=1)  # b stays deferred
    assert env.writer.retry_deferred() == 0
    assert queued(env) == ["b"]


@pytest.mark.parametrize("torn", ['{"key": "x", "op": {"op": "ups', "\x00\x00", "[1]"])
def test_torn_last_line_ignored(env, torn):
    put(env, MOM, "# Mom\n", age=1)
    env.writer.apply([op("whole")])
    with open(env.queue_file, "a") as file:
        file.write(torn)
    writer = env.restart()
    put(env, f"{PEOPLE}/Dad.md", "# Dad\n", age=1)
    writer.apply([op("next", entity="Dad")])  # must not be glued to the torn line
    assert [r["op"]["fact"] for r in env.restart().queue.entries] == ["whole", "next"]
    env.now[0] += 10
    assert env.restart().retry_deferred() == 2 and queued(env) == []


def test_unwritable_queue_still_defers(env):
    env.queue_file.mkdir(parents=True)
    put(env, MOM, "# Mom\n", age=1)
    writer = env.restart()
    assert writer.apply([op("x")]).deferred == ["person/Mom: x"]
    env.now[0] += 10
    assert writer.retry_deferred() == 1


def test_queue_is_fsynced(env, monkeypatch):
    synced, real = [], os.fsync
    put(env, MOM, "# Mom\n", age=1)
    monkeypatch.setattr(os, "fsync", lambda fd: synced.append(fd) or real(fd))
    env.writer.apply([op("x")])
    assert synced


# -- links: identity ignores them, and the writer adds them

PLAIN = "Lives in Ipoh"
TWINS = [PLAIN, "Lives in [[Ipoh]]", "Lives in [[Ipoh|ipoh]].", "lives in [[Ipoh\\|Ipoh]]"]


def place(env, rel="Assistant/Memory/Places/Ipoh.md", text="---\ntype: place\n---\n# Ipoh\n"):
    put(env, rel, text)
    env.indexer.index_path(rel)


def seeded(env, line):
    put(env, MOM, f"# Mom\n- {line}\n- Other\n")


@pytest.mark.parametrize("target", [True, False], ids=["linkable", "no-target"])
@pytest.mark.parametrize("sent", TWINS)
@pytest.mark.parametrize("stored", TWINS)
def test_upsert_never_duplicates_a_linked_twin(env, stored, sent, target):
    if target:
        place(env)
    seeded(env, stored)
    before = read(env)
    result = env.writer.apply([op(sent)])
    assert (result.applied, result.skipped) == (1, [])
    assert read(env) == before and changelog(env) == []


@pytest.mark.parametrize("old", TWINS)
@pytest.mark.parametrize("stored", TWINS)
def test_replace_finds_a_linked_twin(env, stored, old):
    place(env)
    seeded(env, stored)
    result = env.writer.apply([op("Moved to Melaka", kind="replace", old=old)])
    assert (result.applied, result.skipped) == (1, [])
    assert bullets(env) == ["- Moved to Melaka", "- Other"]


@pytest.mark.parametrize("old", TWINS)
@pytest.mark.parametrize("stored", TWINS)
def test_delete_finds_a_linked_twin(env, stored, old):
    place(env)
    seeded(env, stored)
    result = env.writer.apply([op("", kind="delete", old=old)])
    assert (result.applied, result.skipped) == (1, [])
    assert bullets(env) == ["- Other"]


def test_delete_takes_the_exact_twin_only(env):
    put(env, MOM, "# Mom\n- Lives in Ipoh\n- Lives in [[Ipoh]]\n- Other\n")
    env.writer.apply([op("", kind="delete", old=PLAIN)])
    assert bullets(env) == ["- Lives in [[Ipoh]]", "- Other"]


HER = ["Lunch with [[Priya|her]]", "Lunch with [[Mei|her]]"]


def two_hers(env):
    put(env, MOM, f"# Mom\n- {HER[0]}\n- {HER[1]}\n")


@pytest.mark.parametrize("old", [HER[0], "lunch with [[priya|HER]]."])
def test_delete_takes_only_the_fact_with_that_target(env, old):
    two_hers(env)
    env.writer.apply([op("", kind="delete", old=old)])
    assert bullets(env) == [f"- {HER[1]}"]


def test_replace_takes_only_the_fact_with_that_target(env):
    two_hers(env)
    env.writer.apply([op("Dinner", kind="replace", old=HER[1])])
    assert bullets(env) == [f"- {HER[0]}", "- Dinner"]


@pytest.mark.parametrize("kind", ["replace", "delete"])
@pytest.mark.parametrize("old", ["Lunch with her", "Lunch with [[Zed|her]]"])
def test_an_old_fact_that_fits_two_lines_or_neither_changes_nothing(env, kind, old):
    two_hers(env)
    before = read(env)
    result = env.writer.apply([op("Dinner", kind=kind, old=old)])
    assert result.skipped == ["person/Mom: old_fact not found"] and read(env) == before


@pytest.mark.parametrize("kind", ["replace", "delete"])
def test_a_lone_line_with_another_target_is_not_that_fact(env, kind):
    put(env, MOM, f"# Mom\n- {HER[0]}\n")
    before = read(env)
    result = env.writer.apply([op("Dinner", kind=kind, old=HER[1])])
    assert result.skipped == ["person/Mom: old_fact not found"] and read(env) == before


def test_upsert_keeps_facts_that_differ_in_target(env):
    env.writer.apply([op(HER[0])])
    env.writer.apply([op(HER[1])])
    assert bullets(env) == [f"- {fact}" for fact in HER]
    before = read(env)
    for fact in HER:  # each is there already
        env.writer.apply([op(fact)])
    assert read(env) == before


def test_upsert_never_writes_a_line_that_is_already_there(env):
    place(env)
    put(env, MOM, "# Mom\n- Lives in [[Ipoh]]\n- Lives in [[Ipoh|ipoh]]\n")
    before = read(env)
    env.writer.apply([op(PLAIN)])  # fits both, and links to the first
    assert read(env) == before


def test_replace_keeps_the_other_target_when_the_new_fact_differs_only_there(env):
    put(env, MOM, f"# Mom\n- old\n- {HER[0]}\n")
    env.writer.apply([op(HER[1], kind="replace", old="old")])
    assert bullets(env) == [f"- {HER[1]}", f"- {HER[0]}"]


@pytest.mark.parametrize(
    ("stored", "sent", "same"),
    [
        ("[[Ipoh]]", "[[Assistant/Memory/Places/Ipoh|Ipoh]]", True),
        ("[[Ipoh#Food|town]]", "[[Ipoh|town]]", True),
        ("[[Places/Ipoh|town]]", "[[Events/Ipoh|town]]", False),
        ("[[A|x]] and y", "x and [[B|y]]", True),
        ("[[A|x]] and x", "[[B|x]] and x", False),
    ],
)
def test_which_link_targets_conflict(env, stored, sent, same):
    put(env, MOM, f"# Mom\n- {stored}\n")
    env.writer.apply([op(sent)])
    assert len(bullets(env)) == (1 if same else 2)


@pytest.mark.parametrize("twin", TWINS)
def test_replace_never_leaves_a_fact_twice_across_twins(env, twin):
    place(env)
    put(env, MOM, f"# Mom\n- old\n- {twin}\n")
    env.writer.apply([op(PLAIN, kind="replace", old="old")])
    assert bullets(env) == [f"- {twin}"]


def test_upsert_links_an_existing_entity(env):
    place(env)
    assert env.writer.apply([op(PLAIN)]).applied == 1
    assert bullets(env) == ["- Lives in [[Ipoh]]"]
    assert changelog(env)[-1].endswith(f"upsert person/Mom: {PLAIN} (source: otto/1)")
    assert env.writer.apply([op(PLAIN)]).applied == 1  # Kira sends it again
    assert bullets(env) == ["- Lives in [[Ipoh]]"] and len(changelog(env)) == 1
    assert env.store.backlinks("Assistant/Memory/Places/Ipoh.md") == [MOM]


def test_replace_links_the_new_fact(env):
    place(env)
    env.writer.apply([op("old")])
    env.writer.apply([op("born in ipoh", kind="replace", old="old")])
    assert bullets(env) == ["- born in [[Ipoh|ipoh]]"]


def test_entities_written_in_one_batch_link(env):
    env.writer.apply([op("Famous for coffee", type="place", entity="Ipoh"), op(PLAIN)])
    assert bullets(env) == ["- Lives in [[Ipoh]]"]


def test_profile_facts_link_but_nothing_links_to_the_profile(env):
    place(env)
    vaultio.seed_vault(env.vault)
    env.indexer.index_path("Assistant/Profile.md")
    env.now[0] += 10
    env.writer.apply([op("From Ipoh", type="profile", entity="me"), op("Has a Profile")])
    assert bullets(env, "Assistant/Profile.md") == ["- From [[Ipoh]]"]
    assert bullets(env) == ["- Has a Profile"]


def test_a_note_is_not_linked_to_itself(env):
    env.writer.apply([op("Mom sings")])
    env.writer.apply([op("Mom dances")])
    assert bullets(env) == ["- Mom sings", "- Mom dances"]


def test_user_notes_are_never_link_targets(env):
    place(env, "Notes/Melaka.md")
    env.writer.apply([op("Visited Melaka")])
    assert bullets(env) == ["- Visited Melaka"]


# Before or after "Assistant/": Obsidian may pick either for a bare [[Ipoh]].
@pytest.mark.parametrize("namesake", ["Archive/Ipoh.md", "Notes/ipoh.md"])
def test_a_name_shared_with_a_user_note_is_not_linked(env, namesake):
    place(env)
    place(env, namesake)
    env.writer.apply([op(PLAIN)])
    assert bullets(env) == [f"- {PLAIN}"]


def test_a_deleted_entity_still_indexed_is_not_linked(env):
    place(env)
    (env.vault / "Assistant/Memory/Places/Ipoh.md").unlink()
    env.writer.apply([op(PLAIN)])
    assert bullets(env) == [f"- {PLAIN}"]


def test_a_linking_failure_never_loses_the_fact(env, monkeypatch):
    place(env)
    monkeypatch.setattr(env.store, "entity_notes", lambda *_: 1 / 0)
    assert env.writer.apply([op(PLAIN)]).applied == 1
    assert bullets(env) == [f"- {PLAIN}"]


def test_deferred_op_is_linked_when_applied(env):
    place(env)
    put(env, MOM, "# Mom\n", age=1)
    env.writer.apply([op(PLAIN)])
    assert queued(env) == [PLAIN]
    env.now[0] += 10
    assert env.writer.retry_deferred() == 1
    assert bullets(env) == ["- Lives in [[Ipoh]]"]


def test_writing_leaves_the_linked_note_untouched(env):
    place(env)
    ipoh = env.vault / "Assistant/Memory/Places/Ipoh.md"
    before = ipoh.read_bytes()
    env.writer.apply([op(PLAIN)])
    assert ipoh.read_bytes() == before
