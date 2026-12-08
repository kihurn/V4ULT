# Memory Retrieval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Agents get the right memory fact first, in under 300 tokens, in under 250 ms, and nothing when the vault has no answer.

**Architecture:** Fact-sized chunks for memory notes and capped chunks elsewhere; folder weights after RRF; an optional fastembed cross-encoder re-ranks the top 20 and, for agent callers, cuts weak hits; a new MCP `recall` tool returns one line per fact. A benchmark run before and after the change measures the gain.

**Tech Stack:** Python 3.11, FastAPI, MCP SDK, SQLite FTS5 + sqlite-vec, fastembed 0.9.1 (`TextEmbedding`, `TextCrossEncoder`).

**Spec:** `docs/superpowers/specs/2026-12-08-memory-retrieval-design.md`

## Global Constraints

- Never change note bytes; retrieval only reads.
- No change to `va_contracts` request/response shapes; no new Python dependency.
- `CHUNK_CHARS = 600`, `EXCERPT_CHARS = 300`, `RERANK_POOL = 20`, `RERANK_CHARS = 300`.
- Folder weights: memory folders 1.0, other folders 0.8, `inbox/` 0.5.
- Default re-ranker `jinaai/jina-reranker-v1-tiny-en`; setting `rerank_model` (env `V4ULT_HUB_RERANK_MODEL`), empty = off.
- Hub tests: `cd hub && uv run pytest -m "not slow"`; lint `uv run ruff check`.
- The real-vault question file stays outside the repo: `~/.local/share/v4ult-hub/eval/memory.jsonl` on the laptop.

## Review Focus

- A memory note with a sub-heading, nested bullets, or prose between bullets: every fact still findable, none merged across sub-headings. (Task 2 test `test_memory_bullets_under_subheadings`.)
- A non-memory note with a fenced code block longer than 600 characters: never split inside the fence. (Task 2 test `test_long_fence_is_not_split`.)
- The re-ranker missing, still downloading, or raising: search answers as today, no cut. (Task 4 test `test_reranker_failure_falls_back`.)
- A question the vault cannot answer through `recall`: the exact text `Nothing in the notes about that.` (Task 5 test `test_recall_nothing`.)
- An upgraded hub opening an old index: full re-index once, then incremental. (Task 3 test `test_chunker_change_forces_reindex`.)

---

### Task 1: Benchmark and baseline

**Files:**
- Create: `hub/scripts/bench_memory.py`, `hub/scripts/eval_example/memory.jsonl`
- Test: `hub/tests/test_bench_memory.py`

**Interfaces:**
- Produces: `score(question: dict, lines: list[str], took_ms: float, chars: int) -> Row`; `Row(found: bool, rank: int | None, chars: int, ms: float, empty: bool)`; `summary(rows: list[tuple[dict, Row]]) -> dict` with keys `first_pct, found_pct, none_ok_pct, median_tokens, p95_ms`.
- Question line: `{"q": str, "want": str}` or `{"q": str, "none": true}`, plus `"set": "tune" | "hold"`.

Why a new script, not `eval_recall.py`: the spec's numbers are about what agents get through MCP; `eval_recall.py` measures REST note recall. Lead's call.

- [ ] **Step 1: Write the failing tests** in `test_bench_memory.py`:
  - `test_score_rank`: lines `["a", "My CGPA is 3.63", "c"]`, want `"3.63"` gives `found=True, rank=2`.
  - `test_score_none_question`: `{"none": True}` with `[]` gives `empty=True`; with `["x"]` gives `empty=False`.
  - `test_summary`: two answerable rows (ranks 1 and 3) and one `none` row with `empty=True` give `first_pct == 50.0`, `found_pct == 100.0`, `none_ok_pct == 100.0`.
- [ ] **Step 2: Run** `uv run pytest tests/test_bench_memory.py -v`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `bench_memory.py`: `score`, `summary`, and `main(argv)` with `--questions PATH`, `--tool {search_notes,recall}`, `--set {tune,hold,all}` (default `all`), `--url` (default `http://127.0.0.1:8766/mcp`), token from `$V4ULT_HUB_TOKEN`. For `search_notes` (k=5) the lines are each hit's `text`; for `recall` (k=5) they are the returned text's lines, `[]` for `Nothing in the notes about that.` `chars` is the length of the raw tool result. Prints one row per question and the summary as JSON. Uses `mcp.client.streamable_http.streamable_http_client` with an `httpx2.AsyncClient` carrying the bearer header (the installed MCP 2.3 API).
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Write the real question file** on the laptop (lead, not committed): the 12 questions of 2026-12-08, about 20 more answerable from `me/`, `people/`, `places/`, `preferences/`, `events/`, and 10 unanswerable; one third marked `hold` at random.
- [ ] **Step 6: Record the baseline** on the laptop against the running hub (current code): `--tool search_notes --set all`, and `--set hold`. Save both outputs to `~/.local/share/v4ult-hub/eval/baseline-2026-12-08.json`.
- [ ] **Step 7: Commit** script, example file, test.

