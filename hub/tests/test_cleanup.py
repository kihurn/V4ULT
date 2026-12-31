import threading
import time
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from v4ult_hub import cleanup
from v4ult_hub.cleanup import check_note, link_candidates, scan
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder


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
    return f"---\ntype: task\nstatus: {status}\n---\n{extra}- [{box}] milk\neggs\n"


# -- reminder_mismatch


@pytest.mark.parametrize(
    ("status", "box", "wanted"),
    [("done", " ", "x"), ("todo", "x", " "), ("in_progress", "X", " "), ("Done", " ", "x")],
)
def test_mismatch_flips_only_the_box(tmp_path, status, box, wanted):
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


# -- link_candidates


def suggest(root, text, *titles, rel="Notes/Mine.md"):
    files = {rel: text} | {t if "/" in t else f"projects/{t}.md": "x" for t in titles}
    _, names = vault_with(root, files)
    return link_candidates(rel, text, names)


@pytest.mark.parametrize(
    ("title", "qualifies"),
    [
        ("SSS", True),
        ("CVNLP", True),
        ("Project Ideas", True),
        ("ITS65504", True),
        ("iPhone", True),
        ("assignment", False),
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
    assert hit.item.detail == "Project Ideas -> projects/Project Ideas.md"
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


@pytest.mark.parametrize("link", ["[[SSS]]", "[[sss|it]]", "![[SSS]]", "[[projects/SSS#a]]"])
def test_already_linked_note_is_left(tmp_path, link):
    assert suggest(tmp_path, f"SSS and {link}\n", "SSS") == []


def test_no_suggestion_to_itself_or_to_a_shared_name(tmp_path):
    assert suggest(tmp_path, "SSS\n", rel="projects/SSS.md") == []
    assert suggest(tmp_path / "b", "CVNLP\n", "projects/CVNLP.md", "Lists/CVNLP.md") == []


def test_longer_title_claims_its_text(tmp_path):
    text = "Project Ideas 2026\n"
    [hit] = suggest(tmp_path, text, "Project Ideas", "Project Ideas 2026")
    assert hit.fixed == "[[Project Ideas 2026]]\n"
    own = "projects/Project Ideas 2026.md"
    assert suggest(tmp_path / "b", text, "Project Ideas", rel=own) == []


def test_only_projects_people_and_places_are_targets(tmp_path):
    assert suggest(tmp_path / "a", "CS50\n", "Assistant/Sessions/CS50.md") == []
    assert suggest(tmp_path / "b", "README and MCP\n", "README.md", "Notes/MCP.md") == []
    assert suggest(tmp_path / "c", "CS50\n", "places/CS50.md")


@pytest.mark.parametrize(
    ("text", "links"),
    [
        ("I asked Melt to try\n", True),
        ("so, Melt it is\n", True),
        ("Melt the butter\n", False),
        ("Stir. Melt the butter\n", False),
        ("- Melt it\n", False),
        ("the MELT\n", False),
        ("use Melt to melt it\n", False),  # the word is used as a word too
        ("Melt is my app. I like Melt a lot\n", True),
    ],
)
def test_a_plain_name_is_linked_only_where_it_is_a_name(tmp_path, text, links):
    hits = suggest(tmp_path, text, "Melt")
    assert bool(hits) is links
    if links:
        assert hits[0].fixed.replace("[[Melt]]", "Melt") == text


def test_conflict_copies_are_no_target(tmp_path):
    name = "A (conflict, Mac 2026-12-01 1010)"
    assert suggest(tmp_path, f"{name}\n", name) == []


# -- duplicate_fact

DUP = "---\ntype: person\n---\n- likes tea\n- Likes  tea\n- runs\n"


def test_duplicate_fact_found_and_fixed(tmp_path):
    [hit] = check(tmp_path, {"people/alex.md": DUP}, "people/alex.md", "duplicate_fact")
    assert hit.item.fixable
    assert hit.fixed == DUP.replace("- Likes  tea\n", "")


def test_duplicate_fact_keeps_crlf(tmp_path):
    text = DUP.replace("\n", "\r\n")
    [hit] = check(tmp_path, {"people/alex.md": text}, "people/alex.md", "duplicate_fact")
    assert hit.fixed == text.replace("- Likes  tea\r\n", "")


def test_duplicates_outside_entity_folders_ignored(tmp_path):
    assert check(tmp_path, {"Notes/x.md": DUP}, "Notes/x.md", "duplicate_fact") == []


def test_duplicate_fact_folder_is_case_insensitive_and_detail_as_written(tmp_path):
    [hit] = check(tmp_path, {"People/alex.md": DUP}, "People/alex.md", "duplicate_fact")
    assert hit.item.detail == "Likes  tea"


def test_duplicate_fact_ignores_fences_frontmatter_and_rules(tmp_path):
    text = "---\ntags:\n- a\n- a\n---\n```\n- x\n- x\n```\n- - -\n- - -\n* * *\n* * *\n"
    assert check(tmp_path, {"people/alex.md": text}, "people/alex.md", "duplicate_fact") == []


def test_duplicate_fact_three_times_one_item_all_repeats_removed(tmp_path):
    text = "- tea\n- Tea.\n- runs\n- TEA\n"
    [hit] = check(tmp_path, {"people/alex.md": text}, "people/alex.md", "duplicate_fact")
    assert hit.fixed == "- tea\n- runs\n"


def test_duplicate_fact_is_applied_to_a_memory_note(hub):
    hub.write("people/alex.md", DUP)
    items = hub.run()
    item = items[("duplicate_fact", "people/alex.md")]
    assert hub.apply(item) == [(item.id, "applied")]
    assert hub.text("people/alex.md") == DUP.replace("- Likes  tea\n", "")
    assert ("duplicate_fact", "people/alex.md") not in hub.run()


# -- run, report, dismiss


class Hub:
    def __init__(self, root):
        self.vault = root / "vault"
        self.now = time.time() + 3600  # long after the files the test writes
        self.settings = HubSettings(vault_path=self.vault, data_dir=root / "data", token="t")
        self.core = HubCore.build(self.settings, HashEmbedder(), clock=lambda: self.now)
        self.cleanup = self.core.cleanup

    def write(self, rel, text):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())

    def text(self, rel):
        return (self.vault / rel).read_bytes().decode()

    def run(self):
        self.cleanup.run()
        return {(i.kind, i.path): i for i in self.cleanup.report().items}

    def apply(self, *items):
        return [(r.id, r.status) for r in self.cleanup.apply([i.id for i in items])]


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


def test_nothing_before_the_first_run(hub):
    report = hub.cleanup.report()
    assert (report.generated_at, report.running, report.items) == (None, False, [])


def test_run_stores_a_report_outside_the_vault(hub):
    hub.write("Tasks/Milk.md", task("done", " "))
    hub.write("Notes/Bad.md", "[[Gone]]\n")
    (hub.vault / "Notes/Latin.md").write_bytes(b"\xff\xfe")  # unreadable: skipped
    items = hub.run()
    assert set(items) == {
        ("reminder_mismatch", "Tasks/Milk.md"),
        ("broken_link", "Notes/Bad.md"),
    }
    stamp = datetime.fromisoformat(hub.cleanup.report().generated_at)
    assert stamp.tzinfo and abs(stamp.timestamp() - hub.now) < 2
    assert (hub.settings.data_dir / "cleanup" / "report.json").is_file()
    again = HubCore.build(hub.settings, HashEmbedder()).cleanup.report()
    assert {i.id for i in again.items} == {i.id for i in items.values()}


def test_start_runs_in_the_background_once_at_a_time(hub, monkeypatch):
    hub.write("Notes/Idea.md", "")
    release = threading.Event()
    real = cleanup.scan

    def slow(vault):
        assert release.wait(5)
        return real(vault)

    monkeypatch.setattr(cleanup, "scan", slow)
    assert hub.cleanup.start() is True
    assert hub.cleanup.report().running
    assert hub.cleanup.start() is False
    release.set()
    deadline = time.monotonic() + 5
    while hub.cleanup.report().running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert [i.kind for i in hub.cleanup.report().items] == ["empty_note"]


def test_dismissed_ids_stay_out(hub):
    hub.write("Notes/Idea.md", "")
    [item] = hub.run().values()
    hub.cleanup.dismiss([item.id])
    assert hub.cleanup.report().items == []  # at once
    assert hub.run() == {}  # and in later reports
    assert HubCore.build(hub.settings, HashEmbedder()).cleanup.report().items == []
    assert hub.apply(item) == [(item.id, "stale")]
    assert (hub.vault / "Notes/Idea.md").exists()


def test_next_run_is_at_three(hub):
    def at(*when):
        return datetime(*when).timestamp()

    assert cleanup.next_run(at(2026, 12, 1, 2, 59)) == at(2026, 12, 1, 3)
    assert cleanup.next_run(at(2026, 12, 1, 3)) == at(2026, 12, 2, 3)
    assert cleanup.next_run(at(2026, 12, 31, 23)) == at(2027, 1, 1, 3)


def test_nightly_runs_when_due(hub):
    hub.now = datetime(2026, 12, 1, 2, 59).timestamp()
    runs = []

    class Clock:
        def wait(self, _):
            hub.now += 30
            return len(runs) == 1 and hub.now > datetime(2026, 12, 1, 3, 5).timestamp()

    hub.cleanup.run = lambda then: runs.append(datetime.fromtimestamp(hub.now)) or True
    cleanup.run_nightly(hub.cleanup, Clock(), lambda: hub.now)
    assert [r.strftime("%H:%M") for r in runs] == ["03:00"]


def test_nightly_waits_for_a_run_that_is_going(hub):
    hub.now = datetime(2026, 12, 1, 2, 59).timestamp()
    tries = []

    class Clock:
        def wait(self, _):
            hub.now += 60
            return len(tries) == 3

    hub.cleanup.run = lambda then: tries.append(hub.now) or len(tries) == 3
    cleanup.run_nightly(hub.cleanup, Clock(), lambda: hub.now)
    assert len(tries) == 3


# -- the log of runs


def test_a_night_run_logs_its_changes_and_steps(hub):
    hub.write("projects/Nimbus Two.md", "# Nimbus Two\n")
    hub.write("Notes/Day.md", "worked on Nimbus Two today\n")
    hub.write("Notes/Bad.md", "[[Gone]]\n")
    hub.now += 7 * 86400  # long after those edits
    seen = []

    def then():
        seen.append(hub.cleanup.report())
        return [cleanup.Change(kind="tidy", path="me/me.md", title="me", detail="Spacing")]

    assert hub.cleanup.run(then)
    assert seen[0].running and (seen[0].step.n, seen[0].step.of) == (4, 4)
    report = hub.cleanup.report()
    assert (report.running, report.step) == (False, None)
    [run] = report.runs
    assert (run.by, run.ok, run.found) == ("night", True, 1)
    assert [(c.kind, c.path) for c in run.changes] == [
        ("link", "Notes/Day.md"),
        ("tidy", "me/me.md"),
    ]
    due = datetime.fromisoformat(report.next_at)
    assert due.hour == 3 and due.tzinfo and due.timestamp() > hub.now


def test_a_failed_step_is_logged_as_failed(hub, monkeypatch):
    def broken():
        raise RuntimeError("boom")

    assert hub.cleanup.run(broken)
    monkeypatch.setattr(cleanup, "scan", lambda vault: broken())
    assert hub.cleanup.run()
    assert [run.ok for run in hub.cleanup.report().runs] == [False, False]
    assert hub.cleanup.run()  # not stuck


def test_the_log_keeps_the_newest_runs(hub, monkeypatch):
    monkeypatch.setattr(cleanup, "_RUNS", 2)
    for _ in range(3):
        hub.now += 60
        hub.cleanup.run()
    runs = hub.cleanup.report().runs
    assert len(runs) == 2 and runs[0].at > runs[1].at


# -- apply


def changelog(hub):
    return hub.text("Assistant/Changelog.md")


def test_apply_fixes_both_directions_and_logs(hub):
    done = "﻿---\r\ntype: task\r\nstatus: done\r\n---\r\n- [ ] a\nb\r\n"
    todo = task("todo", "x")
    hub.write("Tasks/A.md", done)
    hub.write("Tasks/B.md", todo)
    a, b = hub.run().values()
    assert hub.apply(a, b) == [(a.id, "applied"), (b.id, "applied")]
    assert hub.text("Tasks/A.md") == done.replace("[ ] a", "[x] a")
    assert hub.text("Tasks/B.md") == todo.replace("[x] milk", "[ ] milk")
    assert "Tasks/A.md" in changelog(hub) and "(source: cleanup)" in changelog(hub)
    assert hub.cleanup.report().items == []
    assert hub.apply(a) == [(a.id, "stale")]


def test_apply_deletes_an_empty_note_to_the_trash(hub):
    hub.write("Notes/Idea.md", "# Idea\n")
    [item] = hub.run().values()
    assert hub.apply(item) == [(item.id, "applied")]
    assert not (hub.vault / "Notes/Idea.md").exists()
    assert hub.text(".trash/Notes/Idea.md") == "# Idea\n"
    assert "delete Notes/Idea.md" in changelog(hub)


@pytest.mark.parametrize(
    ("rel", "before", "after"),
    [
        ("Tasks/A.md", task("done", " "), task("done", "x")),  # fixed elsewhere
        ("Tasks/A.md", task("done", " "), task("in_progress", "x")),  # another mismatch
        ("Notes/Idea.md", "", "now with text\n"),
        ("Notes/Idea.md", "", None),
    ],
)
def test_a_stale_item_changes_nothing(hub, rel, before, after):
    hub.write("Notes/SSS.md", "x")
    hub.write(rel, before)
    [item] = hub.run().values()
    (hub.vault / rel).unlink() if after is None else hub.write(rel, after)
    assert hub.apply(item) == [(item.id, "stale")]
    if after is not None:
        assert hub.text(rel) == after
    assert "cleanup" not in changelog(hub)


@pytest.mark.parametrize(("rel", "text"), [("Tasks/A.md", task("done", " ")), ("Idea.md", "")])
def test_a_note_just_edited_is_left(hub, rel, text):
    hub.write(rel, text)
    [item] = hub.run().values()
    hub.now = (hub.vault / rel).stat().st_mtime + 1
    [result] = hub.cleanup.apply([item.id])
    assert (result.status, result.detail) == ("stale", "edited just now")
    assert hub.text(rel) == text
    assert hub.cleanup.report().items == [item]  # can be tried again
    hub.now += 60
    assert hub.apply(item) == [(item.id, "applied")]


@pytest.mark.parametrize(("rel", "text"), [("Tasks/A.md", task("done", " ")), ("Idea.md", "")])
def test_a_change_during_the_write_wins(hub, monkeypatch, rel, text):
    hub.write(rel, text)
    [item] = hub.run().values()

    def someone_types(*args, **kwargs):
        hub.write(rel, "typed meanwhile\n")
        return False

    monkeypatch.setattr(cleanup.vaultio, "is_human_recent", someone_types)
    assert hub.apply(item) == [(item.id, "stale")]
    assert hub.text(rel) == "typed meanwhile\n"


def test_unfixable_and_unknown_items(hub):
    hub.write("Notes/Bad.md", "[[Gone]]\n")
    [item] = hub.run().values()
    results = hub.cleanup.apply([item.id, "nope"])
    assert [(r.id, r.status) for r in results] == [(item.id, "failed"), ("nope", "stale")]
    assert hub.text("Notes/Bad.md") == "[[Gone]]\n"


def test_a_failing_write_fails_only_that_item(hub, monkeypatch):
    hub.write("Tasks/A.md", task("done", " "))
    hub.write("Notes/Idea.md", "")
    items = hub.run()

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(cleanup.vaultio, "atomic_write", broken)
    results = hub.apply(
        items["reminder_mismatch", "Tasks/A.md"], items["empty_note", "Notes/Idea.md"]
    )
    assert [status for _, status in results] == ["failed", "applied"]


# -- routes


OWNER = "owner@example.com"


def client(hub, headers=None):
    app = create_dashboard_app(hub.core, OWNER, None)
    return TestClient(app, client=("127.0.0.1", 50000), headers=headers)


def test_routes(hub):
    hub.write("Notes/Idea.md", "")
    hub.write("Notes/Bad.md", "[[Gone]]\n")
    api = client(hub, {"Tailscale-User-Login": OWNER})
    url = "/app/v1/cleanup"
    fresh = api.get(url).json()
    assert datetime.fromisoformat(fresh.pop("next_at")).hour == 3
    assert fresh == {
        "generated_at": None,
        "running": False,
        "items": [],
        "done": [],
        "step": None,
        "runs": [],
    }
    assert api.post(f"{url}/run").status_code == 202
    deadline = time.monotonic() + 5
    while api.get(url).json()["running"] and time.monotonic() < deadline:
        time.sleep(0.01)
    body = api.get(url).json()
    assert [run["by"] for run in body["runs"]] == ["you"]
    broken, empty = sorted(body["items"], key=lambda item: item["kind"])
    assert set(empty) == {"id", "kind", "path", "title", "detail", "fixable"}
    assert (empty["kind"], empty["title"], empty["fixable"]) == ("empty_note", "Idea", True)
    applied = api.post(f"{url}/apply", json={"ids": [empty["id"]]})
    assert applied.status_code == 200
    [result] = applied.json()["results"]
    assert set(result) == {"id", "status", "detail"} and result["status"] == "applied"
    gone = api.post(f"{url}/dismiss", json={"ids": [broken["id"]]})
    assert (gone.status_code, gone.content) == (204, b"")
    assert api.get(url).json()["items"] == []
    assert api.post(f"{url}/apply", json={}).status_code == 422


@pytest.mark.parametrize(
    ("method", "path"),
    [("get", ""), ("post", "/run"), ("post", "/apply"), ("post", "/dismiss")],
)
def test_routes_are_for_the_owner_only(hub, method, path):
    response = getattr(client(hub), method)(f"/app/v1/cleanup{path}")
    assert response.status_code == 403


# -- review fixes


@pytest.mark.parametrize(
    ("title", "text"),
    [("NEW", "a new phone\n"), ("TODO", "todo list\n"), ("iPhone", "my iphone\n")],
)
def test_a_one_word_title_matches_only_as_written(tmp_path, title, text):
    assert suggest(tmp_path, text, title) == []
    [hit] = suggest(tmp_path / "b", f"the {title} one\n", title)
    assert hit.fixed == f"the [[{title}]] one\n"


@pytest.mark.parametrize(
    "head",
    [
        "remind: 2026-12-02T09:00",
        "due: 2026-12-02",
        "tags: [a]",
        "aliases: [b]",
        "type: note\nmood: good",
        "# call mum",
    ],
)
def test_user_frontmatter_is_not_empty(tmp_path, head):
    text = f"---\n{head}\n---\n"
    assert check(tmp_path, {"Notes/Idea.md": text}, "Notes/Idea.md", "empty_note") == []


def test_bookkeeping_frontmatter_is_empty(tmp_path):
    text = (
        "---\ntype: note\ncreated: 2026-01-01\nupdated: 2026-01-02\nsources: []\n"
        "source: x\napple_notes_file: Idea.md\n---\n"
    )
    assert check(tmp_path, {"Notes/Idea.md": text}, "Notes/Idea.md", "empty_note")


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Notes/A.md", "see [[Idea]]\n"),
        ("Lists/A.md", "![[notes/idea.md#x|y]]\n"),
        ("people/Mum.md", "- likes [[Idea]]\n"),
        ("Notes/A.md", "---\nrelated: '[[Idea]]'\n---\n"),
    ],
)
def test_a_linked_empty_note_is_kept(tmp_path, rel, text):
    files = {"Notes/Idea.md": "", rel: text}
    assert check(tmp_path, files, "Notes/Idea.md", "empty_note") == []


