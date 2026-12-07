import ctypes
import errno
import os
import re
import sys
import threading
import time
from datetime import datetime

import pytest

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer, is_conflict, is_ignored
from v4ult_hub.notes import parse_note
from v4ult_hub.store import Store
from v4ult_hub.watcher import run_watcher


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
    e.clock = lambda: now[0]
    e.indexer = Indexer(settings, store, embedder, clock=e.clock)
    return e


def put(path, text, age=60.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    then = time.time() - age
    os.utime(path, (then, then))
    return path


def files(vault):
    return sorted(p.relative_to(vault).as_posix() for p in vault.rglob("*") if p.is_file())


# -- names and paths


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ('a/b\\c:d*e?f"g<h>i|j', "a-b-c-d-e-f-g-h-i-j"),
        ("../x", "-x"),
        ("  .hidden.  ", "hidden"),
        ("con:", "con-"),
        ("line\r\nbreak\x00", "line--break-"),
        ("x" * 99 + ". y", "x" * 99),
        ("Rene\u0301e", "Ren\u00e9e"),
        ("CON", "CON_"),
        ("con.x", "con_.x"),
        ("con .x", "con_.x"),
        ("nul", "nul_"),
        ("PrN", "PrN_"),
        ("aux.tar.gz", "aux_.tar.gz"),
        ("com0", "com0_"),
        ("COM9", "COM9_"),
        ("COM\u00b9", "COM\u00b9_"),
        ("lpt0", "lpt0_"),
        ("LPT\u00b3.x", "LPT\u00b3_.x"),
        ("CONSOLE", "CONSOLE"),
        ("com10", "com10"),
        ("my con", "my con"),
        ("con." + "y" * 120, "con_." + "y" * 95),
    ],
)
def test_sanitize_name(raw, clean):
    assert vaultio.sanitize_name(raw) == clean


@pytest.mark.parametrize("raw", ["", "...", " . ", "~syncthing~x", "a.sync-conflict-1"])
def test_sanitize_name_refuses(raw):
    # The last two would be written and then never indexed.
    with pytest.raises(ValueError):
        vaultio.sanitize_name(raw)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("Assi\u200bstant", "Assistant"),
        ("\u202eMom\u2066\ufeff", "Mom"),
        ("e\u200d\u0301", "\u00e9"),
        ("C\u200bON", "CON_"),
        ("a .\u200b", "a"),
    ],
)
def test_sanitize_name_drops_format_characters(raw, clean):
    assert vaultio.sanitize_name(raw) == clean


@pytest.mark.parametrize("raw", ["\u200b", ".\u200e.", "\u00ad "])
def test_sanitize_name_refuses_only_format_characters(raw):
    with pytest.raises(ValueError):
        vaultio.sanitize_name(raw)


def test_sanitize_name_fits_a_linux_filename():
    name = vaultio.sanitize_name("\U0001f600" * 100)
    assert len(f"{name}.md".encode()) <= 255


def test_safe_join(env):
    path = vaultio.safe_join(env.vault, "Lists", "Groceries.md")
    assert path == env.vault / "Lists" / "Groceries.md"


@pytest.mark.parametrize(
    ("folder", "name"),
    [
        ("Lists", "../x.md"),
        ("Lists", "../../x.md"),
        ("../outside", "x.md"),
        ("Lists", ""),
        ("Lists", "."),
    ],
)
def test_safe_join_refuses_escape(env, folder, name):
    with pytest.raises(ValueError):
        vaultio.safe_join(env.vault, folder, name)


# -- human recency


def recent(env, path):
    return vaultio.is_human_recent(path, env.indexer, env.clock(), 5.0, vault=env.vault)


def test_fresh_mtime_is_human_recent(env):
    assert recent(env, put(env.vault / "a.md", "x", age=1))
    assert not recent(env, put(env.vault / "b.md", "x", age=60))
    assert not recent(env, env.vault / "missing.md")


def test_far_future_mtime_does_not_defer_forever(env):
    assert not recent(env, put(env.vault / "a.md", "x", age=-3600))


