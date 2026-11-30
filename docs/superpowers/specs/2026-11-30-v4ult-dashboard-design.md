# V4ULT dashboard design

Date: 2026-11-30. Status: draft for approval.

## Intent

The dashboard becomes the user's main notes app, replacing iPhone Notes. It is a web app the user adds to the iPhone home screen and also opens on the desktop and the MacBook. It reads and writes the same Markdown vault that the hub indexes and that Kira, Otto and Obsidian use, so the vault becomes one "second brain": capture, find, get reminded, and (later) ask.

The old V4ULT (React app on PocketBase, tag `v1.2.3`) felt like filling in forms. This one must feel like a notes app: open, type, done.

This is project 1 of 4. The others get their own designs later:

1. **Dashboard** (this document): notes, reminders, search, offline mode.
2. **Cleanup**: the nightly vault check and the cleanup tab with tick-to-apply.
3. **Reminders**: web push notifications to the phone.
4. **Ask**: answers from Otto or Kira on the desktop, with search hits as the fallback.

Importing iPhone Notes (Obsidian's Importer plugin on the MacBook into `Imported/Apple Notes/`) is a one-off user step after project 1, not a build task.

## Goals

- Write and edit notes in a notes-app layout: a list, tap a note, type. Autosave. No save button, no forms.
- Obsidian-style live-preview editor: plain Markdown underneath. Formatting renders in place (bold looks bold, headings look like headings). The syntax marks (`**`, `#`, `- [ ]`) show greyed out only on the line the cursor is on.
- Reminders: the tasks in `Tasks/`, with a due date, tick to complete.
- Search box: keyword and similar-topic search, using the hub's hybrid search.
- Works offline: it opens from the home screen with no signal, shows the last synced copy, accepts edits, and syncs them when the laptop is reachable.
- Reachable only from the user's Tailscale devices (iPhone, desktop, MacBook), over HTTPS.
- The old V4ULT look: Ferro-inspired graphite widgets, off-white accents, dot-matrix display headings, Inter body text, short loading entrances.
- Installable on the iPhone home screen, running full-screen.

## Non-goals (for this project)

- Cleanup suggestions and the cleanup tab (project 2). Leave a place for the tab.
- Push notifications (project 3). Store reminder times now so project 3 can use them.
- LLM answers (project 4). The search box covers finding things for now.
- Public access. Campus wifi blocks Tailscale, and the user accepted that gap: offline mode covers writing, and project 3's push goes through Apple's servers. A Cloudflare Tunnel with Cloudflare Access, exposing only the dashboard, is the known option if this changes later.
- Editing attachments. Images in notes display. Upload can come later.
- More than one user.

## Anti-goals

- Form-like entry: title field, body field, Save button. This is the thing the user disliked in the old app.
- Losing an edit silently. An offline edit that clashes with another edit must survive as a visible copy.
- Rewriting the user's Markdown. Opening and saving a note must not change bytes the user did not touch. Obsidian, the agents and the nightly check must see the same text.
- Opening the hub to the internet, or putting the agent token in the browser.

## Constraints

- Everything runs on the laptop (`kihurn-hp`, Linux Mint, i5-1135G7, 16 GB, no GPU). The desktop does no work beyond a browser tab.
- The vault is the source of truth. The hub's SQLite index is a rebuildable cache. All writes go through the hub's write path (`vaultio.py`): atomic temp-and-rename, one `Assistant/Changelog.md` line per change.
- Agents' access is unchanged: REST `/v1` and `/vault/v1` on 8765 and MCP on 8766, allowlisted to `10.10.10.1` and `127.0.0.1`, bearer token. The dashboard does not widen that.
- `Assistant/` is agent territory. The dashboard shows it read-only.
- Tailscale is already installed on the laptop (`kihurn-hp`, 100.69.43.84), the desktop (`kihurn-desktop`) and the iPhone (`kihurn-iphone`).
- Web push on iOS (project 3) needs iOS 16.4 or later, a home-screen web app and an HTTPS origin. The HTTPS choice here must serve that.
- Git: no AI attribution in commits or PRs.

## Approaches considered

1. **Restore the old React app as an installable offline web app, served by the hub (chosen).** Bring back `v1.2.3`'s components and styles, swap PocketBase calls for the hub, add a service worker, local storage and an edit queue. The hub serves the built files, and `tailscale serve` gives the HTTPS address. This reuses the design and is the only option that does offline mode and web push without an app store.
2. **Server-rendered pages from Python.** Offline mode is close to impossible, and none of the old design code carries over.
3. **Native iPhone app.** Best offline and notifications, but it needs a $99/year Apple developer account to stay installed, can't reuse the web design, and doesn't run on the desktop or MacBook.

Editor choice, made by the user: **Obsidian-style live preview** over an Apple Notes-style formatted editor. A formatted editor converts to and from Markdown and would rewrite formatting it did not understand.

## Decisions

### Where it lives and how it is reached

- The front end goes back into the repo as `web/`, restored from tag `v1.2.3` (`src/`, `public/`, `index.html`, Vite, TypeScript, Tailwind and Vitest config), with PocketBase removed.
- `v4ult-hub` serves the built files and a new dashboard API on a third listener: port 8767, bound to `127.0.0.1` only.
- `tailscale serve` on the laptop publishes that listener as `https://kihurn-hp.<tailnet>.ts.net/`, with a certificate Tailscale manages. Only tailnet devices can reach it. Tailscale Funnel is never enabled.
- Access check on the dashboard listener: every request must carry the `Tailscale-User-Login` header that `tailscale serve` adds, and its value must match the owner login set in `/etc/v4ult-hub.env` as `V4ULT_HUB_DASHBOARD_OWNER`. Anything else gets 403. Binding to `127.0.0.1` means only `tailscale serve` and local processes can reach the port. No password, no token in the browser.
- The desktop uses the same Tailscale URL. It is already on the tailnet.

### Dashboard API (`/app/v1`, on the dashboard listener only)

It is built on `HubCore` and the existing `DocumentWriter`, like the other front ends. It is not part of Kira's contract.

- `GET /app/v1/documents`: every user document (`Notes/`, `Tasks/`, other non-`Assistant/` folders, vault-root notes), with path, title, folder, type, modified time and `version`. Also `Assistant/` documents, marked read-only.
- `GET /app/v1/documents/{path}`: the raw Markdown text and its `version`.
- `PUT /app/v1/documents/{path}`: replace the whole text. The body carries `base_version`. If the file's current version differs, the hub answers 409 with the current text and version and writes nothing. Writes go through `vaultio.py` with source `dashboard`.
- `POST /app/v1/documents`: create a note or task in a folder, from Markdown text.
- `POST /app/v1/documents/{path}/move`: rename or move, with `base_version`.
- `DELETE /app/v1/documents/{path}`: with `base_version`. The file goes to the vault's `.trash/` (the folder Obsidian uses), not a hard delete.
- `POST /app/v1/search`: the existing hybrid search (RRF), with optional folder and type filters.
- `version` is the SHA-256 of the file bytes, as hex. The client never computes it from its own render.
- Writes into `Assistant/` get 403.
- **Exact bytes (my call):** PUT writes exactly the text sent. The hub adds no `updated:` stamp and no heading, so the version the client computes from its own text matches the server's. A note created from the dashboard is saved as typed, with no frontmatter or `# title` added; the file name carries the title. Reminders created from the dashboard's quick add get the reminder frontmatter below. The agent-facing `DocumentWriter.create` keeps its current behaviour.
- **No human-edit grace (my call):** the dashboard user is the human, so dashboard writes skip the 5 s deferral that protects human edits from agent writes. They are never queued in `deferred.jsonl`. `base_version` is the guard: a file changed by Obsidian, Syncthing or an agent since the client read it gets 409, never a silent skip. The status set is 200/201, 403, 404, 409 and 422.
- **Changelog (my call):** create, move, delete and reminder ticks each add one `Assistant/Changelog.md` line, as now. Content edits from autosave add at most one line per note per 10 minutes, so a typing session doesn't flood the file. Obsidian edits are not logged today, and dashboard typing is the same kind of human edit.

### Screens

- **Notes**: a folder list (Notes and its subfolders, Unfiled for vault-root notes, any other user folder), then a note list sorted by modified time with a one-line preview, then the editor. On a phone each is its own screen with back navigation. On a wide screen they show side by side, as in Apple Notes. A + button creates a note in the current folder and puts the cursor in it.
- **Reminders**: the tasks from `Tasks/`, grouped into Overdue, Today, Upcoming, No date and Done (collapsed). Ticking a reminder sets `status: done` in its frontmatter. Tapping one opens it in the editor. Quick add: one line of text plus an optional date and time.
- **Search**: a box on top of every screen. Results show the note title, folder and the matching passage, and tapping opens the note. Online it uses the hub's hybrid search. Offline it falls back to keyword search over the local copy and says "offline, keyword matches only".
- **Assistant**: a read-only browser of `Assistant/` (profile, memory, sessions), so the user can see what the agents remember.
- **Cleanup**: a tab placeholder for project 2.
- **Overview** from the old app becomes **Today**, the landing screen: today's and overdue reminders, recently edited notes, and the sync state (synced, N edits waiting, offline). Library is dropped (see the migration below).

### Editor

- CodeMirror 6 with live-preview decorations: headings, bold, italic, links, `[[wiki links]]`, checklists, code and quotes render in place. Syntax marks are hidden except on the cursor's line, where they show greyed out.
- Tapping a checklist box toggles it without entering the line.
- Tapping a `[[link]]` opens that note.
- The document is the raw text. The editor never re-serialises the note. Only the characters the user types change.
- Frontmatter (the `---` block) folds into a small "properties" row that opens on tap.
- Autosave runs 1 s after typing stops, and when the note closes or the app goes to the background.
- A new note's file name comes from its first line when it is first saved. Changing the first line later does not rename the file; an explicit Rename action does.
- On iOS the editing toolbar sits above the keyboard, with buttons for checklist, heading, bold and link.

### Reminders format

A reminder is a note in `Tasks/`, as the hub and the PocketBase import already write them. Frontmatter is `type: task`, `status: todo|done`, `due: YYYY-MM-DD`, plus a new optional `remind: YYYY-MM-DDTHH:MM` in the laptop's local time zone (Asia/Kuala_Lumpur, +08). Project 3 sends push notifications at `remind` times. The dashboard writes these fields as plain frontmatter edits through the same PUT.

**Which field decides "done" (my call):** frontmatter `status` decides the grouping. `done` counts as done, and any other value (for example an imported `in_progress`) counts as open and shows as a small label. Ticking sets `status: done` and also ticks the note's first `- [ ]` body line if it has one, matching what the PocketBase import wrote and what Kira's `check` op ticks. Unticking reverses both. A note whose body box is ticked but whose status is not `done` shows as open, and the nightly check (project 2) reports the mismatch.

### Offline mode and sync

- A service worker caches the app's files, so the home-screen icon opens with no network.
- IndexedDB holds a copy of every document from `GET /documents` (text and version) and an outbox of pending writes, in order.
- Each edit updates the local copy at once and adds or replaces one outbox entry per document, carrying the `base_version` the edit started from.
- Sync runs when the app opens or comes to the foreground, when the network comes back, and every 30 s while open and online. It first sends the outbox, oldest first, then pulls the document list and fetches anything whose version changed.
- **Conflict rule:** a 409 means the note changed elsewhere (Obsidian, an agent, another device). The client keeps the server's text as the note and saves its own text as a new note beside it, named `<title> (conflict, <device> <YYYY-MM-DD HHmm>).md`. Today shows a banner until the user opens it. Nothing is merged automatically, and nothing is lost.
- A deleted-elsewhere note that has local edits is recreated from the local text, using the same conflict naming.
- Installed home-screen apps on iOS keep their storage. Safari's 7-day clearing applies to sites that are not installed. Today shows the last successful sync time.

### Look and feel

- Reuse `v1.2.3`'s `tokens.css`, `PixelBackground`, `DotText`, `Dialog`, `Navigation`, `Tags` and `index.css`: graphite glass widgets on `--ink`, off-white text and accents, dot-matrix display headings (`DotText`), Inter body text, short entrances on the `--ease-out` curve.
- The editor surface is calm: Inter, no glass behind the text, comfortable line length.
- Reading `.agents/skills/emil-design-eng/SKILL.md` applies to interaction polish. The Design section removed from `AGENTS.md` in the retire commit comes back with the front end.

### One-off migration

- `Notes/Me.md` (the old Library's "information" item) is folded into `Assistant/Profile.md` as a one-off manual step, not a plan task (my call). Its body is appended verbatim under a `## From V4ULT` heading through the hub's write path, the user checks the result, and then the note is deleted. The vault-root `Testing 123.md` stays where it is and shows under Unfiled.
- `hub/README.md`'s "never Tailscale Serve or Funnel" warning gets one line saying it covers 8765, 8766, 8775 and 8776. Port 8767 is served to the tailnet on purpose, and Funnel stays forbidden for every port.

### Testing and checks

- Hub side: pytest for the dashboard API, including the 409 version check, the owner-header check (no header, wrong login, right login), read-only `Assistant/`, the trash-on-delete rule, and a byte-for-byte round trip (GET then PUT of unchanged text writes nothing and changes no bytes).
- Front end: Vitest for the sync engine (queue order, conflict copy, recreate-after-delete) and the editor's checkbox toggle. Playwright for: create a note offline, then go online and see it in the vault; edit a note on two clients and see the conflict copy; tick a reminder.
- Lint and tests green per task, as for the hub.

## Left to the builder

- Component structure inside `web/`, state management, and the IndexedDB wrapper (a small one like `idb` is fine).
- How the hub serves static files (FastAPI `StaticFiles` is expected) and the SPA fallback route.
- The exact live-preview decoration code and the toolbar layout.
- The `tailscale serve` command and the systemd or README steps for it, with the user running the sudo parts.
- Preview line length, list virtualisation (the vault is small for now), and icon set (the old app used `lucide-react`).
