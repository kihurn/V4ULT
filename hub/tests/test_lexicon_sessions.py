import json
import os
import time
from datetime import datetime
from hashlib import sha256

import pytest
from va_contracts.hub import LexiconEntry, MemoryOp
from va_contracts.session import SessionIngest, SessionIngestResponse, TurnRecord

from v4ult_hub.config import HubSettings
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.indexer import Indexer
from v4ult_hub.lexicon import LexiconWriter, read_lexicon
from v4ult_hub.notes import parse_note
from v4ult_hub.sessions import ingest_session
from v4ult_hub.store import Store
from v4ult_hub.writer import MemoryWriter

LEXICON = "Assistant/Lexicon.md"
SEED = "# Lexicon\n\n| term | respelling | stt_hint |\n| --- | --- | --- |\n"
MOM = "Assistant/Memory/People/Mom.md"


@pytest.fixture
def env(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    settings = HubSettings(vault_path=vault, data_dir=tmp_path / "data", token="t")
    embedder = HashEmbedder()
    store = Store(settings.data_dir / "index.sqlite", embedder.dim, embedder.name)
    now = [time.time()]

    def clock():
        return now[0]

    class Env:
        pass

    e = Env()
    e.settings, e.vault, e.now, e.root = settings, vault, now, tmp_path
    e.indexer = Indexer(settings, store, embedder, clock=clock)
    e.writer = MemoryWriter(settings, store, e.indexer, clock=clock)
    e.restart = lambda: LexiconWriter(settings, e.indexer, clock=clock)
    e.lexicon = e.restart()
    e.ingest = lambda req: ingest_session(
        settings, e.writer, e.indexer, req, lexicon=e.lexicon, clock=clock
    )
    return e


def put(env, rel, text, age=60.0):
    path = env.vault / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode())
    then = env.now[0] - age
    os.utime(path, (then, then))
    return path


def text_of(env, rel):
    return (env.vault / rel).read_bytes().decode()


def changelog(env):
    path = env.vault / "Assistant/Changelog.md"
    if not path.exists():
        return []
    return [line for line in path.read_text(encoding="utf-8").splitlines() if line[:2] == "- "]


def entry(term, respelling=None, stt_hint=True):
    return LexiconEntry(term=term, respelling=respelling, stt_hint=stt_hint)


def request(session_id="s-1", started="2026-06-15T10:00:00", **changes):
    fields = {
        "session_id": session_id,
        "started_at": started,
        "ended_at": "2026-06-15T10:05:00",
        "turns": [TurnRecord(turn_id=1, role="user", text="hi Mom", t_start=0, t_end=1)],
        "summary": "Talked about Mom.",
        "facts": [
            MemoryOp(
                op="upsert",
                type="person",
                entity="Mom",
                fact="Likes ramen",
                source=f"voice-session/{session_id}",
            )
        ],
        "new_terms": [entry("Cheras", "CHEH-rahs")],
    }
    return SessionIngest(**(fields | changes))


def session_notes(env):
    return sorted(
        p.relative_to(env.vault).as_posix() for p in env.vault.glob("Assistant/Sessions/**/*.md")
    )


def test_lexicon_round_trip(env):
    assert read_lexicon(env.vault) == []
    terms = [entry("Jalan Jasmin"), entry("Cheras", "CHEH-rahs"), entry("A|B", "a | b", False)]
    assert env.lexicon.add_terms(terms, "otto/1") == (3, 0)
    assert read_lexicon(env.vault) == terms
    assert text_of(env, LEXICON).startswith(SEED)
    lines = changelog(env)
    assert len(lines) == 3
    assert "upsert lexicon/Cheras: CHEH-rahs (source: otto/1)" in lines[1]


