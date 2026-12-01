import pytest

from v4ult_hub.cleanup import check_note, scan


def vault_with(root, files: dict[str, str]):
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    return scan(root)


def check(root, files, rel, kind=None):
    _, names = vault_with(root, files)
    hits = check_note(rel, files[rel], names)
    return [hit for hit in hits if kind in (None, hit.item.kind)]


def task(status, box, extra=""):
    return f"---\ntype: task\nstatus: {status}\n---\n{extra}- [{box}] milk\n- [ ] eggs\n"


# -- reminder_mismatch


@pytest.mark.parametrize(
    ("status", "box", "wanted"),
    [("done", " ", "x"), ("todo", "x", " "), ("in_progress", "X", " "), ("Done", " ", "x")],
)
def test_mismatch_flips_only_the_first_box(tmp_path, status, box, wanted):
    text = task(status, box)
    [hit] = check(tmp_path, {"Tasks/Milk.md": text}, "Tasks/Milk.md")
    assert (hit.item.kind, hit.item.fixable) == ("reminder_mismatch", True)
    assert (hit.item.path, hit.item.title) == ("Tasks/Milk.md", "Milk")
    assert hit.fixed == text.replace(f"- [{box}] milk", f"- [{wanted}] milk")


@pytest.mark.parametrize(("status", "box"), [("done", "x"), ("done", "X"), ("todo", " ")])
def test_agreeing_task_is_fine(tmp_path, status, box):
    assert check(tmp_path, {"Tasks/Milk.md": task(status, box)}, "Tasks/Milk.md") == []


def test_mismatch_skips_boxes_in_code(tmp_path):
    text = "---\nstatus: todo\n---\n```\n- [x] example\n```\n~~~\n- [x] unclosed\n"
    assert check(tmp_path, {"Tasks/Milk.md": text}, "Tasks/Milk.md") == []


def test_mismatch_keeps_bom_and_mixed_line_endings(tmp_path):
    text = "﻿---\r\ntype: task\r\nstatus: done\n---\r\nintro\n  - [ ] milk  \r\nend"
    [hit] = check(tmp_path, {"Tasks/Milk.md": text}, "Tasks/Milk.md")
    assert hit.fixed == text.replace("[ ]", "[x]")


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Tasks/A.md", "- [x] no status\n"),
        ("Tasks/A.md", "---\ntype: task\n---\n- [x] no status\n"),
        ("Notes/A.md", "---\nstatus: draft\n---\n- [x] not a task\n"),
        ("Assistant/A.md", task("done", " ")),
        ("Tasks/A.md", "---\n: [\n---\n- [x] bad yaml\n"),
    ],
)
def test_not_a_reminder(tmp_path, rel, text):
    assert check(tmp_path, {rel: text}, rel, "reminder_mismatch") == []


# -- empty_note


@pytest.mark.parametrize(
    "text",
    [
        "",
        "\n \n",
        "﻿",
        "# Idea\r\n\r\n",
        "---\ntype: note\ncreated: 2026-01-01\n---\n# Idea\n",
        "---\n---\n",
    ],
)
def test_empty_note(tmp_path, text):
    [hit] = check(tmp_path, {"Notes/Idea.md": text}, "Notes/Idea.md")
    assert (hit.item.kind, hit.item.fixable, hit.fixed) == ("empty_note", True, None)


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Notes/Idea.md", "x"),
        ("Notes/Idea.md", "# call mum\n"),
        ("Notes/Idea.md", "# Idea\n# Idea\n"),
        ("Notes/Idea.md", "## Idea\n"),
        ("Notes/Idea.md", "![[photo.png]]\n"),
        ("Notes/Idea.md", "---\nbuy milk\n---\n"),  # two rules around text, not frontmatter
        ("Tasks/Idea.md", ""),
        ("Notes/Idea.md", "---\ntype: task\nstatus: todo\n---\n"),
        ("Assistant/Idea.md", ""),
    ],
)
def test_not_empty(tmp_path, rel, text):
    assert check(tmp_path, {rel: text}, rel, "empty_note") == []


# -- broken_link


