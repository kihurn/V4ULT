import pytest

from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.projects import MAX_CHARS, project_context


@pytest.fixture
def core(tmp_path):
    settings = HubSettings(vault_path=tmp_path / "vault", data_dir=tmp_path / "data", token="t")
    return HubCore.build(settings, HashEmbedder())


def note(core, rel, text):
    path = core.settings.vault_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    core.indexer.sync()


def page(core, name, head="status: active", body="Makes things. More text."):
    note(core, f"projects/{name}.md", f"---\n{head}\n---\n# {name}\n\n{body}\n")


def current(core, folder):
    lines = project_context(core, folder).split("\n")
    return next((line.split(": ", 1)[1] for line in lines if line.startswith("## Current")), None)


def test_no_projects_gives_nothing(core):
    assert project_context(core) == project_context(core, "C:/work/x") == ""


def test_lists_active_projects_by_name(core):
    page(
        core,
        "beta",
        "status: In Progress\nchecked: 2026-12-30",
        "Status: busy\n\n## Goal\nSorts [[Alpha|the alpha]] files. Then more.",
    )
    page(core, "Alpha", body="A" * 100)
    page(core, "Done", "status: done")
    page(core, "Bare", body="## Only a heading")
    page(core, "Broken", "status: active\nfolders: [: [")
    page(core, "Odd", "status: [active]")
    note(
        core,
        "projects/Alpha.sync-conflict-20260101-000000-ABCDEFG.md",
        "---\nstatus: active\n---\n",
    )
    assert project_context(core) == (
        f"- Alpha (active): {'A' * 69}…\n"
        "- Bare (active)\n"
        "- beta (in progress, checked 2026-12-30): Sorts the alpha files."
    )


def test_matching_folder(core):
    page(core, "Alpha", "status: done\nfolders: 'D:\\\\Projects\\\\Alpha\\\\'")
    page(core, "Web", "folders:\n- d:/projects//alpha/web\n- ''\n- /\n- 7")
    assert current(core, "D:/Projects/Alpha") == "Alpha"  # a page of any status can match
    assert current(core, "d:\\PROJECTS\\alpha\\") == "Alpha"
    assert current(core, "D:/Projects/Alpha/.worktrees/fix") == "Alpha"
    assert current(core, "D:/Projects/Alpha/web/src") == "Web"  # the longest match
    assert current(core, "D:/Projects/Alpha2") is None
    assert current(core, "/elsewhere") is None
    assert current(core, "") is None


def test_matched_page_follows_the_list_without_its_heading(core):
    page(core, "Alpha", "status: active\nfolders: /src/alpha", "Makes things.\n\n## Next\n- ship")
    assert project_context(core, "/src/alpha") == (
        "- Alpha (active): Makes things.\n\n"
        "## Current project: Alpha\nMakes things.\n\n## Next\n- ship"
    )


def test_reply_is_capped_and_cut_on_a_line_end(core):
    for number in range(12):
        page(core, f"P{number:02}", body="word " * 30)
    lines = "\n".join(f"- line {n} " + "y" * 40 for n in range(200))
    page(core, "Alpha", "status: active\nfolders: /a", lines)
    got = project_context(core, "/a")
    assert len(got) <= MAX_CHARS and got.count("\n- P") >= 11
    assert got.endswith("y" * 40 + "\n(cut: read projects/Alpha.md for the rest)")
    page(core, "Alpha", "status: active\nfolders: /a", "z" * 5000)  # one line: nothing to keep
    assert project_context(core, "/a").endswith(
        "## Current project: Alpha\n(cut: read projects/Alpha.md for the rest)"
    )


def test_a_list_too_long_says_how_many_are_left_out(core):
    for number in range(60):
        page(core, f"Project {number:02}", body="word " * 30)
    got = project_context(core)
    shown = got.count("\n- ") + 1
    assert len(got) <= MAX_CHARS and got.endswith(f"\n({60 - shown} more)")
    page(core, "Alpha", "status: active\nfolders: /a", "body\n" * 500)
    got = project_context(core, "/a")
    assert len(got) <= MAX_CHARS and "## Current project: Alpha\n" in got and " more)" in got


def test_newer_linked_notes_are_named(core):
    page(core, "Alpha", "status: active\nchecked: 2026-06-01\nfolders: /a")
    for rel, day in [
        ("Notes/a.md", "2026-06-02"),
        ("Notes/b.md", "2026-06-03"),
        ("Notes/c.md", "2026-06-04"),
        ("Notes/d.md", "2026-06-05"),
        ("Notes/same.md", "2026-06-01"),
        ("Log/x.md", "2026-07-01"),
        ("inbox/y.md", "2026-07-01"),
        ("projects/Other.md", "2026-07-01"),
    ]:
        note(core, rel, f"---\nupdated: {day}\n---\nsee [[Alpha]]\n")
    got = project_context(core, "/a")
    assert "\n\nNewer than this page: Notes/d.md, Notes/c.md, Notes/b.md\n\n## Current" in got
