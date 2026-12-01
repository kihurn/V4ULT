# Link graph implementation plan

**Goal:** backlinks, two-way search expansion, a related-notes tool, writer auto-links and a
backfill script for the V4ULT hub, with a before/after retrieval check.

**Spec:** `docs/superpowers/specs/2026-12-01-link-graph-design.md` (source of truth).

**Stack:** Python 3.11, FastAPI, SQLite (FTS5, sqlite-vec), MCP. Tests: `cd hub && uv run pytest
-m "not slow"`.

## Rules for every task

- TDD: failing test first, then code, then one conventional commit.
- No byte of a note outside `Assistant/` changes. `va_contracts` / `MemoryOp` do not change.
- No vault text in the repo, commit messages or shared notes. Questions and answers about the
  real vault stay on the laptop.
- The `v4ult-hub` service and `~/vault` are never restarted or written.

## Starting facts about the live vault

It holds about ten indexed notes, no wiki links and no `Assistant/Memory/` notes. So the live
before/after numbers can only show "no regression", and a backfill dry run on a copy of it has
nothing to link. The effect is therefore also measured on a synthetic vault committed under
`hub/scripts/eval_example/`, run with base code and with branch code.

## Tasks

### 1. Question-set script and baselines

Files: `hub/scripts/eval_recall.py`, `hub/scripts/eval_example/`, `hub/tests/test_scripts.py`.

- [ ] JSONL in: `{"question": str, "expected": [path, ...]}`. Calls `POST /v1/search` for each
  `--k` (default 1, 3, 5), with `expand_links` off and on. Prints per question what was found,
  then mean recall@k and mean hit count (the noise measure). Token from `V4ULT_HUB_TOKEN`.
- [ ] Baseline on the live hub (REST 8765) and on the synthetic vault with base-commit code on
  ports 8775/8776, temp data dir. Base-commit `bench_search.py` p95 on a 2,000-note vault.

### 2. Backlinks in the store

Files: `store.py`, `test_store.py`.

- [ ] Table `links(source, stem)`, filled in `upsert_note`, cleared in `_remove`, and rebuilt
  from `chunks.links` at every start (migrates an old index without re-embedding, and heals rows
  left stale by a rollback to older code).
- [ ] `backlinks(path) -> list[str]`: sources, sorted, whose link `resolve_link`s to `path`;
  never `path` itself.

### 3. Expansion both ways and related notes

Files: `search.py`, `core.py`, `vault_api.py`, `vault_models.py`, `mcp_server.py`, tests.

- [ ] `search_core`: all forward links of all parents first, then backlinkers of all parents,
  under the same `2 * k` cap and `_LINK_WEIGHT`; backlinkers already among the hits are skipped;
  every added note passes `_safe_path`.
- [ ] `related_notes(note_path)` MCP tool and `GET /vault/v1/related?path=`: `links` and
  `backlinks` as `{path, title, type, snippet}`, `unresolved` as link text. Not under `/v1`:
  that is Kira's contract, and `/v1/notes/{path}` would swallow the route.

### 4. Link-blind fact identity, then auto-link

Files: new `autolink.py`, `writer.py`, `store.py`, `test_autolink.py`, `test_writer.py`,
`test_documents.py`.

- [ ] `normalize_fact` strips `[[...]]` to the shown text (`alias`, else target; `\|` too).
  Tests: upsert, replace, delete, each with linked and unlinked twins.
- [ ] `link_fact(fact, names, own)`: whole word, case-insensitive, longest name first; protects
  links, code spans, URLs; one link per target; names under 3 characters skipped. A name two
  notes answer to, or a stem that `resolve_link` sends elsewhere, is not linked. If the result's
  `normalize_fact` differs from the input's, the input is returned.
- [ ] The writer links the fact of an upsert or replace just before merging.

### 5. Backfill

Files: `hub/scripts/backfill_links.py`, `hub/tests/test_backfill.py`.

- [ ] Own temporary index (never the live `index.sqlite`). Edits only the content of fact lines
  under `Assistant/Memory/`; frontmatter, line endings and BOM untouched. Dry run prints a diff.
  `--apply` uses `is_human_recent`, `atomic_write` and the changelog; skips and reports recent
  human edits, unreadable notes and symlinks.

### 6. After numbers, contract test, bench

- [ ] Branch hub on the laptop against a vault copy and synthetic vaults: recall, contract
  16/16, bench p95. Backfill dry run on a copy of the live vault and a synthetic one; outputs
  saved under `~/.local/share/v4ult-hub/eval/`.
