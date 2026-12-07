import importlib.util
import sys
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from va_contracts.hub import ENDPOINTS, SearchRequest

from v4ult_hub.api import create_app
from v4ult_hub.config import HubSettings
from v4ult_hub.core import HubCore
from v4ult_hub.embed import HashEmbedder
from v4ult_hub.vault_layout import SEEDS

SCRIPTS = Path(__file__).parents[1] / "scripts"
TOKEN = "test-token"


def load(name):
    """``scripts/`` is not a package. The bench imports ``gen_vault`` by name, as when run."""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gen_vault():
    return load("gen_vault")


@pytest.fixture(scope="module")
def contract_test():
    return load("contract_test")


@pytest.fixture(scope="module")
def bench(gen_vault):
    return load("bench_search")


def build_hub(root, vault=None):
    """An indexed in-process hub, its clock past the human-edit grace."""
    settings = HubSettings(vault_path=vault or root / "vault", data_dir=root / "data", token=TOKEN)
    now = [time.time()]
    core = HubCore.build(settings, HashEmbedder(), clock=lambda: now[0])
    core.indexer.sync()
    now[0] += 60
    return core


def client_for(core):
    # No default Authorization: the checks add it, and leave it out for the 401 checks.
    return TestClient(create_app(core, TOKEN), client=("127.0.0.1", 50000))


def files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


# ---------------------------------------------------------------- gen_vault


def test_gen_vault_deterministic_count(gen_vault, tmp_path):
    out = tmp_path / "vault"
    args = ["--out", str(out), "--notes", "50", "--seed", "1"]
    assert gen_vault.main(args) == 0
    first = files(out)
    assert len(first) == 50
    assert all(path.endswith(".md") for path in first)
    assert gen_vault.main([*args, "--force"]) == 0
    assert files(out) == first

    other = tmp_path / "again"
    assert gen_vault.main(["--out", str(other), "--notes", "50", "--seed", "1"]) == 0
    assert files(other) == first
    assert gen_vault.main(["--out", str(other), "--notes", "50", "--seed", "2", "--force"]) == 0
    assert files(other) != first


def test_gen_vault_layout(gen_vault, tmp_path):
    out = tmp_path / "vault"
    gen_vault.main(["--out", str(out), "--notes", "200"])
    paths = list(files(out))
    assert len(paths) == 200
    for folder in ("People", "Places", "Preferences", "Events"):
        assert sum(p.startswith(f"{folder.lower()}/") for p in paths) == 20
    sessions = [p for p in paths if p.startswith("Assistant/Sessions/")]
    assert sessions and all(len(p.split("/")) == 5 for p in sessions)
    for folder in ("Notes", "Lists", "Tasks"):
        assert any(p.startswith(f"{folder}/") for p in paths)
    assert {"me/me.md", "Assistant/Lexicon.md"} <= set(paths)
    assert "Assistant/Changelog.md" not in paths  # not indexed: it would skew the count
    stems = [Path(p).stem.casefold() for p in paths]
    assert len(set(stems)) == len(stems)  # case-insensitive filesystems, unambiguous links


def test_gen_vault_indexes_every_note_and_links_resolve(gen_vault, tmp_path):
    out = tmp_path / "vault"
    gen_vault.main(["--out", str(out), "--notes", "200"])
    core = build_hub(tmp_path, out)
    assert core.health().notes_indexed == 200 + len(SEEDS)  # the hub seeds its own pages
    hits = core.search(SearchRequest(query="Cheras", k=5, expand_links=True)).hits
    assert any(hit.via_link for hit in hits)
    for kind in ("person", "place", "preference", "event"):
        assert core.search(SearchRequest(query="Cheras", types=[kind])).hits


def test_gen_vault_refuses_non_empty_out(gen_vault, tmp_path):
    (tmp_path / "keep.md").write_text("mine")
    with pytest.raises(SystemExit) as stop:
        gen_vault.main(["--out", str(tmp_path), "--notes", "10"])
    assert stop.value.code == 2
    assert files(tmp_path) == {"keep.md": b"mine"}
    assert gen_vault.main(["--out", str(tmp_path), "--notes", "10", "--force"]) == 0
    assert files(tmp_path)["keep.md"] == b"mine"  # --force never deletes


