import os
import sys
import time
from hashlib import sha256

import pytest

from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_docs import DashboardDocs, VersionConflict
from v4ult_hub.dashboard_models import DeleteBody, MoveBody, PutBody, TickBody
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.vault_models import DocumentAppend

LOG = "Assistant/Changelog.md"
NOTE = "Notes/x.md"
TASK = "Tasks/ML Midterm.md"
BOM = "\ufeff"
linux = pytest.mark.skipif(sys.platform != "linux", reason="needs a case-sensitive file system")


class Clock:
    def __init__(self):
        self.now = time.time()

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def vault(tmp_path):
    return tmp_path / "vault"


@pytest.fixture
def core(tmp_path, vault, clock):
    settings = HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t")
    return HubCore.build(settings, HashEmbedder(), clock=clock)


@pytest.fixture
def docs(core, vault):
    return DashboardDocs(vault, core.indexer, core.documents, core.indexer.now)


def write(vault, rel, text):
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    return sha256(text.encode()).hexdigest()


def put(docs, rel, text, base=None):
    return docs.put(rel, PutBody(text=text, base_version=base))


def logged(vault):
    return [line for line in (vault / LOG).read_text("utf-8").split("\n") if line.startswith("- ")]


# -- put


def test_put_creates_with_null_base(docs, vault):
    text = "Groceries\n- [ ] milk\n"
    r = put(docs, "Notes/Groceries.md", text)
    assert (vault / "Notes/Groceries.md").read_bytes() == text.encode()
    assert r.version == sha256(text.encode()).hexdigest()
    assert (r.path, r.text, r.read_only) == ("Notes/Groceries.md", text, False)
    [line] = logged(vault)
    assert "create Notes/Groceries.md" in line and line.endswith("(source: dashboard)")
    assert "milk" not in line


def test_put_writes_exact_bytes_no_stamp(docs, vault):
    base = write(vault, NOTE, "---\ntype: notes\nupdated: 2020-01-01\n---\nold\n")
    text = "---\ntype: notes\nupdated: 2020-01-01\n---\nnew, no newline"
    put(docs, NOTE, text, base)
    assert (vault / NOTE).read_bytes() == text.encode()


def test_put_unchanged_text_is_noop(docs, vault):
    text = f"{BOM}# T\r\n\r\nline  \r\n"
    base = write(vault, NOTE, text)
    os.utime(vault / NOTE, (1_000_000, 1_000_000))
    got = docs.read(NOTE)
    assert (got.text, got.version) == (text, base)
    put(docs, NOTE, got.text, got.version)
    assert (vault / NOTE).read_bytes() == text.encode()
    assert (vault / NOTE).stat().st_mtime == 1_000_000
    assert not logged(vault)


def test_bom_and_crlf_survive_an_edit(docs, vault):
    base = write(vault, NOTE, f"{BOM}a\r\nb\r\n")
    put(docs, NOTE, f"{BOM}a\r\nc\r\n", base)
    assert (vault / NOTE).read_bytes() == f"{BOM}a\r\nc\r\n".encode()


def test_put_stale_base_is_conflict(docs, vault):
    base = write(vault, NOTE, "theirs")
    with pytest.raises(VersionConflict) as refused:
        put(docs, NOTE, "mine", "0" * 64)
    current = refused.value.current
    assert (current.text, current.version) == ("theirs", base)
    with pytest.raises(VersionConflict):
        put(docs, NOTE, "mine")  # a create over an existing note
    assert (vault / NOTE).read_bytes() == b"theirs"


def test_put_to_a_deleted_note_is_conflict_without_current(docs, vault):
    with pytest.raises(VersionConflict) as refused:
        put(docs, NOTE, "mine", "0" * 64)
    assert refused.value.current is None and not (vault / NOTE).exists()


def test_put_conflict_when_the_file_changes_during_the_write(docs, vault, monkeypatch):
    base = write(vault, NOTE, "old")

    def raced(path, *args, **kwargs):
        path.write_bytes(b"theirs")
        return False

    monkeypatch.setattr("v4ult_hub.vaultio.atomic_write", raced)
    with pytest.raises(VersionConflict) as refused:
        put(docs, NOTE, "mine", base)
    assert refused.value.current.text == "theirs" and not logged(vault)


def test_put_same_text_as_current_is_success(docs, vault):
    base = write(vault, NOTE, "same")
    assert put(docs, NOTE, "same", "0" * 64).version == base
    assert put(docs, NOTE, "same").version == base  # a retried create
    assert not logged(vault)


