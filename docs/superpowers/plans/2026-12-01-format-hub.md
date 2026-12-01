# Format cleanup (hub) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans.

**Goal:** `POST /app/v1/format` proposes word-preserving formatting hunks from a desktop Ollama model, and a batch tidies `Assistant/` files with the same engine.

**Architecture:** One new module `hub/src/v4ult_hub/format.py` (word lock, hunking, Ollama client, route, batch) plus `hub/scripts/format_assistant.py`. Shared files get only settings fields and one `include_router` line. Cleanup is not on `main`, so the PM wires the batch.

**Tech Stack:** stdlib `urllib`, `difflib`; FastAPI. No new dependency.

**Spec:** `docs/superpowers/specs/2026-12-01-cleanup-push-ollama-design.md`, Module 6.

## Global Constraints

- API: `POST /app/v1/format {path, text}` -> `200 {changes: [{id, start_line, end_line, before, after}]}`; lines 0-based over `text`, `end_line` exclusive, non-overlapping, in order; `503 {detail}` when Ollama is unreachable ("Desktop is off, try later").
- Ollama default `http://10.10.10.1:11434`, model `gemma4-hybridagent:latest`, both settings.
- Word lock: marks (`#`, `-`, `*`, `**`, `_`, `[ ]`, `[x]`, numbering, `>`, backticks) removed and whitespace collapsed, `before` and `after` words identical; a failing change is dropped. Frontmatter never sent or changed.
- Marks are removed only where Markdown reads them as marks. No case, Unicode or punctuation normalising. Numbers and checkbox states cannot be removed or changed.
- Fenced code, math, comments, tables and indented code are never sent or changed.

## Review Focus

- `-5`, `2.50`, `a_b`, `__init__`, `*.py`: a symbol that is content must fail the lock when removed.
- Model deletes or adds a code fence: hunk dropped.
- Memory fact bolded or nested by the batch: writer could no longer match it, so rejected.
- CRLF note or note with frontmatter: line numbers and endings stay right.
- Long note or truncated model answer: no silent word loss.

### Task 1: word lock and protected lines

**Files:** Create `hub/src/v4ult_hub/format.py`, `hub/tests/test_format.py`.

**Produces:** `word_lock(before: list[str], after: list[str]) -> bool`; `split_lines(text) -> list[str]`; `body_start(lines) -> int`; `protected(lines) -> set[int]`.

- [ ] Failing tests: allowed marks pass; reworded, dropped, added, reordered, punctuation, case, NFD, quotes, `-5`, `2.50`, `a_b`, `__init__`, dropped number, toggled or removed checkbox, added fence all fail; protected ranges.
- [ ] Implement, pass, commit.

### Task 2: hunking, engine, Ollama client

**Produces:** `format_text(text, ask: Callable[[str], str | None], guard=None) -> Result(changes: list[Change], rejected: int)`; `apply_changes(text, changes) -> str`; `Ollama(url, model, timeout_s).ask(chunk)` raising `OllamaUnavailable`.

- [ ] Failing tests with a fake `ask` and a fake HTTP Ollama: per-line hunks, bad line dropped alone, frontmatter never sent, offsets, code never sent, wrapper fence stripped, truncated answer ignored, any subset of changes keeps all words.
- [ ] Implement, pass, commit.

### Task 3: route and settings

**Files:** `config.py` (+`ollama_url`, `ollama_model`, `ollama_timeout_s`), `dashboard_api.py` (+include after `health`).

**Produces:** `format_router(settings, route_class) -> APIRouter`.

- [ ] Failing tests: 200 shape, 503 unreachable, 403 without owner, 413 too long. Implement, pass, commit.

### Task 4: Assistant batch and CLI

**Produces:** `tidy_assistant(vault, data_dir, ask, indexer, *, grace_s, clock) -> Tidied(changed, unchanged, skipped, offline)`; `scripts/format_assistant.py`.

- [ ] Failing tests: writes and logs once, second run does nothing, Changelog excluded, recent human edit skipped and retried, Ollama down stops, memory facts and lexicon untouched.
- [ ] Implement, pass, README section, commit.

### Task 5: real try, full tests, ruff, hand-over note

- [ ] Formatter against `127.0.0.1:11434` on 2-3 notes from a scratchpad copy; record hunks passed/failed and time; `uv run pytest -m "not slow"`, `uv run ruff check .`, `uv run ruff format --check .`.