def test_add_terms_dedupes(env):
    put(env, LEXICON, SEED + "| cheras | mine | true |\n")
    batch = [entry("CHERAS", "other"), entry("Ipoh"), entry("  ipoh  "), entry(" \n ")]
    assert env.lexicon.add_terms(batch, "otto/1") == (1, 0)
    assert read_lexicon(env.vault) == [entry("cheras", "mine"), entry("Ipoh")]
    env.now[0] += 60
    assert env.lexicon.add_terms(batch, "otto/1") == (0, 0)
    assert len(changelog(env)) == 1


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_lexicon_keeps_hand_rows(env, newline):
    before = (
        "﻿# Lexicon\nMy notes, keep a | b.\n\n"
        "|term|respelling|stt_hint|\n|:---|---:|---|\n"
        "|   Puchong    |   POO-chong |  no |\n"
        "| Cheras |\n"
        "|||| ???\n"
        "Kepong | KUH-pong\n"
    ).replace("\n", newline)
    after = "\nAnother table:\n\n| city | x |\n|---|---|\n| Penang | y |\n".replace("\n", newline)
    put(env, LEXICON, before + after)

    assert env.lexicon.add_terms([entry("Klang"), entry("cheras"), entry("kepong")], "o") == (1, 0)
    new_row = f"| Klang |  | true |{newline}"
    assert text_of(env, LEXICON) == before + new_row + after
    assert read_lexicon(env.vault) == [
        entry("Puchong", "POO-chong", False),
        entry("Cheras"),
        entry("Kepong", "KUH-pong"),
        entry("Klang"),
    ]


def test_lexicon_without_table_or_final_newline(env):
    put(env, LEXICON, "just prose")
    assert env.lexicon.add_terms([entry("Ipoh")], "o") == (1, 0)
    assert text_of(env, LEXICON) == (
        "just prose\n\n| term | respelling | stt_hint |\n| --- | --- | --- |\n| Ipoh |  | true |\n"
    )
    env.now[0] += 60
    put(env, LEXICON, SEED + "| a |")
    assert env.lexicon.add_terms([entry("b\n| injected | x")], "o") == (1, 0)
    assert [e.term for e in read_lexicon(env.vault)] == ["a", "b | injected | x"]


def test_lexicon_deferred_then_retried(env):
    path = put(env, LEXICON, SEED, age=1.0)
    assert env.lexicon.add_terms([entry("Ipoh")], "otto/1") == (0, 1)
    assert path.read_bytes() == SEED.encode() and changelog(env) == []
    restarted = env.restart()  # the queue survives a restart
    assert restarted.retry_deferred() == 0
    put(env, LEXICON, SEED + "| Klang | mine | true |\n", age=1.0)
    env.now[0] += 60
    assert restarted.add_terms([entry("klang", "late")], "otto/2") == (1, 0)
    assert read_lexicon(env.vault) == [entry("Klang", "mine"), entry("Ipoh")]
    assert "(source: otto/1)" in changelog(env)[0]
    assert restarted.retry_deferred() == 0 and env.restart().retry_deferred() == 0


def test_lexicon_non_utf8_left_alone(env):
    path = env.vault / LEXICON
    path.parent.mkdir(parents=True)
    path.write_bytes(b"| caf\xe9 |\n")
    os.utime(path, (env.now[0] - 60,) * 2)
    assert env.lexicon.add_terms([entry("Ipoh")], "o") == (0, 1)
    assert path.read_bytes() == b"| caf\xe9 |\n"
    assert [e.term for e in read_lexicon(env.vault)] == ["caf�"]


def test_ingest_writes_note_transcript_and_facts(env):
    req = request()
    res = env.ingest(req)
    assert res == SessionIngestResponse(
        session_note_path="Assistant/Sessions/2026/06/s-1.md",
        facts_applied=1,
        facts_deferred=0,
    )
    note = parse_note(res.session_note_path, text_of(env, res.session_note_path))
    assert note.type == "session" and note.frontmatter["source"] == "voice-session/s-1"
    assert str(note.frontmatter["date"]) == "2026-06-15"
    assert [(c.heading_path, c.text) for c in note.chunks] == [
        ("Session 2026-06-15", "Talked about Mom.")
    ]
    raw = (env.settings.data_dir / "transcripts/s-1.json").read_text(encoding="utf-8")
    assert SessionIngest.model_validate_json(raw) == req
    assert "- Likes ramen" in text_of(env, MOM)
    assert read_lexicon(env.vault) == [entry("Cheras", "CHEH-rahs")]
    assert any("create session/s-1" in line for line in changelog(env))