def test_put_into_assistant_is_forbidden(docs, vault):
    for rel in ("me/me.md", "assistant/new.md", "Assistant\u200b/new.md"):
        with pytest.raises(PermissionError):
            put(docs, rel, "x")
    assert not (vault / "Assistant/new.md").exists()


@pytest.mark.parametrize(
    "rel",
    [
        "../x.md",
        "/x.md",
        "Notes/../../x.md",
        "Notes\\x.md",
        "C:/x.md",
        ".obsidian/x.md",
        "Notes/.x.md",
        "Notes/\u200bx.md",
        "No\u200btes/x.md",
        "Notes/a:b.md",
        "Notes/x.txt",
        "Notes/x .md",
        "Notes/CON.md",
        f"Notes/{'x' * 300}.md",
        "Notes/x.sync-conflict-1.md",
    ],
)
def test_put_rejects_escaping_paths(docs, vault, rel):
    with pytest.raises(PermissionError):
        put(docs, rel, "x")
    assert not list(vault.parent.rglob("x*"))


def test_awkward_but_safe_names_are_accepted(docs, vault):
    conflict_copy = "Notes/Groceries (conflict, kihurn-iphone 2026-11-30 1405).md"
    names = ("Notes/Plan \U0001f680 (v2).md", "Root note.md", "New folder/Sub/n.md")
    for rel in (*names, conflict_copy):
        assert put(docs, rel, "x").path == rel
        assert (vault / rel).is_file()


def test_an_existing_long_name_stays_editable(docs, vault):
    rel = f"Imported/{'a' * 150}.md"
    base = write(vault, rel, "old")
    put(docs, rel, "new", base)
    assert (vault / rel).read_bytes() == b"new"


def test_put_below_a_file_is_forbidden(docs, vault):
    write(vault, NOTE, "x")
    with pytest.raises(PermissionError):
        put(docs, f"{NOTE}/y.md", "y")


@linux
def test_create_refuses_a_name_differing_only_in_case(docs, vault):
    write(vault, NOTE, "x")
    with pytest.raises(VersionConflict):
        put(docs, "Notes/X.md", "y")
    with pytest.raises(PermissionError):
        put(docs, "notes/new.md", "y")
    assert sorted(p.name for p in (vault / "Notes").iterdir()) == ["x.md"]


def test_put_ignores_human_grace(core, docs, vault, clock):
    base = write(vault, NOTE, "typed in Obsidian")
    os.utime(vault / NOTE, (clock.now - 1, clock.now - 1))
    core.indexer.record_change(NOTE, external=True)
    put(docs, NOTE, "typed in the dashboard", base)
    assert (vault / NOTE).read_bytes() == b"typed in the dashboard"
    assert not core.memory.queue.entries


def test_changelog_throttled_per_note(docs, vault, clock):
    version = put(docs, NOTE, "one").version
    for text in ("two", "three"):
        clock.now += 200
        version = put(docs, NOTE, text, version).version
    assert len(logged(vault)) == 1
    clock.now += 201  # 601 s after the logged line
    put(docs, NOTE, "four", version)
    assert len(logged(vault)) == 2 and "edit Notes/x.md" in logged(vault)[1]
    put(docs, "Notes/y.md", "y")  # another note has its own window
    assert len(logged(vault)) == 3


def test_a_failing_changelog_does_not_fail_the_write(docs, monkeypatch):
    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("v4ult_hub.vaultio.append_changelog", broken)
    assert put(docs, NOTE, "x").text == "x"


# -- delete and move


def test_delete_moves_to_trash(docs, vault):
    base = write(vault, NOTE, "bye")
    with pytest.raises(VersionConflict) as refused:
        docs.delete(NOTE, DeleteBody(base_version="0" * 64))
    assert refused.value.current.text == "bye" and (vault / NOTE).is_file()
    docs.delete(NOTE, DeleteBody(base_version=base))
    assert not (vault / NOTE).exists()
    assert (vault / ".trash" / NOTE).read_bytes() == b"bye"
    assert "delete Notes/x.md" in logged(vault)[-1]
    with pytest.raises(FileNotFoundError):
        docs.delete(NOTE, DeleteBody(base_version=base))


def test_delete_move_and_tick_in_assistant_are_forbidden(docs, vault):
    memory = "Assistant/Memory/m.md"
    base = write(vault, memory, "x")
    own = write(vault, NOTE, "y")
    with pytest.raises(PermissionError):
        docs.delete(memory, DeleteBody(base_version=base))
    with pytest.raises(PermissionError):
        docs.move(memory, MoveBody(to="Notes/m.md", base_version=base))
    with pytest.raises(PermissionError):
        docs.move(NOTE, MoveBody(to="Assistant/x.md", base_version=own))
    with pytest.raises(PermissionError):
        docs.tick(memory, TickBody(done=True, base_version=base))
    assert (vault / memory).read_bytes() == b"x" and (vault / NOTE).is_file()


