# Link graph design (2026-12-01)

## Intent

The vault is the shared memory for all of the user's AI agents (Kira, Otto, later ones). An agent asking about the user must find the right notes and *everything connected to them*. Today a search hit only brings along the notes it links to (one hop forward). Nothing knows what links *back*, and the memory writer's facts are plain text, so "Mum lives in Ipoh" never connects `Mum.md` to `Ipoh.md`.

Success: agents get the connected context they need in one or two calls, and a before/after question set shows retrieval got better, not just bigger.

## Decisions (user)

- **Scope A:** the hub adds links automatically only inside `Assistant/` (agent-owned notes). It never edits the user's own notes. Link *suggestions* for the user's notes belong to the nightly Cleanup project, not this one.
- **Approach 2:** a simple link graph plus a measured check (chosen over "measure only" and over typed relations).

## Approaches considered

1. **Measure first, fix only misses.** Cheapest and honest, but builds no graph. Its question set is kept here as the before/after check.
2. **Simple link graph + measured check (picked).** Backlinks, both-direction expansion, a related-notes tool, auto-links in agent notes.
3. **Typed relations** ("Mum *lives in* Ipoh"). Needs an LLM to infer relations (laptop has no GPU) and a `MemoryOp` relation field, a Kira contract change. Too heavy now.

## Goals

1. **Backlinks.** The store knows, for any note, which notes link to it. Built at index time from the `[[links]]` already parsed per chunk; kept current by the watcher like everything else.
2. **Search expands both ways.** With `expand_links=true`, hits bring in notes they link to *and* notes that link to them, under the existing `2 * k` cap and `_LINK_WEIGHT` scoring. Linked-to notes keep priority over backlinkers. Backlinked hits reuse `via_link=true`; no response-shape change.
3. **Related-notes tool.** New MCP tool and REST route: given a note path, return its forward links and backlinks (path, title, type, first chunk snippet), one hop. Same path safety rules as search (`_safe_path`). Unresolved forward links are listed as unresolved, not dropped.
4. **Auto-link in the memory writer.** When the writer adds or replaces a fact in an `Assistant/` note, any name of an *existing* entity note (stem or alias, from `Assistant/Memory/{People,Places,Preferences,Events}/` and `Assistant/Profile.md` excluded) found in the fact is wrapped as `[[Name]]` (or `[[Stem|as written]]` when the text differs from the stem).
5. **Backfill.** A one-off hub script links existing facts in `Assistant/Memory/` the same way. Dry run by default (prints the diff); `--apply` writes through the writer's normal safe path.
6. **Measured check.** A script runs a question set against search and reports, per question, whether the expected notes came back (recall@k, with and without `expand_links`). Run it before the change and after; put both numbers in the builder's report.

## Non-goals

- Link suggestions or any edit to notes outside `Assistant/` (Cleanup project).
- Typed relations, multi-hop traversal, graph visualisation in the web app.
- Changes to `va_contracts` / `MemoryOp`.

## Anti-goals (a failure even if it works)

- The writer creates duplicate facts because a linked fact no longer matches its unlinked twin.
- Any byte of a user note changes.
- Search results get noisier: expansion floods `k` with weakly related notes.
- An agent sees a link into a note `_safe_path` rejects.

## Constraints

- **Fact identity ignores links.** `normalize_fact` (and every match on `old_fact` for replace/delete) must treat `[[Ipoh]]`, `[[Ipoh|ipoh]]` and `Ipoh` as the same text. Otherwise Kira's next upsert of "Mum lives in Ipoh" duplicates the linked fact, and replace/delete stop finding it. Test this explicitly.
- **Linking rules:** whole-word, case-insensitive, longest name first; never inside existing `[[...]]`, code spans or URLs; never link a note to itself; each target linked at most once per fact. Names shorter than 3 characters are skipped.
- **Writes stay on the existing safe path:** `vaultio.atomic_write` with hash check, `is_human_recent` grace, changelog entry. The backfill uses the same path and skips (reports) any note a human edited recently.
- **Never re-serialise** a note: only the fact lines being written change.
- Vault content and the question set's real answers are private: the question file lives outside the repo (for example `~/.local/share/v4ult-hub/eval/questions.jsonl` on the laptop). Only the script and a synthetic example file are committed.
- Kira contract test (`hub/scripts/contract_test.py`) stays 16/16. Search p95 must not regress noticeably (`bench_search.py`).
- Hub writes are data-safety code: the PM gets an Opus review before merge.

## Left to the builder

- Backlink storage shape (a `links` table keyed by folded target stem is the obvious fit with `resolve_link`), migration of an existing index (a reindex is acceptable if the hub already does one on schema change).
- Tool and route names (follow existing naming, e.g. `related_notes` / `GET /v1/notes/related`).
- How the question set is drafted: the builder may draft 20–30 questions from the laptop vault over ssh, without committing vault content; the user can add more later.

## Order of work

1. Question-set script + baseline numbers.
2. Backlinks in the store and indexer.
3. Search expansion both ways + related-notes tool (MCP + REST).
4. `normalize_fact` link-blind, then writer auto-link.
5. Backfill script (dry run, then `--apply` only after the PM and user see the dry-run diff).
6. After numbers, contract test, bench.
