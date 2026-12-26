"""The Apple Notes import. Every note here is made up: the repo is public."""

import importlib.util
import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder

SCRIPT = Path(__file__).parents[1] / "scripts" / "import_apple_notes.py"
TOKEN = "test-token-123"


@pytest.fixture(scope="module")
def mod():
    spec = importlib.util.spec_from_file_location("import_apple_notes", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["import_apple_notes"] = module
    spec.loader.exec_module(module)
    return module


class Hub:
    def __init__(self, root):
        self.vault = root / "vault"
        (self.vault / "Notes").mkdir(parents=True)
        (self.vault / "Notes" / "Garden Plan.md").write_bytes(b"mine\n")
        settings = HubSettings(vault_path=self.vault, data_dir=root / "data", token=TOKEN)
        now = time.time() + 60
        self.core = HubCore.build(settings, HashEmbedder(), clock=lambda: now)
        self.core.indexer.sync()
        self.client = TestClient(create_app(self.core, TOKEN), client=("127.0.0.1", 50000))

    def files(self):
        return {
            p.relative_to(self.vault).as_posix(): p.read_bytes()
            for p in self.vault.rglob("*")
            if p.is_file()
        }


@pytest.fixture
def hub(tmp_path):
    return Hub(tmp_path)


@pytest.fixture
def export(tmp_path):
    root = tmp_path / "export"
    (root / "Attachments").mkdir(parents=True)
    notes = {
        "Tomato Soup.md": "# Tomato Soup\n\n![pot](Attachments/pot.png)\nSee the Bread Recipe.\n",
        "Bread Recipe.md": "no heading, no final newline",
        "Empty.md": "",
        "Spaced.md": "# Spaced  \n\ntext  \n",
        "garden plan.md": "# garden plan\ntheirs\n",
    }
    for name, text in notes.items():
        (root / name).write_bytes(text.encode())
    (root / "Attachments" / "pot.png").write_bytes(b"png")
    return root


@pytest.fixture
def run(mod, hub, export, monkeypatch):
    monkeypatch.setenv("V4ULT_HUB_TOKEN", TOKEN)

    def run(*extra):
        argv = ["--export", str(export), "--vault", str(hub.vault), "--url", "http://hub"]
        return mod.main([*argv, *extra], client=hub.client)

    return run


def under_frontmatter(data: bytes) -> bytes:
    return data.split(b"---\n", 2)[2]


def test_dry_run_writes_nothing_and_reports_the_clash(run, hub, capsys):
    before = hub.files()
    assert run() == 1
    assert hub.files() == before
    out = capsys.readouterr().out
    assert "clash: 'garden plan.md'" in out
    assert "would import 4" in out


def test_apply_keeps_text_and_overwrites_nothing(run, hub, export):
    assert run("--apply") == 1
    files = hub.files()
    assert (
        under_frontmatter(files["Notes/Tomato Soup.md"]) == (export / "Tomato Soup.md").read_bytes()
    )
    assert under_frontmatter(files["Notes/Bread Recipe.md"]) == (
        b"# Bread Recipe\nno heading, no final newline\n"
    )
    assert under_frontmatter(files["Notes/Empty.md"]) == b"# Empty\n"
    assert b"source: apple-notes-import" in files["Notes/Empty.md"]
    assert under_frontmatter(files["Notes/Spaced.md"]) == b"# Spaced\n\ntext  \n"
    assert files["Notes/Attachments/pot.png"] == b"png"
    assert files["Notes/Garden Plan.md"] == b"mine\n"
    assert "Notes/garden plan.md" not in files


def test_a_second_run_changes_nothing(run, hub, capsys):
    run("--apply")
    before = hub.files()
    capsys.readouterr()
    run("--apply")
    assert hub.files() == before
    assert "already imported 4" in capsys.readouterr().out


def test_title_option_frees_a_clashing_note(run, hub):
    assert run("--apply", "--title", "garden plan.md=garden plan 2") == 0
    assert "Notes/garden plan 2.md" in hub.files()


def test_a_different_attachment_is_not_replaced(run, hub):
    target = hub.vault / "Notes" / "Attachments"
    target.mkdir()
    (target / "pot.png").write_bytes(b"other")
    assert run("--apply") == 1
    assert (target / "pot.png").read_bytes() == b"other"


def test_a_vault_that_is_not_the_hubs_stops_after_one_note(mod, hub, export, tmp_path, monkeypatch):
    monkeypatch.setenv("V4ULT_HUB_TOKEN", TOKEN)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    argv = ["--export", str(export), "--vault", str(elsewhere), "--url", "http://hub", "--apply"]
    assert mod.main(argv, client=hub.client) == 2
    assert sorted(p for p in hub.files() if p.startswith("Notes/")) == [
        "Notes/Bread Recipe.md",
        "Notes/Garden Plan.md",
    ]
    assert not list(elsewhere.rglob("*"))


def test_broken_reference_and_stray_file_are_reported(run, export, capsys):
    (export / "Lost.md").write_text("![x](Attachments/gone.jpg)\n", encoding="utf-8")
    (export / "stray.txt").write_text("x", encoding="utf-8")
    assert run() == 1
    out = capsys.readouterr().out
    assert "'gone.jpg' is not in the export" in out
    assert "neither a note nor an attachment: 'stray.txt'" in out


def test_suggestions_then_only_the_approved_ones_are_applied(run, hub, export, tmp_path):
    (export / "Menu.md").write_bytes(
        b"# Menu\n"
        b"## Tomato Soup\n"
        b"`Bread Recipe` http://x.test/Empty Emptying\n"
        b"```\nEmpty\n```\n"
        b"| tomato soup | Garden Plan |\n"
        b"Tomato Soup again\n"
    )
    preview = tmp_path / "preview"
    run("--preview", str(preview))
    found = json.loads((preview / "suggestions.json").read_text(encoding="utf-8"))
    mine = [(s["line"], s["link"]) for s in found if s["note"] == "Menu.md"]
    assert mine == [
        (7, "[[Tomato Soup\\|tomato soup]]"),
        (7, "[[Garden Plan]]"),
    ]
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps([s for s in found if s["note"] == "Menu.md"][:1]))
    run("--apply", "--links", str(approved))
    menu = under_frontmatter(hub.files()["Notes/Menu.md"])
    expected = (export / "Menu.md").read_bytes()
    assert menu == expected.replace(b"| tomato soup |", b"| [[Tomato Soup\\|tomato soup]] |")


def test_a_suggestion_that_no_longer_fits_keeps_the_note_out(run, hub, tmp_path):
    stale = {"id": 1, "note": "Tomato Soup.md", "line": 4, "column": 0, "phrase": "Bread"}
    approved = tmp_path / "approved.json"
    approved.write_text(json.dumps([stale | {"link": "[[Bread]]"}]))
    assert run("--apply", "--links", str(approved)) == 1
    assert "Notes/Tomato Soup.md" not in hub.files()