### Task 2: Fact and capped chunking

**Files:**
- Modify: `hub/src/v4ult_hub/notes.py` (`Chunk`, `_split_chunks`, `parse_note`)
- Test: `hub/tests/test_notes.py`

**Interfaces:**
- Produces: `Chunk.embed_text: str` (defaults to `text`); `CHUNK_CHARS = 600`; `CHUNKER_VERSION = "2"`; `is_memory_path(note_path: str) -> bool` (true for `vault_layout.PROFILE` and paths under `MEMORY_FOLDERS` values).

- [ ] **Step 1: Write the failing tests:**
  - `test_memory_note_one_chunk_per_bullet`: `people/Alex.md` with `# Alex\n- likes tea\n- moved to Penang\n  in 2024\n` gives 2 chunks; texts `"- likes tea"` and `"- moved to Penang\n  in 2024"`; heading `"Alex"`; `embed_text == "Alex: - moved to Penang\n  in 2024"`.
  - `test_memory_bullets_under_subheadings`: `me/me.md` with `# Profile\n## Work\n- a\n## School\n- b\n` gives headings `"Profile > Work"` and `"Profile > School"`.
  - `test_memory_note_title_falls_back_to_stem`: `people/Yusri.md` with only `- x` gives heading `"Yusri"`.
  - `test_long_section_split_at_lines`: a `Notes/x.md` section of 20 lines of 80 characters gives chunks each at most 600 characters (plus one word), all with the same heading, joined back equal to the section.
  - `test_long_fence_is_not_split`: a fenced block of 1,000 characters stays in one chunk.
  - `test_long_single_line_split_at_words`: one 1,500-character line gives chunks of at most 600 characters plus one word.
  - Existing `test_notes.py` tests keep passing.
- [ ] **Step 2: Run** `uv run pytest tests/test_notes.py -v`. Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** `parse_note` passes `note_path` to `_split_chunks`. For memory paths, each top-level bullet (`^[-*] `) starts a chunk that runs until the next top-level bullet, heading, or blank line followed by non-indented text; the heading path is the note title (first `# `, else the stem) plus sub-headings. Other text goes through the capped rule: flush when adding a line would pass `CHUNK_CHARS`, never inside a fence; a single over-long line splits at the last space before the cap.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 3: Index the new chunks

**Files:**
- Modify: `hub/src/v4ult_hub/indexer.py` (`index_path`, `sync`), `hub/src/v4ult_hub/store.py` (`upsert_note`, new `stored_chunker`)
- Test: `hub/tests/test_indexer.py`

**Interfaces:**
- Consumes: `Chunk.embed_text`, `CHUNKER_VERSION` (Task 2).
- Produces: `Store.stored_chunker() -> str | None`.

- [ ] **Step 1: Write the failing tests:**
  - `test_embeds_embed_text`: a recording embedder sees `"Alex: - likes tea"` for `people/Alex.md`.
  - `test_chunker_change_forces_reindex`: a store whose meta `chunker` is missing makes `sync()` call `full_reindex()` once; a second `sync()` does not.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `index_path` embeds `c.embed_text`. `upsert_note` also writes meta `('chunker', CHUNKER_VERSION)`. `sync()` reindexes fully when `stored_embed_model() != embedder.name` or `stored_chunker() != CHUNKER_VERSION`. FTS keeps indexing `heading` and `text` (the heading already carries the note title).
- [ ] **Step 4: Run** the tests and the whole suite. Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 4: Folder weights, re-ranker, cut

**Files:**
- Create: `hub/src/v4ult_hub/rerank.py`
- Modify: `hub/src/v4ult_hub/search.py` (`search_core`), `hub/src/v4ult_hub/config.py` (`rerank_model: str = "jinaai/jina-reranker-v1-tiny-en"`), `hub/src/v4ult_hub/core.py` (build and start the re-ranker; `HubCore.reranker`)
- Test: `hub/tests/test_rerank.py`, `hub/tests/test_search.py`

**Interfaces:**
- Produces:
  - `class Reranker`: `__init__(self, model: str, load: Callable[[str], Any] = TextCrossEncoder)`; `start() -> None` (loads on a daemon thread); `score(query: str, texts: list[str]) -> list[float] | None` (None when not ready, off, or on error, logging the error once); `threshold() -> float | None` from `THRESHOLDS: dict[str, float]`.
  - `folder_weight(note_path: str) -> float`.
  - `search_core(..., max_distance=None, *, reranker: Reranker | None = None, cut: bool = False) -> list[Hit]`.