def test_a_note_linking_itself_is_still_empty(tmp_path):
    files = {"Notes/Idea.md": "---\nsources: ['[[Idea]]']\n---\n"}
    assert check(tmp_path, files, "Notes/Idea.md", "empty_note")


@pytest.mark.parametrize(
    "block", ["<!--\n- [x] old\n-->\n", "%%\n- [x] old\n%%\n", "`<!--`\n<!--\n- [x] old\n-->\n"]
)
def test_commented_boxes_are_not_touched(tmp_path, block):
    head = "---\ntype: task\nstatus: {}\n---\n"
    todo = head.format("todo") + block + "- [ ] real\n"
    assert check(tmp_path, {"Tasks/A.md": todo}, "Tasks/A.md") == []
    done = head.format("done") + block + "- [ ] real\n"
    [hit] = check(tmp_path, {"Tasks/A.md": done}, "Tasks/A.md")
    assert hit.fixed == done.replace("[ ] real", "[x] real")


@pytest.mark.parametrize(
    "second",
    [
        "- [ ] b",
        "- [x] b",
        "  - [ ] sub",
        "1. [ ] b",
        "> - [x] b",
        "`<!--`\n- [ ] b",
        "it`s `<!--`\n- [ ] b",
    ],
)
@pytest.mark.parametrize(("status", "first"), [("done", " "), ("todo", "x")])
def test_a_task_with_several_boxes_is_never_flagged(tmp_path, second, status, first):
    text = f"---\nstatus: {status}\n---\n- [{first}] a\n{second}\n"
    assert check(tmp_path, {"Tasks/A.md": text}, "Tasks/A.md", "reminder_mismatch") == []


