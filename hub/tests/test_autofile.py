import os
import time

import pytest
from fastapi.testclient import TestClient

from v4ult_hub import autofile
from v4ult_hub.autofile import OVERVIEW, drop_subject, overview_text, set_subject, subject_in_title
from v4ult_hub.cleanup import make_item
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.dashboard_api import create_dashboard_app
from v4ult_hub.embed import HashEmbedder

NET = "router switch vlan subnet packet trunk port gateway routing table " * 4
BAKE = "flour sugar butter oven dough yeast crumb proof knead bake " * 4
DAY = 86400


def note(subject, body):
    return f"---\ntype: note\nsubject: {subject}\n---\n{body}\n"


class Hub:
    def __init__(self, root):
        self.vault = root / "vault"
        self.now = time.time()
        self.settings = HubSettings(vault_path=self.vault, data_dir=root / "data", token="t")
        self.core = HubCore.build(self.settings, HashEmbedder(), clock=lambda: self.now)
        self.cleanup = self.core.cleanup

    def write(self, rel, text, age=DAY):
        path = self.vault / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        os.utime(path, (self.now - age, self.now - age))

    def text(self, rel):
        return (self.vault / rel).read_bytes().decode()

    def has(self, rel):
        return (self.vault / rel).exists()

    def run(self):
        """The next night."""
        self.now += DAY
        self.cleanup.run()
        return [(d.kind, d.path, d.detail) for d in self.cleanup.report().done]

    def undo(self, *kinds):
        ids = [d.id for d in self.cleanup.report().done if d.kind in kinds]
        return [r.status for r in self.cleanup.undo(ids)]

    def everything(self):
        return {
            p.relative_to(self.vault).as_posix(): p.read_bytes()
            for p in self.vault.rglob("*.md")
            if ".trash" not in p.parts
        }


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


@pytest.fixture
def study(hub):
    hub.write("Study/CNS Finals.md", note("CNS", NET))
    hub.write("Study/BKG Finals.md", note("BKG", BAKE))
    return hub


# -- links


def test_links_are_added_without_asking_and_only_once(hub):
    hub.write("projects/Zorp.md", "x\n")
    hub.write("places/Blue House.md", "x\n")
    hub.write("Notes/A.md", "\ufeffI use Zorp at the blue house.\r\nZorp again\r\n")
    assert len(hub.run()) == 2
    wanted = "\ufeffI use [[Zorp]] at the [[Blue House|blue house]].\r\nZorp again\r\n"
    assert hub.text("Notes/A.md") == wanted
    before = hub.everything()
    hub.run()
    assert hub.everything() == before
    assert hub.cleanup.report().items == []


def test_a_link_the_user_removed_or_turned_down_stays_away(hub):
    hub.write("projects/Zorp.md", "x\n")
    hub.write("Notes/A.md", "I use Zorp\n")
    hub.write("Notes/B.md", "I use Zorp\n")
    item = make_item("link_suggestion", "Notes/B.md", "Zorp -> projects/Zorp.md", True)
    hub.cleanup.dismiss([item.id])
    hub.run()
    assert hub.text("Notes/B.md") == "I use Zorp\n"
    hub.write("Notes/A.md", "I use Zorp now\n")
    hub.run()
    assert hub.text("Notes/A.md") == "I use Zorp now\n"


def test_undo_takes_the_link_out_for_good(hub):
    hub.write("places/Blue House.md", "x\n")
    hub.write("Notes/A.md", "the blue house\n")
    hub.run()
    assert hub.undo("link") == ["applied"]
    assert hub.text("Notes/A.md") == "the blue house\n"
    assert hub.run() == []
    assert hub.text("Notes/A.md") == "the blue house\n"


def test_agents_memories_are_linked_again_after_each_copy(hub):
    hub.write("projects/Zorp.md", "x\n")
    hub.write("Robot memory/A.md", "I use Zorp\n")
    hub.run()
    hub.write("Robot memory/A.md", "I use Zorp twice\n")
    assert len(hub.run()) == 1  # one row, not one a night
    assert hub.text("Robot memory/A.md") == "I use [[Zorp]] twice\n"


def test_recent_protected_and_root_notes_are_left(hub):
    hub.write("projects/Zorp.md", "x\n")
    left = ["GUIDE.md", "me/me.md", "Assistant/Log.md"]
    for rel in left:
        hub.write(rel, "I use Zorp\n")
    hub.write("Notes/Now.md", "I use Zorp\n", age=-DAY + 60)  # a minute old by the run
    hub.run()
    assert all(hub.text(rel) == "I use Zorp\n" for rel in [*left, "Notes/Now.md"])