def test_move_renames_and_logs(core, docs, vault):
    base = write(vault, NOTE, "keep me")
    write(vault, "Notes/taken.md", "other")
    with pytest.raises(VersionConflict) as refused:
        docs.move(NOTE, MoveBody(to="Notes/taken.md", base_version=base))
    assert refused.value.current is None
    assert (vault / "Notes/taken.md").read_bytes() == b"other"
    with pytest.raises(VersionConflict) as refused:
        docs.move(NOTE, MoveBody(to="Notes/new.md", base_version="0" * 64))
    assert refused.value.current.text == "keep me"
    for bad in ("../x.md", "Notes/\u200bx.md", ".trash/x.md"):
        with pytest.raises(PermissionError):
            docs.move(NOTE, MoveBody(to=bad, base_version=base))
    core.indexer.sync()
    moved = docs.move(NOTE, MoveBody(to="Other/new.md", base_version=base))
    assert (moved.path, moved.version) == ("Other/new.md", base)
    assert not (vault / NOTE).exists()
    assert (vault / "Other/new.md").read_bytes() == b"keep me"
    indexed = core.store.note_mtimes()
    assert "Other/new.md" in indexed and NOTE not in indexed
    assert "move Notes/x.md: to Other/new.md" in logged(vault)[-1]
    with pytest.raises(FileNotFoundError):
        docs.move(NOTE, MoveBody(to="Notes/new.md", base_version=base))


def test_move_to_the_same_path_changes_nothing(docs, vault):
    base = write(vault, NOTE, "x")
    assert docs.move(NOTE, MoveBody(to=NOTE, base_version=base)).path == NOTE
    assert not logged(vault)


def test_move_puts_back_a_note_that_changed_underneath(docs, vault, monkeypatch):
    base = write(vault, NOTE, "old")
    real = os.link

    def raced(source, target, *args, **kwargs):
        monkeypatch.setattr("os.link", real)
        (vault / NOTE).write_bytes(b"theirs")
        return real(source, target, *args, **kwargs)

    monkeypatch.setattr("v4ult_hub.vaultio._renameat2", None)
    monkeypatch.setattr("os.link", raced)
    with pytest.raises(VersionConflict) as refused:
        docs.move(NOTE, MoveBody(to="Notes/new.md", base_version=base))
    assert refused.value.current.text == "theirs"
    assert (vault / NOTE).read_bytes() == b"theirs" and not (vault / "Notes/new.md").exists()


# -- tick


def test_tick_sets_status_and_first_box(docs, vault):
    text = "---\ntype: task\nstatus: todo\n---\n- [ ] ML Midterm\n- [ ] other\n"
    base = write(vault, TASK, text)
    ticked = docs.tick(TASK, TickBody(done=True, base_version=base))
    done = text.replace("status: todo", "status: done").replace("[ ] ML", "[x] ML")
    assert ticked.text == done and (vault / TASK).read_bytes() == done.encode()
    assert "tick Tasks/ML Midterm.md" in logged(vault)[-1]
    back = docs.tick(TASK, TickBody(done=False, base_version=ticked.version))
    assert back.text == text and len(logged(vault)) == 2
    with pytest.raises(VersionConflict) as refused:
        docs.tick(TASK, TickBody(done=True, base_version=ticked.version))
    assert refused.value.current.text == text


def test_tick_keeps_bom_crlf_and_works_without_a_box(docs, vault):
    text = f"{BOM}---\r\ntype: task\r\nstatus: in_progress\r\n---\r\nbody\r\n"
    base = write(vault, TASK, text)
    ticked = docs.tick(TASK, TickBody(done=True, base_version=base))
    assert ticked.text == text.replace("in_progress", "done")


def test_tick_flips_the_first_open_box_and_untick_the_first_done_one(docs, vault):
    base = write(vault, TASK, "---\nstatus: todo\n---\n- [x] a\n- [ ] b\n")
    ticked = docs.tick(TASK, TickBody(done=True, base_version=base))
    assert ticked.text == "---\nstatus: done\n---\n- [x] a\n- [x] b\n"
    base = write(vault, TASK, "---\nstatus: done\n---\n- [x] a\n- [ ] b\n")
    back = docs.tick(TASK, TickBody(done=False, base_version=base))
    assert back.text == "---\nstatus: todo\n---\n- [ ] a\n- [ ] b\n"


