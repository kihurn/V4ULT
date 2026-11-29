# V4ULT Hub — Design

Date: 2026-11-29
Status: Draft for approval

## 1. Intent

V4ULT becomes the shared **knowledge layer** for the user's local AI agents. The first clients are
Kira (self-hosted voice assistant, `github.com/kihurn/Kira`, private) and Otto (desktop assistant,
`github.com/kihurn/Otto`). Future local agents connect the same way.

The user wants one memory that every agent reads and writes, so that what one agent learns, the
others know. The user reads and edits the same knowledge as plain notes in Obsidian.

The hub replaces V4ULT's current PocketBase backend and React web app.

## 2. Goals, non-goals, anti-goals

**Goals**
- A plain Markdown vault on the laptop is the single source of truth. The index can always be rebuilt from it.
- Kira's hub contract (`va_contracts.hub`, `va_contracts.session`) is served exactly, under `/v1`.
- Any agent can store and find any kind of item: notes, lists (groceries), tracked tasks, past events, and categories nobody has thought of yet.
- One shared memory. Facts about people, places, preferences and events are merged into one note per entity, whichever agent wrote them.
- Hybrid search over the whole vault: p95 under 50 ms measured from the desktop.
- REST and MCP (streamable HTTP) over the same core.

**Non-goals (for now)**
- Any web UI. Obsidian is the human view.
- Access from anywhere except the desktop PC (no phone, no Tailscale, no public URL).
- File uploads and attachments (images and PDFs in the vault are ignored by the indexer).
- A reranker on the live search path.
- Cloud services of any kind (HeyBrain was evaluated and rejected: hosted on AWS us-east-2, no local option, no Markdown storage).

**Anti-goals** (failure even if it technically works)
- The same fact stored twice in different places and disagreeing.
- An agent's write silently overwriting a human edit made in Obsidian.
- Any agent writing outside the vault folder, or any path escaping its folder.
- The hub reachable from anything other than the desktop.
- Agents editing vault files directly instead of through the hub.

## 3. Constraints

- **Laptop** (`kihurn@kihurn-hp`): Linux Mint 22.3, i5-1135G7, 16 GB RAM, no usable GPU, Python 3.12.3 system. Docker, Tailscale, ufw, git present. Syncthing, uv, sqlite3 CLI not installed. `sudo` needs the user's password: every sudo step is run by the user.
- **Network:** a direct Ethernet cable links desktop and laptop: desktop `10.10.10.1`, laptop `10.10.10.2` (`/30`, no gateway; set up 2026-11-29, ping < 1 ms). Both machines also use Wi-Fi (`192.168.100.0/24`) for internet and are on Tailscale.
- **The desktop is reachable from the internet through Tailscale Funnel.** The hub's ports must never be forwarded or funnelled through the desktop.
- **Contract:** `va-contracts` 0.1.0 in the Kira repo (`contracts/`, merged to Kira `master` at `f4aa145`) requires Python `>=3.11,<3.12`. The hub therefore runs on Python 3.11 (installed by uv), not the system 3.12.
- **Contract changes** go to Kira's project manager as a written proposal. The hub never works around the contract.
- **Git:** no AI attribution lines in commits or PRs. Pushing to `github.com/kihurn/V4ULT` is allowed without asking.
- The vault is new and empty.

## 4. Approaches considered

| Approach | Trade-off | Decision |
|---|---|---|
| **A. Own Python service**: FastAPI, SQLite FTS5 + sqlite-vec, fastembed (bge-small), watchdog, official MCP Python SDK | Most code to write, but every rule and gate is ours. Imports Kira's Pydantic contract directly. Kira and Otto are Python. Kira's M2 plan already specifies most of it. | **Chosen by the user** |
| B. Same design in TypeScript/Node | Keeps V4ULT's language, but Kira's Pydantic models must be mirrored by hand, and Node embedding tooling is weaker. Nothing else in the ecosystem stays TypeScript. | Rejected |
| C. Adopt an existing open-source Markdown + MCP memory tool and wrap Kira's contract around it | Least code at first, but its own layout, note format and write behaviour conflict with Kira's strict rules (layout, 5 s grace, changelog, RRF). Forks drift. | Rejected |
| Keep PocketBase | Its JS hooks can't practically run vector search or CPU embeddings; a database as source of truth contradicts the vault rule. | Rejected |
| HeyBrain (heybrain.io) | Hosted SaaS, US servers, no self-hosting, no Markdown files, $30+/month. Can't be LAN-only or meet 50 ms from the desktop. | Rejected |

