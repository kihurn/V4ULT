# Cleanup, push reminders and the vault chat test (2026-12-01)

Projects 2 and 3 from the dashboard spec, plus a quick test that a local LLM can use the vault. Project 4 (Ask via Otto/Kira) waits until Otto and Kira exist; the vault chat test below is its first step.

The user asked for the work to be split into modules, one builder each, merged by the PM. The API between hub and web modules is fixed here so the halves can be built in parallel. Calls marked *(PM call)* were not discussed with the user and can be corrected.

## Module 1: vault chat test (desktop, standalone)

Goal: show that a local LLM finds specific facts in the vault through the hub.

- `hub/scripts/vault_chat.py`, run on the Windows desktop. Talks to Ollama at `127.0.0.1:11434` (default model `gemma4-12b-otto:latest`, `--model` to change; `gemma4-hybridagent` makes no tool calls) with tool calling. Tools map to the hub REST API on `http://10.10.10.2:8765` (bearer token from an env var, never printed or logged): search, get note, related notes. Plain stdin/stdout chat; `--ask "question"` for one shot; `--show-tools` prints each tool call and the note paths it got.
- `--eval questions.jsonl`: runs the question set from the link graph work (each line has a question and expected note paths, kept outside the repo) and reports per question whether the model's tool calls fetched the expected notes and whether its answer cites them.
- No new hub code. Uses only existing endpoints. No dependency beyond what `hub/` already has plus `httpx`/`requests` if already present.

## Module 2 + 3: Cleanup (project 2)

A nightly check of the vault produces a list of suggested fixes; the Cleanup tab shows them, and the user ticks the ones to apply.

### Checks (PM call: first set, more later)

