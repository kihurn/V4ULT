import errno
import json
import os
import sys
import time
from datetime import date

import pytest
from va_contracts.hub import MemoryOp

from v4ult_hub import vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.documents import DocumentWriter
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer, is_conflict
from v4ult_hub.notes import parse_note
from v4ult_hub.store import Store
from v4ult_hub.vault_models import (
    DocumentAppend,
    DocumentCheck,
    DocumentCreate,
    VaultSearchRequest,
)
from v4ult_hub.writer import MemoryWriter

GROCERIES = "Lists/Groceries.md"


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

    def start():
        e.memory = MemoryWriter(settings, store, e.indexer, clock=lambda: now[0])
        e.docs = DocumentWriter(
            settings, store, e.indexer, clock=lambda: now[0], queue=e.memory.queue
        )

    e.start = start
    start()
    e.queue_file = settings.data_dir / "deferred.jsonl"
    return e


def create(env, title="Groceries", folder="Lists", body="", **extra):
    request = DocumentCreate(folder=folder, title=title, body=body, source="otto", **extra)
    return env.docs.create(request)


def append(env, path=GROCERIES, items=(), text=None):
    return env.docs.append(path, DocumentAppend(text=text, items=list(items), source="otto"))


def check(env, item, done=True, path=GROCERIES):
    return env.docs.check(path, DocumentCheck(item=item, done=done, source="otto"))


def read(env, rel=GROCERIES):
    return (env.vault / rel).read_bytes().decode()


def put(env, rel, text, age=60.0):
    path = env.vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    os.utime(path, (env.now[0] - age,) * 2)
    return path


def settle(env, rel=GROCERIES):
    """Make a note look untouched for a while."""
    os.utime(env.vault / rel, (env.now[0] - 60,) * 2)
    env.now[0] += 10


def changelog(env):
    path = env.vault / "Assistant/Changelog.md"
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line[:2] == "- "]


def queued(env):
    return [json.loads(line) for line in env.queue_file.read_text().splitlines()]


def items(env, path=GROCERIES):
    return [(i.text, i.done) for i in env.docs.read(path).items]


def today(env):
    return date.fromtimestamp(env.now[0])


def test_create_list_with_items(env):
    result = create(env, body="- [ ] milk\n- [x] eggs")
    assert (result.path, result.status, result.reason) == (GROCERIES, "applied", None)
    day = today(env).isoformat()
    assert read(env) == (
        f"---\ntype: lists\ncreated: {day}\nupdated: {day}\nsource: otto\n---\n"
        "# Groceries\n- [ ] milk\n- [x] eggs\n"
    )
    doc = env.docs.read(GROCERIES)
    assert doc.path == GROCERIES and doc.frontmatter["type"] == "lists"
    assert doc.body == "# Groceries\n- [ ] milk\n- [x] eggs\n"
    assert items(env) == [("milk", False), ("eggs", True)]
    assert env.store.note_mtimes().keys() == {GROCERIES}
    [line] = changelog(env)
    assert line.endswith(f" create {GROCERIES}: Groceries (source: otto)")


def test_create_keeps_caller_frontmatter_but_not_its_reserved_keys(env):
    create(
        env,
        type="list",
        frontmatter={"tags": ["food"], "due": "2026-12-01", "type": "person", "source": "x"},
    )
    meta = parse_note(GROCERIES, read(env)).frontmatter
    assert meta["type"] == "list" and meta["source"] == "otto"
    assert meta["tags"] == ["food"] and meta["due"] == "2026-12-01"


@pytest.mark.parametrize(("title", "folder"), [("Groceries", "Lists"), ("groceries", "lists")])
def test_create_duplicate_title_conflict(env, title, folder):
    create(env)
    before = read(env)
    with pytest.raises(FileExistsError):
        create(env, title=title, folder=folder, body="other")
    assert read(env) == before and os.listdir(env.vault / "Lists") == ["Groceries.md"]
    assert "Lists" in os.listdir(env.vault) and "lists" not in os.listdir(env.vault)


def test_existing_folder_is_reused_in_any_case(env):
    (env.vault / "Lists").mkdir()
    assert create(env, folder="LISTS").path == GROCERIES


def test_nested_folder(env):
    result = create(env, folder="Projects/House")
    assert result.path == "Projects/House/Groceries.md"
    assert parse_note(result.path, read(env, result.path)).type == "projects"


def test_append_dedupes_items(env):
    create(env, body="- [x] Milk.")
    result = append(env, items=["milk", "bread", "Bread.", "  ", "eggs"])
    assert result.status == "applied"
    assert items(env) == [("Milk.", True), ("bread", False), ("eggs", False)]
    assert changelog(env)[-1].endswith(f" append {GROCERIES}: bread; eggs (source: otto)")
    entries, text = len(changelog(env)), read(env)
    assert append(env, items=["BREAD"]).status == "applied"
    assert len(changelog(env)) == entries and read(env) == text


