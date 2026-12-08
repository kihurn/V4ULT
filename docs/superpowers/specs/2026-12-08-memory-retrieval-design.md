# Memory retrieval: precise, small, fast

Date: 2026-12-08. Status: draft for approval. Project 1 of 4 (then: keeping memory clean, app layout, wider changes).

## Why

AI agents (Claude Code, Codex, the desktop agent behind the phone) read the vault through the hub to get context about the user. They need the right fact, fast, at the lowest token cost. The phone's Ask goes through the desktop agent, so its local-model latency is not a goal here.

A live test on 2026-12-08 (12 questions with known answers, through MCP `search_notes`, k=5):

- Found: 12/12 in the top 5; ranked first: 9/12. Latency 10–13 ms.
- Cost: 7,613 characters (~1,900 tokens) per search on average; worst 30,479 characters for a one-line answer ("What laptop do I use for testing models?", top hit a section of `inbox/... Imported - V4ULT.md`).
- Noise: "How should commit messages be written for me?" ranked `inbox/... Day summary.md` first and `preferences/Git commits.md` fourth.

Root causes in the code today:

- `notes._split_chunks` splits only at headings, with no size cap. `me/me.md` (19 facts under `# Profile`) is one chunk; a long note section is one chunk.
- The embedder (`BAAI/bge-small-en-v1.5`) reads at most 512 tokens per chunk, so the tail of a long chunk is invisible to meaning search.
- `ask.py` cuts each note at `NOTE_CHARS = 1200` and adds the whole profile for personal questions.
- `search_core` fuses keyword and vector ranks with RRF only; it returns a fixed k, whatever the quality.
- MCP `search_notes` returns each hit's full chunk text.
- Every folder ranks equally: curated memory competes with `inbox/`, imported project notes and long personal notes.

## Goals

1. The right fact ranks first for questions the vault can answer, measured on a fixed benchmark.
2. A typical agent lookup costs under 300 tokens of results.
3. A question the vault cannot answer returns nothing, so the agent asks the user instead of guessing.
4. Search stays under 250 ms on the laptop (i5-1135G7, CPU only), end to end through MCP.

## Non-goals

- Cleaning memory (overlapping facts, facts that changed over time): project 2.
- A structured fact table: project 2 at the earliest.
- Ask's local model and its speed.
- UI changes beyond what falls out of smaller hits.

## Anti-goals

- No change to note bytes. Retrieval reads Markdown; it never rewrites it (AGENTS.md: never re-serialise a note).
- No change to the Kira `/v1` contract shape (`va_contracts`), and no new Python dependency.
- Not slower than a person would notice in the app's search box.

## Approaches considered

- **A. Smaller pieces, folder weighting, short excerpts.** No new model. Cuts tokens, but ranking stays RRF-only, so close calls still go wrong as the vault grows.
- **B. A + a cross-encoder re-ranker + a `recall` tool for agents.** Picked by the user. Re-scores the top candidates against the question and returns only confident matches. The re-ranker ships in fastembed 0.9.1, already a dependency.
- **C. B + a structured fact table** (entity, type, date, source per fact). Mostly serves cleaning (latest value, overlaps), so it moves to project 2.

## Design

### 1. Chunking (`notes.py`)

- **Memory notes** (`me/me.md` and every note under `people/`, `places/`, `preferences/`, `events/`, as named by `vault_layout`): each top-level bullet is its own chunk, together with its nested and wrapped continuation lines. The chunk's heading path is the note's title (its first `# ` heading, or the file stem), plus any sub-heading the bullet sits under. Frontmatter is excluded, as today. Non-bullet text in a memory note follows the general rule.
- A fact chunk is embedded and keyword-indexed as `<note title>: <bullet text>`, so a bullet like "- He moved to Penang" in `people/Alex.md` still carries "Alex". The stored and returned `text` is the bullet itself.
- **All other notes:** a section longer than `CHUNK_CHARS = 600` splits at line boundaries into pieces of at most about 600 characters. Splits never fall inside a fenced code block; a single line longer than the cap is split at word boundaries, so no chunk exceeds the cap by more than one word. Each piece keeps the section's heading path.
- Notes that are only headings keep today's rule (heading-only chunks).
- An index version in the store's `meta` table (`chunker = "2"`) forces a full re-index on first start, the same way an embed-model change does today.

### 2. Folder weighting (`search.py`)

After RRF fusion, before re-ranking, multiply each candidate's score by a folder weight:

| Folder | Weight |
|---|---|
| `me/`, `people/`, `places/`, `preferences/`, `events/` | 1.0 |
| everything else (`Notes/`, `Tasks/`, `projects/`, …) | 0.8 |
| `inbox/` | 0.5 |

The weights only decide which candidates reach the re-ranker and break near-ties after it; they never remove a hit. They are constants in `search.py`, tuned against the benchmark.

### 3. Re-ranking (`search.py`, `rerank.py`)

