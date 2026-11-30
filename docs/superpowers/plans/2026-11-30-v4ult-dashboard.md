# V4ULT Dashboard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An installable, offline-capable notes app (notes, reminders, search) in the old V4ULT look, served by the hub on the laptop to the user's Tailscale devices.

**Architecture:**
- The hub gets a third listener (`127.0.0.1:8767`) with its own `/app/v1` API and serves the built front end. `tailscale serve` publishes it as HTTPS on the tailnet, and an owner-login header check guards it.
- The front end is the `v1.2.3` React app restored into `web/`, with PocketBase replaced by an IndexedDB copy of the vault plus an outbox that syncs to `/app/v1`. A service worker makes it open offline.
- Editing uses CodeMirror 6 with Obsidian-style live preview over the raw Markdown text.

**Tech Stack:**
- Hub: Python 3.11, FastAPI, uvicorn, pytest, ruff.
- Front end: React 19, TypeScript 5.7, Vite 6, Tailwind 4, `idb`, `fake-indexeddb` (tests), CodeMirror 6 (`@codemirror/state`, `@codemirror/view`, `@codemirror/lang-markdown`, `@codemirror/language`), `vite-plugin-pwa`, Vitest, Playwright.

**Spec:** `docs/superpowers/specs/2026-11-30-v4ult-dashboard-design.md`

## Global Constraints

- Dashboard listener: port `8767`, bound to `127.0.0.1` only. Published only by `tailscale serve`. Tailscale Funnel is never enabled on any port.
- Access: every dashboard request needs header `Tailscale-User-Login` equal to `V4ULT_HUB_DASHBOARD_OWNER`, otherwise 403. When `V4ULT_HUB_DASHBOARD_OWNER` is unset, the listener does not start.
- The agent API (8765, 8766), its allowlist and its token are unchanged. The token never reaches the browser.
- `version` = lowercase hex SHA-256 of the file's bytes.
- PUT writes exactly the bytes sent: no `updated:` stamp, no heading, no frontmatter. BOM and CRLF survive a round trip.
- Dashboard writes skip the 5 s human-edit grace and are never queued in `deferred.jsonl`. `base_version` mismatch means 409 with the current text and version, never a silent skip.
- Status codes: 200, 201, 403, 404, 409, 413, 422.
- `Assistant/` is read-only from the dashboard (403 on any write).
- Delete moves the file to `.trash/` with `vaultio.move_to_trash`.
- Changelog: create, move, delete and tick log one line each, with source `dashboard`. Content PUTs log at most one line per note per 600 s.
- Reminders: `type: task`, `status: todo|done` (other values count as open), `due: YYYY-MM-DD`, optional `remind: YYYY-MM-DDTHH:MM` (local time, +08).
- Conflict copy name: `<title> (conflict, <device> <YYYY-MM-DD HHmm>).md`, in the same folder.
- Autosave runs 1 s after typing stops, on note close, and on `visibilitychange` to hidden. Sync runs on open, on foreground, on `online`, and every 30 s while visible and online.
- Look: `v1.2.3` tokens (`--ink #161719`, `--text #f2f1ee`, `--ease-out cubic-bezier(.23,1,.32,1)`), Inter, `DotText` headings, `PixelBackground`, short entrances.
- Git: no AI attribution in commits or PRs. Hub: `uv run pytest -m "not slow"` and `uv run ruff check .` green. Web: `npm run lint`, `npm test`, `npm run build` green.

## Review Focus

