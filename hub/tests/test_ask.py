from types import SimpleNamespace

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


def run(fake, question="what tea?", profile=None):
    return ask.answer(question, lambda q: HITS, fake, 5, profile)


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
    ask.answer("my tea", lambda q: hits, fake, 5, "p")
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