- Take the top `RERANK_POOL = 20` candidates after weighting.
- Score each (question, first `RERANK_CHARS = 300` characters of the chunk, prefixed by its heading path) pair with `fastembed.rerank.cross_encoder.TextCrossEncoder`. Default model `jinaai/jina-reranker-v1-tiny-en`; setting `V4ULT_HUB_RERANK_MODEL`, empty to turn re-ranking off. The model loads once in `HubCore` on a background thread at start; until it is ready, search runs without re-ranking or cut (the fallback below), so the hub serves at once, including on first run while the model downloads.
- Final score = re-ranker score adjusted by the folder weight (exact formula is the builder's, chosen on the benchmark). Sort by it.
- **Confidence cut** (only for callers that ask for it, section 4): drop hits whose re-ranker score is below the threshold for the loaded model. Thresholds live in a dict keyed by model name, set from the benchmark; a model with no entry gets no cut. Then apply k as an upper bound, so a search can return 0 to k hits.
- `Hit.score` becomes the logistic of the final score (0 to 1, higher is better), so sorting by `score` and the returned order agree. The contract field is a plain float; no client relies on RRF's scale.
- Hits added by `expand_links` are appended after the cut, as today, keep `score = parent score × _LINK_WEIGHT`, are never cut, and the `2 * k` limit still holds.
- `max_distance` (the meaning-only guard used by the dashboard and Ask) stays as it is and applies before re-ranking.
- If the model fails to load or score, log once and fall back to today's ordering with no cut. Search never fails because of the re-ranker.

### 4. Who uses what

`search_core` gains folder weighting for all callers, and two keyword arguments: `rerank: bool` and `cut: bool`. Per caller:

| Caller | Re-rank | Cut |
|---|---|---|
| MCP `recall`, MCP `search_notes` | yes | yes |
| Ask, main search | yes | yes |
| Ask, `me/me.md`-only search | yes | no |
| REST `/vault/v1/search`, `/v1/search` (Kira) | yes | no |
| Dashboard search box | no | no |

The dashboard box is typed keywords and titles, not questions; a question-trained re-ranker would score them poorly, and the box needs every keystroke fast. Kira gets better ordering but keeps its k results.

- **MCP `search_notes`**: unchanged arguments. Each hit's `text` is now an excerpt of at most `EXCERPT_CHARS = 300` around the best-matching lines; `heading` and `note_path` as today. The agent calls `get_note` for more.
- **New MCP `recall(question: str, k: int = 5) -> str`**: the agent-facing default. Returns plain text, one line per confident hit: `- <excerpt> (<note_path>)`. Hits whose normalised text equals an earlier hit's are dropped; there is no per-note cap, since a question about the user can rightly draw several facts from `me/me.md`. No hits: `Nothing in the notes about that.` Its description tells agents to prefer it over `search_notes` and `get_profile` for questions about the user.
- **MCP `get_profile`**: unchanged (whole profile), its description now pointing agents to `recall` for specific questions.
- **REST `/vault/v1/search`, `/v1/search` (Kira), dashboard search**: same request and response shapes. Hits are now smaller chunks and confidence-cut; `text` stays the full chunk (not the 300-character excerpt), since the app and Kira show or speak it.
- **Ask (`ask.py`)**: uses the re-ranked hits. For personal questions it adds the best 3 `me/me.md` chunks from a search limited to that note, not the first 1,200 characters of the whole profile. Zero hits after the cut keeps today's behaviour: "No notes match."

### 5. Benchmark (`scripts/eval_recall.py`)

- Extend the existing script (JSON-lines questions, read-only against a live hub) to score, per question: found or not, rank of the first hit containing an expected substring, result characters, and latency; plus "should return nothing" questions.
- Question format gains `"want": "<substring>"` and `"none": true`. Expected notes (`"expected"`) keep working.
- The real-vault question file stays outside the repo (privacy), as today; a synthetic example goes in `scripts/eval_example/`.
- The lead writes the real file before any tuning: the 12 questions from 2026-12-08, about 20 more answerable ones, and 10 the vault cannot answer. It is split once, at random, into a tuning set (two thirds) and a held-out set (one third). Weights, thresholds, the score formula and the model choice are tuned on the tuning set only.
- Before/after numbers on the held-out set, on the laptop, are the acceptance check.

## Acceptance

On the laptop, through MCP, against the held-out part of the real-vault benchmark:

- Ranked first: at least 90% of answerable questions (today 75% on the first 12).
- Found in results: 100% of answerable questions.
- Unanswerable questions: `recall` returns nothing for at least 80% of them.
- `recall` result size: median under 300 tokens (characters / 4).
- p95 latency under 250 ms.

Hub tests (`uv run pytest -m "not slow"`) cover chunking rules, folder weighting, the confidence cut, the re-ranker fallback, `recall` output, and the excerpt. The re-ranker model test is marked slow.

## Deploy

Push, pull on the laptop, `uv sync --frozen`, restart the hub (the user's sudo). The first start downloads the re-ranker model and re-indexes the vault. Then run the benchmark and record the numbers.

## Left to the builder

- The exact excerpt algorithm (which lines around the match), within 300 characters.
- The final-score formula combining re-ranker score and folder weight, and `RERANK_MIN`, both from the benchmark.
- Whether `jina-reranker-v1-tiny-en` or `Xenova/ms-marco-MiniLM-L-6-v2` scores better on the benchmark within the latency goal. Measured on the laptop on 2026-12-08 at 30 pairs × 600 characters: jina-tiny 373 ms median, MiniLM-L-6 638 ms; hence the pool of 20 and the 300-character cap (about 120 ms expected). If the goal is still missed, lower `RERANK_POOL` before changing the goal.

## Calls made by the lead (not discussed with the user)

- The dashboard search box keeps today's ranking: no re-ranker, no cut.
- Kira's `/v1/search` is re-ranked but never cut, so it keeps returning k results.
- `Hit.score` becomes 0 to 1 (logistic of the final score).
- Fact chunks are indexed with their note title in front.
- Re-ranking reads at most 300 characters of each of 20 candidates, after the laptop measurement.
- The re-ranker loads in the background; search works without it until it is ready.
- Benchmark: 10 unanswerable questions, and a held-out third for acceptance.