def test_append_text(env):
    create(env, body="- [ ] milk")
    append(env, text="Remember the bags.\nSecond line", items=["jam"])
    assert read(env).endswith("- [ ] milk\n\nRemember the bags.\nSecond line\n- [ ] jam\n")


def test_append_nothing_refused(env):
    create(env)
    with pytest.raises(ValueError):
        append(env, text="  \n", items=[" "])


def test_append_bumps_updated_and_keeps_human_formatting(env):
    put(
        env,
        GROCERIES,
        "\ufeff---\r\nz: 1  # mine\r\nupdated: 2020-01-01\r\ntags:\r\n- a\r\n---\r\n"
        "# Groceries\r\n* [X] milk",
    )
    append(env, items=["jam"])
    assert read(env) == (
        f"\ufeff---\r\nz: 1  # mine\r\nupdated: {today(env)}\r\ntags:\r\n- a\r\n---\r\n"
        "# Groceries\r\n* [X] milk\r\n- [ ] jam\r\n"
    )


def test_note_without_frontmatter_gains_updated_only(env):
    put(env, "Welcome.md", "hello\n")
    append(env, path="Welcome.md", items=["jam"])
    assert read(env, "Welcome.md") == f"---\nupdated: {today(env)}\n---\nhello\n- [ ] jam\n"


def test_check_and_uncheck(env):
    create(env, body="- [ ] Milk\n  * [ ] eggs\n```\n- [ ] milk\n```")
    assert check(env, "milk.").status == "applied"
    assert check(env, "eggs").status == "applied"
    assert "- [x] Milk\n  * [x] eggs\n```\n- [ ] milk\n```" in read(env)
    assert changelog(env)[-1].endswith(f" check {GROCERIES}: eggs (source: otto)")
    check(env, "Milk", done=False)
    assert "- [ ] Milk\n" in read(env)
    assert changelog(env)[-1].endswith(f" uncheck {GROCERIES}: Milk (source: otto)")
    entries = len(changelog(env))
    assert check(env, "Milk", done=False).status == "applied"
    assert len(changelog(env)) == entries


def test_check_missing_item_skipped(env):
    create(env, body="- [ ] milk\n- plain bullet")
    before = read(env)
    for item in ("bread", "plain bullet", " "):
        result = check(env, item)
        assert (result.status, result.reason) == ("skipped", "item not found")
    assert read(env) == before


def test_soft_delete_moves_to_trash_and_unindexes(env):
    create(env, body="first")
    original = read(env)
    result = env.docs.delete(GROCERIES, "otto")
    assert (result.path, result.status) == (GROCERIES, "applied")
    assert not (env.vault / GROCERIES).exists()
    assert read(env, f".trash/{GROCERIES}") == original
    assert env.store.count_notes() == 0
    assert changelog(env)[-1].endswith(
        f" delete {GROCERIES}: moved to .trash/{GROCERIES} (source: otto)"
    )

    env.now[0] += 10
    create(env, body="second")
    settle(env)
    env.docs.delete(GROCERIES, "otto")
    assert read(env, f".trash/{GROCERIES}") == original  # the older one is not overwritten
    [other] = [n for n in os.listdir(env.vault / ".trash/Lists") if n != "Groceries.md"]
    assert other.startswith("Groceries ") and other.endswith(".md")
    assert "second" in read(env, f".trash/Lists/{other}")


def test_delete_of_a_file_changed_meanwhile_is_deferred(env, monkeypatch):
    path = put(env, GROCERIES, "old\n")
    real = vaultio.is_human_recent

    def edit_meanwhile(*args, **kwargs):
        result = real(*args, **kwargs)
        path.write_bytes(b"typed just now\n")
        return result

    monkeypatch.setattr(vaultio, "is_human_recent", edit_meanwhile)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    assert path.read_bytes() == b"typed just now\n" and changelog(env) == []
    assert [p for p in (env.vault / ".trash").rglob("*") if p.is_file()] == []


def test_change_between_check_and_move_is_put_back(env, monkeypatch):
    path = put(env, GROCERIES, "old\n")
    real = vaultio._rename_new

    def rename(src, dst):
        if src == path:
            path.write_bytes(b"typed during the move\n")
        return real(src, dst)

    monkeypatch.setattr(vaultio, "_rename_new", rename)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    assert path.read_bytes() == b"typed during the move\n"
    assert [p for p in (env.vault / ".trash").rglob("*") if p.is_file()] == []