# ---------------------------------------------------------------- contract_test


def test_contract_test_against_testclient(contract_test, tmp_path):
    client = client_for(build_hub(tmp_path))
    results = list(contract_test.run_checks(client, TOKEN))
    assert [r for r in results if not r.ok] == []
    names = [r.name for r in results]
    assert len(names) == len(set(names)) == 2 * len(ENDPOINTS)
    assert "health without token is 200" in names
    for route in ENDPOINTS:
        assert route in names
        assert (f"{route} without token is 401" in names) == (route != "health")


def test_contract_test_reports_failures(contract_test, tmp_path, capsys):
    client = client_for(build_hub(tmp_path))
    assert contract_test.report(contract_test.run_checks(client, "wrong")) == 1
    lines = capsys.readouterr().out.splitlines()
    assert "PASS health" in lines
    assert any(line.startswith("FAIL search: status 401") for line in lines)
    assert any(line.startswith("NOTE ") and "lexicon" in line for line in lines)


def test_contract_test_fails_when_a_route_is_open(contract_test):
    def answer(request):
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://hub")
    results = {r.name: r for r in contract_test.run_checks(client, TOKEN)}
    assert not results["search"].ok  # 200, but not a SearchResponse
    assert not results["search without token is 401"].ok
    assert not results["health without token is 200"].ok  # 200, but not a HealthResponse


def test_contract_test_refuses_live_port(contract_test, monkeypatch, capsys):
    def no_client(*args, **kwargs):
        raise AssertionError("the live hub must not be contacted")

    monkeypatch.setattr(contract_test.httpx, "Client", no_client)
    for url in ("http://10.10.10.2:8765", "http://127.0.0.1:8765/"):
        with pytest.raises(SystemExit) as stop:
            contract_test.main(["--url", url, "--token", TOKEN])
        assert stop.value.code == 2
    assert "--allow-live" in capsys.readouterr().err
    with pytest.raises(AssertionError):  # allowed: it goes on to connect
        contract_test.main(["--url", url, "--token", TOKEN, "--allow-live"])


def test_contract_test_fails_when_health_needs_a_token(contract_test):
    health = {"status": "ok", "notes_indexed": 1, "embed_model": "m"}

    def answer(request):
        return httpx.Response(200 if "authorization" in request.headers else 401, json=health)

    client = httpx.Client(transport=httpx.MockTransport(answer), base_url="http://hub")
    results = {r.name: r for r in contract_test.run_checks(client, TOKEN)}
    assert results["health"].ok
    open_health = results["health without token is 200"]
    assert (open_health.ok, open_health.detail) == (False, "status 401")


# ---------------------------------------------------------------- bench_search


def test_percentiles(bench):
    samples = [float(n) for n in range(100, 0, -1)]
    assert bench.percentiles(samples) == pytest.approx((50.5, 95.05, 99.01))
    assert bench.percentiles([7.0]) == (7.0, 7.0, 7.0)


def test_bench_queries_deterministic_and_accepted(bench, tmp_path):
    queries = bench.make_queries(40, seed=1)
    assert queries == bench.make_queries(40, seed=1)
    assert queries != bench.make_queries(40, seed=2)
    assert any(q.types for q in queries) and any(q.expand_links for q in queries)
    assert any(not q.types and not q.expand_links for q in queries)
    client = client_for(build_hub(tmp_path))
    samples = bench.measure(client, TOKEN, queries, warmup=5)
    assert len(samples) == 35 and all(ms > 0 for ms in samples)


@pytest.mark.parametrize(("p95", "code"), [(49.9, 0), (50.0, 1)])
def test_bench_exit_code(bench, monkeypatch, capsys, p95, code):
    monkeypatch.setattr(bench, "measure", lambda *a, **k: [p95] * 3)
    assert bench.main(["--url", "http://hub", "--token", TOKEN, "--queries", "3"]) == code
    assert f"n=3 p50={p95:.2f} ms p95={p95:.2f} ms p99={p95:.2f} ms" in capsys.readouterr().out


