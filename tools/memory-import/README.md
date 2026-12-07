# Memory import

`run.ps1` gathers what your coding assistants remember about you and has `claude -p` file it into the hub for review:

- Claude Code: every `%USERPROFILE%\.claude\projects\*\memory\*.md` except `MEMORY.md`.
- Codex: the rows of `stage1_outputs` in `%USERPROFILE%\.codex\memories_1.sqlite`, read-only. Missing file means 0 rows; no `python` on PATH prints "codex skipped: python not found" and carries on.
- `-Paste <path>[,<path>...]`: any other files. A missing path exits 1 before any work.

Claude turns durable facts into `write_memory` ops (source `import-claude-code`, `import-codex` or `import-paste`) and files each project's context as one `Imported: <project>` inbox note via `add_to_inbox`. Rules that matter only inside one repo are skipped.

**What leaves the machine:** the full text of every memory file goes to claude on stdin, and claude calls the hub. Nothing else is sent. The bundle sits in a temp file during the run and is deleted afterwards.

**Nothing is applied directly.** Every staged fact and note waits in Cleanup, "From your assistants", until you accept or reject it.

`-DryRun` builds the bundle, prints its temp path, size in characters and per-source counts, keeps the file, and calls nothing (no network, no log).

Setup is the same `%USERPROFILE%\.v4ult\mcp.json` as the day summary: see [../day-summary/README.md](../day-summary/README.md). Run: `powershell -NoProfile -File tools\memory-import\run.ps1 -DryRun`, then without `-DryRun`. Errors go to `%LOCALAPPDATA%\v4ult\memory-import.log`. The run allows up to 40 turns.