def test_new_file_during_the_move_keeps_both(env, monkeypatch):
    path = put(env, GROCERIES, "old\n")
    real = vaultio._rename_new

    def rename(src, dst):
        if src == path:
            path.write_bytes(b"edited\n")
            moved = real(src, dst)
            path.write_bytes(b"brand new\n")
            return moved
        return real(src, dst)

    monkeypatch.setattr(vaultio, "_rename_new", rename)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    assert path.read_bytes() == b"brand new\n"
    [kept] = [n for n in os.listdir(path.parent) if n != "Groceries.md"]
    assert is_conflict(f"Lists/{kept}") and (path.parent / kept).read_text() == "edited\n"
    assert [p for p in (env.vault / ".trash").rglob("*") if p.is_file()] == []


@pytest.mark.parametrize("without", ["renameat2", "renameat2 and hard links"])
def test_soft_delete_never_overwrites_the_trash(env, monkeypatch, without):
    def no_link(*_):
        raise OSError(errno.EPERM, "no hard links here")

    monkeypatch.setattr(vaultio, "_renameat2", None)
    if "hard" in without:
        monkeypatch.setattr(vaultio.os, "link", no_link)
    for number in range(3):
        put(env, GROCERIES, f"version {number}\n")
        assert env.docs.delete(GROCERIES, "otto").status == "applied"
        env.now[0] += 0.001  # the same second
    trash = env.vault / ".trash/Lists"
    assert sorted(p.read_text() for p in trash.iterdir()) == [
        "version 0\n",
        "version 1\n",
        "version 2\n",
    ]


def symlink(link, target):
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("symlinks need privilege here")


@pytest.mark.parametrize("target", ["Assistant", ".trash", "outside"])
def test_symlinks_cannot_reach_protected_folders(env, tmp_path, target):
    real = tmp_path / target if target == "outside" else env.vault / target
    real.mkdir()
    (real / "x.md").write_text("keep")
    (env.vault / "Notes").mkdir()
    symlink(env.vault / "Notes/link", real)
    with pytest.raises(PermissionError):
        create(env, title="y", folder="Notes/link")
    for call in (
        lambda: append(env, path="Notes/link/x.md", items=["x"]),
        lambda: env.docs.delete("Notes/link/x.md", "otto"),
    ):
        with pytest.raises(PermissionError):
            call()
    assert os.listdir(real) == ["x.md"] and (real / "x.md").read_text() == "keep"