def test_broken_link(tmp_path):
    text = "[[Gone]] [[gone|again]] [[Here]] [[sub/here.md#part]] [[#top]] ![[lost.png]]\n"
    files = {"Notes/A.md": text, "Lists/Here.md": "x"}
    hits = check(tmp_path, files, "Notes/A.md")
    assert [(h.item.kind, h.item.detail, h.item.fixable) for h in hits] == [
        ("broken_link", "[[Gone]]", False),
        ("broken_link", "[[gone]]", False),
    ]


def test_links_in_code_are_not_broken(tmp_path):
    text = "`[[a]]`\n<!-- [[c]] -->\n```\n[[b]]\n```\n~~~\n[[d]]\n"
    assert check(tmp_path, {"Notes/A.md": text}, "Notes/A.md") == []


def test_links_to_other_files_are_not_broken(tmp_path):
    files = {
        "Notes/A.md": "[[scan.pdf]] [[Changelog]] [[Resnet v1.5]]\n",
        "Notes/Attachments/scan.pdf": "x",
        "Assistant/Changelog.md": "x",
        "Notes/Resnet v1.5.md": "x",
    }
    assert check(tmp_path, files, "Notes/A.md", "broken_link") == []


def test_link_into_the_trash_is_broken(tmp_path):
    files = {"Notes/A.md": "[[Old]]\n", ".trash/Old.md": "x"}
    assert len(check(tmp_path, files, "Notes/A.md", "broken_link")) == 1


# -- sync_conflict


@pytest.mark.parametrize(
    ("rel", "original"),
    [
        ("Notes/A.sync-conflict-20261201-101010-ABCDEFG.md", "Notes/A.md"),
        ("A (conflict, iPhone 2026-12-01 1010).md", "A.md"),
        ("Notes/A (b) (conflict, My Mac 2026-12-01 1010) 2.md", "Notes/A (b).md"),
    ],
)
def test_conflict_copies(tmp_path, rel, original):
    [hit] = check(tmp_path, {rel: "[[Gone]]"}, rel)  # a copy gets no other check
    assert (hit.item.kind, hit.item.fixable) == ("sync_conflict", False)
    assert hit.item.detail == f"conflict copy of {original}"


def test_scan_lists_notes_and_skips_hidden_and_changelog(tmp_path):
    notes, _ = vault_with(
        tmp_path,
        {
            "Notes/A.md": "",
            "Notes/A.sync-conflict-1.md": "",
            ".trash/B.md": "",
            ".obsidian/C.md": "",
            "Assistant/Changelog.md": "",
            "Notes/pic.png": "",
        },
    )
    assert notes == ["Notes/A.md", "Notes/A.sync-conflict-1.md"]


def test_ids_are_stable_and_distinct(tmp_path):
    files = {"Tasks/Milk.md": task("done", " ")}
    [one] = check(tmp_path, files, "Tasks/Milk.md")
    [same] = check(tmp_path, {"Tasks/Milk.md": task("done", " ", "note\n\n")}, "Tasks/Milk.md")
    [other] = check(tmp_path, {"Tasks/Milk.md": task("todo", "x")}, "Tasks/Milk.md")
    assert one.item.id == same.item.id != other.item.id


# -- link_suggestion


def suggest(root, text, *titles, rel="Notes/Mine.md"):
    files = {rel: text} | {t if "/" in t else f"Notes/{t}.md": "x" for t in titles}
    return check(root, files, rel, "link_suggestion")


@pytest.mark.parametrize(
    ("title", "qualifies"),
    [
        ("SSS", True),
        ("CVNLP", True),
        ("Project Ideas", True),
        ("ITS65504", True),
        ("iPhone", True),
        ("assignment", False),
        ("Questions", False),
        ("AI", False),  # under three characters
    ],
)
def test_which_titles_qualify(tmp_path, title, qualifies):
    assert bool(suggest(tmp_path, f"about {title} today\n", title)) is qualifies