def test_own_mtime_is_not_human_recent(env):
    path = put(env.vault / "a.md", "x", age=0)
    env.indexer.mark_own_write("a.md", path.stat().st_mtime)
    assert not recent(env, path)


def test_grace_uses_arrival_time(env):
    path = put(env.vault / "a.md", "from the desktop", age=60)
    env.indexer.record_change("a.md")
    env.now[0] += 1
    assert recent(env, path)
    env.now[0] += 5
    assert not recent(env, path)


def test_recent_human_delete_counts(env):
    env.indexer.record_change("gone.md")
    assert recent(env, env.vault / "gone.md")


# -- atomic write


def write(env, rel, text, expected):
    return vaultio.atomic_write(env.vault / rel, text, expected, env.indexer, vault=env.vault)


def test_atomic_write_creates_indexes_and_marks_own(env):
    assert write(env, "Notes/deep/a.md", "apple", None)
    path = env.vault / "Notes/deep/a.md"
    assert path.read_bytes() == b"apple"
    assert env.indexer.is_own_write("Notes/deep/a.md", path.stat().st_mtime)
    assert set(env.store.note_mtimes()) == {"Notes/deep/a.md"}
    env.indexer.record_change("Notes/deep/a.md")
    assert env.indexer.last_external_change("Notes/deep/a.md") is None
    assert files(env.vault) == ["Notes/deep/a.md"]


def test_atomic_write_replaces_when_hash_matches(env):
    put(env.vault / "a.md", "old")
    text, digest = vaultio.read_file(env.vault / "a.md")
    assert text == "old"
    assert write(env, "a.md", "new\r\nlines\n", digest)
    assert (env.vault / "a.md").read_bytes() == b"new\r\nlines\n"


def test_read_file_missing(env):
    assert vaultio.read_file(env.vault / "nope.md") == (None, None)


@pytest.mark.parametrize("expected", [None, "0" * 64])
def test_atomic_write_refuses_changed_file(env, expected):
    # None means "must not exist": a file Syncthing just delivered is not clobbered.
    path = put(env.vault / "a.md", "human")
    assert not write(env, "a.md", "hub", expected)
    assert path.read_bytes() == b"human"
    assert files(env.vault) == ["a.md"]


def test_atomic_write_refuses_vanished_file(env):
    assert not write(env, "a.md", "hub", "0" * 64)
    assert files(env.vault) == []


@pytest.mark.parametrize("failing", ["replace", "fsync"])
def test_atomic_write_error_leaves_no_temp_file(env, monkeypatch, failing):
    path = put(env.vault / "a.md", "human")
    _, digest = vaultio.read_file(path)

    def boom(*_):
        raise OSError("disk full")

    monkeypatch.setattr(vaultio, "_exchange", lambda *_: False)
    monkeypatch.setattr(vaultio.os, failing, boom)
    with pytest.raises(OSError, match="disk full"):
        write(env, "a.md", "hub", digest)
    assert path.read_bytes() == b"human"
    assert files(env.vault) == ["a.md"]


def test_atomic_write_temp_is_beside_target_fsynced_and_ignored(env, monkeypatch):
    seen, synced = [], []
    real_replace, real_fsync = os.replace, os.fsync

    def replace(src, dst):
        seen.append((src, dst))
        real_replace(src, dst)

    monkeypatch.setattr(vaultio, "_exchange", lambda *_: False)
    monkeypatch.setattr(vaultio.os, "replace", replace)
    monkeypatch.setattr(vaultio.os, "fsync", lambda fd: synced.append(fd) or real_fsync(fd))
    put(env.vault / "Notes/a.md", "old")
    write(env, "Notes/a.md", "x", vaultio.read_file(env.vault / "Notes/a.md")[1])
    [(src, dst)] = seen
    temp = os.path.basename(src)
    assert os.path.dirname(src) == str(env.vault / "Notes") and dst == env.vault / "Notes/a.md"
    assert temp.startswith(".") and is_ignored(f"Notes/{temp}")
    assert not temp.startswith((".syncthing.", "~syncthing~")) and synced


