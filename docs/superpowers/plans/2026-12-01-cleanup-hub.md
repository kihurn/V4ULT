# Cleanup, hub side (module 2) plan

Spec: `docs/superpowers/specs/2026-12-01-cleanup-push-ollama-design.md`. API shape is fixed there.

## Shape

New module `hub/src/v4ult_hub/cleanup.py`; tests `hub/tests/test_cleanup.py`. Shared files get only
the wiring: `core.py` builds one `Cleanup`, `dashboard_api.py` includes its router, `server.py`
starts the nightly thread.

- `check_note(rel, text, names)` is pure. The nightly run calls it per file; apply re-reads the
  file, calls it again and acts only if the same id comes out. No stored offsets.
- `id` = hash of kind, path, detail. `detail` holds no line numbers, so unrelated edits keep an id.
- A fix splices the original string, so every other byte (BOM, CRLF, mixed endings) stays.
- Writes: `is_human_recent` check, `vaultio.atomic_write` with the read hash, Changelog line.
  Delete goes through `DashboardDocs.delete` (`.trash/`). Anything else is `stale`.

## Calls

- A one-word title qualifies with a digit, or a capital after the first letter (`Questions` no).
- Suggestions skip headings, table rows, indented lines, code, comments, math, links, URLs,
  frontmatter, and names shared by two notes. Only titles of two words or more ignore case; one
  item per note and target.
- A reminder needs a `status` key; `done` means ticked, anything else open. Only tasks with
  exactly one checkbox outside code and comments; none if a comment is left open.
- Empty: no body, or only a `# <file name>` heading. Never tasks, `Assistant/` or conflict files.
  Frontmatter that is not a mapping counts as text. Only bookkeeping keys may stand in it, and
  no other note may link to the note.
- `generated_at`: ISO 8601 with offset, `null` before the first run.
- Apply: unknown or dismissed id `stale`; unfixable `failed`; human edit within grace `stale`.
- Report and dismissed ids: JSON in `<data_dir>/cleanup/`.

## Steps (TDD, one commit each)

- [x] 1. Checks: reminder mismatch, empty note, broken link, sync conflict.
- [x] 2. Check: link suggestions.
- [x] 3. Run, report store, dismiss.
- [x] 4. Apply fixes.
- [x] 5. Routes, nightly thread, README.
- [x] 6. `uv run pytest -m "not slow"`, ruff, trial on a copy of the laptop vault.
