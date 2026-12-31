import os
from types import SimpleNamespace

import pytest
from test_dashboard_api import AUTH, Env

from v4ult_hub import ask

HITS = [SimpleNamespace(note_path=f"Notes/{n}.md", text=f"text {n}") for n in "abcd"]


class Fake:
    def __init__(self, answer):
        self.answer, self.users = answer, []

    def deadline(self, budget):
        return budget

    def ask_json(self, version, system, user, schema, **kw):
        self.users.append(user)
        return self.answer


def me(text):
    """A ``profile`` search that finds one me/me.md chunk, or none for None."""
    return lambda q: [] if text is None else [SimpleNamespace(note_path="me/me.md", text=text)]


def run(fake, question="what tea?", profile=None):
    return ask.answer(question, lambda q: HITS, fake, 5, me(profile))


def test_answer_cites_hits():
    got = run(Fake({"answer": "Tea.", "sources": [1]}))
    assert (got.text, got.sources, got.used_model) == ("Tea.", ["Notes/b.md"], True)


def test_bad_indices_dropped():
    assert run(Fake({"answer": "x", "sources": [0, 7, -1, True, "1", 0]})).sources == ["Notes/a.md"]


def test_no_model_lists_matches():
    for labeller in (Fake(None), None):
        got = run(labeller)
        assert not got.used_model and got.text == ask.FALLBACK_TEXT
        assert got.sources == ["Notes/a.md", "Notes/b.md", "Notes/c.md"]


def test_answer_not_a_string_falls_back():
    assert not run(Fake({"answer": 3, "sources": []})).used_model


def test_profile_added_for_personal_question():
    fake = Fake({"answer": "x", "sources": []})
    run(fake, "what do I like", profile="likes tea")
    assert "me/me.md\nlikes tea" in fake.users[0]
    run(fake, "what is a me-too", profile="likes tea")  # "me-too" still has "me" as a word
    run(fake, "what is i", profile="likes tea")
    assert "me/me.md" not in fake.users[2]
    assert "[0] Notes/a.md\ntext a" in fake.users[2]


def test_profile_not_added_twice():
    hits = [*HITS, SimpleNamespace(note_path="me/me.md", text="p")]
    fake = Fake({"answer": "x", "sources": []})
    ask.answer("my tea", lambda q: hits, fake, 5, me("p"))
    assert fake.users[0].count("me/me.md") == 1


def test_ask_route(tmp_path):
    env = Env(tmp_path)
    client = env.client(AUTH)
    assert env.core.asker is not None
    env.core.asker = None
    res = client.post("/app/v1/ask", json={"question": "tea"})
    assert res.status_code == 200 and res.json()["used_model"] is False
    for question in ("", "   "):
        assert client.post("/app/v1/ask", json={"question": question}).status_code == 422


def test_profile_alone_is_asked_when_search_misses():
    fake = Fake({"answer": "Tea.", "sources": [0]})
    got = ask.answer("what do I like", lambda q: [], fake, 5, me("likes tea"))
    assert "[0] me/me.md\nlikes tea" in fake.users[0]
    assert (got.sources, got.used_model) == (["me/me.md"], True)


def test_profile_not_read_for_other_questions():
    def boom(q):
        raise AssertionError("read")

    ask.answer("what tea?", lambda q: HITS, Fake({"answer": "x", "sources": []}), 5, boom)


def test_blank_answer_falls_back():
    assert not run(Fake({"answer": "  ", "sources": [0]})).used_model


def test_nothing_found_and_no_model():
    got = ask.answer("what tea?", lambda q: [], None, 5)
    assert (got.text, got.sources, got.used_model) == ("No notes match.", [], False)


def test_ask_route_with_a_model(tmp_path):
    env = Env(tmp_path)
    env.core.asker = Fake({"answer": "Tea.", "sources": [0]})
    (env.vault / "Notes").mkdir(parents=True)
    (env.vault / "Notes/Tea.md").write_text("oolong tea")
    env.core.indexer.sync()
    res = env.client(AUTH).post("/app/v1/ask", json={"question": "oolong"})
    assert res.json() == {
        "text": "Tea.",
        "sources": ["Notes/Tea.md"],
        "used_model": True,
        "private": [],
        "engine": "local",
    }


def test_profile_symlink_out_of_vault_not_read(tmp_path):
    env = Env(tmp_path)
    secret = tmp_path / "secret.md"
    secret.write_text("private")
    (env.vault / "me").mkdir(parents=True, exist_ok=True)
    try:
        os.symlink(secret, env.vault / "me/me.md")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted")
    fake = Fake({"answer": "x", "sources": []})
    env.core.asker = fake
    ask.ask_notes(env.core, "what do I like")
    assert not fake.users or "private" not in fake.users[0]


def test_each_model_has_its_own_label_cache(tmp_path):
    from v4ult_hub.config import HubSettings

    settings = HubSettings(
        vault_path=tmp_path / "v",
        data_dir=tmp_path / "d",
        token="t",
        ask_model="a:1b",
        ask_url="http://127.0.0.1:1",
        format_model="f:1b",
        format_url="http://127.0.0.1:1",
        organise_model="o:1b",
    )
    from v4ult_hub.dashboard_api import organiser_for
    from v4ult_hub.format import make_labeller

    stores = {
        x._store
        for x in (ask.asker_for(settings), organiser_for(settings), make_labeller(settings))
    }
    assert len(stores) == 3


def test_ask_profile_uses_best_three(tmp_path):
    env = Env(tmp_path)
    facts = "".join(f"- Fact number {i} about me\n" for i in range(12))
    (env.vault / "me/me.md").write_text(f"# Me\n\n{facts}", encoding="utf-8")
    env.core.indexer.sync()
    fake = Fake({"answer": "x", "sources": []})
    env.core.asker = fake
    ask.ask_notes(env.core, "what do I like")
    assert fake.users[0].count("Fact number") <= ask.HITS + ask.PROFILE_HITS
    assert "me/me.md" in fake.users[0]


def test_ask_no_hits_after_the_cut(tmp_path):
    env = Env(tmp_path)
    (env.vault / "Notes").mkdir(parents=True)
    (env.vault / "Notes/Tea.md").write_text("oolong tea")
    env.core.indexer.sync()
    env.core.reranker = SimpleNamespace(score=lambda q, t: [-5.0] * len(t), threshold=lambda: 0.0)
    got = ask.ask_notes(env.core, "oolong")
    assert (got.text, got.sources) == (ask.NO_MATCH_TEXT, [])