# -- subjects


@pytest.mark.parametrize(
    ("title", "wanted"),
    [
        ("CNS Finals", "CNS"),
        ("cns finals", None),  # a code needs its capitals
        ("PaloAlto Notes", "Palo Alto"),
        ("palo alto lab", "Palo Alto"),
        ("How it works", None),
        ("IT basics", "IT"),
        ("CNS and IT", None),
        ("CNSX lab", None),
    ],
)
def test_subject_in_title(title, wanted):
    assert subject_in_title(title, ["CNS", "Palo Alto", "IT"]) == wanted


@pytest.mark.parametrize(
    "text",
    [
        "plain\n",
        "\ufeffplain\r\ntext",
        "",
        "---\ntype: note\ntags: [a,  b]\n---\n\nbody  \n",
        "\ufeff---\r\ntype: note\r\n---\r\nbody\r\n",
        "a\r\nb\nmixed\n",
    ],
)
@pytest.mark.parametrize("subject", ["CNS", "No", "C#: part 1"])
def test_a_subject_goes_in_and_out_without_touching_the_rest(text, subject):
    made = autofile.vaultio.split_note(text)[2] is None
    labelled = set_subject(text, subject)
    if labelled.count("\r\n") and "b\nmixed" in text:
        return  # taking it out again is refused, see below
    head = autofile.vaultio.split_note(labelled)[2]
    assert autofile.vaultio.load_frontmatter(head)["subject"] == subject
    assert drop_subject(labelled, subject, made=made) == text


def test_mixed_line_endings_in_a_note_with_frontmatter_are_refused():
    assert set_subject("---\r\ntype: note\n---\nx\n", "CNS") is None


def test_notes_are_labelled_by_title_then_by_likeness(study):
    study.write("Study/CNS Lab.md", "short\n")
    study.write("Study/Week 3.md", NET + "\n")
    study.write("Study/Odd.md", "poem about nothing much at all, really nothing here to see\n")
    done = study.run()
    assert ("subject", "Study/CNS Lab.md", "Subject: CNS") in done
    assert study.text("Study/Week 3.md") == f"---\nsubject: CNS\n---\n{NET}\n"
    assert "subject" not in study.text("Study/Odd.md")
    before = study.everything()
    study.run()
    assert study.everything() == before


def test_the_users_subject_is_never_changed(study):
    study.write("Study/CNS Lab.md", note("My own", "x"))
    study.write("Study/Week 3.md", NET)
    study.run()
    assert study.text("Study/CNS Lab.md") == note("My own", "x")
    assert study.undo("subject") == ["applied"]
    assert study.text("Study/Week 3.md") == NET
    study.run()
    assert study.text("Study/Week 3.md") == NET


def test_undo_leaves_a_subject_the_user_set_since(study):
    study.write("Study/CNS Lab.md", NET)
    study.run()
    study.write("Study/CNS Lab.md", note("Other", NET))
    assert study.undo("subject") == ["stale"]
    assert study.text("Study/CNS Lab.md") == note("Other", NET)


def test_a_guessed_label_is_no_evidence_for_the_next(study, monkeypatch):
    study.write("Study/Week 3.md", NET)
    study.run()
    seen = []
    real = autofile.nearest
    monkeypatch.setattr(autofile, "nearest", lambda v, a: seen.append(len(a)) or real(v, a))
    study.write("Study/Week 4.md", NET)
    study.run()
    assert seen == [2]


def test_three_notes_with_one_code_make_a_subject(study):
    for n in (1, 2):
        study.write(f"Study/OPS week {n}.md", f"thing {n}\n")
    study.run()
    assert "subject" not in study.text("Study/OPS week 1.md")
    study.write("Study/OPS lab.md", "thing 3\n")
    study.run()
    assert all("subject: OPS\n" in study.text(f"Study/OPS {x}.md") for x in ("week 1", "lab"))


# -- moves


