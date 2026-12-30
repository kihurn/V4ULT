"""The Pi Brain layout: paths, seeds, the nightly index and the one-off migration."""

import os
from pathlib import Path

from test_scripts import files, load
from test_writer import env, op, read  # noqa: F401  (env is a fixture)

from v4ult_hub import vault_layout, vaultio
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder


def put(vault: Path, rel: str, data: bytes) -> None:
    path = vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_person_fact_lands_in_people(env):  # noqa: F811
    env.writer.apply([op("Likes tea", entity="Alex")])
    assert "Likes tea" in read(env, "people/Alex.md")


def test_profile_path(env):  # noqa: F811
    env.writer.apply([op("Tall", entity="me", type="profile")])
    assert "- Tall" in read(env, vault_layout.PROFILE)
    assert vault_layout.PROFILE == "me/me.md"


def test_seeds_never_overwrite(tmp_path):
    put(tmp_path, "README.md", b"mine")
    vaultio.seed_vault(tmp_path)
    assert (tmp_path / "README.md").read_bytes() == b"mine"
    for rel in vault_layout.SEEDS:
        assert (tmp_path / rel).is_file()
    agents = (tmp_path / "AGENTS.md").read_text(encoding="utf-8")
    assert "write_memory" in agents and "replace_document" in agents and "approve" not in agents
    readme = vault_layout.SEEDS["README.md"]  # the one on disk is the user's own
    assert "`Study/`" in readme and "`Log/`" in readme


def test_only_the_guides_are_seeded():
    assert set(vault_layout.SEEDS) == {"README.md", "AGENTS.md"}


def test_build_index_lists_pages_by_folder(tmp_path):
    put(tmp_path, "people/Alex.md", b"# Alex\n")
    put(tmp_path, "projects/Lifebot.md", b"# L\n")
    put(tmp_path, "topics/Empty/Deep.md", b"x")  # only direct children
    text = vault_layout.build_index(tmp_path)
    assert text.startswith("---\ngenerated: true\n---\n")
    assert "## projects\n- [[Lifebot]]" in text
    assert "## people\n- [[Alex]]" in text
    assert text.index("## projects") < text.index("## people")
    assert "## topics" not in text and "## places" not in text


def test_index_links_the_profile_not_a_namesake(tmp_path):
    vault = tmp_path / "vault"
    put(vault, "Notes/Me.md", b"# Me\n")
    settings = HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t")
    core = HubCore.build(settings, HashEmbedder())  # seeds me/me.md
    for rel in ("me/me.md", "Notes/Me.md"):
        core.indexer.index_path(rel)
    assert "- [[me/me|me]]" in vault_layout.build_index(vault)
    assert core.store.resolve_link("me/me") == "me/me.md"


def test_index_rewrite_skips_when_unchanged(env):  # noqa: F811
    put(env.vault, "people/Alex.md", b"# Alex\n")
    assert vaultio.rebuild_index(env.vault, env.indexer) is True
    path = env.vault / vault_layout.INDEX
    os.utime(path, (1_000_000, 1_000_000))
    assert vaultio.rebuild_index(env.vault, env.indexer) is False
    assert path.stat().st_mtime == 1_000_000
    put(env.vault, "people/Bo.md", b"# Bo\n")
    assert vaultio.rebuild_index(env.vault, env.indexer) is True
    assert "[[Bo]]" in path.read_text(encoding="utf-8")


def test_index_of_the_users_own_is_left_alone(env):  # noqa: F811
    put(env.vault, "index.md", b"# My own index\nprecious\n")
    put(env.vault, "people/Alex.md", b"# Alex\n")
    assert vaultio.rebuild_index(env.vault, env.indexer) is False
    assert (env.vault / "index.md").read_bytes() == b"# My own index\nprecious\n"


def test_index_is_readable_but_not_indexed_or_a_backlink(tmp_path):
    vault = tmp_path / "vault"
    put(vault, "projects/Lifebot.md", b"# Lifebot\n")
    settings = HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t")
    core = HubCore.build(settings, HashEmbedder())
    vaultio.rebuild_index(vault, core.indexer)
    core.indexer.index_path("index.md")
    core.indexer.index_path("projects/Lifebot.md")
    assert "[[Lifebot]]" in core.get_note("index.md").body
    assert core.store.backlinks("projects/Lifebot.md") == []


def test_migrate_replaces_the_seeded_profile(tmp_path):
    migrate = load("migrate_layout")
    put(tmp_path, "Assistant/Profile.md", b"# Mine\n- Tall\n")
    vaultio.seed_vault(tmp_path)  # a restarted hub seeds me/me.md
    (tmp_path / "Assistant/Profile.md").write_bytes(b"# Mine\n- Tall\n")
    assert migrate.main([str(tmp_path), "--apply"]) == 0
    assert (tmp_path / "me/me.md").read_bytes() == b"# Mine\n- Tall\n"
    assert not (tmp_path / "Assistant/Profile.md").exists()


def test_migrate_refuses_an_edited_profile_target(tmp_path):
    migrate = load("migrate_layout")
    put(tmp_path, "Assistant/Profile.md", b"# Old\n")
    put(tmp_path, "me/me.md", b"# Edited\n")
    assert migrate.main([str(tmp_path), "--apply"]) == 1
    assert (tmp_path / "me/me.md").read_bytes() == b"# Edited\n"