def test_tick_without_frontmatter_flips_only_the_box(docs, vault):
    text = f"{BOM}Shop\r\n- [ ] milk\r\n"
    base = write(vault, NOTE, text)
    ticked = docs.tick(NOTE, TickBody(done=True, base_version=base))
    assert ticked.text == text.replace("[ ]", "[x]")
    assert (vault / NOTE).read_bytes() == ticked.text.encode()
    # Nothing left to tick: not a byte changes, mixed line endings included.
    base = write(vault, NOTE, "a\r\n- [x] b\n")
    assert docs.tick(NOTE, TickBody(done=True, base_version=base)).version == base
    assert (vault / NOTE).read_bytes() == b"a\r\n- [x] b\n"


def test_tick_needs_frontmatter_or_a_box(docs, vault):
    base = write(vault, NOTE, "just text\n")
    with pytest.raises(ValueError):
        docs.tick(NOTE, TickBody(done=True, base_version=base))
    assert (vault / NOTE).read_bytes() == b"just text\n" and not logged(vault)


# -- agents


@pytest.mark.parametrize("how", ["put", "tick", "move"])
def test_agent_writes_wait_while_the_user_is_writing(core, docs, vault, clock, how):
    base = write(vault, NOTE, "- [ ] a\n")
    os.utime(vault / NOTE, (1_000_000, 1_000_000))  # nobody has touched it lately
    rel = NOTE
    if how == "put":
        put(docs, rel, "- [ ] typed\n", base)
    elif how == "tick":
        docs.tick(rel, TickBody(done=True, base_version=base))
    else:
        rel = "Notes/renamed.md"
        docs.move(NOTE, MoveBody(to=rel, base_version=base))
    before = (vault / rel).read_bytes()
    clock.now += 4
    append = DocumentAppend(items=["eggs"], source="otto")
    assert core.documents.append(rel, append).status == "deferred"
    assert (vault / rel).read_bytes() == before
    # The dashboard itself does not wait.
    current = docs.read(rel)
    assert put(docs, rel, "- [ ] more\n", current.version).text == "- [ ] more\n"
    clock.now += 6
    core.memory.retry_deferred()
    assert b"eggs" in (vault / rel).read_bytes()


# -- list and read


def test_list_skips_hidden_and_marks_assistant(docs, vault):
    version = write(vault, "Notes/Sub/a.md", "a")
    write(vault, "Root.md", "r")
    write(vault, "Assistant/Memory/m.md", "m")
    for rel in (
        ".obsidian/o.md",
        ".trash/t.md",
        ".stfolder/s.md",
        "Notes/.hidden.md",
        "Notes/a.sync-conflict-1.md",
        "Notes/~syncthing~a.md",
        "Notes/pic.png",
    ):
        write(vault, rel, "no")
    (vault / "Notes/latin1.md").write_bytes(b"caf\xe9")
    found = {meta.path: meta for meta in docs.list()}
    assert set(found) == {
        "AGENTS.md",
        "Assistant/Lexicon.md",
        "Assistant/Memory/m.md",
        "README.md",
        "me/me.md",
        "me/work-activity-log.md",
        "me/working-preferences.md",
        "Notes/Sub/a.md",
        "Root.md",
    }
    a = found["Notes/Sub/a.md"]
    assert (a.title, a.folder, a.version, a.read_only) == ("a", "Notes/Sub", version, False)
    assert a.modified == (vault / "Notes/Sub/a.md").stat().st_mtime
    assert found["Root.md"].folder == ""
    assert found["Assistant/Memory/m.md"].read_only


def test_read(docs, vault):
    assert docs.read("me/me.md").read_only
    for rel in ("Notes/none.md", "Notes/x.txt", "Notes"):
        with pytest.raises(FileNotFoundError):
            docs.read(rel)
    write(vault, ".obsidian/o.md", "secret")
    for rel in ("../x.md", ".obsidian/o.md"):
        with pytest.raises(PermissionError):
            docs.read(rel)


def test_a_symlink_out_of_the_vault_is_neither_listed_nor_followed(docs, vault, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("secret")
    (vault / "Notes").mkdir()
    try:
        (vault / "Notes/link.md").symlink_to(outside)
    except OSError:
        pytest.skip("symlinks need a privilege here")
    assert "Notes/link.md" not in {meta.path for meta in docs.list()}
    with pytest.raises(PermissionError):
        docs.read("Notes/link.md")
    with pytest.raises(PermissionError):
        put(docs, "Notes/link.md", "x", sha256(b"secret").hexdigest())
    assert outside.read_text() == "secret"