def test_atomic_write_stays_applied_if_indexing_fails(env, monkeypatch):
    def boom(rel):
        raise RuntimeError("embedder down")

    monkeypatch.setattr(env.indexer, "index_path", boom)
    assert write(env, "a.md", "hub", None)
    assert (env.vault / "a.md").read_bytes() == b"hub"


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_atomic_write_file_mode(env):
    write(env, "new.md", "x", None)
    assert (env.vault / "new.md").stat().st_mode & 0o777 == 0o644
    path = put(env.vault / "old.md", "x")
    path.chmod(0o600)
    write(env, "old.md", "y", vaultio.read_file(path)[1])
    assert path.stat().st_mode & 0o777 == 0o600


# -- create never clobbers


def appear_then(real, path):
    """A human file arrives after the hub's check, just before it creates the note."""

    def call(*args, **kwargs):
        path.write_bytes(b"HUMAN TEXT")
        return real(*args, **kwargs)

    return call


def test_create_never_overwrites_a_file_that_appears(env, monkeypatch):
    path = env.vault / "Race.md"
    monkeypatch.setattr(vaultio.os, "link", appear_then(os.link, path))
    assert not write(env, "Race.md", "hub", None)
    assert path.read_bytes() == b"HUMAN TEXT" and files(env.vault) == ["Race.md"]


def no_hard_links(*_):
    raise OSError(errno.EPERM, "no hard links here")


def test_create_without_hard_links(env, monkeypatch):
    monkeypatch.setattr(vaultio.os, "link", no_hard_links)
    assert write(env, "a.md", "hub", None)
    path = env.vault / "a.md"
    assert path.read_bytes() == b"hub" and files(env.vault) == ["a.md"]
    assert env.indexer.is_own_write("a.md", path.stat().st_mtime)


def test_create_without_hard_links_never_overwrites(env, monkeypatch):
    path = env.vault / "Race.md"
    monkeypatch.setattr(vaultio.os, "link", appear_then(no_hard_links, path))
    assert not write(env, "Race.md", "hub", None)
    assert path.read_bytes() == b"HUMAN TEXT" and files(env.vault) == ["Race.md"]


def test_create_without_hard_links_removes_a_partial_file(env, monkeypatch):
    real, calls = os.fsync, []

    def second_fails(fd):
        calls.append(fd)
        if len(calls) == 2:  # the first is the temp file
            raise OSError(errno.ENOSPC, "disk full")
        real(fd)

    monkeypatch.setattr(vaultio.os, "link", no_hard_links)
    monkeypatch.setattr(vaultio.os, "fsync", second_fails)
    with pytest.raises(OSError, match="disk full"):
        write(env, "a.md", "hub", None)
    assert files(env.vault) == []


# -- replacing never destroys a newer version

linux = pytest.mark.skipif(sys.platform != "linux", reason="renameat2 is Linux only")


def human_replaces(path, text=b"HUMAN TEXT"):
    other = path.with_name("incoming.tmp")
    other.write_bytes(text)
    os.replace(other, path)


def old_note(env):
    path = put(env.vault / "a.md", "old")
    return path, vaultio.read_file(path)[1]


@linux
def test_exchange_is_used_and_writes(env, monkeypatch):
    path, digest = old_note(env)
    real, calls = vaultio._exchange, []
    monkeypatch.setattr(vaultio, "_exchange", lambda a, b: calls.append(1) or real(a, b))
    assert write(env, "a.md", "hub", digest)
    assert calls == [1] and path.read_bytes() == b"hub" and files(env.vault) == ["a.md"]
    assert env.indexer.is_own_write("a.md", path.stat().st_mtime)


@linux
def test_exchange_swaps_back_a_newer_human_file(env, monkeypatch):
    path, digest = old_note(env)
    real, calls = vaultio._exchange, []

    def exchange(a, b):
        if not calls:
            human_replaces(path)  # after the hash check, before the swap
        calls.append(1)
        return real(a, b)

    monkeypatch.setattr(vaultio, "_exchange", exchange)
    assert not write(env, "a.md", "hub", digest)
    assert len(calls) == 2 and path.read_bytes() == b"HUMAN TEXT"
    assert files(env.vault) == ["a.md"]
    env.indexer.record_change("a.md")
    assert env.indexer.last_external_change("a.md") is not None