def test_unhandled_documents_survive_a_rewrite(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    put(env, "Assistant/Memory/People/Mom.md", "# Mom\n", age=1)
    append(env, items=["milk"])
    env.memory.apply([MemoryOp(op="upsert", type="person", entity="Mom", fact="hi", source="kira")])
    [doc_line, _] = env.queue_file.read_text().splitlines()
    env.now[0] += 10
    settings = HubSettings(vault_path=env.vault, data_dir=env.queue_file.parent, token="t")
    alone = MemoryWriter(settings, env.store, env.indexer, clock=lambda: env.now[0])
    assert alone.retry_deferred() == 1  # rewrites the file
    assert env.queue_file.read_text().splitlines() == [doc_line]


def test_retry_never_raises_and_keeps_the_change_on_a_bug(env, monkeypatch):
    put(env, GROCERIES, "# Groceries\n", age=1)
    append(env, items=["milk"])
    env.now[0] += 10

    def bug(*_, **__):
        raise RuntimeError("bug")

    monkeypatch.setattr(env.docs, "_write", bug)
    assert env.memory.retry_deferred() == 0 and len(queued(env)) == 1
    monkeypatch.undo()
    assert env.memory.retry_deferred() == 1


def test_queued_path_that_is_now_forbidden_is_dropped(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    append(env, items=["milk"])
    line = env.queue_file.read_text().replace("Lists/Groceries.md", "Assistant/Profile.md")
    env.queue_file.write_text(line)
    vaultio.seed_vault(env.vault)
    before = read(env, "Assistant/Profile.md")
    env.now[0] += 10
    env.start()
    assert env.memory.retry_deferred() == 0 and queued(env) == []
    assert read(env, "Assistant/Profile.md") == before


def test_create_losing_the_race_is_deferred(env, monkeypatch):
    real = vaultio.atomic_write

    def lost(path, *args, **kwargs):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("human")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(vaultio, "atomic_write", lost)
    assert create(env).status == "deferred" and read(env) == "human"


@pytest.mark.parametrize("kind", ["Lists", "my list", "", "a\nb"])
def test_type_must_be_a_slug(env, kind):
    with pytest.raises(ValueError):
        create(env, type=kind)


def test_title_cannot_inject_lines(env):
    result = create(env, title="a\n# b")
    assert "\n# a # b\n" in read(env, result.path)


def test_read_survives_bad_encoding(env):
    (env.vault / "x.md").write_bytes(b"caf\xe9")
    assert env.docs.read("x.md").body.startswith("caf")


@pytest.mark.parametrize("action", ["append", "check", "delete", "read"])
def test_missing_note(env, action):
    calls = {
        "append": lambda: append(env, items=["x"]),
        "check": lambda: check(env, "x"),
        "delete": lambda: env.docs.delete(GROCERIES, "otto"),
        "read": lambda: env.docs.read(GROCERIES),
    }
    with pytest.raises(FileNotFoundError):
        calls[action]()


@pytest.mark.parametrize("kind", ["person", "place", "preference", "event", "session", "Profile"])
def test_reserved_type_rejected(env, kind):
    with pytest.raises(ValueError):
        create(env, type=kind)
    with pytest.raises(ValueError):
        create(env, folder=kind)  # the default type comes from the folder
    assert os.listdir(env.vault) == []


@pytest.mark.parametrize(
    "folder",
    ["Assistant", "assistant", "ASSISTANT/Memory/Events", "Assistant.", "Assistant/../../etc"]
    + ["../outside", "/etc", "Lists/../..", "C:/x", "a\\..\\b", "."],
)
def test_assistant_folder_refused(env, folder):
    with pytest.raises(PermissionError):
        create(env, folder=folder)
    assert os.listdir(env.vault) == []


@pytest.mark.parametrize(
    "path",
    [
        "Assistant/Profile.md",
        "assistant/Profile.md",
        "./Assistant/Profile.md",
        "Lists/../Assistant/Profile.md",
        "../x.md",
        "/etc/x.md",
        ".trash/x.md",
        ".obsidian/x.md",
    ],
)
def test_writes_outside_documents_refused(env, path):
    vaultio.seed_vault(env.vault)
    put(env, ".trash/x.md", "binned")
    before = read(env, "Assistant/Profile.md")
    for call in (
        lambda: append(env, path=path, items=["x"]),
        lambda: check(env, "x", path=path),
        lambda: env.docs.delete(path, "otto"),
    ):
        with pytest.raises(PermissionError):
            call()
    assert read(env, "Assistant/Profile.md") == before and read(env, ".trash/x.md") == "binned"


@pytest.mark.parametrize("title", ["../x", "a/b", "con:", "CON", "..\\..\\y"])
def test_document_title_sanitized(env, title):
    result = create(env, title=title, folder="Notes")
    [name] = os.listdir(env.vault / "Notes")
    assert result.path == f"Notes/{name}" and (env.vault / result.path).is_file()
    assert set(os.listdir(env.vault)) == {"Notes", "Assistant"}


@pytest.mark.parametrize(
    "bad", [{"title": "..."}, {"folder": " "}, {"title": "a\ud800"}, {"body": "\ud800"}]
)
def test_unusable_input_refused(env, bad):
    with pytest.raises(ValueError):
        create(env, **bad)
    assert os.listdir(env.vault) == []


def test_read_works_anywhere_in_the_vault(env):
    vaultio.seed_vault(env.vault)
    assert env.docs.read("Assistant/Profile.md").frontmatter["type"] == "profile"
    assert env.docs.read("Assistant/Changelog.md").body.startswith("# Changelog")
    put(env, "x.md", "---\na: b: [\n---\n- [ ] y\n")
    doc = env.docs.read("x.md")
    assert doc.frontmatter == {} and doc.body.startswith("---") and doc.items[0].text == "y"


@pytest.mark.parametrize(
    ("path", "error"),
    [
        ("../data/index.sqlite", PermissionError),
        ("/etc/passwd", PermissionError),
        (".obsidian/x.md", PermissionError),
        ("img.png", FileNotFoundError),
        ("Lists", FileNotFoundError),
    ],
)
def test_read_refused(env, path, error):
    (env.vault / "Lists").mkdir()
    put(env, ".obsidian/x.md", "secret")
    put(env, "img.png", "png")
    with pytest.raises(error):
        env.docs.read(path)


def test_recent_human_edit_deferred(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    result = append(env, items=["milk"])
    assert (result.path, result.status) == (GROCERIES, "deferred")
    assert read(env) == "# Groceries\n" and changelog(env) == []
    assert env.memory.retry_deferred() == 0
    env.now[0] += 10
    assert env.memory.retry_deferred() == 1
    assert items(env) == [("milk", False)] and queued(env) == []


def test_queue_shared_with_memory_and_survives_restart(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    put(env, "Assistant/Memory/People/Mom.md", "# Mom\n", age=1)
    append(env, items=["milk"])
    env.memory.apply([MemoryOp(op="upsert", type="person", entity="Mom", fact="hi", source="kira")])
    check(env, "milk")  # waits behind the append
    assert [sorted(line) for line in queued(env)] == [["doc", "key"], ["key", "op"], ["doc", "key"]]
    env.now[0] += 10
    env.start()
    assert env.memory.retry_deferred() == 3
    assert items(env) == [("milk", True)] and queued(env) == []
    assert "- hi" in read(env, "Assistant/Memory/People/Mom.md")


def test_document_ops_kept_until_their_writer_exists(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    append(env, items=["milk"])
    env.now[0] += 10
    settings = HubSettings(vault_path=env.vault, data_dir=env.queue_file.parent, token="t")
    alone = MemoryWriter(settings, env.store, env.indexer, clock=lambda: env.now[0])
    assert alone.retry_deferred() == 0 and len(queued(env)) == 1


def test_queued_create_blocks_a_twin_and_orders_later_ops(env):
    env.indexer.record_change(GROCERIES)  # just deleted by the human
    assert create(env, body="- [ ] milk").status == "deferred"
    with pytest.raises(FileExistsError):
        create(env, title="GROCERIES")
    env.now[0] += 10
    assert check(env, "milk").status == "deferred"  # may not overtake the create
    assert env.memory.retry_deferred() == 2
    assert items(env) == [("milk", True)]


def test_queued_create_gives_way_to_a_human_file(env):
    env.indexer.record_change(GROCERIES)
    create(env, body="hub")
    put(env, "Lists/groceries.md", "human\n")
    env.now[0] += 10
    assert env.memory.retry_deferred() == 0
    assert os.listdir(env.vault / "Lists") == ["groceries.md"] and queued(env) == []


def test_create_over_a_note_with_a_queued_append_conflicts(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    append(env, items=["x"])
    before = queued(env)
    with pytest.raises(FileExistsError):
        create(env)
    assert queued(env) == before


def test_create_after_a_queued_delete_replaces_the_note(env):
    put(env, GROCERIES, "old version\n", age=1)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    assert create(env, body="new version").status == "deferred"
    with pytest.raises(FileExistsError):
        create(env)  # one create is already waiting
    for _ in range(2):  # the delete's own arrival may hold the create back once
        env.now[0] += 10
        env.memory.retry_deferred()
    assert read(env, f".trash/{GROCERIES}") == "old version\n"
    assert "new version" in read(env) and queued(env) == []


def test_ops_after_a_queued_delete(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    assert append(env, items=["x"]).status == "deferred"
    env.now[0] += 10
    assert env.memory.retry_deferred() == 1
    assert not (env.vault / GROCERIES).exists() and queued(env) == []


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        (b"---\na: b: [\n---\n- [ ] x\n", "frontmatter is not valid YAML"),
        (b"caf\xe9\n- [ ] x\n", "note is not valid UTF-8"),
    ],
)
def test_unreadable_note_is_left_alone(env, data, reason):
    path = put(env, GROCERIES, "")
    path.write_bytes(data)
    os.utime(path, (env.now[0] - 60,) * 2)
    for result in (append(env, items=["y"]), check(env, "x")):
        assert (result.status, result.reason) == ("skipped", reason)
    assert path.read_bytes() == data


@pytest.mark.parametrize(
    ("code", "status"), [(errno.ENOSPC, "deferred"), (errno.EACCES, "skipped")]
)
def test_write_errors(env, monkeypatch, code, status):
    put(env, GROCERIES, "# Groceries\n")

    def boom(*_, **__):
        raise OSError(code, "nope")

    monkeypatch.setattr(vaultio, "atomic_write", boom)
    assert append(env, items=["x"]).status == status


def test_changelog_failure_keeps_the_write(env):
    (env.vault / "Assistant/Changelog.md").mkdir(parents=True)
    assert create(env).status == "applied"


def test_list_filters_by_folder_and_since(env):
    put(env, "Lists/old.md", "---\ntype: list\nupdated: 2020-01-01\n---\n# Old\n")
    put(env, "Notes/n.md", "---\ntype: note\nupdated: 2026-01-02\n---\n# N\n")
    env.indexer.sync()
    create(env)
    paths = lambda result: [d.path for d in result.documents]
    assert paths(env.docs.list(None, None, None, None, 10))[-1] == "Lists/old.md"
    assert paths(env.docs.list("Lists", None, None, None, 10)) == [GROCERIES, "Lists/old.md"]
    assert paths(env.docs.list("Lists", None, "2025-01-01", None, 10)) == [GROCERIES]
    assert paths(env.docs.list(None, "note", None, None, 10)) == ["Notes/n.md"]
    assert paths(env.docs.list(None, None, None, "2020-12-31", 10)) == ["Lists/old.md"]
    assert len(env.docs.list(None, None, None, None, 1).documents) == 1
    assert env.docs.list(None, None, None, None, -1).documents == []
    [first] = env.docs.list("Lists", None, "2025-01-01", None, 10).documents
    assert (first.title, first.type, first.updated) == ("Groceries", "lists", str(today(env)))


def test_vault_search_request_bounds():
    assert VaultSearchRequest(query="x").k == 5
    for bad in ({"query": ""}, {"query": "x", "k": 0}, {"query": "x", "k": 51}):
        with pytest.raises(ValueError):
            VaultSearchRequest(**bad)


@pytest.mark.skipif(sys.platform != "linux", reason="renameat2 is Linux only")
def test_soft_delete_uses_a_no_replace_rename(env, monkeypatch):
    put(env, f".trash/{GROCERIES}", "older\n")
    put(env, GROCERIES, "newer\n")
    real, calls = vaultio._rename_flagged, []

    def spy(first, second, flag):
        done = False
        try:
            done = real(first, second, flag)
        finally:
            calls.append((second.name == "Groceries.md", flag, done))
        return done

    monkeypatch.setattr(vaultio, "_rename_flagged", spy)
    assert env.docs.delete(GROCERIES, "otto").status == "applied"
    assert calls == [(True, 1, False), (False, 1, True)]
    assert read(env, f".trash/{GROCERIES}") == "older\n"


def refused_delete(env, caplog):
    env.now[0] += 10
    assert env.memory.retry_deferred() == 0
    assert queued(env) == [] and "note changed since the delete was requested" in caplog.text
    assert [p for p in (env.vault / ".trash").rglob("*") if p.is_file()] == []
    assert not [line for line in changelog(env) if " delete " in line]


@pytest.mark.parametrize("restart", [False, True])
def test_deferred_delete_skips_if_note_changed(env, caplog, restart):
    path = put(env, GROCERIES, "# Groceries\n", age=1)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    path.write_text("# Groceries\nstill typing\n")
    os.utime(path, (env.now[0] - 1,) * 2)
    if restart:
        env.start()
    refused_delete(env, caplog)
    assert path.read_text() == "# Groceries\nstill typing\n"


def test_delete_of_a_file_changed_meanwhile_stays_undone(env, monkeypatch, caplog):
    path = put(env, GROCERIES, "old\n")
    real = vaultio.is_human_recent

    def edit_meanwhile(*args, **kwargs):
        result = real(*args, **kwargs)
        path.write_bytes(b"typed just now\n")
        return result

    monkeypatch.setattr(vaultio, "is_human_recent", edit_meanwhile)
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    monkeypatch.undo()
    refused_delete(env, caplog)
    assert path.read_bytes() == b"typed just now\n"


def test_deferred_delete_of_an_unchanged_note_applies_after_restart(env):
    put(env, GROCERIES, "# Groceries\n", age=1)
    env.docs.delete(GROCERIES, "otto")
    env.start()
    env.now[0] += 10
    assert env.memory.retry_deferred() == 1
    assert read(env, f".trash/{GROCERIES}") == "# Groceries\n"


def test_delete_queued_behind_an_append_keeps_the_note(env, caplog):
    put(env, GROCERIES, "# Groceries\n", age=1)
    append(env, items=["milk"])
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    env.now[0] += 10
    assert env.memory.retry_deferred() == 1  # the append
    env.now[0] += 10
    env.memory.retry_deferred()
    assert items(env) == [("milk", False)] and queued(env) == []
    assert "note changed since the delete was requested" in caplog.text


@pytest.mark.parametrize("appears", ["the queued create", "a human file"])
def test_delete_of_a_note_not_yet_there_never_trashes_it(env, caplog, appears):
    env.indexer.record_change(GROCERIES)
    assert create(env).status == "deferred"
    assert env.docs.delete(GROCERIES, "otto").status == "deferred"
    if appears == "a human file":
        put(env, GROCERIES, "human\n")
    for _ in range(2):
        env.now[0] += 10
        env.memory.retry_deferred()
    assert (env.vault / GROCERIES).is_file() and queued(env) == []
    assert "note changed since the delete was requested" in caplog.text


@pytest.mark.parametrize(
    "asked", ["lists/shopping.md", "LISTS/Shopping.md", "Lists/SHOPPING.md", "lists/Shopping.md"]
)
def test_read_matches_names_in_any_case_like_writes(env, asked):
    (env.vault / "Lists").mkdir(exist_ok=True)
    (env.vault / "Lists" / "Shopping.md").write_text("- [ ] milk\n", encoding="utf-8")
    # A file system that folds case answers to the asked name itself.
    expected = asked if (env.vault / asked).is_file() else "Lists/Shopping.md"
    doc = env.docs.read(asked)
    assert doc.path == expected
    assert [item.text for item in doc.items] == ["milk"]


def test_read_prefers_the_exact_path(env):
    for folder in ("Lists", "lists"):
        (env.vault / folder).mkdir(exist_ok=True)
    if len([p for p in env.vault.iterdir() if p.name.lower() == "lists"]) < 2:
        pytest.skip("this file system folds case")
    (env.vault / "Lists" / "a.md").write_text("upper\n", encoding="utf-8")
    (env.vault / "lists" / "a.md").write_text("lower\n", encoding="utf-8")
    assert env.docs.read("lists/a.md").body.strip() == "lower"
    assert env.docs.read("Lists/a.md").body.strip() == "upper"


@pytest.mark.parametrize("path", [".OBSIDIAN/x.md", ".Trash/x.md"])
def test_read_of_a_hidden_path_in_another_case_is_refused(env, path):
    for folder in (".obsidian", ".trash"):
        (env.vault / folder).mkdir(exist_ok=True)
        (env.vault / folder / "x.md").write_text("secret\n", encoding="utf-8")
    with pytest.raises(PermissionError):
        env.docs.read(path)


# ---------------------------------------------------------------- names in any case

_NOTE = "- [ ] milk\n"
_ACTIONS = {
    "append": lambda env, path: append(env, path, items=["eggs"]),
    "check": lambda env, path: check(env, "milk", path=path),
    "delete": lambda env, path: env.docs.delete(path, "otto"),
}


def done_to(env, action, note):
    if action == "delete":
        return not note.exists()
    wanted = "- [ ] eggs" if action == "append" else "- [x] milk"
    return wanted in note.read_text(encoding="utf-8")


@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize("asked", ["Tasks/x.md", "TASKS/X.md", "tasks/X.md"])
def test_write_matches_names_in_any_case_like_read(env, action, asked):
    note = put(env, "tasks/x.md", _NOTE)
    shown = env.docs.read(asked).path
    result = _ACTIONS[action](env, asked)
    assert (result.status, result.path) == ("applied", shown)
    assert done_to(env, action, note)
    assert [p.name for p in env.vault.iterdir() if p.name.lower() == "tasks"] == ["tasks"]


@pytest.mark.parametrize("action", _ACTIONS)
def test_deferred_write_in_another_case_applies_later(env, action):
    note = put(env, "tasks/x.md", _NOTE, age=1)
    assert _ACTIONS[action](env, "Tasks/x.md").status == "deferred"
    env.now[0] += 10
    env.start()
    assert env.memory.retry_deferred() == 1
    assert done_to(env, action, note)


@pytest.mark.parametrize("action", ["append", "check"])
def test_change_in_another_case_follows_a_queued_create(env, action):
    # A file in the way keeps the create queued: the note does not exist at request time.
    put(env, "tasks/other.md", "x\n")
    blocked = pytest.MonkeyPatch()
    blocked.setattr(vaultio, "atomic_write", lambda *args, **kwargs: False)
    assert create(env, "x", "Tasks", body="- [ ] milk").status == "deferred"
    assert _ACTIONS[action](env, "Tasks/X.md").status == "deferred"
    blocked.undo()
    env.now[0] += 10
    assert env.memory.retry_deferred() == 2
    assert done_to(env, action, env.vault / "tasks" / "x.md")


@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize(
    "asked",
    [
        "assistant/Memory/People/Mom.md",
        "ASSISTANT/memory/people/mom.md",
        "Assistant\u200b/Memory/People/Mom.md",
        "assi\u200bstant/Memory/People/Mom.md",
    ],
)
def test_assistant_in_another_case_stays_refused(env, action, asked):
    note = put(env, "Assistant/Memory/People/Mom.md", _NOTE)
    with pytest.raises(PermissionError):
        _ACTIONS[action](env, asked)
    assert note.read_text(encoding="utf-8") == _NOTE
    assert not (env.vault / ".trash").exists() and not env.queue_file.exists()


@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize("asked", [".OBSIDIAN/x.md", ".Trash/x.md"])
def test_hidden_folder_in_another_case_stays_refused(env, action, asked):
    notes = [put(env, f"{folder}/x.md", _NOTE) for folder in (".obsidian", ".trash")]
    with pytest.raises(PermissionError):
        _ACTIONS[action](env, asked)
    assert [note.read_text(encoding="utf-8") for note in notes] == [_NOTE, _NOTE]


# ---------------------------------------------------------------- names differing only in case


def twins(env, *notes):
    """Put each note; skip where the file system cannot hold two cases of a name."""
    paths = [put(env, rel, _NOTE) for rel in notes]
    real = [p.relative_to(env.vault).as_posix() for p in env.vault.rglob("*.md")]
    if not set(notes) <= set(real):
        pytest.skip("this file system folds case")
    return paths


def untouched(env, paths):
    assert [p.read_text(encoding="utf-8") for p in paths] == [_NOTE] * len(paths)
    assert not (env.vault / ".trash").exists() and not env.queue_file.exists()
    assert changelog(env) == []


@pytest.mark.parametrize("folder", ["Tasks", "tasks"])
def test_each_twin_folder_is_reached_by_its_own_name(env, folder):
    twins(env, "Tasks/a.md", "tasks/a.md", "Tasks/up.md", "tasks/low.md")
    own = "up" if folder == "Tasks" else "low"
    # A file name in another case still stays inside the folder that was named.
    assert env.docs.read(f"{folder}/{own.upper()}.md").path == f"{folder}/{own}.md"
    assert append(env, f"{folder}/{own.upper()}.md", items=["eggs"]).status == "applied"
    assert "eggs" in read(env, f"{folder}/{own}.md")
    result = create(env, "new", folder)
    assert (result.path, result.status) == (f"{folder}/new.md", "applied")


def test_a_third_spelling_of_a_twin_folder_creates_in_one_of_them(env):
    twins(env, "Tasks/a.md", "tasks/b.md")
    assert create(env, "new", "TASKS").path == "Tasks/new.md"
    assert not (env.vault / "TASKS").exists()


@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize(
    ("notes", "asked"),
    [
        (("Notes/Mom.md", "Notes/mom.md"), "Notes/MOM.md"),
        (("Notes/Mom.md", "Notes/mom.md"), "notes/MOM.md"),
        (("Notes/x.md", "notes/x.md"), "NOTES/x.md"),
        # Only one folder holds the file: which folder was meant is still a guess.
        (("Notes/x.md", "notes/y.md"), "NOTES/y.md"),
    ],
)
def test_a_name_matching_two_entries_is_refused(env, action, notes, asked):
    paths = twins(env, *notes)
    with pytest.raises(FileExistsError):
        _ACTIONS[action](env, asked)
    untouched(env, paths)


@pytest.mark.parametrize("action", _ACTIONS)
@pytest.mark.parametrize("own", ["Notes/Mom.md", "Notes/mom.md"])
def test_an_exact_name_acts_on_that_twin_only(env, action, own):
    paths = twins(env, "Notes/Mom.md", "Notes/mom.md")
    assert _ACTIONS[action](env, own).path == own
    other = next(p for p in paths if p.name != own.split("/")[1])
    assert done_to(env, action, env.vault / own)
    assert other.read_text(encoding="utf-8") == _NOTE


@pytest.mark.parametrize("action", _ACTIONS)
def test_twin_assistant_folders_stay_refused(env, action):
    paths = twins(env, "Assistant/x.md", "assistant/x.md")
    for asked in ("Assistant/x.md", "assistant/x.md", "ASSISTANT/x.md"):
        with pytest.raises(PermissionError):
            _ACTIONS[action](env, asked)
    assert [p.read_text(encoding="utf-8") for p in paths] == [_NOTE] * 2


@pytest.mark.parametrize("action", ["append", "check"])
def test_a_queued_change_is_dropped_if_its_name_has_become_ambiguous(env, caplog, action):
    put(env, "Notes/other.md", "x\n")
    with pytest.MonkeyPatch.context() as blocked:
        blocked.setattr(vaultio, "atomic_write", lambda *args, **kwargs: False)
        assert create(env, "mom", "Notes", body="- [ ] milk").status == "deferred"
        assert _ACTIONS[action](env, "Notes/MOM.md").status == "deferred"
    paths = twins(env, "Notes/Mom.md", "Notes/mom.md")
    env.now[0] += 10
    assert env.memory.retry_deferred() == 0
    assert queued(env) == [] and "name matches more than one note" in caplog.text
    assert [p.read_text(encoding="utf-8") for p in paths] == [_NOTE] * 2


def test_checklist_items_with_other_targets_stay_apart(env):
    create(env, body="- [ ] Email [[Alice|her]]\n- [ ] Email [[Beth|her]]")
    settle(env)
    assert check(env, "Email [[Alice|her]]").status == "applied"
    assert "- [x] Email [[Alice|her]]\n- [ ] Email [[Beth|her]]" in read(env)
    settle(env)
    assert append(env, items=["Email [[Cara|her]]", "email her"]).status == "applied"
    assert [text for text, _ in items(env)][2:] == ["Email [[Cara|her]]", "email her"]


def test_checklist_matching_does_not_look_through_links(env):
    create(env, body="- [ ] Call [[Mum]]")
    settle(env)
    assert check(env, "Call Mum").status == "skipped"