def test_apply_scans_the_vault_once(hub, monkeypatch):
    for name in "ABC":
        hub.write(f"Tasks/{name}.md", task("done", " "))
    items = list(hub.run().values())
    scans = []
    real = cleanup.scan
    monkeypatch.setattr(cleanup, "scan", lambda vault: scans.append(1) or real(vault))
    assert [status for _, status in hub.apply(*items)] == ["applied"] * 3
    assert len(scans) == 1


def test_an_older_reports_link_suggestions_are_left_out(hub):
    old = cleanup.make_item("link_suggestion", "Notes/A.md", "SSS -> projects/SSS.md", True)
    hub.cleanup._save("report.json", {"generated_at": None, "items": [old.model_dump()]})
    assert hub.cleanup.report().items == []


def test_deleting_a_note_drops_its_other_items(hub):
    hub.write("Notes/Idea.md", "")
    [empty] = hub.run().values()
    other = empty.model_copy(update={"id": "other", "kind": "broken_link"})
    stored = {"generated_at": None, "items": [empty.model_dump(), other.model_dump()]}
    hub.cleanup._save("report.json", stored)
    assert hub.apply(empty) == [(empty.id, "applied")]
    assert hub.cleanup.report().items == []


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Notes/A.md", "[x](My%20Idea.md)\n"),
        ("Notes/A.md", "[x](../Notes/my%20idea.MD#part)\n"),
        ("Notes/A.md", "[x](<Notes/My Idea.md>)\n"),
        ("Notes/A.md", '[x](My%20Idea.md "title")\n'),
        ("Notes/A.md", "![x](My Idea.md)\n"),
        ("Notes/A.md", "[x]: My%20Idea.md\n"),
        ("Map.canvas", '{"nodes": [{"type": "file", "file": "Notes/My Idea.md"}]}'),
        ("Map.canvas", '{"nodes": [{"type": "text", "text": "see [[My Idea]]"}]}'),
    ],
)
def test_a_markdown_or_canvas_link_keeps_an_empty_note(tmp_path, rel, text):
    files = {"Notes/My Idea.md": "", rel: text}
    _, names = vault_with(tmp_path, files)
    assert check_note("Notes/My Idea.md", "", names) == []