def test_migrate_keeps_spaces_in_a_link_and_lists_the_rest(tmp_path, capsys):
    migrate = load("migrate_layout")
    put(tmp_path, "Assistant/Memory/People/Alex.md", b"# Alex\n")
    put(tmp_path, "Assistant/Profile.md", b"# P\n")
    note = (
        b"[[ Assistant/Memory/People/Alex |A]] [[Profile]] [[assistant/memory/people/alex]] "
        b"[[Assistant/Memory/People/Alex.MD]] [x](Assistant/Memory/People/Alex.md) [[Alex]]\n"
    )
    put(tmp_path, "Notes/N.md", note)
    assert migrate.main([str(tmp_path)]) == 0
    out = capsys.readouterr().out
    for link in (
        "[[Profile]]",
        "[[assistant/memory/people/alex]]",
        "[[Assistant/Memory/People/Alex.MD]]",
        "](Assistant/Memory/People/Alex.md)",
    ):
        assert f"not relinked: Notes/N.md: {link}" in out
    assert "not relinked: Notes/N.md: [[Alex]]" not in out
    assert (tmp_path / "Notes/N.md").read_bytes() == note
    migrate.main([str(tmp_path), "--apply"])
    assert (tmp_path / "Notes/N.md").read_bytes().startswith(b"[[ people/Alex |A]] [[Profile]]")


def test_migrate_moves_and_relinks(tmp_path):
    migrate = load("migrate_layout")
    profile = "\ufeff---\r\ntype: profile\r\n---\r\n# Profile\r\n- Tall\r\n".encode()
    note = (
        "\ufeff# Trip\r\nSee [[Assistant/Memory/People/Alex|Alex]] and "
        "![[Assistant/Memory/Places/Ipoh.md#x]]\r\nplain [[Alex]]\n"
    ).encode()
    put(tmp_path, "Assistant/Profile.md", profile)
    put(tmp_path, "Assistant/Memory/People/Alex.md", b"# Alex\r\n")
    put(tmp_path, "Assistant/Memory/Places/Ipoh.md", b"# Ipoh\n")
    put(tmp_path, "Notes/Trip.md", note)

    before = files(tmp_path)
    assert migrate.main([str(tmp_path)]) == 0  # dry run
    assert files(tmp_path) == before

    assert migrate.main([str(tmp_path), "--apply"]) == 0
    after = files(tmp_path)
    assert after["me/me.md"] == profile
    assert after["people/Alex.md"] == b"# Alex\r\n"
    assert after["places/Ipoh.md"] == b"# Ipoh\n"
    assert (
        after["Notes/Trip.md"]
        == (
            "\ufeff# Trip\r\nSee [[people/Alex|Alex]] and ![[places/Ipoh.md#x]]\r\nplain [[Alex]]\n"
        ).encode()
    )
    assert not any(p.startswith("Assistant/") for p in after)

    assert migrate.main([str(tmp_path), "--apply"]) == 0  # second run changes nothing
    assert files(tmp_path) == after


def test_migrate_refuses_when_target_exists(tmp_path):
    migrate = load("migrate_layout")
    put(tmp_path, "Assistant/Profile.md", b"old")
    put(tmp_path, "Assistant/Memory/People/Alex.md", b"a")
    put(tmp_path, "people/Alex.md", b"other")
    before = files(tmp_path)
    assert migrate.main([str(tmp_path), "--apply"]) == 1
    assert files(tmp_path) == before


def test_migrate_leaves_fenced_links_alone(tmp_path, capsys):
    migrate = load("migrate_layout")
    put(tmp_path, "Assistant/Profile.md", b"# P\n")
    note = b"[[Assistant/Profile]]\n```\n[[Assistant/Profile]] [x](Assistant/Profile.md)\n```\n"
    put(tmp_path, "Notes/N.md", note)
    assert migrate.main([str(tmp_path), "--apply"]) == 0
    assert (tmp_path / "Notes/N.md").read_bytes() == note.replace(
        b"[[Assistant/Profile]]", b"[[me/me]]", 1
    )
    assert "not relinked" not in capsys.readouterr().out


def test_migrate_lists_existing_target_folders(tmp_path, capsys):
    migrate = load("migrate_layout")
    put(tmp_path, "People/Sam.md", b"# Sam\n")
    assert migrate.main([str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "already in People: People/Sam.md" in out and "memory notes" in out


def test_migrate_lists_what_it_leaves_and_removes_empty_folders(tmp_path, capsys):
    migrate = load("migrate_layout")
    put(tmp_path, "Assistant/Memory/People/Alex.md", b"# Alex\n")
    put(tmp_path, "Assistant/Memory/Misc/x.md", b"x\n")
    (tmp_path / "Assistant/Memory/People/Old/Deep").mkdir(parents=True)
    migrate.main([str(tmp_path)])
    assert "not moved: Assistant/Memory/Misc/x.md" in capsys.readouterr().out
    migrate.main([str(tmp_path), "--apply"])
    assert (tmp_path / "Assistant/Memory/Misc/x.md").is_file()
    assert not (tmp_path / "Assistant/Memory/People").exists()
    (tmp_path / "Assistant/Memory/Misc/x.md").unlink()
    (tmp_path / "Assistant/Memory/Misc").rmdir()
    migrate.main([str(tmp_path), "--apply"])
    assert not (tmp_path / "Assistant").exists()