@linux
def test_exchange_of_a_vanished_file_defers(env, monkeypatch):
    path, digest = old_note(env)
    real = vaultio._exchange
    monkeypatch.setattr(vaultio, "_exchange", lambda a, b: path.unlink() or real(a, b))
    assert not write(env, "a.md", "hub", digest)
    assert files(env.vault) == []


@linux
def test_exchange_restores_when_the_check_fails(env, monkeypatch):
    path, digest = old_note(env)
    real, calls = vaultio._content_hash, []

    def hashed(target):
        calls.append(target)
        if len(calls) == 2:  # reading the swapped-out file
            raise OSError(errno.EIO, "bad sector")
        return real(target)

    monkeypatch.setattr(vaultio, "_content_hash", hashed)
    with pytest.raises(OSError, match="bad sector"):
        write(env, "a.md", "hub", digest)
    assert path.read_bytes() == b"old" and files(env.vault) == ["a.md"]


@linux
def test_failed_swap_back_keeps_the_human_text_visible(env, monkeypatch):
    path, digest = old_note(env)
    real, calls = vaultio._exchange, []

    def exchange(a, b):
        calls.append(1)
        if len(calls) == 1:
            human_replaces(path)
            return real(a, b)
        raise OSError(errno.EIO, "cannot swap back")

    monkeypatch.setattr(vaultio, "_exchange", exchange)
    assert not write(env, "a.md", "hub", digest)
    [kept] = [f for f in files(env.vault) if f != "a.md"]
    assert is_conflict(kept) and (env.vault / kept).read_bytes() == b"HUMAN TEXT"


@linux
def test_second_human_write_during_swap_back_is_shown_as_conflict(env, monkeypatch):
    path, digest = old_note(env)
    real, versions = vaultio._exchange, [b"HUMAN 1", b"HUMAN 2"]

    def exchange(a, b):
        human_replaces(path, versions.pop(0))  # before the swap, then before the swap back
        return real(a, b)

    monkeypatch.setattr(vaultio, "_exchange", exchange)
    assert not write(env, "a.md", "hub", digest)
    [kept] = [f for f in files(env.vault) if f != "a.md"]
    assert re.fullmatch(r"a\.sync-conflict-v4ult-\d{8}-\d{6}-\w+\.md", kept)
    assert is_conflict(kept) and (env.vault / kept).read_bytes() == b"HUMAN 2"
    assert path.read_bytes() == b"HUMAN 1"


@linux
def test_conflict_name_fits_a_long_note_name(env, monkeypatch):
    name = vaultio.sanitize_name("😀" * 100) + ".md"
    path = put(env.vault / name, "old")
    digest = vaultio.read_file(path)[1]
    real, versions = vaultio._exchange, [b"HUMAN 1", b"HUMAN 2"]

    def exchange(a, b):
        human_replaces(path, versions.pop(0))
        return real(a, b)

    monkeypatch.setattr(vaultio, "_exchange", exchange)
    assert not write(env, name, "hub", digest)
    [kept] = [f for f in files(env.vault) if f != name]
    assert is_conflict(kept) and (env.vault / kept).read_bytes() == b"HUMAN 2"


@linux
@pytest.mark.parametrize("code", [errno.ENOSYS, errno.EINVAL])
def test_exchange_unsupported_falls_back_to_replace(env, monkeypatch, code):
    path, digest = old_note(env)

    def unsupported(*_):
        ctypes.set_errno(code)
        return -1

    monkeypatch.setattr(vaultio, "_renameat2", unsupported)
    assert write(env, "a.md", "hub", digest)
    assert path.read_bytes() == b"hub" and files(env.vault) == ["a.md"]


def test_replace_without_exchange(env, monkeypatch):
    monkeypatch.setattr(vaultio, "_renameat2", None)
    path, digest = old_note(env)
    assert write(env, "a.md", "hub", digest)
    assert path.read_bytes() == b"hub" and files(env.vault) == ["a.md"]
    assert not write(env, "a.md", "again", digest)
    assert path.read_bytes() == b"hub" and files(env.vault) == ["a.md"]