@pytest.mark.parametrize(
    ("rel", "text"),
    [
        ("Notes/A.md", "[x](My%20Idea.pdf) [y](http://example.com) (My Idea.md)\n"),
        ("Map.canvas", "not json"),
        ("Map.canvas", '[{"file": 1}]'),
    ],
)
def test_other_links_do_not(tmp_path, rel, text):
    _, names = vault_with(tmp_path, {"Notes/My Idea.md": "", rel: text})
    assert check_note("Notes/My Idea.md", "", names)


# -- inbox_waiting


def test_inbox_waiting_staged(hub):
    from va_contracts.hub import MemoryOp, NoteType

    op = MemoryOp(op="upsert", type=NoteType.person, entity="Alex", fact="likes tea", source="t")
    hub.core.inbox.stage([op])
    hub.now += 6 * 86400
    assert ("inbox_waiting", "inbox") not in hub.run()
    hub.now += 2 * 86400
    item = hub.run()[("inbox_waiting", "inbox")]
    assert (item.detail, item.fixable) == ("1", False)
    hub.write("inbox/idea.md", "x")  # the count changes, the id does not
    hub.now += 9 * 86400
    again = hub.run()[("inbox_waiting", "inbox")]
    assert again.detail == "2" and again.id == item.id


def test_inbox_waiting_old_note(hub):
    hub.write("inbox/idea.md", "thought\n")
    assert ("inbox_waiting", "inbox") not in hub.run()
    hub.now += 8 * 86400
    assert hub.run()[("inbox_waiting", "inbox")].detail == "1"