1. **Awkward note names:** a first line with `/`, `\`, `..`, a leading dot, emoji or 300+ characters must save to a sanitised name inside its folder, never outside the vault. Pinned in Task 2 (`test_put_rejects_escaping_paths`) and Task 5 (`nameFromFirstLine` tests).
2. **Windows-edited files:** a note with a UTF-8 BOM and CRLF line endings, opened and saved unchanged, must keep identical bytes. Pinned in Task 2 (`test_put_unchanged_text_is_noop`) and Task 6 (`preserves CRLF and BOM`).
3. **Retry after a lost response:** an offline create or edit that reached the hub, but whose answer never arrived, must not become a conflict copy when retried. The server returns 200 when the current text already equals the sent text. Pinned in Task 2 (`test_put_same_text_as_current_is_success`) and Task 4 (`retried put after lost response`).
4. **Backgrounding mid-typing on iOS:** text typed less than 1 s before the app is swiped away must already be in the outbox. Pinned in Task 6 (`flushes on visibilitychange`).
5. **Huge paste:** a body over 5 MB gets 413, and the client keeps the outbox entry and shows "note too large to sync". Pinned in Task 2 (`test_put_too_large`) and Task 4 (`413 keeps entry and flags it`).

---

### Task 1: Dashboard listener and owner check

**Files:**
- Modify: `hub/src/v4ult_hub/config.py`. Add `dashboard_port: int = 8767`, `dashboard_host: str = "127.0.0.1"`, `dashboard_owner: str | None = None`, `dashboard_static: Path | None = None`.
- Create: `hub/src/v4ult_hub/dashboard_access.py`
- Create: `hub/src/v4ult_hub/dashboard_api.py`
- Modify: `hub/src/v4ult_hub/server.py`. Start a third uvicorn server in an `essential` thread when `dashboard_owner` is set, with `proxy_headers=False` like the others.
- Test: `hub/tests/test_dashboard_api.py`

**Interfaces:**
- Produces:
  - `OwnerMiddleware(app, owner: str)`: ASGI middleware. It gives 403 `"not allowed"` unless the peer is `127.0.0.1` and the header `Tailscale-User-Login` equals `owner`, compared exactly.
  - `create_dashboard_app(core: HubCore, owner: str, static_dir: Path | None) -> FastAPI`, with `GET /app/v1/health` returning `{"status":"ok"}`.

- [ ] **Step 1: Write failing tests**

```python
def test_no_header_is_403(dash): assert dash.get("/app/v1/health").status_code == 403
def test_wrong_owner_is_403(dash):
    assert dash.get("/app/v1/health", headers={"Tailscale-User-Login": "eve@x"}).status_code == 403
def test_owner_gets_health(dash):
    r = dash.get("/app/v1/health", headers={"Tailscale-User-Login": OWNER})
    assert r.status_code == 200 and r.json() == {"status": "ok"}