## 5. Architecture

```
Desktop (10.10.10.1)                         Laptop (10.10.10.2)
  Kira  ── REST /v1 ──────────┐               ┌──────────── v4ult-hub (systemd) ─────────────┐
  Otto  ── REST /vault/v1 ────┼── cable ─────▶│ REST :8765        MCP :8766 (streamable HTTP) │
  other agents ── MCP ────────┘               │        └──────── HubCore ───────┘            │
  Obsidian ◀── Syncthing ─────────────────────│ parser · store · search · writer · indexer   │
                                              │ watcher (2 s debounce)                       │
                                              └── ~/vault (Markdown)   ~/.local/share/v4ult-hub│
                                                                         (index.sqlite, transcripts)
```

One core library (`HubCore`) with two thin front ends: REST and MCP. Both share one process.

## 6. Vault layout

```
vault/
  Assistant/                       # shared agent memory (path fixed by Kira's contract)
    Profile.md                     # short, always-loaded profile, shared by all agents
    Memory/
      People/ Places/ Preferences/ Events/   # one note per entity, facts merged
    Sessions/YYYY/MM/<session_id>.md          # Kira session summaries
    Lexicon.md                     # pronunciation + STT hint table
    Changelog.md                   # one line per change, naming the agent
  Notes/  Lists/  Tasks/  <any new category>/   # documents, any agent
```

**Two kinds of content:**
- **Facts** go through the memory operation (`upsert` / `replace` / `delete`) into entity notes under `Assistant/Memory/`. Both Kira and Otto use it. Facts are merged without duplicates, so corrections replace the old fact in one place. **Past events are facts**: they go to `Assistant/Memory/Events/<Event>.md`, never to a document folder, so there is only ever one version.
- **Documents** (notes, lists, tasks, event records, anything else) live in top-level category folders. Any agent can create, append to, or tick items in them.

`Assistant/` is shared memory for every agent, despite the name.

### 6.1 Note conventions

Entity notes and session notes follow Kira's spec 7.1 and M2 plan exactly:

```yaml
---
type: person | place | preference | event | session | profile
updated: 2026-11-29
sources: [voice-session/abc123, otto/2026-11-29T10:00]
---
# Mom
- Trip to Japan is nine days
- Likes [[Cheras]] food
```

Documents:

```yaml
---
type: list            # free-form category; equals the folder in lowercase singular by default
created: 2026-11-29
updated: 2026-11-29
source: otto
tags: [groceries]
due: 2026-12-01       # optional
date: 2026-11-20      # optional, for past events
---
# Groceries
- [ ] milk
- [x] eggs
```

- Lists and tasks are Markdown checkboxes, so the user can tick them in Obsidian.
- `type` for documents is any lowercase slug. The core types `person, place, preference, event, session, profile` are reserved for memory notes and are rejected for documents.

### 6.2 One note per entity

- An entity name resolves to an existing note in its folder by case-insensitive filename match (`mom` → `Mom.md`), so case variants never create a second file (and never collide on Windows through Syncthing).
- The hub also honours Obsidian's built-in `aliases:` frontmatter on entity notes: a write for `Mother` lands in `Mom.md` if `Mom.md` lists `Mother` as an alias. Aliases are maintained by the user in Obsidian; agents don't write them in this version.

### 6.3 Seeded files