| kind | what | fix on tick |
|---|---|---|
| `reminder_mismatch` | task whose `status` disagrees with its first body checkbox | make the checkbox match `status` |
| `broken_link` | `[[link]]` that resolves to no note | none; open the note |
| `link_suggestion` | a user note mentions another note's exact title (rules below) and does not link it | wrap that one phrase as `[[Title]]` / `[[Title\|as written]]` |
| `empty_note` | note with no text besides frontmatter/title | delete through the hub (undo-able like a swipe delete is not required; the hub's normal delete) |
| `sync_conflict` | Syncthing conflict file or dashboard conflict copy | none; open both |

Link suggestion rules: only titles that are 2+ words, or contain an uppercase letter or digit as written in the file name (so `SSS`, `CVNLP`, `Project Ideas` qualify; `assignment`, `Questions` do not); whole word; never inside code, URLs, existing links or frontmatter; not in `Assistant/` (the writer links those); never self.

### Hub (module 2)

- Runs nightly at 03:00 local time and on demand. Report stored in the hub data dir as JSON (not in the vault). Each item: `id` (stable hash of kind + path + detail), `kind`, `path`, `title`, `detail`, `fixable`.
- Dismissed ids persist in the data dir and are left out of later reports.
- Applying a fix re-reads the file and re-checks the item first; it writes through the existing safe path (`vaultio.atomic_write` with the hash check, `is_human_recent` grace, changelog line). A fix changes only the bytes it names. A stale item returns `stale` and changes nothing.
- API (dashboard auth, same as `/app/v1`):
  - `GET /app/v1/cleanup` -> `{generated_at, running, items: [...]}`
  - `POST /app/v1/cleanup/run` -> starts a run, `202`
  - `POST /app/v1/cleanup/apply` `{ids: [...]}` -> `{results: [{id, status: applied|stale|failed, detail}]}`
  - `POST /app/v1/cleanup/dismiss` `{ids: [...]}` -> `204`
- Data-safety code: Opus review before merge.

### Web (module 3)

- Replace the Cleanup placeholder tab. Items grouped by kind, a checkbox per fixable item, "Apply selected", "Dismiss", "Run now", last-run time. Tapping an item opens its note. Online only: offline it says so and shows the last loaded list read-only.
- Applied items leave the list; stale ones show "changed since the check, run again".
- Applied fixes reach open notes through normal sync. Do not touch `web/src/sync/` or the editor's save logic.
- Styling per `AGENTS.md` Design section. Sonnet review.

## Module 4 + 5: Push reminders (project 3)

Reminders with a `remind: YYYY-MM-DDTHH:MM` (Asia/Kuala_Lumpur) send a Web Push notification to the user's iPhone home-screen app at that time.

### Hub (module 4)

- VAPID key pair: generated once by a script, stored in `/etc/v4ult-hub.env` by the user (sudo step); public key served to the web app. `pywebpush` is the one new dependency.
- Subscriptions stored in the hub data dir; a 404/410 from the push service removes that subscription.
- A scheduler thread checks open tasks once a minute; sends each `remind` at most once (sent ids persisted in the data dir), skips `status: done`, sends ones missed by up to 6 hours after a restart and drops older ones (PM call). Payload: title, due/remind time, note path.
- API (dashboard auth): `GET /app/v1/push/key`, `POST /app/v1/push/subscribe` (subscription JSON), `DELETE /app/v1/push/subscribe` (endpoint), `POST /app/v1/push/test`.
- Pushes go out from the laptop to Apple's push service over the internet; nothing new is exposed. Opus review (hub sends and stores state).

### Web (module 5)

- In the Assistant tab, a "Notifications" row: Enable (asks permission on the tap; iOS requires a user gesture and the home-screen app), state shown (on / off / blocked / not supported), "Send test".
- Service worker: `push` shows the notification; `notificationclick` focuses the app and opens the reminder. The app update rules (reload only with no note open and nothing typed) stay as they are. Changing the service worker is update-path code: Opus review.
- The reminder quick add and editor gain nothing new here; `remind` is already stored.

## Merge order (PM)

Module 1 any time. Then 2 before 3, 4 before 5 (web halves are tested against their hub half merged into a local branch). Each module on its own branch from `main`; the PM merges, runs `cd hub && uv run pytest -m "not slow"` and `cd web && npm run lint && npm test && npm run build` chained with `&&`, pushes, deploys.

## Module 6 + 7: format cleanup (added 2026-12-01)

The user wants a note's messy text turned into tidy point form without any word changing, and agent-readable files kept tidy automatically.

### User decisions

- **No global switch for the user's notes.** Cleanup of a note happens only when the user taps "Clean up" on that note.
- **Preview first, tick to apply:** the user sees each proposed change and ticks the ones to apply.
- **Undo and redo buttons** for the note.
- **Format only, never reword**, for the user's notes: headings, `-` bullets with indentation for sub-points, **bold** key terms, `- [ ]` checklists where the text is clearly a list of to-dos. Target style: the user's own "DL Midterms Notes" (topic headings, numbered items, dash sub-points).
- **Agent-readable files** (`Assistant/`) are always cleaned, after they are saved, in a batch (not at write time), to save compute.

### PM calls

- The LLM runs on the desktop's Ollama (the laptop has no GPU). The hub calls it at `http://10.10.10.1:11434`. User step: Ollama listens on `10.10.10.1` and Windows Firewall allows port 11434 from `10.10.10.2` only. If the desktop is off, cleanup says "Desktop is off, try later" and the batch waits for the next run.
- **Word lock (hard rule, in code):** for each change, the words of `before` and `after`, with Markdown marks removed (`#`, `-`, `*`, `**`, `_`, `[ ]`, `[x]`, numbering like `1.`, `>`, backticks) and whitespace collapsed, must be identical. A change that fails is dropped, never shown. Frontmatter is never sent or changed.
- Agent-file batch: same engine and the same word lock, applied automatically to `Assistant/` files changed since the last run (tracked by hash in the data dir), excluding `Assistant/Changelog.md`. Merging or rewording facts is left for later.

### API (fixed; dashboard auth)

- `POST /app/v1/format` `{path, text}` -> `200 {changes: [{id, start_line, end_line, before, after}]}` where lines are 0-based over `text`, `end_line` exclusive, changes non-overlapping and in order; `503 {detail}` when Ollama is unreachable. The hub formats the text the client sent (no staleness), splits the result into line hunks, applies the word lock per hunk.

### Hub (module 6)

- `format.py`: Ollama client (model configurable, default `gemma4-12b-otto:latest`, timeout), prompt, hunking, word lock; the route; the nightly `Assistant/` batch hooked into the Cleanup run, writing through `atomic_write` with the hash check and `is_human_recent` grace, one changelog line per file. Tests with a fake Ollama. Opus review.

### Web (module 7)

- Note header gains "Clean up" (in the existing actions menu) plus Undo and Redo buttons wired to CodeMirror's history (`undo`/`redo` commands; disabled when there is nothing to undo/redo).
- "Clean up" sends the editor's current text, shows a sheet listing each change (before/after, a tick each, all ticked by default), "Apply" dispatches the ticked changes as ONE editor transaction, so one Undo reverts the cleanup and autosave saves it the normal way. If the text changed while the sheet was open, Apply asks to re-run.
- Touches the editor: Opus review. Never `web/src/sync/` or `web/src/editor/text.ts`.

## Module 8 + 9: iCloud calendar (added 2026-12-01)

The user tracks events and assignment deadlines in iCloud Calendar and wants everything in one place: agents can see what is going on, Today and Reminders show it, and important items notify.

### User decisions

- **Read-only.** The hub never writes to iCloud. Adding events is done in iCloud or by agents, out of scope here.
- **Connection:** iCloud CalDAV with an app-specific password the user already created. The user puts it in `/etc/v4ult-hub.env` (sudo step); it is never typed into chat, logged or committed.
- **Categories:** holidays, events, deadlines, urgent.
- **Notifications per item, toggleable.** Not every event notifies. Deadlines notify, and can nag until marked complete.
- **Mark complete** for deadlines, which stops the nagging.

### PM calls

- Sync every 15 minutes, window: 30 days back to 90 days ahead, all calendars the account can read (including shared ones). Recurring events expand into occurrences. Stored in the hub's SQLite (not as vault files), keyed by `uid` + occurrence start.
- **Category rules** (deterministic, first match wins), and the user can change any item's category in the app (override stored by `uid`, applies to all occurrences):
  - `holiday`: from a holiday/subscribed holiday calendar (name contains "holiday"), or all-day with a holiday-calendar source.
  - `urgent`: title contains "urgent" or starts/ends with "!".
  - `deadline`: title contains one of: due, deadline, submit, submission, assignment, quiz, test, exam, midterm, final, project, report (whole word, case-insensitive).
  - `event`: everything else.
- **Notification defaults by category** (each item can be switched on/off in the app; the choice is stored by `uid`):
  - `deadline`: on, nagging. Notifies 1 day before, then every 2 hours from 12 hours before until marked complete, and every 2 hours after it is overdue, for up to 3 days. Quiet hours 23:00 to 08:00 (no pushes; one catch-up at 08:00).
  - `urgent`: on, nagging like a deadline.
  - `event`: off. When switched on: one push 30 minutes before (all-day: 08:00 that day).
  - `holiday`: off. When switched on: 08:00 that day.
- Completion is stored in the hub (by `uid` + occurrence), never in iCloud. Completing an occurrence stops its nagging; recurring deadlines nag per occurrence.
- Pushes go through Module 4's push sender and dedupe store; a nag is a new send each time with the same notification tag so it replaces the last one on the phone.
- Agents: an MCP tool `calendar_events(start, end, category?)` and a REST route return events with title, time, location, calendar name, category, completed, notify. Event text is also searchable from `search_notes`? No (PM call): kept separate so search ranking is not diluted; the MCP tool is the agents' way in.

### API (fixed; dashboard auth)

- `GET /app/v1/calendar?start=ISO&end=ISO` -> `{synced_at, error, events: [{key, uid, title, start, end, all_day, location, calendar, category, notify, nag, completed}]}` (`key` = uid + occurrence start; `error` set when the last sync failed, e.g. bad password).
- `PATCH /app/v1/calendar/{key}` `{category?, notify?, completed?}` -> the updated event. `category` and `notify` apply to every occurrence of the `uid`; `completed` to that occurrence.
- `POST /app/v1/calendar/sync` -> `202`.

### Hub (module 8)

- `calendar.py`: CalDAV client (the `caldav` package; one new dependency, pinned), sync thread, recurrence expansion, category rules, overrides, completion, the nag scheduler plugged into Module 4's sender, the routes and the MCP tool. No credentials: calendar disabled, routes return `error: "not configured"`, hub unaffected. Tests with a fake CalDAV server/fixtures; timezone is Asia/Kuala_Lumpur for quiet hours and all-day items. Opus review (stores state, sends pushes, handles a credential).

### Web (module 9)

- **Today:** today's events and deadlines (time, title, category chip) above the reminders.
- **Reminders:** a "Deadlines" group with calendar deadlines and urgent items next to tasks; a tick marks complete (PATCH `completed`).
- **Event sheet** (tap an event): title, time, location, calendar, a category picker, a notification switch, "Mark complete" for deadlines/urgent.
- Shows the hub's sync error plainly ("Calendar not connected" / "Calendar sync failed"). Offline: last loaded list, read-only. Sonnet review. Never `web/src/sync/` or the editor.

## Module 10 + 11: reminder categories and notification schedule (added 2026-12-01)

User decisions (after using the app):

- **Two categories only: `event` and `deadline`.** `urgent` is removed (deadlines show red instead). `holiday` is removed entirely; anything that used to be a holiday is an `event`. Every reminder has a category; the default is `event`.
- **Notifications on by default** for every item, events included. Each item can still be switched off.
- **Deadline schedule:** 7 days before, 3 days before, 2 days before, and on the day. On the day (and if overdue) it keeps nagging every 2 hours until marked complete, overdue up to 3 days (the user's earlier wish). Quiet hours 23:00–08:00 as before.
- **Event schedule (PM call, user asked for advice):** timed events 1 hour before; all-day events at 20:00 the day before. Reason: a heads-up the evening before is useful for a whole-day thing; a timed event needs a nudge close to the start.
- **Adding a reminder means adding an event or a deadline.** Quick add gets an Event / Deadline choice (default Event). Tasks in `Tasks/` carry it as frontmatter `category: event|deadline`; a task without it is an `event`. Tasks follow the same notification schedule as calendar items (based on `due`, or `remind` if set; an explicit `remind` still sends at that time).
- **Reminders:** one "Done" group for completed tasks and completed calendar deadlines (no separate "Completed deadlines").
- **Activity and Reminders calendar lists** sit in a fixed-height container that scrolls inside, so the page stays short.
- **Scrollbars:** minimal and hidden until scrolling, app-wide.

### API changes (fixed)

- Calendar `category` values: `event` | `deadline` (plus `auto` to reset). Stored overrides of `urgent` become `deadline`, `holiday` become `event` (one-time migration). Classification rules: deadline keywords as before plus the old urgent rule (title contains "urgent" or starts/ends with "!"); everything else `event`.
- Calendar `notify` defaults to `true` for both categories; `nag` true for deadlines.
- No new routes. Task notifications come from the hub scheduler reading task frontmatter.

## Module 12 + 13: Organise, grouped preview, small fixes (added 2026-12-02)

User decisions:
- **Organise** (new, separate from Clean up): sorts a messy note's lines into sections, e.g. Meeting, To do, Grocery list, Ideas, Notes. Target example agreed in chat (meeting notes / grocery list / to do / ideas). To-do lines found by Organise can optionally be added to Reminders (a tick per item in the preview).
- **Grouped preview** for Clean up: changes grouped by kind ("Bullet points", "Headings", "Bold", "Checklist", "Indentation", "Spacing"), each a collapsible group showing the result compactly (after-text only, one line per changed line), with a tick for the whole group and per-line ticks inside; tap a line to see its before-text. The long one-card-per-change list goes away.
- **Notes tab** hides the `Tasks/` folder and its notes (they live in Reminders).
- **No two `<br>` in a row** after Clean up: consecutive `<br>` (and `<br>` next to a blank line) collapse to one.

PM calls:
- Organise lock (in code, server side): every word of every original line appears exactly once, in its line's original word order; a line's words stay together on one line. Allowed changes: line order, list/heading/checkbox marks, indentation, blank lines, removing code fences around ordinary prose, and dropping trailing `?`/`!`/`:` plus case on a line that becomes a section heading. New words only in new `##` section headings: Meeting, To do, Grocery list, Ideas, Notes, or a model-proposed label of at most 3 words. Anything else is rejected and nothing is shown.
- The model (`granite4.1:3b`, laptop CPU) only classifies each line: section, and main point vs sub-point of the line above. Rules render. A style guide plus worked examples (the agreed meeting-notes example, the DL Midterms style, the FAQ-and-prizes note) live in the repo as prompt examples AND golden tests; new good results from the user become new examples.
- Clean up also removes empty heading marks (a line that is only `#`).

API (fixed; dashboard auth):
- `POST /app/v1/format` changes gain `kind`: `bullets` | `headings` | `bold` | `checklist` | `indent` | `spacing` | `other` (a hunk mixing kinds takes the first that applies in that order). Additive.
- `POST /app/v1/organise` `{path, text}` -> `200 {text, sections: [{title, lines}], todos: [{text}]}` where `text` is the whole organised note (applied as one replacement of the body; frontmatter untouched), `todos` are to-do lines without their checkbox marks. `422 {detail}` if the lock fails (nothing to apply). Model unreachable -> rules-only sorting into "Notes" plus detected To do / Grocery list by keyword, never a 5xx.
- To-dos are added to Reminders by the web app through the existing task-create path, `category: event`, one task per ticked item.