def test_agent_token_not_accepted_without_owner(dash):
    assert dash.get("/app/v1/health", headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 403
def test_listener_absent_without_owner(settings_no_owner): ...  # server builds no dashboard server
```

The `dash` fixture is a `TestClient(create_dashboard_app(core, OWNER, None), client=("127.0.0.1", 50000))`, built on the existing `core` fixture in `tests/`.

- [ ] **Step 2:** `cd hub && uv run pytest tests/test_dashboard_api.py -v`. Expected: FAIL, import error.
- [ ] **Step 3:** Implement the settings, middleware, app factory and server wiring.
- [ ] **Step 4:** Run the same command. Expected: PASS. Then `uv run pytest -m "not slow" && uv run ruff check .` is green.
- [ ] **Step 5:** Commit `feat(hub): dashboard listener with tailscale owner check`.

### Task 2: Dashboard document operations

**Files:**
- Create: `hub/src/v4ult_hub/dashboard_docs.py`
- Create: `hub/src/v4ult_hub/dashboard_models.py`
- Modify: `hub/src/v4ult_hub/documents.py`. Make the writable-path check public as `check_writable(self, rel: str) -> None` (rename `_check_writable` and update its callers), so the dashboard reuses the same path rules (sanitised names, no hidden folders, Cf look-alikes refused).
- Modify: `hub/src/v4ult_hub/dashboard_api.py`. Add the routes.
- Test: `hub/tests/test_dashboard_docs.py`, plus route tests in `hub/tests/test_dashboard_api.py`

**Interfaces:**
- Consumes: `vaultio.read_file`, `vaultio.atomic_write(path, text, expected_hash, indexer, vault=)`, `vaultio.move_to_trash`, `vaultio.append_changelog`, `vaultio.safe_join`, `vaultio.split_note` / `set_frontmatter` / `join_note`, `DocumentWriter.check_writable`.
- Produces (models in `dashboard_models.py`):
  - `DocMeta{path: str, title: str, folder: str, modified: float, version: str, read_only: bool}`
  - `DocBody{path: str, text: str, version: str, read_only: bool}`
  - `PutBody{text: str, base_version: str | None}`: `None` means "expect no file", which is how create works.
  - `MoveBody{to: str, base_version: str}`, `DeleteBody{base_version: str}`, `TickBody{done: bool, base_version: str}`
  - `Conflict{detail: "changed", current: DocBody | None}`, sent with status 409.
- Produces (class `DashboardDocs(vault: Path, indexer: Indexer, writer: DocumentWriter, clock: Callable[[], float])`):
  - `list() -> list[DocMeta]`: every `.md` file, skipping dot-folders (`.obsidian`, `.trash`, `.stfolder`) and Syncthing temp and conflict files (reuse `is_ignored`). `read_only` is true under `Assistant/`.
  - `read(path) -> DocBody`, raising `FileNotFoundError`.
  - `put(path, body: PutBody) -> DocBody`, raising `VersionConflict(current: DocBody | None)` or `PermissionError`.
  - `move(path, body: MoveBody) -> DocBody`, `delete(path, body: DeleteBody) -> None`, `tick(path, body: TickBody) -> DocBody`.
- Routes:
  - `GET /app/v1/documents` returns `list[DocMeta]`.
  - `GET|PUT /app/v1/documents/{path:path}`.
  - `POST /app/v1/documents/{path:path}/move`, `/tick`, `/delete`. Delete uses POST so it can carry a body.
  - `POST /app/v1/search` takes `VaultSearchRequest` and runs the same code path as `vault_api`'s search.
  - PUT returns 201 when it created the file, 200 otherwise. Bodies over 5 MB get 413.
  - This plan uses PUT with `base_version: null` for create, in place of the spec's `POST /app/v1/documents`. That makes an offline create safe to retry.

- [ ] **Step 1: Write failing tests** in `test_dashboard_docs.py`:

```python
def test_put_creates_with_null_base(docs, vault):
    r = docs.put("Notes/Groceries.md", PutBody(text="Groceries\n- [ ] milk\n", base_version=None))
    assert (vault / "Notes/Groceries.md").read_bytes() == b"Groceries\n- [ ] milk\n"
    assert r.version == sha256(b"Groceries\n- [ ] milk\n").hexdigest()
def test_put_writes_exact_bytes_no_stamp(docs, vault): ...  # no "updated:" added to existing frontmatter
def test_put_unchanged_text_is_noop(docs, vault):  # BOM + CRLF file, same text: bytes and mtime unchanged
def test_put_stale_base_is_conflict(docs): ...  # raises VersionConflict carrying the current text and version
def test_put_same_text_as_current_is_success(docs): ...  # stale base_version but identical text: returns current, no error
def test_put_into_assistant_is_forbidden(docs): ...  # PermissionError
def test_put_rejects_escaping_paths(docs):  # "../x.md", ".obsidian/x.md", "Notes/â€‹x.md" all raise
def test_put_ignores_human_grace(docs, vault): ...  # file touched 1 s ago by "Obsidian": PUT still writes, deferred.jsonl untouched
def test_changelog_throttled_per_note(docs, vault, clock):  # 3 PUTs within 600 s: 1 line; a 4th at +601 s: 2 lines
def test_delete_moves_to_trash(docs, vault): ...  # .trash/Notes/x.md exists, a "delete" line logged
def test_move_renames_and_logs(docs, vault): ...  # target taken: VersionConflict(current=None)
def test_tick_sets_status_and_first_box(docs, vault):
    # "---\ntype: task\nstatus: todo\n---\n- [ ] ML Midterm\n" + done=True
    # gives status: done and "- [x] ML Midterm"; untick reverses both; a "tick" line is logged
def test_list_skips_hidden_and_marks_assistant(docs, vault): ...
```

In `test_dashboard_api.py`: `test_put_too_large` (413), `test_conflict_response_shape` (409 body `{"detail":"changed","current":{...}}`), and `test_search_route` (returns hits for a seeded note).

- [ ] **Step 2:** `uv run pytest tests/test_dashboard_docs.py tests/test_dashboard_api.py -v`. Expected: FAIL.
- [ ] **Step 3:** Implement `DashboardDocs`.
  - PUT reads with `read_file`. If the current text equals the sent text, return the current state. If the current version differs from `base_version`, raise `VersionConflict`. Otherwise call `atomic_write(path, text, base_version, indexer, vault=vault)`; a `False` return also means `VersionConflict`.
  - The changelog throttle is an in-memory `dict[str, float]` of the last time each path was logged.
  - Tick edits frontmatter with `split_note`, `set_frontmatter` and `join_note`, and flips the first `- [ ]` / `- [x]` body line, then writes through the same compare-and-write.
- [ ] **Step 4:** Tests PASS. The full hub suite and ruff are green.
- [ ] **Step 5:** Commit `feat(hub): dashboard document api with version checks`.

### Task 3: Restore the front end into `web/` and serve it

**Files:**
- Create: `web/` from tag `v1.2.3`: `git archive v1.2.3 src public index.html package.json package-lock.json vite.config.ts tsconfig.json playwright.config.ts | tar -x -C web`, then remove `src/lib/pocketbase.ts`, `src/lib/telemetry.ts` and their tests.
- Create: `web/src/lib/api.ts`
- Modify: `web/package.json`. Remove `pocketbase`; add `idb`; dev-add `fake-indexeddb`; add a `"lint": "tsc -b --noEmit"` script.
- Modify: `web/vite.config.ts`. Set the dev proxy for `/app/v1` to `http://127.0.0.1:8767`. The dev server injects the `Tailscale-User-Login` header from env `V4ULT_DEV_OWNER`.
- Modify: `hub/src/v4ult_hub/dashboard_api.py`. When `static_dir` is set, mount it at `/`. Unknown non-`/app/` GET paths return `index.html`.
- Modify: `.gitignore`. Add `web/node_modules/`, `web/dist/`, `web/playwright-report/`, `web/test-results/`, `*.tsbuildinfo`.
- Test: `web/src/lib/api.test.ts`; `hub/tests/test_dashboard_api.py::test_spa_fallback`

**Interfaces:**
- Produces, in `web/src/lib/api.ts`:
  - `type DocMeta`, `DocBody` mirroring Task 2.
  - `class ConflictError { current: DocBody | null }`, `class TooLargeError {}`.
  - `listDocs(): Promise<DocMeta[]>`, `getDoc(path): Promise<DocBody>`.
  - `putDoc(path, text, baseVersion: string | null): Promise<DocBody>`.
  - `moveDoc(path, to, baseVersion)`, `deleteDoc(path, baseVersion)`, `tickDoc(path, done, baseVersion)`.
  - `search(query, opts?): Promise<SearchHit[]>`.
  - Every call uses `credentials: "same-origin"` with no token. A 409 throws `ConflictError`; a 413 throws `TooLargeError`.

- [ ] **Step 1:** Write failing tests: `api.test.ts` (with a mocked `fetch`: a 409 maps to `ConflictError` carrying `current`, and PUT sends `{text, base_version}`), and `test_spa_fallback` (`GET /notes/x` serves `index.html`; `GET /app/v1/nope` is still 404).
- [ ] **Step 2:** Run `cd web && npm ci && npm test` and the pytest. Expected: FAIL.
- [ ] **Step 3:** Implement. Keep the old components compiling. `App.tsx` renders a placeholder shell until Task 7.
- [ ] **Step 4:** `npm run lint && npm test && npm run build` are green, the pytest passes, and the hub with `V4ULT_HUB_DASHBOARD_STATIC=web/dist` serves the shell.
- [ ] **Step 5:** Commit `feat(web): restore v1.2.3 front end on the dashboard api`.

### Task 4: Local copy and sync engine

**Files:**
- Create: `web/src/sync/db.ts`, `web/src/sync/sync.ts`, `web/src/sync/names.ts`
- Test: `web/src/sync/sync.test.ts`, `web/src/sync/names.test.ts`

**Interfaces:**
- Consumes: `api.ts` from Task 3.
- Produces:
  - `openStore(): Promise<Store>` (`idb` DB `v4ult`, version 1, with stores `docs` keyed by path, `outbox` keyed by path, and `meta`).
  - `Store.saveLocal(path, text)`: updates `docs` at once, and creates or updates one outbox entry `{path, op: "put"|"delete"|"move"|"tick", text?, to?, done?, base: string|null, queuedAt}`. Edits to the same path collapse into one entry and keep the first `base`.
  - `Store.queueTick(path, done)`, `queueDelete(path)`, `queueMove(path, to)`.
  - `syncOnce(store, api, device: string, now: () => Date): Promise<SyncReport>` with `SyncReport{sent: number, pulled: number, conflicts: string[], tooLarge: string[], offline: boolean}`.
  - `conflictName(title, device, at: Date): string` and `nameFromFirstLine(text, folder, existing: Set<string>): string`.

`syncOnce` order:
1. Send the outbox oldest first.
2. On `ConflictError`, write the local text as a new note named with `conflictName` (PUT with base `null`), replace the local doc with `current`, and list it in `conflicts`. When `current` is null (deleted elsewhere), recreate the note from the local text under the conflict name.
3. On `TooLargeError`, keep the entry and list it in `tooLarge`.
4. On a network error, stop and report `offline: true`.
5. Then `listDocs`, fetch each doc whose version differs, and drop local docs the server no longer lists, unless they have a pending outbox entry.

- [ ] **Step 1:** Write failing tests with `fake-indexeddb` and a fake api:
  - `queues one entry per path keeping first base`
  - `sends oldest first`
  - `conflict saves local text as conflict copy and adopts server text`
  - `deleted elsewhere with local edits is recreated as conflict copy`
  - `retried put after lost response` (fake api returns 200 for identical text: no conflict copy)
  - `413 keeps entry and flags it`
  - `network error stops and reports offline`
  - `pull drops server-deleted docs without pending edits`

  `names.test.ts`:
  - `"Shopping / list"` gives `Shopping - list.md`
  - `"../etc"` gives `etc.md`
  - a leading dot is stripped
  - a 300-char line is capped at 120 characters plus `.md`
  - a clash gives `Name 2.md`
  - an empty first line gives `Untitled.md`
  - `conflictName("Groceries","iPhone",new Date("2026-11-30T14:05"))` gives `"Groceries (conflict, iPhone 2026-11-30 1405).md"`
- [ ] **Step 2:** `npm test -- sync`. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS. Lint is green.
- [ ] **Step 5:** Commit `feat(web): offline store and sync engine`.

### Task 5: Installable app shell (service worker, manifest, sync triggers)

**Files:**
- Modify: `web/vite.config.ts`. Add `vite-plugin-pwa` with `registerType: "autoUpdate"`, precaching the app shell, and `navigateFallbackDenylist: [/^\/app\//]`. Manifest: name `V4ULT`, `display: "standalone"`, `background_color` and `theme_color` `#161719`, icons 192 and 512 from `public/`.
- Create: `web/src/sync/useSync.ts`
- Modify: `web/index.html`. Add `apple-mobile-web-app-capable`, the status-bar style `black-translucent` and the apple touch icon.
- Test: `web/src/sync/useSync.test.ts`; Playwright `web/tests/e2e/offline.spec.ts`

**Interfaces:**
- Consumes: `syncOnce`, `openStore`.
- Produces: `useSync(): {state: "synced"|"pending"|"offline"|"syncing", pending: number, lastSynced: Date | null, conflicts: string[], tooLarge: string[], syncNow(): void}`. It triggers on mount, on `visibilitychange` to visible, on `online`, and every 30 s while visible. Device name comes from `localStorage["v4ult.device"]`, defaulting from the user agent (`iPhone`, `Mac`, `Windows`).

- [ ] **Step 1:** Write failing tests:
  - `useSync.test.ts`, using fake timers: `syncs on mount`, `syncs on online event`, `no interval sync while hidden`.
  - `offline.spec.ts`: load the app, go offline with `context.setOffline(true)`, reload, and expect the note list visible from cache. Create a note, go online, and expect it to appear in the hub's vault through `GET /app/v1/documents`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS. `npm run build` emits `sw.js` and `manifest.webmanifest`.
- [ ] **Step 5:** Commit `feat(web): installable offline app shell`.

### Task 6: Live-preview editor

**Files:**
- Create: `web/src/editor/Editor.tsx`, `web/src/editor/livePreview.ts`, `web/src/editor/checkbox.ts`, `web/src/editor/toolbar.tsx`
- Test: `web/src/editor/editor.test.ts`

**Interfaces:**
- Consumes: `Store.saveLocal`.
- Produces: `<Editor path text readOnly onOpenLink={(target) => void} />`. It owns autosave: 1 s after the last change it calls `saveLocal`; on unmount, and on `visibilitychange` to hidden, it flushes. Also `toggleCheckbox(text, line): string`.
- Behaviour:
  - **Hidden marks:** decorations hide `#`, `**`, `*`, `` ` ``, `[[`/`]]` and link URLs on every line except the cursor's. On the cursor line they show with class `cm-mark-dim` (greyed out).
  - **Checkboxes:** `- [ ]` / `- [x]` render as a tappable box, and a tap calls `toggleCheckbox` without moving the cursor.
  - **Wiki links:** tapping a `[[Target]]` calls `onOpenLink("Target")`.
  - **Frontmatter:** a leading `---` block collapses to one "properties" widget that expands on tap.
  - **Line endings:** the line separator is detected from the text and kept (`EditorState.lineSeparator`). The BOM is stripped for editing and put back on save.
  - **Toolbar:** sits above the keyboard on touch devices, with checklist, heading, bold and link buttons.

- [ ] **Step 1:** Write failing tests:
  - `toggleCheckbox` flips only the target line.
  - `preserves CRLF and BOM`: load `"ï»¿a\r\n- [ ] b\r\n"`, type nothing, and the saved text is identical.
  - `typing one char changes one char`.
  - `flushes on visibilitychange` (fake timers: type, fire hidden before 1 s, and `saveLocal` was called).
  - `autosave debounces to 1 s`.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** PASS.
- [ ] **Step 5:** Commit `feat(web): obsidian-style live preview editor`.

### Task 7: Screens

**Files:**
- Modify: `web/src/App.tsx`, `web/src/components/Navigation.tsx`. Tabs: Today, Notes, Reminders, Assistant, Cleanup, with the search box on top.
- Create:
  - `web/src/features/today/Today.tsx`
  - `web/src/features/notes/{Folders,NoteList,NoteView}.tsx`
  - `web/src/features/reminders/{Reminders,reminders}.ts(x)`
  - `web/src/features/search/{SearchBox,searchLocal}.ts(x)`
  - `web/src/features/assistant/Assistant.tsx`
  - `web/src/features/cleanup/Cleanup.tsx` (placeholder text "Coming with the nightly check")
- Remove: `web/src/features/library/`, `web/src/components/Overview.tsx`
- Test: `web/src/features/reminders/reminders.test.ts`, `web/src/features/search/searchLocal.test.ts`, and Playwright `web/tests/e2e/notes.spec.ts`

**Interfaces:**
- Consumes: `useSync`, `Store`, `Editor`, `api.search`.
- Produces:
  - `groupReminders(docs: {path, text}[], today: string): {overdue, today, upcoming, noDate, done}`. It parses frontmatter. `status` decides done; any other status is open, with `label = status` when it isn't `todo`. Within a group, items sort by `due` then `remind`.
  - `searchLocal(docs, query): {path, title, snippet}[]`: case-insensitive keyword match over title and body. Title hits rank first.
- Behaviour:
  - **Notes layout:** on screens narrower than 768px, folders, list and note are separate screens. Wider, they show as three columns.
  - **Folders:** a folder list (`Notes/â€¦`, `Unfiled` for vault root, other user folders). `Assistant/` is excluded here and shown under the Assistant tab, read-only.
  - **New notes:** + creates `Untitled` in the current folder. The file name comes from `nameFromFirstLine` at the first save.
  - **Rename and delete:** the note's menu has Rename (`queueMove`, same name rules as `nameFromFirstLine`) and Delete (`queueDelete`, with a confirm dialog saying it goes to the vault's trash).
  - **Reminder quick add:** one text line plus an optional date and time. It writes a new `Tasks/` note with `type: task`, `status: todo`, `due` and `remind` frontmatter and body `- [ ] <text>`.
  - **Search:** online, `api.search`; offline, `searchLocal` with the note "offline, keyword matches only".
  - **Today:** shows overdue and today reminders, the 5 most recently modified notes, sync state with the last synced time, and a conflict banner listing `conflicts` until each one is opened.
  - **Look:** reuse `DotText` for screen titles and `PixelBackground` behind the nav. Entrances stay â‰¤ 200 ms on `--ease-out`.
- [ ] **Step 1:** Write failing tests:
  - `reminders.test.ts`: overdue, today, upcoming, no date and done grouping on fixed text; `in_progress` is open with a label; a body box ticked while status is `todo` stays open.
  - `searchLocal.test.ts`: a title hit ranks before a body hit; matching ignores case.
  - `notes.spec.ts`: create a note by typing, and it appears in the list with its first line as the title. Tick a reminder, and the vault file has `status: done` and `- [x]`. Edit the same note in two browser contexts, and a conflict copy appears.
- [ ] **Step 2:** Run. Expected: FAIL.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** All web checks are green, and the Playwright suite passes against a hub started on a temp vault.
- [ ] **Step 5:** Commit `feat(web): notes, reminders, search, today and assistant screens`.

### Task 8: Deploy and docs

**Files:**
- Modify: `hub/README.md`
  - A dashboard section: the laptop has no Node. Install Node 22 in user space without sudo (`curl -fsSL https://fnm.vercel.app/install | bash -s -- --skip-shell`, then `~/.local/share/fnm/fnm install 22`). Build with `cd web && npm ci && npm run build` on the laptop. Set `V4ULT_HUB_DASHBOARD_OWNER=<tailscale login>` and `V4ULT_HUB_DASHBOARD_STATIC=/home/kihurn/v4ult/web/dist` in `/etc/v4ult-hub.env`, then restart.
  - The user runs `sudo tailscale serve --bg --https=443 http://127.0.0.1:8767` once.
  - The warning is amended: Serve is allowed only for 8767; Funnel is never allowed.
  - Install: open `https://kihurn-hp.tailec5cbe.ts.net` in Safari, then Share, then Add to Home Screen.
- Modify: `hub/deploy/v4ult-hub.env.example`. Add the two variables with comments.
- Modify: `AGENTS.md`. Restore the Design section (the `v1.2.3` wording on Ferro graphite widgets, off-white accents, dot-matrix headings, Inter, short entrances, and `emil-design-eng`). Under Hub, note that `web/` is the dashboard and give its check commands.
- Modify: `README.md`. Add one line about the dashboard.

- [ ] **Step 1:** Write the docs.
- [ ] **Step 2:** On the laptop:
  - `git pull`, then `cd web && npm ci && npm run build`.
  - `cd ../hub && uv run pytest -m "not slow" && uv run ruff check .` is green.
  - The user edits the env file, restarts the service, and runs the `tailscale serve` command.
- [ ] **Step 3:** Verify from the desktop:
  - `curl -s -o /dev/null -w "%{http_code}" https://kihurn-hp.tailec5cbe.ts.net/app/v1/health` gives 200, because `tailscale serve` adds the header.
  - `curl` to `http://10.10.10.2:8767/` gets no connection.
  - The iPhone installs it to the home screen and opens it in airplane mode.
- [ ] **Step 4:** Commit `docs: dashboard deploy and design rules`.

One-off manual step after Task 8, not part of any task: fold `Notes/Me.md` into `Assistant/Profile.md` under `## From V4ULT` through the hub, show the user, then delete `Notes/Me.md` (spec, One-off migration).
