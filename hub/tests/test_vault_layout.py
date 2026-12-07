"""The Pi Brain layout: paths, seeds, the nightly index and the one-off migration."""

import os
from pathlib import Path

from test_scripts import files, load
from test_writer import env, op, read  # noqa: F401  (env is a fixture)

from v4ult_hub import vault_layout, vaultio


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
    assert "write_memory" in (tmp_path / "AGENTS.md").read_text(encoding="utf-8")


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


def test_index_rewrite_skips_when_unchanged(tmp_path):
    put(tmp_path, "people/Alex.md", b"# Alex\n")
    assert vault_layout.rebuild_index(tmp_path) is True
    path = tmp_path / vault_layout.INDEX
    os.utime(path, (1_000_000, 1_000_000))
    assert vault_layout.rebuild_index(tmp_path) is False
    assert path.stat().st_mtime == 1_000_000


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