def test_suggestion_wraps_the_one_phrase(tmp_path):
    head = "﻿---\r\naliases: [x]\r\n---\r\n"
    text = head + "See Project Ideas, then\nProject Ideas  \r\n"
    [hit] = suggest(tmp_path, text, "Project Ideas")
    assert hit.item.fixable
    assert hit.item.detail == "Project Ideas -> Notes/Project Ideas.md"
    assert hit.fixed == text.replace("See Project Ideas", "See [[Project Ideas]]")


def test_suggestion_keeps_the_text_as_written(tmp_path):
    [hit] = suggest(tmp_path, "my project ideas.\n", "Project Ideas")
    assert hit.fixed == "my [[Project Ideas|project ideas]].\n"


@pytest.mark.parametrize(
    "text",
    [
        "---\ntitle: SSS\n---\nx\n",
        "`SSS`\n",
        "``a ` SSS``\n",
        "`open\nSSS\nclose`\n",
        "stray ` here\n\n```\nSSS\n```\n",
        "```\nSSS\n```\n",
        "~~~py\nSSS\n",
        "````\n```\nSSS\n````\n",
        "> ```\n> SSS\n> ```\n",
        "- ```\n  SSS\n  ```\n",
        "    SSS indented code\n",
        "\tSSS indented code\n",
        "<!-- a\n\nSSS -->\n",
        "%%\nSSS\n%%\n",
        "$$\nSSS\n$$\n",
        "cost $SSS + 1$\n",
        "<pre>\n\nSSS\n</pre>\n",
        "https://example.com/a?q=SSS\n",
        "www.example.com/SSS\n",
        "example.com/a/SSS\n",
        "[a SSS b](http://x)\n",
        "[doc](My SSS (v2)/SSS file.pdf)\n",
        "[id]: My SSS file.pdf\n",
        "![[SSS notes]]\n",
        "[[Other|about SSS]]\n",
        "[see SSS] later\n",
        "[[broken SSS\n",
        "<span title='SSS'>\n",
        "# SSS\n",
        "| a | SSS |\n",
        "#SSS and SSS-2 and xSSS and SSS.md and a/SSS\n",
    ],
)
def test_no_suggestion_inside_protected_text(tmp_path, text):
    assert suggest(tmp_path, text, "SSS") == []


@pytest.mark.parametrize(
    "text", ["- SSS\n", "    - SSS nested\n", "- [ ] ask SSS\n", "a `x` SSS\n", "(SSS)\n"]
)
def test_suggestion_in_ordinary_text(tmp_path, text):
    [hit] = suggest(tmp_path, text, "SSS")
    assert hit.fixed == text.replace("SSS", "[[SSS]]")


@pytest.mark.parametrize("link", ["[[SSS]]", "[[sss|it]]", "![[SSS]]", "[[Notes/SSS#a]]"])
def test_already_linked_note_is_left(tmp_path, link):
    assert suggest(tmp_path, f"SSS and {link}\n", "SSS") == []


def test_no_suggestion_to_itself_or_to_a_shared_name(tmp_path):
    assert suggest(tmp_path, "SSS\n", rel="Notes/SSS.md") == []
    assert suggest(tmp_path / "b", "CVNLP\n", "Notes/CVNLP.md", "Lists/CVNLP.md") == []


def test_longer_title_claims_its_text(tmp_path):
    text = "Project Ideas 2026\n"
    [hit] = suggest(tmp_path, text, "Project Ideas", "Project Ideas 2026")
    assert hit.fixed == "[[Project Ideas 2026]]\n"
    own = "Notes/Project Ideas 2026.md"
    assert suggest(tmp_path / "b", text, "Project Ideas", rel=own) == []


def test_assistant_is_no_source_and_only_memory_is_a_target(tmp_path):
    assert suggest(tmp_path, "SSS\n", "SSS", rel="Assistant/Memory/People/Mum.md") == []
    assert suggest(tmp_path / "b", "CS50\n", "Assistant/Sessions/CS50.md") == []
    assert suggest(tmp_path / "c", "CS50\n", "Assistant/Memory/Places/CS50.md")


def test_conflict_copies_are_no_target(tmp_path):
    name = "A (conflict, Mac 2026-12-01 1010)"
    assert suggest(tmp_path, f"{name}\n", name) == []
