# V4ULT hub

An always-on knowledge service over a Markdown vault. It indexes the vault and serves Kira's
`/v1` contract, a document API under `/vault/v1`, and MCP. It runs on the laptop and is used from
the desktop over the direct cable.

> [!WARNING]
> **Never expose ports 8765, 8766, 8775 or 8776: no Tailscale Funnel, no Tailscale Serve, no
> port forwarding.** The hub holds personal notes, speaks plain HTTP and relies on one shared
> token. It is built for the direct cable between the desktop and the laptop only. Serve and
> other local proxies also make remote callers appear as `127.0.0.1`, which is on the allowlist.
>
> The dashboard port 8767 is the one exception: it is published to the tailnet with Tailscale
> Serve on purpose (see [Dashboard](#dashboard)). Tailscale Funnel stays forbidden for every port.

## Ports and access

| What | Address |
| --- | --- |
| REST (`/v1`, `/vault/v1`) | `http://10.10.10.2:8765` |
| MCP (streamable HTTP) | `http://10.10.10.2:8766/mcp` |
| Bench and test instance | REST 8775, MCP 8776 |

- Only `10.10.10.1` (the desktop) and `127.0.0.1` (the laptop itself) may connect. Any other
  address gets 403, even with a valid token.
- Every request needs `Authorization: Bearer <token>`, otherwise 401. The one exception is
  `GET /v1/health`, which needs no token.
- MCP accepts only the host names `10.10.10.2`, `127.0.0.1` and `localhost` (anything else,
  including the laptop's hostname, gets 421) and refuses requests that carry an `Origin`.
- ufw on the laptop allows the four hub ports from `10.10.10.1` only.

## Install (on the laptop, as `kihurn`)

1. Install [uv](https://docs.astral.sh/uv/) and Python 3.11 (the only supported version):

   ```sh
   curl -LsSf https://astral.sh/uv/install.sh | sh
   uv python install 3.11
   ```

2. The `va-contracts` dependency comes from the private `kihurn/Kira` repository, so the laptop
   needs read access to it (a read-only deploy key).

3. Clone and install:

   ```sh
   git clone https://github.com/kihurn/V4ULT ~/v4ult
   cd ~/v4ult/hub
   uv sync --frozen
   ```

4. Create `/etc/v4ult-hub.env`, locked down before the token goes in. Neither command prints the
   token or replaces an existing one:

   ```sh
   sudo test -e /etc/v4ult-hub.env || sudo install -m 600 -o kihurn -g kihurn /dev/null /etc/v4ult-hub.env
   ```

   ```sh
   f=/etc/v4ult-hub.env; grep -q '^V4ULT_HUB_TOKEN=' "$f" || { grep -v '^V4ULT_HUB_TOKEN=' ~/v4ult/hub/deploy/v4ult-hub.env.example; python3 -c 'import secrets;print("V4ULT_HUB_TOKEN="+secrets.token_urlsafe(32))'; } > "$f"
   ```

5. Install and start the service. The first start downloads the embedding model, so it needs the
   internet once; later starts do not.

   ```sh
   sudo install -m 644 ~/v4ult/hub/deploy/v4ult-hub.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now v4ult-hub
   ```

6. Set up the firewall. Keep the current SSH session open until a new one from the desktop works.
   The script adds rules and removes none, so check its first status print for broader ones.

   ```sh
   sudo bash ~/v4ult/hub/deploy/setup-firewall.sh
   ```

The unit and the script assume the user `kihurn`, the checkout `/home/kihurn/v4ult` and the two
networks above. Edit them if any of those differ.

## The token

It lives in `/etc/v4ult-hub.env` (mode 600, owned by `kihurn`). To read it from the desktop:

```sh
ssh kihurn@10.10.10.2 cat /etc/v4ult-hub.env
```

That prints it on screen. To use it without showing it, load it straight into the environment
variable `V4ULT_HUB_TOKEN` (PowerShell):

```powershell
$env:V4ULT_HUB_TOKEN = (ssh kihurn@10.10.10.2 "sed -n 's/^V4ULT_HUB_TOKEN=//p' /etc/v4ult-hub.env")
```

Prefer the variable over `--token`: an argument ends up in shell history and the process list.

## Service and logs

```sh
systemctl status v4ult-hub
journalctl -u v4ult-hub -f
curl http://127.0.0.1:8765/v1/health
```

Health is `degraded` while the vault holds a `*.sync-conflict-*` file, or if the file watcher has
stopped. systemd restarts the service whenever it exits.

To update:

```sh
cd ~/v4ult && git pull --ff-only && cd hub && uv sync --frozen && sudo systemctl restart v4ult-hub
```

If `deploy/v4ult-hub.service` changed, install it again and run `sudo systemctl daemon-reload`.

## Vault and data

The vault (`/home/kihurn/vault`) is the source of truth:

```text
README.md  AGENTS.md    (seeded once, then yours)
index.md                (generated each night; the only file the hub rewrites whole)
me/me.md                (the profile)
Study/                  (study notes)
Log/                    (day summaries)
{people,places,preferences,events}/<Entity>.md   (facts from write_memory)
projects/  topics/  activities/  comparisons/    (pages for you and your agents)
inbox/                  (free text staged by add_to_inbox)
Assistant/Sessions/YYYY/MM/<session_id>.md
Assistant/Lexicon.md
Assistant/Changelog.md
Notes/  Lists/  Tasks/  (and any other top-level category folder)
.trash/                 (deleted documents)
```

Documents cannot be created under `Assistant/`, in `people/`, `places/`, `preferences/` or
`events/`, or at `me/me.md`: only the memory writer changes those. A write to a file a person changed in the last
5 seconds is deferred and retried.

The data directory (`/home/kihurn/.local/share/v4ult-hub`) must stay outside the vault. Its
database, `index.sqlite`, is only an index and **rebuilds from the vault**:

```sh
sudo systemctl stop v4ult-hub
rm ~/.local/share/v4ult-hub/index.sqlite*
sudo systemctl start v4ult-hub
```

Do not delete the rest of that directory. Session transcripts (`transcripts/`), writes still
waiting to be applied (`deferred.jsonl`, `lexicon_pending.jsonl`) and push state (`push/`:
subscribed devices and sent reminders) and `calendar.sqlite` (per-event categories,
notification switches and completions) and `planner.sqlite` (timers and their undo log) cannot be
rebuilt.

## Agent inbox

- MCP `write_memory` stages its facts in `inbox.json` (in `data_dir`) until the user accepts
  them in the dashboard; it returns `{"staged": [ids], "note": ...}`. Set
  `V4ULT_HUB_AGENT_INBOX=false` to write straight to memory as before. The inbox applies to
  MCP `write_memory` only; REST `/v1/memory` and session ingest stay direct for the hub's own
  voice-assistant pipeline.
- MCP `add_to_inbox(title, text, source)` files `inbox/<YYYY-MM-DD> <title>.md` (hub local
  date); a taken title gets ` 2`, ` 3`, up to 9.

## Agent tools for current facts

- MCP `replace_document(path, body, version, source, frontmatter=None)` replaces a note in one
  step. `version` comes from `read_document`; `body` is the whole new text below the
  frontmatter. The old version goes to `.trash/`. It answers `applied`; `conflict` with the
  `current` note if the page changed since it was read; or `busy` if you are editing it (nothing
  is written or queued, so send it again). `type` and `created` are never changed, and a `# `
  title line is kept. It refuses the same paths as the other document tools.
- MCP `project_context(folder="")` lists the pages in `projects/` whose `status` is `active` or
  `in progress`, and adds the full page of the project whose `folders` hold `folder` (the longest
  match). Frontmatter: `status`, `checked` (a date), `folders` (one path or a list). Notes that
  link to the page and changed after `checked` are named. At most 2,400 characters.
- Search ranks `projects/` pages with memory, and `Log/`, `inbox/` and
  `me/work-activity-log.md` lowest. Each `recall` line ends with the note and its date.

## Access log

Every agent read and write over MCP is recorded in `access.sqlite` in the data directory: time,
kind (`read`, `write`, `delete`), tool, client, project and note paths. Never the question, a
title or note text. `client` is the first word of the `User-Agent`; `project` is the
`X-V4ULT-Project` header. Both are what the caller says, not proof. Rows are kept 90 days.
`GET /app/v1/access?after=0&limit=100` (dashboard listener; `limit` 1 to 500) returns them
oldest first: those after the id `after`, or the newest without it. Reads that bypass MCP (the
dashboard, REST, files) are not recorded.

`GET /app/v1/map?version=&after=&wait=` (dashboard listener) feeds the Map screen: every note's
path, the links between notes as pairs of positions in that list, and the log rows after the id
`after`. `notes` and `links` are null when `version` is still current. With `wait` (seconds, at
most 20) the reply is held until a note or link changes or an agent reads or writes.

## Links

- Search with `expand_links` also brings in the notes the hits link to, then the notes that
  link to the hits, marked `via_link`, up to `2 * k` hits.
- `related_notes` (MCP) and `GET /vault/v1/related?path=...` list one note's links, backlinks
  and links that name no note.
- When the memory writer adds or replaces a fact in the fact folders, it links the names (file
  name or alias, three characters or more) of notes in them. A name stays plain
  if two of those notes share it, or if any other note in the vault has the same file name.
  A fact is matched as typed first; failing that, links are ignored if only one fact then fits
  and it links no text elsewhere. Other notes are never edited.

A vault from before the Pi Brain layout (`Assistant/Profile.md`, `Assistant/Memory/...`) moves
with `scripts/migrate_layout.py <vault>`. Stop the hub, pull, let the vault sync, run the script
(a dry run, which prints each move and link change, then again with `--apply`), then start the
hub (it reindexes). It refuses if a target exists, except a `me/me.md` the new hub only seeded. It
changes only the moved link targets in your notes, and lists (`not relinked:`) the links it
cannot be sure of, such as `[[Profile]]`, other-case paths and Markdown-style links.

To link facts written earlier, on the laptop. The first command is a dry run that prints the
diff and writes nothing:

```sh
cd ~/v4ult/hub
.venv/bin/python scripts/backfill_links.py --vault ~/vault
```

Read the diff, then add `--apply`. Stop the hub and Kira's writes for that run
(`sudo systemctl stop v4ult-hub`, then start it again): the script and the hub do not lock each
other out. A note changed in the last 5 seconds is skipped and listed; run it again for those.
The script sees only file times, not when Syncthing delivered a file, so edit no memory note
meanwhile.

## Retrieval check

`scripts/eval_recall.py` asks a running hub a set of questions and reports recall@k with and
without `expand_links`. It only reads. Questions about the real vault are private and live
outside the repository, in `~/.local/share/v4ult-hub/eval/questions.jsonl` on the laptop;
`scripts/eval_example/` is a synthetic vault and question file.

```sh
V4ULT_HUB_TOKEN="$(sed -n 's/^V4ULT_HUB_TOKEN=//p' /etc/v4ult-hub.env)"   .venv/bin/python scripts/eval_recall.py --questions ~/.local/share/v4ult-hub/eval/questions.jsonl
```

## Vault chat test

`scripts/vault_chat.py` is a desktop chat in which a local Ollama model answers from the vault.
It only reads: search, get note and related notes. On the desktop, in `hub/`, with Ollama
running and `V4ULT_HUB_TOKEN` set as under [The token](#the-token):

```sh
uv run python scripts/vault_chat.py --show-tools
```

An empty line ends the chat. The default model is `gemma4-12b-qat-bf16-mtp:latest`; `--model NAME` picks
another tool-capable model and `--ask
"question"` answers once. `--eval questions.jsonl` takes the question file of the retrieval check
and reports, per question, which expected notes the tool calls fetched, which were opened and
which the answer cites (by path or `[[wiki link]]`). It does not judge the answer:
`--out FILE` writes the answers for that. They quote the vault, so keep the file outside the
repository.

## Contract test and benchmark

Both write to or load the hub they point at, so run them against a bench instance, not the live
one. On the laptop:

```sh
cd ~/v4ult/hub
.venv/bin/python scripts/gen_vault.py --out /tmp/v4ult-bench/vault --notes 2000
V4ULT_HUB_TOKEN="$(sed -n 's/^V4ULT_HUB_TOKEN=//p' /etc/v4ult-hub.env)" \
FASTEMBED_CACHE_PATH="$HOME/.cache/v4ult-hub/fastembed" \
  .venv/bin/v4ult-hub --vault /tmp/v4ult-bench/vault --data-dir /tmp/v4ult-bench/data \
  --rest-port 8775 --mcp-port 8776
```

Wait until `curl http://127.0.0.1:8775/v1/health` reports `notes_indexed` 2000. Then, on the
desktop, in `hub/`, with `V4ULT_HUB_TOKEN` set as above:

```sh
uv run python scripts/contract_test.py --url http://10.10.10.2:8775
uv run python scripts/bench_search.py --url http://10.10.10.2:8775 --queries 200
```

Afterwards stop the bench instance with Ctrl+C and delete `/tmp/v4ult-bench`.

### Results (2026-11-30)

2,000 notes, run from the desktop over the cable, one run:

- Contract test: **16/16 checks passed**.
- Search latency over 200 queries: **p50 24.28 ms, p95 40.06 ms, p99 46.45 ms** (target: p95
  under 50 ms).

## PocketBase import

`uv run python scripts/import_pocketbase.py --export DIR --url URL [--dry-run]` takes about
30-110 ms per record (a 10k-record import: about 17 min), and every 409 on a re-run logs a
hub WARNING.

## Apple Notes import

For a folder of exported `.md` files with an `Attachments/` folder. On the laptop, in `hub/`,
with `V4ULT_HUB_TOKEN` set as under [Retrieval check](#retrieval-check) and exported:

```sh
.venv/bin/python scripts/import_apple_notes.py --export DIR --vault ~/vault \
  --url http://127.0.0.1:8765 --preview PREVIEW_DIR
```

That is a dry run. `--apply` creates the notes in `Notes/` through the hub and copies the
attachments to `Notes/Attachments/`. Nothing is overwritten, and a second run changes nothing.
The hub writes the `# Title` line itself. `--title "FILE.md=New title"` renames a clashing note.
`PREVIEW_DIR/suggestions.json` lists links that could be added; pass the entries you approve
back with `--links FILE`. They apply only to notes that the run creates. The preview quotes
note lines, so keep it out of the repository.

## Dashboard

The notes app in `web/` is served by the hub on a third listener, `127.0.0.1:8767`, and published
to the tailnet as `https://kihurn-hp.tailec5cbe.ts.net` by `tailscale serve`. Only requests whose
`Tailscale-User-Login` header (added by `tailscale serve`) equals `V4ULT_HUB_DASHBOARD_OWNER` get
in; everything else gets 403. With the owner unset, the listener does not start. The agent token
is never used or accepted there.

Build (on the laptop, as `kihurn`; Node 22 is installed in user space with fnm, no sudo):

```sh
eval "$(~/.local/share/fnm/fnm env)"
cd ~/v4ult/web && npm ci && npm run build
```

Enable (once). Add to `/etc/v4ult-hub.env`:

```sh
V4ULT_HUB_DASHBOARD_OWNER=<your tailscale login, as in `tailscale whois`>
V4ULT_HUB_DASHBOARD_STATIC=/home/kihurn/v4ult/web/dist
```

Then, as root:

```sh
systemctl restart v4ult-hub
tailscale serve --bg --https=443 http://127.0.0.1:8767
```

Install on the iPhone: open `https://kihurn-hp.tailec5cbe.ts.net` in Safari with Tailscale on,
then Share, Add to Home Screen. After an update, rebuild `web/` and reload the app: the service
worker picks up the new files, and no hub restart is needed unless `hub/` changed.

## Attachments

Images in notes live in `<note folder>/Attachments/` and are written in Markdown as
`![alt](Attachments/photo.png)`, spaces as `%20`.

- `POST /app/v1/attachments?folder=Notes&name=photo.png` takes the raw bytes, at most 15 MB, and
  answers 201 with `{"path": "Notes/Attachments/photo.png"}`. Only png, jpeg, gif and webp, told
  by their bytes (415 otherwise). An existing name is never overwritten: `photo 2.png`. Folders the
  user cannot write notes to are refused with 403.
- `GET /app/v1/attachments/{path}` serves those four types from anywhere in the vault except hidden
  folders.

Moving a note to another folder does not move its images.

## Trash

- `GET /app/v1/trash` lists the notes under `.trash/`, newest first, as
  `[{"id", "path", "title", "deleted_at"}]`. `path` is where the note was. A file Obsidian put
  straight into `.trash/` restores to the vault root.
- `POST /app/v1/trash/restore` with `{"id"}` moves the note back unchanged and answers
  `{"path"}`. If the old name is taken it becomes `<title> (restored).md`, then `(restored 2)`.

There is no permanent delete. A time stamp that the hub added to a trashed name is removed again.
A note whose own name ends in a time stamp later than its last edit loses it too.

## Push reminders

An open note in `Tasks/` (`status` not `done`) sends Web Push notifications to every
subscribed dashboard: at its `remind: YYYY-MM-DDTHH:MM` time (Asia/Kuala_Lumpur), and on the
schedule below from its `due` (a date, or a date and time). Its `category` is `deadline` or
`event`; without one a task is an `event`. `status: done` stops all of them.
A timed task added in the dashboard can also carry `ends: YYYY-MM-DDTHH:MM`. The dashboard
shows it; nothing here reads it for pushes.

### Notification schedule

Calendar items and tasks share it. All times are Asia/Kuala_Lumpur.

- `deadline`: at 08:00 7, 3 and 2 days before the due day, then every 2 hours from 08:00 to
  22:00 on that day and after it until completed, up to 3 days after it is overdue. A timed
  one is overdue from its time, an all-day one when its (last) day ends. Nothing is sent from
  23:00 to 08:00. For one timed before 08:00, the two-hourly pushes begin the day before.
  A task without `due` is due at its `remind` time. What was already overdue at the first sync
  (calendar) or the first check (tasks) is not nagged.
- `event`: a timed one 1 hour before, at any hour; an all-day one at 20:00 the day before its
  (first) day.
- A task's `remind` goes at its time, also at night. A scheduled push in the same minute is
  not sent a second time.
- A scheduled push timed before the hub first ran with this schedule is not sent.

### Delivery

- Checked once a minute. Each time is sent once; changing `remind` makes a new reminder.
  Renaming a note within six hours of a push sends it again.
- After downtime, reminders up to 6 hours old still go out. Older ones are dropped.
- A failed send is retried each minute, 30 times at most. A subscription the push service
  reports as gone (404/410) is removed.
- The laptop needs internet access: pushes go to the phone's push service (Apple's for an
  iPhone). Nothing new listens for connections.
- Only subscriptions on the push services of Apple, Google, Mozilla and Windows are accepted,
  and redirects are not followed.

Enable (once, on the laptop, as `kihurn`, after updating). This appends a new key pair to the
env file without showing it, and does nothing if one is there:

```sh
cd ~/v4ult/hub
f=/etc/v4ult-hub.env; sudo grep -q '^V4ULT_HUB_VAPID_PRIVATE_KEY=' "$f" || { echo; .venv/bin/python scripts/gen_vapid_keys.py; } | sudo tee -a "$f" >/dev/null
```

Push services ask for a contact address. Put yours in the same file (without this line the hub
sends the placeholder `mailto:hub@example.com`, which a push service may refuse with 403):

```sh
V4ULT_HUB_VAPID_SUBJECT=mailto:<your address>
```

Restart:

```sh
sudo systemctl restart v4ult-hub
```

Then subscribe from the installed app on the phone and send a test notification. Without a
working pair the push routes answer 503 and the rest of the hub runs as before; the reason is
in `journalctl -u v4ult-hub`. A new pair ends every subscription, so subscribe again.

## Cleanup

Every night at 03:00 local time, and when the dashboard asks, the hub checks the vault for tasks
whose `status` disagrees with their first checkbox, `[[links]]` that lead nowhere, empty notes
and conflict copies. None of these changes until its item is ticked. Applying one reads the note again and answers `stale` if
the item no longer holds or someone edited the note in the last 5 seconds. A deleted empty note
goes to `.trash/`. A run missed while the hub was off is not made up.

The report and the dismissed ids are in `cleanup/` in the data directory; delete
`dismissed.json` there to see dismissed items again. The routes are under `/app/v1/cleanup` on
the dashboard listener only.

## iCloud Calendar

The hub reads iCloud Calendar over CalDAV, and writes to it only what the user asks for in
the dashboard. Every calendar the account can read is checked every 5 minutes, 30 days back
to 365 days ahead. A calendar whose ctag has not changed is not fetched again, except once an hour. `POST /app/v1/calendar/sync`
asks for a check now; the dashboard sends it when it opens or comes back to the front. A
request within a minute of the last check is ignored.

- Categories are `event` and `deadline`. An item in a calendar whose name contains "holiday"
  is an `event`. Else it is a `deadline` if its title contains "urgent", starts or ends with
  "!", or has the word due, deadline, submit, submission, assignment, quiz, test, exam,
  midterm, final, project or report; else an `event`. Choices stored as `urgent` or `holiday`
  become `deadline` and `event` when the hub starts.
- Both notify unless switched off, on the [notification schedule](#notification-schedule).
- Category and notification choices hold for every occurrence, completion for one. A moved
  occurrence counts as new.
- Agents read it with the MCP tool `calendar_events` or `GET /vault/v1/calendar`; the
  dashboard uses `/app/v1/calendar`. It is not part of note search.
- The dashboard creates (`POST /app/v1/calendar/events`), changes (`PUT .../events/{key}`) and
  deletes (`DELETE .../events/{key}`) single events. Repeating events and calendars the account
  cannot write are read only. A change goes through only if the event is still as last read
  (`If-Match`), else it answers 409. A change keeps alarms, attendees, notes and everything
  else in the event; a new place also drops Apple's map pin of the old one. An event cannot
  move to another calendar. Changing or deleting an event with attendees may make iCloud
  notify them.
- New events go to `V4ULT_HUB_CALENDAR_DEFAULT` (`Events`), else the first writable calendar.
  An event outside the window of 30 days back to 365 ahead is written, but leaves the list at
  the next sync.
- Agents can only propose events: the MCP tool `propose_calendar_events` or
  `POST /vault/v1/calendar/proposals`. Nothing reaches iCloud until the user accepts it
  (`/app/v1/calendar/proposals`). At most 200 wait, 100 per call, and they are kept in
  `<data_dir>/calendar_proposals.json`.
- Notifications need [Push reminders](#push-reminders) set up.
- A failed sync keeps the last events and says so in the `error` field. After a refused
  sign-in the wait doubles, from 15 minutes to at most 6 hours, until a sync works.
- An event that repeats hourly or more often is skipped, and `error` says so.

### Calendar API

On the dashboard listener, with its owner check:

| Route | Body or query | Answer |
| --- | --- | --- |
| `GET /app/v1/calendar` | `start`, `end` (ISO, optional) | `{synced_at, error, events}` |
| `PATCH /app/v1/calendar/{key}` | `category`, `notify`, `completed`, each optional | the event |
| `POST /app/v1/calendar/sync` | none | 202; ignored within 60 s of the last try |

`category` is `event`, `deadline` or `auto`; `notify` is `true`, `false`
or `"auto"`. `auto` removes your choice, so the rules decide again.

Enable (once, on the laptop, as `kihurn`), with an app-specific password made at
[account.apple.com](https://account.apple.com). This asks for both values and appends them to
the env file; the password is not shown and stays out of the shell history:

```sh
read -r -p 'Apple ID: ' u && read -r -s -p 'App-specific password: ' p && echo && printf '\nV4ULT_HUB_ICLOUD_USER=%s\nV4ULT_HUB_ICLOUD_APP_PASSWORD=%s\n' "$u" "$p" | sudo tee -a /etc/v4ult-hub.env >/dev/null; unset u p
```

```sh
sudo systemctl restart v4ult-hub
```

Then `journalctl -u v4ult-hub -n 50 | grep -E 'calendar.*(failed|off|not )'` shows nothing if
all is well. Running the first command again replaces the values (the last line for a name wins). Without both, the
calendar is off and the routes answer `not configured`.

## Timers

The hub keeps each timer's end time and wakes for it, so timers survive a restart. The same
routes are on the agents' listener under `/vault/v1` and on the dashboard under `/app/v1`:

| Route | Body or query | Answer |
| --- | --- | --- |
| `GET .../timers` | `after`, `wait` (0 to 20), optional | `{now, version, helper, timers}` |
| `POST .../timers` | `text` ("10m pasta") or `duration` and `label`; `another`, `source` | 201 `{timer, change, say, existing}` |
| `POST .../timers/cancel` | `which`: id, label, part of one, or null | `{cancelled, change, choices, say}` |
| `POST .../timers/{id}/dismiss` | none | 204 |
| `POST .../undo` | `change` | `{say}` |

With `after` equal to the current `version`, `GET` is held until something changes or `wait`
seconds pass. The Windows helper adds `helper=1` on `/vault/v1`: for the next 30 seconds only
Apple devices get the timer push, so nothing shows twice. An Android phone is skipped too.

MCP tools: `start_timer`, `cancel_timer`, `undo` and `get_today` (timers, the day's events and
open deadlines).

Limits: 5 seconds to 24 hours, 50 running at once, labels of 80 characters. The same label and
length started again within 60 seconds is the same timer unless `another` is true. A timer that
ended more than 120 seconds ago, because the hub was off or asleep, is marked missed and sends
no push. Ended timers are listed for 10 minutes; records are kept for 7 days. A push needs the
VAPID keys (see Push reminders); the timers themselves do not.

## Links, subjects and filing

Before each check (nightly, or `POST /app/v1/cleanup/run`) the hub links and files notes by
itself (`autofile.py`). No language model is used.

- **Links:** the first mention of a page in `projects/`, `people/` or `places/` becomes a link.
- **Subjects:** a `Study/` note without a `subject` gets one if its title holds a subject that
  exists, or if it is clearly like one subject's notes. Otherwise it stays unsorted. Three notes
  whose titles start with the same code (`OPS week 1`) make a new subject.
- **Filing:** a note in `Notes/` that is very like a subject's notes moves to `Study/`. Notes
  with pictures or files beside them stay.
- **Overview:** the list between the markers in `Study/Study overview.md` follows the subjects.

A `subject` you set is never changed. Every change but the overview's list is in `done` in the
report and can be undone with `POST /app/v1/cleanup/undo` (`{"ids": [...]}`). One that was
undone, or taken out by hand, is not made again. The record is `cleanup/auto.json` in the data
directory.

## Format cleanup

"Clean up" on a note (`POST /app/v1/format`, `{path, text}`) lays the text out by fixed rules
(`layout.py`, on the hub), helped by a small local model on two judgment calls (below), and
returns line changes. It writes nothing. A change is
offered only if the word lock passes: with Markdown marks removed, its words are exactly the old
ones, in order. Cleaning up a cleaned note changes nothing. Notes over 100,000 characters are
refused (413).

A note with no `##` heading (or deeper) is treated as raw text:

- The first line becomes the `#` title, if it is a short line (12 words, no ending punctuation,
  not `Q:`, `A:` or `Note:`).
- A short line (10 words, no ending punctuation) that introduces a list or a sentence becomes
  `##`. `Lecture 2`, `Topic 3`, `Chapter 1` and the like are `##`, and later headings `###`.
  So are `Mod 4` and `tut 5`, if nothing follows the number and a blank line or heading is
  above.
- Plain lines under such a heading become `-` bullets. A short line alone between blank lines
  stays as it is.
- The term a bullet opens by defining (up to 5 words before `is`, `are` or `:`, 2 before `,`)
  is bolded.
- Short lines become `- [ ]` in a note whose name or title is just a list word (to-do,
  checklist, groceries, or grocery, shopping or packing list), and under a heading of up to
  4 words that starts with to-do, checklist, grocery, packing or shopping list. So do plain
  lines in a block that already has a checkbox.
- Blank lines between sibling bullets go.

### The model

Only for a raw note, the hub asks `granite4.1:3b` on its own machine's Ollama, or the hosted
model below if its key is set (never about a private note):

- Is this short line, which the rules passed over, a heading? Asked only of lines that stand
  alone or sit right above a list, and never of values, addresses or `key: value` lines. The
  model can add a heading, not remove one.
- Which term does this bullet define? The answer counts only if the bullet starts with those
  words (up to 5) and goes on with `,`, `:`, `(`, `-`, `is`, `are` or `which`. No term from the
  model also drops the rules' bold before `is` or `are`.

The model returns a choice, never note text. Its answers are kept in
`<data dir>/format/labels.json` (hashed questions), so the same note gives the same result.
Delete that file to ask again. A request spends at most 150 s asking; what is left over goes by
the rules, and a second "Clean up" asks about the rest. No Ollama, no model or a bad answer:
the rules alone, with no error. The nightly `Assistant/` tidy never asks the model.

| setting | default | |
| --- | --- | --- |
| `V4ULT_HUB_FORMAT_MODEL` | `granite4.1:3b` | empty: rules only |
| `V4ULT_HUB_FORMAT_URL` | `http://127.0.0.1:11434` | the hub machine's own Ollama |
| `V4ULT_HUB_FORMAT_NUM_GPU` | `0` | `0`: CPU only |
| `V4ULT_HUB_ORGANISE_URL` | empty | Ollama for Organise, e.g. `http://kihurn-desktop:7080` (the desktop GPU, through C0RE); empty: `FORMAT_URL` |
| `V4ULT_HUB_ORGANISE_KEY` | unset | C0RE key for `ORGANISE_URL`; unset: no key is sent |
| `V4ULT_HUB_ORGANISE_NUM_GPU` | unset | GPU layers for Organise; unset: `FORMAT_NUM_GPU` |
| `V4ULT_HUB_ASK_MODEL` | `qwen3.5:4b` | model for Ask; empty: no model, the answer lists the matching notes |
| `V4ULT_HUB_ASK_URL` | empty | Ollama for Ask; empty: `FORMAT_URL` |
| `V4ULT_HUB_ASK_BUDGET_S` | `90` | seconds a question may wait for the model |

Ask (the box on the dashboard's Assistant screen, `POST /app/v1/ask`, and the MCP tool
`ask_notes(question)`) searches the notes, gives the best 6 hits (plus `me/me.md` for a question
that says "me", "my" or "I") to the model, and returns `{text, sources, used_model, private, engine}`. `sources`
are the notes the model used; `private` are matches the hosted model was not shown. If the model is off, busy or too slow, `used_model` is false and
`sources` are the top 3 matches. Setup, once: `ollama pull qwen3.5:4b`.

Setup, once: `ollama pull granite4.1:3b`. The model stays in memory for 2 minutes after a
request.

Every note, raw or already Markdown, also gets a blank line before each heading, and bullets
written right under a numbered item are indented under it, unless that run of bullets has
continuation lines or deeper bullets.

Never changed: frontmatter, code (fenced, indented, or lines that read as code), math, tables,
quotes and callouts, `%%` and HTML comments, and lines that open with a link, embed, URL, HTML,
tag or emphasis.

As the last step of the nightly run (03:00) the hub tidies its own notes (`Assistant/` and the
memory folders) that changed since the last run, by the rules alone, and rebuilds `index.md`.
"Run now" on the dashboard does not do this step. To run it by hand (on the laptop, in `hub/`):

```sh
.venv/bin/python scripts/format_assistant.py --vault ~/vault --data-dir ~/.local/share/v4ult-hub
```

The script cannot tell the running hub that a write was its own, so the hub treats the notes it
changed as edited by you for the grace period (`V4ULT_HUB_HUMAN_EDIT_GRACE_S`, 5 s): its own
writes to them wait that long.

Use the hub's own data directory, and not while the nightly run is going: the one-at-a-time lock
is inside the hub. `Assistant/Changelog.md` is left alone, and so are existing list items and `#` titles, which the memory writer matches on.

### Organise and bold headings

A note with two or more whole lines in bold (`**Topic**`) has its sections already: Organise
turns them into headings, in the note's own order, and asks no model (`own_headings.py`,
`engine` is `headings`). If some are also underlined (`**++Topic++**`), those are `##` and the
others `###`.

### The hosted model

With a key set, Organise (always as a plan), "Clean up" and Ask use NVIDIA's chat API and no
local model stands in for it: if it fails, Organise and "Clean up" go by the rules and Ask lists
the matching notes. Without a key nothing is sent and the local models are used.

Only notes under `Notes/`, `Study/`, `projects/`, `topics/`, `activities/`, `comparisons/` and
`Tasks/` may be sent, and of those not a note named after you or someone in `people/`, nor one
with `private: true` in its frontmatter. Every other folder, a new one too, is private. For a
private note Organise goes by the rules, "Clean up" asks the hub's own `FORMAT_MODEL`, and Ask
names it in `private` for you to open. The weekly fact check reads only private notes, so it too
stays on `FORMAT_MODEL`.

| setting | default | |
| --- | --- | --- |
| `V4ULT_HUB_CLOUD_KEY` | unset | NVIDIA API key; unset or empty: off |
| `V4ULT_HUB_CLOUD_URL` | `https://integrate.api.nvidia.com/v1` | base of `/chat/completions` |
| `V4ULT_HUB_CLOUD_MODEL` | `nvidia/nemotron-3-ultra-550b-a55b` | |
| `V4ULT_HUB_CLOUD_BUDGET_S` | `60` | seconds a request may take |

Before a note leaves the machine these are swapped for placeholders such as `[person 1]`, and
swapped back in the answer: names and aliases from `people/`, your names and address from
`me/me.md` (`My name is ...`, `I live at ...`), emails, phone and IC numbers, runs of 7 or more
digits, street addresses, passwords, keys and tokens, and the value after a label such as
`Name:`, `Student ID:` or `Lecturer:`. Code blocks and tables are not sent.

This is pattern matching, not a guarantee. A name the vault does not know, in ordinary text,
goes out as it is, as does one word of a labelled name used alone; so does a value on the line below its label, a password not written right after
its word with `:`, `=`, `-` or `is` (so `password for wifi: x` and `enable secret x` go out), and a short ID with letters in it.

## Known contract gap

The contract defines no request or response model for `POST /v1/lexicon`. The hub accepts and
returns the `LexiconResponse` shape, and the contract test checks only that.

## Development

From `hub/`:

```sh
uv run pytest
uv run ruff check .
uv run ruff format --check .
```