- [ ] **Step 1: Write the failing tests:**
  - `test_folder_weight`: `me/me.md` 1.0, `people/A.md` 1.0, `Notes/x.md` 0.8, `inbox/x.md` 0.5.
  - `test_inbox_loses_tie`: two notes with identical text in `inbox/` and `preferences/` rank `preferences/` first.
  - `test_rerank_reorders`: a fake reranker scoring the third RRF candidate highest puts it first; `0 < score < 1` and scores descend.
  - `test_cut_drops_weak_hits`: fake threshold 0.0 and scores `[2, -1, -3]` with `cut=True` return 1 hit; with `cut=False`, 3.
  - `test_cut_can_return_nothing`: all scores below threshold give `[]`.
  - `test_reranker_failure_falls_back`: a reranker whose `score` returns None gives today's order and no cut.
  - `test_rerank_reads_capped_text`: the fake sees texts of at most `RERANK_CHARS` plus the heading prefix.
  - `test_links_appended_after_cut`: with `expand_links=True`, linked hits follow the kept hits and the total stays within `2 * k`.
  - `test_reranker_not_ready_until_loaded` (test_rerank.py): `score` returns None before the load finishes and floats after.
  - `test_reranker_model_loads` marked `slow`: the real model scores "My test laptop has an Intel i5" above "I like flowers" for "what laptop do I use".
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** `rerank.py` and the search changes. Order: RRF, multiply by `folder_weight`, take `RERANK_POOL`, filter unsafe paths, then if `reranker` returns scores: final = re-ranker score + `math.log(folder_weight)`, sort, and when `cut` drop hits below `threshold()` (no entry: no cut); apply k; `Hit.score = 1 / (1 + exp(-final))`. Without scores, keep the weighted RRF order and score. Link expansion unchanged, after this. `THRESHOLDS` starts with a placeholder for the default model that Task 6 replaces with the tuned value.
- [ ] **Step 4: Run** the tests and the whole suite. Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 5: Callers, `recall`, excerpts, Ask

**Files:**
- Modify: `hub/src/v4ult_hub/mcp_server.py` (`search_notes`, new `recall`, `get_profile` description), `hub/src/v4ult_hub/vault_api.py` (`run_search`: `reranker=core.reranker`, `cut=False`), `hub/src/v4ult_hub/dashboard_api.py` (unchanged call: no reranker), `hub/src/v4ult_hub/ask.py` (`ask_notes`, `answer`'s profile input), `hub/src/v4ult_hub/search.py` (`excerpt`)
- Test: `hub/tests/test_mcp.py` (or the existing MCP test file), `hub/tests/test_ask.py`, `hub/tests/test_search.py`

**Interfaces:**
- Consumes: `search_core(..., reranker=, cut=)`, `HubCore.reranker` (Task 4).
- Produces: `excerpt(text: str, query: str, limit: int = EXCERPT_CHARS) -> str`; MCP `recall(question: str, k: int = 5) -> str`.

- [ ] **Step 1: Write the failing tests:**
  - `test_excerpt_short_text_unchanged`: text under 300 characters comes back whole.
  - `test_excerpt_centres_on_match`: a 2,000-character text with "Ideabase" near the end gives at most 300 characters containing "Ideabase", cut at word boundaries.
  - `test_search_notes_returns_excerpts`: each hit's `text` is at most 300 characters.
  - `test_recall_lines`: two facts give `"- <excerpt> (<path>)"` lines, best first.
  - `test_recall_nothing`: no confident hit returns exactly `Nothing in the notes about that.`
  - `test_recall_drops_repeats`: two hits with the same normalised text give one line.
  - `test_ask_profile_uses_best_three`: a personal question passes at most 3 `me/` chunks, not the whole profile file.
  - `test_ask_no_hits`: zero hits after the cut answers `No notes match.`
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `search_notes` and `recall` call `search_core` with `reranker=core.reranker, cut=True`. `recall`'s description: prefer it over `search_notes` and `get_profile` for questions about the user. Ask's main search uses `reranker` and `cut=True`; its profile search is `search_core(..., k=3, types=None, folder="me", expand_links=False, reranker=core.reranker, cut=False)`, replacing `read_profile`. REST keeps full chunk `text`.
- [ ] **Step 4: Run** the tests and the whole suite. Expected: PASS.
- [ ] **Step 5: Commit.**

### Task 6: Deploy, tune, compare

- [ ] **Step 1:** Push (user approval), pull on the laptop, `uv sync --frozen`, user restarts the hub. Wait for the re-index and re-ranker load (log line).
- [ ] **Step 2:** Run the benchmark with `--set tune` and `--tool recall`, printing every re-ranker score; set `THRESHOLDS[default]` to the weakest correct answer's score less 0.5, and adjust folder weights only if a tuning question needs it. Commit, push, pull, restart.
- [ ] **Step 3:** Run on `--set hold` with `--tool recall` and `--tool search_notes`, and on `--set all`. Compare with the baseline file.
- [ ] **Step 4:** Report before/after to the user against the spec's acceptance numbers. If p95 exceeds 250 ms, lower `RERANK_POOL` and re-measure before anything else.