At install the hub creates, if missing: `Assistant/Profile.md` (`type: profile`, `# Profile`, empty body), `Assistant/Lexicon.md` (empty table) and `Assistant/Changelog.md`. `GET /v1/profile` therefore always has a note to return.
- Notes the user writes by hand need no frontmatter. A note with no frontmatter and no headings indexes as one chunk with `type = None`.

## 7. Write path

Agents never write vault files. Every write goes through the hub, which:
- **writes atomically:** temp file in the same directory, then `os.replace`
- **appends one Changelog line per change:** `- <ISO8601> <op> <target>: <text> (source: <source>)`, where `source` names the agent (`voice-session/<id>`, `otto/...`)
- **defers** any change to a file a human changed less than **5.0 s** ago. Syncthing keeps the desktop's original mtime, so mtime alone is not enough. A file counts as recently human-edited if either its mtime **or** the time the watcher last saw a non-hub change to it is within 5 s. Deferred work is returned as `deferred` and retried every 5 s by a background loop
- **checks for a race:** the writer hashes the file when it reads it and again just before `os.replace`. If the content changed in between, the op is deferred instead of written
- **sanitizes names:** entity names, document titles and category names replace `/\:*?"<>|` with `-`, strip leading and trailing dots and spaces, cap at 100 chars, and are checked to resolve inside their folder
- **merges facts** with the comparison `casefold`, strip, strip trailing `.`
- **re-indexes** the changed file immediately