def test_ingest_idempotent(env):
    first = env.ingest(request())
    edited = text_of(env, first.session_note_path) + "my own remark\n"
    put(env, first.session_note_path, edited)
    env.now[0] += 60
    # A resend with another start month must still find the same note.
    again = env.ingest(request(started="2026-07-01T10:00:00", summary="Rewritten."))
    SessionIngestResponse.model_validate(again.model_dump())
    assert again == first
    assert session_notes(env) == [first.session_note_path]
    assert text_of(env, first.session_note_path) == edited
    assert text_of(env, MOM).count("- Likes ramen") == 1
    assert len(read_lexicon(env.vault)) == 1
    assert sum("create session/" in line for line in changelog(env)) == 1


def test_ingest_heals_after_a_partial_run(env):
    env.ingest(request(facts=[], new_terms=[]))
    env.now[0] += 60
    res = env.ingest(request())
    assert res.facts_applied == 1 and "- Likes ramen" in text_of(env, MOM)
    assert len(session_notes(env)) == 1 and len(read_lexicon(env.vault)) == 1


def test_deferred_facts_counted(env):
    put(env, MOM, "---\ntype: person\n---\n# Mom\n", age=1.0)
    res = env.ingest(request())
    assert (res.facts_applied, res.facts_deferred) == (0, 1)


def test_month_folder_uses_local_time(env):
    started = "2026-11-30T20:00:00+00:00"
    local = datetime.fromisoformat(started).astimezone()
    res = env.ingest(request(started=started))
    assert res.session_note_path == f"Assistant/Sessions/{local:%Y/%m}/s-1.md"
    assert f"# Session {local.date().isoformat()}" in text_of(env, res.session_note_path)


@pytest.mark.parametrize(
    "session_id", ["../../x", "..\\..\\x", "a/b", "[x]*", "k: v #c", "a\u200db"]
)
def test_session_id_cannot_escape(env, session_id):
    res = env.ingest(request(session_id))
    note = env.vault / res.session_note_path
    assert note.stem.endswith(sha256(session_id.encode()).hexdigest()[:8])
    assert note.parent == env.vault / "Assistant/Sessions/2026/06" and note.is_file()
    [transcript] = (env.settings.data_dir / "transcripts").iterdir()
    assert json.loads(transcript.read_text(encoding="utf-8"))["session_id"] == session_id
    parsed = parse_note(res.session_note_path, text_of(env, res.session_note_path))
    assert parsed.frontmatter["source"] == f"voice-session/{session_id}"
    assert not list(env.root.rglob("x.md")) and not list(env.root.rglob("x.json"))
    env.now[0] += 60
    assert env.ingest(request(session_id)) == res.model_copy(update={"facts_applied": 1})
    assert session_notes(env) == [res.session_note_path]


@pytest.mark.parametrize("session_id", ["", "..", " . "])
def test_unusable_session_id_rejected(env, session_id):
    with pytest.raises(ValueError):
        env.ingest(request(session_id))
    assert list(env.vault.iterdir()) == []


def test_similar_session_ids_get_their_own_files(env):
    first = env.ingest(request("a/b"))
    env.now[0] += 60
    second = env.ingest(request("a-b", summary="Other."))
    assert second.session_note_path == "Assistant/Sessions/2026/06/a-b.md"
    assert session_notes(env) == sorted([first.session_note_path, second.session_note_path])
    assert "Talked about Mom." in text_of(env, first.session_note_path)
    assert len(list((env.settings.data_dir / "transcripts").iterdir())) == 2