def test_a_study_note_left_in_notes_moves(study):
    study.write("Notes/Week 3.md", NET)
    study.write("Notes/Shopping.md", "eggs, milk, bread, coffee, soap, rice, apples and some tea\n")
    study.write("Notes/B.md", "see [[Week 3]]\n")
    study.run()
    assert not study.has("Notes/Week 3.md")
    assert study.text("Study/Week 3.md") == f"---\nsubject: CNS\n---\n{NET}"
    assert study.has("Notes/Shopping.md")
    assert not [i for i in study.cleanup.report().items if i.kind == "broken_link"]
    assert study.undo("move") == ["applied"]
    assert study.text("Notes/Week 3.md") == NET
    study.run()
    assert study.has("Notes/Week 3.md")


@pytest.mark.parametrize(
    "text",
    [
        NET + "\n![](Attachments/a.png)\n",
        NET + "\n![[a.png]]\n",
        NET + "\n[x](Other.md)\n",
        "---\ntype: task\n---\n" + NET,
        note("Mine", NET),
    ],
)
def test_notes_that_must_stay_do_not_move(study, text):
    study.write("Notes/Week 3.md", text)
    study.run()
    assert study.text("Notes/Week 3.md") == text


def test_a_move_never_overwrites_waits_and_keeps_links_by_path(study):
    study.write("Notes/Taken.md", NET)
    study.write("Study/taken.md", note("BKG", BAKE))
    study.write("Notes/Fresh.md", NET, age=-DAY + 3600)
    study.write("Notes/Named.md", NET)
    study.write("Notes/B.md", "[[Notes/Named|it]]\n")
    study.run()
    assert all(study.has(f"Notes/{x}.md") for x in ("Taken", "Fresh", "Named"))


# -- the overview


def test_the_overview_follows_the_labels(study):
    text = "# Study\r\nmine\r\n\r\n- **CNS:** [[Old]]\r\n\r\nalso mine\r\n"
    study.write(OVERVIEW, text)
    study.write("Study/CNS Lab.md", "x\n")
    study.write("Study/Odd.md", "x\n")
    study.run()
    rows = (
        "<!-- subjects -->\r\n- **BKG:** [[BKG Finals]]\r\n- **CNS:** [[CNS Finals]], [[CNS Lab]]"
        "\r\n- **Unsorted:** [[Odd]]\r\n<!-- /subjects -->\r\n"
    )
    assert study.text(OVERVIEW) == text.replace("- **CNS:** [[Old]]\r\n", rows)
    before = study.everything()
    study.run()
    assert study.everything() == before


def test_the_overview_keeps_remarks_after_the_links():
    text = "- **CNS:** [[Old]], [[B]], see [[Course]] too\n- **Gone:** [[X]], my remark\n"
    groups = [("CNS", ["[[A]]", "**C# x**"])]
    once = overview_text(text, groups)
    assert once == (
        "<!-- subjects -->\n- **CNS:** [[A]], **C# x**, see [[Course]] too\n"
        "- **Gone:** my remark\n<!-- /subjects -->\n"
    )
    assert overview_text(once, groups) == once


@pytest.mark.parametrize(
    "text",
    ["no list\n", "- **A:** x\ntext\n- **B:** y\n", "<!-- subjects -->\n- **A:** x\n"],
)
def test_an_overview_without_a_clear_place_is_left(text):
    assert overview_text(text, [("CNS", ["[[A]]"])]) == text


# -- the record and the route


def test_a_failed_run_does_not_lose_the_report(hub, monkeypatch):
    hub.write("Notes/Bad.md", "[[Gone]]\n")
    monkeypatch.setattr(autofile, "scan", lambda vault: 1 / 0)
    hub.run()
    assert [i.kind for i in hub.cleanup.report().items] == ["broken_link"]


def test_done_and_undo_over_http(hub):
    hub.write("projects/Zorp.md", "x\n")
    hub.write("Notes/A.md", "I use Zorp\n")
    hub.run()
    app = create_dashboard_app(hub.core, "me@x.test", None)
    login = {"Tailscale-User-Login": "me@x.test"}
    client = TestClient(app, client=("127.0.0.1", 50000), headers=login)
    [done] = client.get("/app/v1/cleanup").json()["done"]
    assert (done["kind"], done["path"], done["title"]) == ("link", "Notes/A.md", "A")
    assert done["detail"] == "Linked to Zorp"
    reply = client.post("/app/v1/cleanup/undo", json={"ids": [done["id"], "nope"]}).json()
    assert [r["status"] for r in reply["results"]] == ["applied", "stale"]
    assert client.get("/app/v1/cleanup").json()["done"] == []
    assert hub.text("Notes/A.md") == "I use Zorp\n"