def test_watcher_sees_hub_writes_as_own(env):
    stop, ready = threading.Event(), threading.Event()
    settings = HubSettings(
        vault_path=env.vault, data_dir=env.vault.parent / "d", token="t", debounce_s=0.2
    )
    thread = threading.Thread(
        target=run_watcher, args=(settings, env.indexer, stop, ready), daemon=True
    )
    thread.start()
    try:
        assert ready.wait(5)
        assert write(env, "a.md", "one", None)
        assert write(env, "a.md", "two", vaultio.read_file(env.vault / "a.md")[1])
        time.sleep(1.5)
        assert env.indexer.last_external_change("a.md") is None
        assert set(env.store.note_mtimes()) == {"a.md"}
    finally:
        stop.set()
        thread.join(5)


# -- changelog


def changelog(env):
    return (env.vault / "Assistant/Changelog.md").read_text(encoding="utf-8")


def test_append_changelog_creates_and_appends(env):
    vaultio.append_changelog(
        env.vault, "upsert", "person/Mom", "Likes ramen", "otto/1", env.clock, indexer=env.indexer
    )
    vaultio.append_changelog(env.vault, "delete", "person/Mom", "two\nlines", "k", env.clock)
    lines = changelog(env).splitlines()
    assert lines[0] == "# Changelog"
    stamp = lines[-2].split(" ")[1]
    assert datetime.fromisoformat(stamp).utcoffset() is not None
    assert lines[-2] == f"- {stamp} upsert person/Mom: Likes ramen (source: otto/1)"
    assert lines[-1].endswith(" delete person/Mom: two lines (source: k)")


def test_append_changelog_marks_own_write(env):
    vaultio.append_changelog(env.vault, "op", "t", "x", "s", env.clock, indexer=env.indexer)
    env.indexer.record_change("Assistant/Changelog.md")
    assert env.indexer.last_external_change("Assistant/Changelog.md") is None


def test_append_changelog_keeps_human_text_without_newline(env):
    # Never deferred: the human edited it just now.
    put(env.vault / "Assistant/Changelog.md", "# Changelog\nmy note", age=0)
    vaultio.append_changelog(env.vault, "op", "t", "x", "s", env.clock)
    assert changelog(env).splitlines()[1] == "my note"
    assert changelog(env).splitlines()[2].startswith("- ")


def test_append_conflict_line(env):
    vaultio.append_conflict_line(
        env.vault, "Notes/a.sync-conflict-1.md", env.clock, indexer=env.indexer
    )
    line = changelog(env).splitlines()[-1]
    assert line == f"- {line.split(' ')[1]} conflict Notes/a.sync-conflict-1.md"


def test_append_changelog_lets_errors_raise(env):
    (env.vault / "Assistant/Changelog.md").mkdir(parents=True)
    with pytest.raises(OSError):
        vaultio.append_conflict_line(env.vault, "a.md", env.clock)


# -- seeding


def test_seed_vault_idempotent(env):
    vaultio.seed_vault(env.vault)
    assert files(env.vault) == [
        "AGENTS.md",
        "Assistant/Changelog.md",
        "Assistant/Lexicon.md",
        "README.md",
        "me/me.md",
        "me/work-activity-log.md",
        "me/working-preferences.md",
    ]
    profile = env.vault / "me/me.md"
    note = parse_note("me/me.md", profile.read_text(encoding="utf-8"))
    assert note.type == "profile" and note.title == "Profile"
    assert note.frontmatter["sources"] == []
    lexicon = (env.vault / "Assistant/Lexicon.md").read_text(encoding="utf-8")
    assert "| term | respelling | stt_hint |\n| --- | --- | --- |\n" in lexicon

    put(profile, "# Mine\n", age=100)
    before = profile.stat().st_mtime
    vaultio.seed_vault(env.vault)
    assert profile.read_bytes() == b"# Mine\n" and profile.stat().st_mtime == before
    assert files(env.vault) == [
        "AGENTS.md",
        "Assistant/Changelog.md",
        "Assistant/Lexicon.md",
        "README.md",
        "me/me.md",
        "me/work-activity-log.md",
        "me/working-preferences.md",
    ]
