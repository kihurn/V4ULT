import json
from pathlib import Path

from v4ult_hub.config import HubSettings
from v4ult_hub.notes import extract_links, jsonable, parse_note


def test_links_forms():
    t = "See [[Mom]], [[Mom|my mother]], [[Trip#Day 1]] and ![[photo.png]]"
    assert extract_links(t) == ["Mom", "Trip"]


def test_plain_note_single_chunk():
    n = parse_note("Inbox/idea.md", "just a thought about Cheras")
    assert n.type is None and len(n.chunks) == 1 and n.chunks[0].heading_path == ""


def test_frontmatter_and_headings():
    md = (
        "---\ntype: person\npeople: [Mom]\n---\n"
        "Intro\n# Trips\nJapan in Dec\n## Food\nramen [[Tokyo]]\n"
    )
    n = parse_note("Assistant/Memory/People/Mom.md", md)
    assert n.type == "person"
    assert [c.heading_path for c in n.chunks] == ["", "Trips", "Trips > Food"]
    assert n.chunks[2].links == ["Tokyo"] and n.links == ["Tokyo"]


def test_aliases_parsed():
    assert parse_note("a.md", "---\naliases: [Mother]\n---\nx").aliases == ["Mother"]
    assert parse_note("a.md", "---\naliases: Mother\n---\nx").aliases == ["Mother"]
    assert parse_note("a.md", "x").aliases == []
    assert parse_note("a.md", "---\naliases:\n---\nx").aliases == []


def test_empty_sections_dropped_and_sibling_headings():
    n = parse_note("a.md", "# A\n## B\n\n## C\ntext\n# D\n#tag line\n")
    assert [(c.heading_path, c.text) for c in n.chunks] == [("A > C", "text"), ("D", "#tag line")]


def test_hash_inside_code_fence_is_not_a_heading():
    n = parse_note("a.md", "# A\n```sh\n# comment\n```\ntail\n")
    assert [c.heading_path for c in n.chunks] == ["A"]
    assert "# comment" in n.chunks[0].text


def test_broken_frontmatter_still_indexes():
    n = parse_note("a.md", "---\ntitle: a: b: [\n---\nbody words\n")
    assert n.frontmatter == {} and n.type is None
    assert "body words" in n.chunks[-1].text


def test_impossible_date_still_indexes():
    n = parse_note("a.md", "---\ndue: 2026-13-45\n---\nbody words\n")
    assert n.frontmatter == {} and "body words" in n.chunks[-1].text


def test_reserved_looking_keys_keep_frontmatter():
    n = parse_note("a.md", "---\ntype: list\nhandler: x\ncontent: y\n---\nbody")
    assert n.type == "list" and n.frontmatter["content"] == "y"
    assert n.chunks[0].text == "body"


def test_bom_does_not_hide_frontmatter():
    assert parse_note("a.md", "﻿---\ntype: place\n---\nx").type == "place"


def test_heading_only_note_kept():
    n = parse_note("Lists/Groceries.md", "---\ntype: list\n---\n# Groceries\n")
    assert [(c.heading_path, c.text) for c in n.chunks] == [("Groceries", "Groceries")]
    n = parse_note("a.md", "# A\n\n## [[Mom]]\n")
    assert [(c.heading_path, c.text, c.links) for c in n.chunks] == [
        ("A", "A", []),
        ("A > [[Mom]]", "[[Mom]]", ["Mom"]),
    ]


def test_title_is_first_level_one_heading():
    md = "## Sub\nx\n```\n# no\n```\n# Real\n# Later\n"
    assert parse_note("a.md", md).title == "Real"
    assert parse_note("a.md", "## Sub\nx\n").title is None


def test_crlf_note():
    md = "---\r\ntype: list\r\n---\r\n# A\r\n```sh\r\n# not a heading\r\n```\r\n## B\r\ntext\r\n"
    n = parse_note("a.md", md)
    assert n.type == "list"
    assert [(c.heading_path, c.text) for c in n.chunks] == [
        ("A", "```sh\n# not a heading\n```"),
        ("A > B", "text"),
    ]


def test_non_dict_frontmatter():
    n = parse_note("a.md", "---\n- a\n---\nbody")
    assert n.frontmatter == {} and n.type is None
    assert [c.text for c in n.chunks] == ["body"]


def test_contract_importable():
    from va_contracts.hub import ENDPOINTS

    assert ENDPOINTS["health"] == "GET /v1/health"


def test_settings_defaults_and_env_prefix(monkeypatch):
    monkeypatch.setenv("V4ULT_HUB_VAULT_PATH", "/tmp/v")
    monkeypatch.setenv("V4ULT_HUB_DATA_DIR", "/tmp/d")
    monkeypatch.setenv("V4ULT_HUB_TOKEN", "t")
    s = HubSettings()
    assert (s.vault_path, s.data_dir, s.token) == (Path("/tmp/v"), Path("/tmp/d"), "t")
    assert (s.host, s.rest_port, s.mcp_port) == ("0.0.0.0", 8765, 8766)
    assert (s.debounce_s, s.human_edit_grace_s) == (2.0, 5.0)
    assert s.embed_model == "BAAI/bge-small-en-v1.5"
    assert s.allowed_clients == ["10.10.10.1", "127.0.0.1"]


def test_jsonable_bounds_repeated_strings_and_huge_numbers():
    out = jsonable({"big": ["x" * 100_000] * 1000})
    assert len(json.dumps(out)) < 2_000_000
    assert jsonable({"n": int("f" * 5000, 16)}) == {"n": "..."}