**Deletes are soft.** Deleting a document moves it to `vault/.trash/` (Obsidian's own trash folder, ignored by the indexer). Fact `delete` removes the fact line, as Kira's contract specifies.

## 8. Indexing and search

Exactly as Kira's M2 plan, Tasks 1–5:
- Chunk by heading. Each chunk keeps note path, heading path (`" > "`), frontmatter, type and outgoing links.
- Wiki links `[[X]]`, `[[X|alias]]`, `[[X#Heading]]` resolve to `X`. Embeds `![[...]]` are ignored.
- SQLite: FTS5 (`unicode61 remove_diacritics 2`) and sqlite-vec `vec0`. User text is always quoted per token, never passed as FTS syntax.
- Embeddings: fastembed `BAAI/bge-small-en-v1.5` (384-dim) on CPU. The model name is stored; a different configured model triggers a full re-index at startup.
- Search: 30 candidates each from FTS and vector, fused with RRF `k=60`, top `k`. Optional type filter. Optional one-hop link expansion adds each linked note's first chunk with `via_link=True` and `score = parent_score * 0.5`, at most `2 * k` hits.
- One search index covers the whole vault: memory, sessions and documents.

**Watcher:** watchdog, 2.0 s debounce. Ignores `.syncthing.*`, `~syncthing~*`, `*.sync-conflict-*`, `.obsidian/**`, `.trash/**`, `.stversions/**` (Syncthing file versions) and all non-`.md` files. Renames are delete-old plus index-new. A full mtime sync runs at startup. The watcher records the arrival time of every non-hub change (used by the 5 s grace).

**Sync conflicts are surfaced, not hidden.** `*.sync-conflict-*.md` files are not indexed, but the watcher tracks them: each new one adds a Changelog line (`conflict <path>`), and while any exist `GET /v1/health` reports `status: "degraded"`. The user resolves them in Obsidian.

## 9. Interfaces

### 9.1 Kira contract — REST `/v1` (exact)

Routes, request and response bodies exactly as `va_contracts.hub.ENDPOINTS` and models, imported from the package, never redefined:

`POST /v1/search` · `GET /v1/notes/{note_path}` · `GET /v1/profile` · `GET /v1/lexicon` · `POST /v1/lexicon` · `POST /v1/memory` · `POST /v1/sessions` · `GET /v1/health`

Behaviour as M2 Tasks 6–8 (session ingest: note under `Assistant/Sessions/YYYY/MM/`, raw JSON transcript in the data dir outside the vault, facts through the memory writer, new terms into `Lexicon.md`, idempotent per `session_id`).

### 9.2 General API — REST `/vault/v1` (V4ULT's own)

For Otto and other agents. Outside Kira's `/v1` set, so the Kira contract is untouched. Pydantic models live in the hub package.

| Route | Does |
|---|---|
| `POST /vault/v1/search` | Same core search; `types` is any list of strings, plus optional `folder` |
| `GET /vault/v1/documents?folder=&type=&since=&until=&limit=` | List notes in any folder, including `Assistant/Memory/Events` (path, title, type, dates), newest first |
| `GET /vault/v1/documents/{path}` | Read any note (frontmatter, body, parsed checklist items) |
| `POST /vault/v1/documents` | Create: `folder`, `title`, `type?`, `body`, `frontmatter?`, `source`. Returns the path. An existing title in that folder → 409 |
| `POST /vault/v1/documents/{path}/append` | Append text or checklist items (`- [ ] x`); skips an item already present (same normalization as facts) |
| `POST /vault/v1/documents/{path}/check` | Tick or untick a checklist item by its text |
| `DELETE /vault/v1/documents/{path}` | Soft delete to `.trash/` |

Facts from any agent use the contract's `POST /v1/memory` with their own `source`.
Reading works anywhere in the vault. Writing documents under `Assistant/` is refused (403): that area changes only through memory, lexicon and session operations.

### 9.3 MCP (streamable HTTP, port 8766)

Same `HubCore`. Tools:
- From M2 Task 9: `search_notes`, `get_note`, `get_profile`, `write_memory`
- General: `list_documents`, `read_document`, `create_document`, `append_to_document`, `check_item`, `delete_document`

Tool results are compact: hits return heading, text and path only, no full notes, to keep agent token use low.

### 9.4 Auth and access

- Every route except `GET /v1/health` requires `Authorization: Bearer <token>` and returns 401 otherwise. MCP requires the same token.
- One shared token, generated on the laptop at install (`secrets.token_urlsafe(32)`), stored in the service's environment file readable only by the service user. Agents on the desktop copy it into their own `.env` over SSH.
- **Network:** the service binds `0.0.0.0` (so it starts even if the cable is unplugged at boot). Access is limited twice:
  1. ufw allows ports 8765/8766 (and the benchmark port 8775) only from `10.10.10.1`. **Order matters, so SSH is never locked out:** check `ufw status` first; allow SSH (22) from `10.10.10.1`, `192.168.100.0/24` and the Tailscale range `100.64.0.0/10`; add the hub rules; only then `ufw enable` with default-deny incoming.
  2. An app-level allowlist (`allowed_clients`, default `10.10.10.1`, `127.0.0.1`) rejects any other client address with 403, independent of the firewall.
- Ports are never added to Tailscale Funnel or serve, or forwarded by the desktop.

## 10. Deployment

- Repo: this repo, `github.com/kihurn/V4ULT`. The hub lives in `hub/` (Python package `v4ult_hub`, console script `v4ult-hub`), managed with uv, Python 3.11.
- `va-contracts` is a uv git dependency on `kihurn/Kira` pinned to a commit (`#subdirectory=contracts`). The laptop reads it with a read-only GitHub deploy key on the Kira repo (user creates it).
- Laptop paths: vault `~/vault`, data `~/.local/share/v4ult-hub/` (`index.sqlite`, `transcripts/`), code `~/v4ult`.
- systemd system unit `v4ult-hub.service`: `User=kihurn`, `Restart=always`, `EnvironmentFile=/etc/v4ult-hub.env` (mode 600, owned by kihurn). Installed by the user with sudo.
- **Test and benchmark instance:** a second, temporary `v4ult-hub` process with its own vault and data dirs under `/tmp/v4ult-bench/` on port **8775**. The 2,000-note synthetic vault and the contract test's writes go there, never into `~/vault` (which Syncthing would copy to the desktop). The real service keeps running.
- Syncthing on the laptop and desktop syncs `~/vault` ↔ a new desktop folder outside OneDrive (default `C:\Users\User\Vault`). Syncthing's own ignore list also excludes `.obsidian/workspace*`. Installed by the user.

## 11. Retiring the old V4ULT

- The current React app and PocketBase backend are removed from `main` once the hub ships. The last app release stays in git history, tagged `v1.2.3` before removal.
- A one-time import script reads a PocketBase JSON export (`tasks`, `notes`, `items`) and writes it through the general API: tasks → `Tasks/`, notes → `Notes/`, items by kind (`checklist` → `Lists/`, `link`/`information`/`other` → `Notes/`, `event` → memory facts in `Assistant/Memory/Events/` via `POST /v1/memory`, with the date as a fact line). It never reads PocketBase with the user's password. The user makes the export.
- Shutting down the live PocketBase and the `v4ult.kihurn.me` Cloudflare tunnel is the user's step, after the import is checked.

## 12. Gates (definition of done)

- **Preflight, before any builder starts:** on the laptop, uv's Python 3.11 can `enable_load_extension(True)` and load sqlite-vec. If not, stop and choose another interpreter with the user.
- All tests green and ruff clean, shown as command output. **The authoritative run is on the laptop (Linux)** over SSH; Windows runs on the desktop are only for convenience.
- **Contract test:** an automated test that runs every `/v1` route against a running app (by default the bench instance on 8775, never the real vault) and validates each response body with the `va_contracts` models (`model_validate`), plus 401 without a token on every route except health. Kira can run it with `--url` and `--token`.
- **M2 review-focus cases**, all tested: plain note as one chunk; wiki-link forms; deleted or renamed file gone after debounce; case and period dedupe; unsafe entity names sanitized.
- **Access:** a request from any address other than `10.10.10.1` gets no response or 403 (tested in-app; checked by hand from the Wi-Fi address).
- **Latency:** `POST /v1/search` p95 < 50 ms on a 2,000-note synthetic vault, measured from the desktop to `10.10.10.2`, printed as p50/p95/p99.
- **Final report** for Kira's project manager: repo and tag, base URL and ports, how to get the token, contract-test result, benchmark numbers.

## 13. Build process

The V4ULT session is project manager. Modules go to builder sessions (cheaper model) on separate branches; no two builders touch the same files. Each builder's diff is reviewed by a separate Opus reviewer session before merge. If parallel sessions are unavailable, tasks run one after another. Order:
1. Core: parser, embedders, store, search, indexer and watcher, memory writer, lexicon and sessions.
2. Documents writer and general API, REST `/v1`, MCP, contract test.
3. Deploy, benchmark from the desktop, import, retire the old app.

## 14. Calls made by Claude (user may override)

- The hub lives in the V4ULT repo; the old app is removed after the hub ships.
- General API under `/vault/v1`; documents in top-level category folders; past events only as memory facts.
- 5 s grace uses mtime **or** watcher arrival time, plus a hash check before replace; sync-conflict files surface in Changelog and health.
- Case-insensitive entity matching plus Obsidian `aliases:`; agents don't write aliases yet.
- Profile, Lexicon and Changelog seeded at install.
- Separate bench/test instance on port 8775 with its own `/tmp` vault.
- Laptop test run is authoritative.
- Soft deletes to `.trash/`.
- Bind `0.0.0.0` plus firewall plus app allowlist, instead of binding to the cable address.
- Python 3.11 via uv (forced by the contract's `<3.12`).
- Contract pulled as a pinned git dependency with a read-only deploy key.
- Paths: `~/vault`, `~/.local/share/v4ult-hub/`, desktop `C:\Users\User\Vault`.

## 15. Left to the builder

- Exact Pydantic shapes of the `/vault/v1` models, consistent with 9.2.
- Synthetic vault generator details for the benchmark.
- How the background retry loop and watcher threads are supervised inside the process.
- Whether fastembed's model cache lives in the data dir.
