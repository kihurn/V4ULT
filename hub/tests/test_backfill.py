"""The one-off script that links facts already in the vault: it must change nothing else."""

import os
import time
import unicodedata

import pytest
from test_scripts import files, load

from v4ult_hub import vaultio
from v4ult_hub.writer import normalize_fact

MEMORY = "Assistant/Memory"
MUM = f"{MEMORY}/People/Mum.md"
OLD = time.time() - 3600
NFD_LINE = unicodedata.normalize("NFD", "- Café near Ipoh")
# BOM, CRLF but one bare LF, odd frontmatter, no final newline: all must stay.
MUM_BYTES = (
    "﻿---\r\ntype:   person   # mine\r\naliases: [Ipoh]\r\n---\r\n# Mum in Ipoh\r\n"
    "Prose about Ipoh.\r\n"
    "- Lives in Ipoh  \r\n"
    "  * born in ipoh.\n"
    "- Loves [[Ipoh]] and Ipoh\r\n"
    "```\r\n- code Ipoh\r\n```\r\n"
    f"{NFD_LINE}\r\n"
    "- Last: Ipoh"
).encode()


@pytest.fixture(scope="module")
def backfill():
    return load("backfill_links")


def put(vault, rel, data):
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    os.utime(path, (OLD, OLD))
    return path


@pytest.fixture
def vault(tmp_path):
    vault = tmp_path / "vault"
    put(vault, MUM, MUM_BYTES)
    put(vault, f"{MEMORY}/Places/Ipoh.md", "# Ipoh\n- Mum's town\n")
    put(vault, "Notes/Trip.md", "- Drive to Ipoh with Mum\n")
    put(vault, "Assistant/Profile.md", "# Profile\n- From Ipoh\n")
    put(vault, "Assistant/Sessions/2026/01/s.md", "- talked about Ipoh\n")
    return vault


def run(backfill, vault, *more):
    return backfill.main(["--vault", str(vault), *more])


def test_dry_run_prints_a_diff_and_writes_nothing(backfill, vault, capsys):
    before = files(vault)
    assert run(backfill, vault) == 0
    assert files(vault) == before
    out = capsys.readouterr().out
    assert f"--- a/{MUM}" in out
    assert "-- Lives in Ipoh" in out and "+- Lives in [[Ipoh]]" in out
    assert "+- [[Mum]]'s town" in out
    assert "2 notes, 4 facts would change" in out
    assert "Notes/Trip.md" not in out and "Profile.md" not in out


def test_apply_changes_only_the_fact_lines(backfill, vault, capsys):
    before = files(vault)
    assert run(backfill, vault, "--apply") == 0
    after = files(vault)
    changed = {rel for rel in after if after[rel] != before.get(rel)}
    assert changed == {MUM, f"{MEMORY}/Places/Ipoh.md", "Assistant/Changelog.md"}
    expected = (
        MUM_BYTES.replace(b"- Lives in Ipoh  ", b"- Lives in [[Ipoh]]  ")
        .replace(b"born in ipoh.", b"born in [[Ipoh|ipoh]].")
        .replace(b"- Last: Ipoh", b"- Last: [[Ipoh]]")
    )
    assert after[MUM] == expected
    assert after[f"{MEMORY}/Places/Ipoh.md"] == b"# Ipoh\n- [[Mum]]'s town\n"
    log = after["Assistant/Changelog.md"].decode()
    assert log.count("(source: backfill_links)") == 4
    assert "link person/Mum: Lives in Ipoh (source" in log
    assert "2 notes, 4 facts changed" in capsys.readouterr().out
    for old, new in zip(before[MUM].splitlines(), after[MUM].splitlines(), strict=True):
        assert normalize_fact(old.decode()) == normalize_fact(new.decode())


def test_a_second_run_finds_nothing(backfill, vault, capsys):
    run(backfill, vault, "--apply")
    for path in vault.rglob("*.md"):
        os.utime(path, (OLD, OLD))
    before = files(vault)
    capsys.readouterr()
    assert run(backfill, vault, "--apply") == 0
    assert files(vault) == before
    assert "0 notes, 0 facts changed" in capsys.readouterr().out


def test_recently_edited_note_is_reported_and_left(backfill, vault, capsys):
    os.utime(vault / MUM)
    assert run(backfill, vault, "--apply") == 1
    assert (vault / MUM).read_bytes() == MUM_BYTES
    assert f"SKIPPED {MUM}: edited just now" in capsys.readouterr().out
    assert b"[[Mum]]" in (vault / f"{MEMORY}/Places/Ipoh.md").read_bytes()


def test_note_changed_meanwhile_is_reported_and_left(backfill, vault, capsys, monkeypatch):
    real = vaultio.is_human_recent

    def edit_meanwhile(path, *args, **kwargs):
        result = real(path, *args, **kwargs)
        path.write_bytes(b"- typed just now\n")
        return result

    monkeypatch.setattr(vaultio, "is_human_recent", edit_meanwhile)
    assert run(backfill, vault, "--apply") == 1
    assert (vault / MUM).read_bytes() == b"- typed just now\n"
    assert f"SKIPPED {MUM}: changed while linking" in capsys.readouterr().out
    assert not (vault / "Assistant/Changelog.md").exists()


def test_unreadable_note_is_reported(backfill, vault, capsys):
    bad = put(vault, f"{MEMORY}/People/Bad.md", b"- Ipoh caf\xe9\n")
    assert run(backfill, vault, "--apply") == 1
    assert bad.read_bytes() == b"- Ipoh caf\xe9\n"
    assert f"SKIPPED {MEMORY}/People/Bad.md: not valid UTF-8" in capsys.readouterr().out


def test_sync_conflicts_and_nested_folders_are_left(backfill, vault):
    conflict = put(vault, f"{MEMORY}/People/Mum.sync-conflict-1.md", "- Ipoh\n")
    nested = put(vault, f"{MEMORY}/People/Old/Aunt.md", "- Ipoh\n")
    run(backfill, vault, "--apply")
    assert conflict.read_bytes() == nested.read_bytes() == b"- Ipoh\n"


@pytest.mark.parametrize("folder", [False, True], ids=["note", "folder"])
def test_symlink_into_the_users_notes_is_never_written(backfill, vault, folder):
    user = put(vault, "Notes/Mine.md", "- I like Ipoh\n")
    link = vault / MEMORY / ("Events" if folder else "People/Mine.md")
    try:
        link.symlink_to(user.parent if folder else user, target_is_directory=folder)
    except OSError:
        pytest.skip("symlinks are not available")
    run(backfill, vault, "--apply")
    assert user.read_bytes() == b"- I like Ipoh\n" and link.is_symlink()


def test_vault_without_memory_notes(backfill, tmp_path, capsys):
    put(tmp_path, "Notes/A.md", "- x\n")
    before = files(tmp_path)
    assert run(backfill, tmp_path, "--apply") == 0
    assert files(tmp_path) == before
    assert "0 notes, 0 facts changed" in capsys.readouterr().out


def test_missing_vault_is_refused(backfill, tmp_path):
    with pytest.raises(SystemExit):
        run(backfill, tmp_path / "nope")
    assert not (tmp_path / "nope").exists()