def test_bench_reports_a_refused_request(bench, tmp_path):
    client = client_for(build_hub(tmp_path))
    # Not httpx.HTTPStatusError: TestClient may be built on another httpx.
    with pytest.raises(Exception, match="401 Unauthorized"):  # no timing for a refusal
        bench.measure(client, "wrong", bench.make_queries(2, seed=1), warmup=0)


# ---------------------------------------------------------------- the token


def tokens_used(script, monkeypatch, argv):
    """Run ``script.main`` without a hub, returning the tokens it would have sent."""
    used = []
    if script.__name__ == "contract_test":
        monkeypatch.setattr(script, "run_checks", lambda client, token: used.append(token) or [])
    else:
        monkeypatch.setattr(
            script, "measure", lambda client, token, *a: used.append(token) or [1.0]
        )
    assert script.main(["--url", "http://hub", *argv]) == 0
    return used


@pytest.fixture(params=["contract_test", "bench"])
def script(request):
    return request.getfixturevalue(request.param)


@pytest.mark.parametrize(
    "env, argv, expected",
    [
        ("from-env", [], "from-env"),
        ("from-env\r\n", [], "from-env"),  # a stray newline would end up quoted in an error
        ("from-env", ["--token", "from-flag"], "from-flag"),
        (None, ["--token", "from-flag"], "from-flag"),
    ],
)
def test_script_token_from_flag_or_environment(script, monkeypatch, env, argv, expected):
    monkeypatch.delenv("V4ULT_HUB_TOKEN", raising=False)
    if env is not None:
        monkeypatch.setenv("V4ULT_HUB_TOKEN", env)
    assert tokens_used(script, monkeypatch, argv) == [expected]


@pytest.mark.parametrize("env", [None, "", "  "])
def test_script_without_a_token_exits_without_echo(script, monkeypatch, capsys, env):
    monkeypatch.delenv("V4ULT_HUB_TOKEN", raising=False)
    if env is not None:
        monkeypatch.setenv("V4ULT_HUB_TOKEN", env)

    def no_client(*args, **kwargs):
        raise AssertionError("nothing to connect with")

    monkeypatch.setattr(script.httpx, "Client", no_client)
    with pytest.raises(SystemExit) as stop:
        script.main(["--url", "http://PRIVMARK"])
    assert stop.value.code == 2
    output = capsys.readouterr()
    assert "no token: set V4ULT_HUB_TOKEN" in output.err
    assert "PRIVMARK" not in output.err + output.out


# -- eval_recall


@pytest.fixture(scope="module")
def eval_recall():
    return load("eval_recall")


def test_eval_recall_scores_both_modes(eval_recall, tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "Mom.md").write_text("Mom is planning the [[Japan Trip]]", encoding="utf-8")
    (vault / "Japan Trip.md").write_text("Nine days in December", encoding="utf-8")
    client = client_for(build_hub(tmp_path, vault))
    questions = [{"question": "Mom planning", "expected": ["Mom.md", "Japan Trip.md"]}]
    [off], [on] = (eval_recall.run(client, TOKEN, questions, 1, expand) for expand in (False, True))
    assert (off.recall, off.missed, off.notes) == (0.5, ["Japan Trip.md"], 1)
    assert (on.recall, on.missed, on.notes) == (1.0, [], 2)


@pytest.mark.parametrize(
    "line",
    ["{", '{"question": "x"}', '{"question": "x", "expected": []}', '["x"]'],
)
def test_eval_recall_refuses_a_bad_question_file(eval_recall, tmp_path, line):
    path = tmp_path / "questions.jsonl"
    path.write_text(line + "\n", encoding="utf-8")
    with pytest.raises(SystemExit, match="line 1"):
        eval_recall.read_questions(path)


def test_eval_example_expects_notes_that_exist(eval_recall):
    example = SCRIPTS / "eval_example"
    questions = eval_recall.read_questions(example / "questions.jsonl")
    assert questions
    for question in questions:
        for rel in question["expected"]:
            assert (example / "vault" / rel).is_file(), rel
