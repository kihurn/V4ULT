# Upkeep Layer Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep the vault's memory clean without the user tending it: agents propose and the user approves, the day's work arrives as an inbox note each night, and a regular check-up flags duplicate and conflicting facts. Heavy model work runs on the desktop GPU when it is on.

**Architecture:** There are four phases, and each ships on its own.
- **A.** Organise gets its own Ollama URL and GPU setting, pointed at the desktop over the 10.10.10.0/30 link. If the desktop is off, Organise falls back to rules.
- **B.** A hub-side inbox stages `write_memory` operations from agents. The dashboard accepts or rejects them, and an accepted one goes through the existing `MemoryWriter`.
- **C.** A desktop scheduled job summarises the day's commits into an `Inbox/` note through a new MCP tool.
- **D.** The existing nightly Cleanup check gains duplicate-fact and inbox-waiting items. A model pass marks conflicting facts.

**Tech Stack:** Python 3.11, FastAPI, the MCP SDK, pydantic-settings, Ollama HTTP, React + vitest, Windows Task Scheduler, and the `claude -p` CLI.

**Design:** The design is agreed in chat on 2026-12-07 and summarised in §Design below. No separate spec exists.

## Design

- **Single writer.** The inbox follows Tina Huang's "Pi Brain" `inbox/` rule, adapted for V4ULT.
  - Agents no longer edit People, Places, Preferences, Events or Profile facts directly. Their `write_memory` calls are staged, and only the user's Accept applies them.
  - `create_document`, `append_to_document`, `check_item` and `delete_document` stay direct. Create refuses existing titles. Append only adds at the end. Delete moves the note to trash, so it can be recovered.
- **Where the work runs.**
  - The laptop hub stays the always-on store, search, MCP, calendar and push.
  - Organise and the conflict check use the desktop GPU (RTX 4070 SUPER, 12 GB) at `http://10.10.10.1:11434`.
  - Clean up stays on the laptop's `format_model`.
  - The user lifted the earlier "never on the desktop GPU" rule for these jobs on 2026-12-07.
- **Model.** The model comes from the 2026-12-07 GPU eval of gemma4-12b-otto, gemma4-hybridagent, qwen3-vl:8b-instruct and gemma3:12b.
  - The winner goes into `/etc/v4ult-hub.env`.
  - Code takes the model only from settings.
- **Nightly summary.** Only commit subjects and changed file names from the user's repos go to `claude -p`. Chat transcripts are not sent, and nothing from other providers' histories is used.
- **Check-up.** It only flags problems; it never rewrites a note. A duplicate-fact fix deletes exactly one line by splicing it out. Conflicts carry no automatic fix.

## Global Constraints

- Never re-serialise a note. Fixes splice the original string, and every byte they do not name stays.
- No new Python or npm dependencies.
- Never expose ports 8765, 8766, 8775 or 8776 beyond their current binding, and never use Tailscale Funnel.
- Desktop Ollama port 11434 accepts only from `10.10.10.2` and loopback.
- Commits carry no attribution trailers and no mention of AI tools.
- Hub checks: `cd hub && uv run pytest -m "not slow"` and `uv run ruff check`.
- Web checks: `cd web && npm run lint && npm test && npm run build`.

## Review Focus

1. **Desktop asleep or off mid-Organise.** The request must reach the rules fallback within the 3 s connect timeout and must not hang until the 170 s budget runs out. Task 1 test: `test_organiser_uses_its_own_url`. Task 2 manual check.
2. **The same fact staged twice** (an agent retries). The inbox shows it once. Task 3 test: `test_staging_the_same_op_twice_keeps_one`.
3. **Accept after the user hand-edited the entity note.** `MemoryWriter` decides; the inbox reports its status and drops the entry only when the write was applied or skipped. Task 3 test: `test_accept_keeps_a_deferred_op`.
4. **A fact holding `[[links]]` or Markdown** shows as plain text in the dashboard and is applied unchanged. Task 5 test: `shows a staged fact as text`.
5. **Ollama bound to `0.0.0.0` with Wi-Fi up** must not be reachable from Wi-Fi. Task 2 check: the firewall rule scope.

---

## Phase A: Organise on the desktop GPU

### Task 1: Organise URL and GPU settings

**Files:**
- Modify: `hub/src/v4ult_hub/config.py:36-41`
- Modify: `hub/src/v4ult_hub/dashboard_api.py:82-86`
- Modify: `hub/scripts/organise_eval.py` (the uncommitted `--num-gpu` option, already written)
- Modify: `hub/README.md` (Organise settings)
- Test: `hub/tests/test_dashboard_api.py`

**Interfaces:**
- Produces:
  - `HubSettings.organise_url: str = ""`. Empty means `format_url`.
  - `HubSettings.organise_num_gpu: int | None = None`. None means `format_num_gpu`.
  - A separate organiser `Labeller` whenever the URL, model or GPU setting differs from the Clean up one.

- [ ] **Step 1: Write the failing test**

```python
def test_organiser_uses_its_own_url(make_settings):
    s = make_settings(organise_url="http://10.10.10.1:11434", organise_model="m", organise_num_gpu=99)
    labeller = organiser_for(s)
    assert (labeller._url, labeller.model, labeller._num_gpu) == ("http://10.10.10.1:11434/api/chat", "m", 99)

def test_organiser_defaults_to_clean_up_labeller(make_settings):
    s = make_settings()
    assert organiser_for(s) is None  # None: share the Clean up labeller
```

Adjust the `_url` assertion to however `Labeller` stores its endpoint (`labels.py:99-112`).

- [ ] **Step 2: Run it and see it fail**

Run: `cd hub && uv run pytest tests/test_dashboard_api.py -k organiser -v`
Expected: FAIL. `organiser_for` is not defined.

- [ ] **Step 3: Implement**
  - Add `organiser_for(settings) -> Labeller | None` to `dashboard_api.py`. It returns None when URL, model and GPU all resolve to the Clean up values.
  - Use it in place of the inline `if` at lines 83-86.
  - Add the two settings with one-line comments.
  - Document them in README, with the desktop example `V4ULT_HUB_ORGANISE_URL=http://10.10.10.1:11434`.

- [ ] **Step 4: Run hub checks.** Expected: all pass, ruff clean.

- [ ] **Step 5: Commit**

```bash
git add hub/src/v4ult_hub/config.py hub/src/v4ult_hub/dashboard_api.py hub/scripts/organise_eval.py hub/README.md hub/tests/test_dashboard_api.py
git commit -m "feat(hub): Organise can use its own Ollama and GPU, such as the desktop's"
```

### Task 2: Point the laptop hub at the desktop (operations, no code)

The user approves each system change before it is made. The hub restart needs the user's sudo.

- [ ] **Step 1: Inspect the desktop firewall.**
  - Run: `Get-NetFirewallApplicationFilter | Where-Object Program -like '*ollama*' | Get-NetFirewallRule | Select DisplayName,Enabled,Action,Profile`.
  - Any enabled Allow rule for `ollama.exe` with remote address `Any` must be disabled first.
- [ ] **Step 2: Bind Ollama to all interfaces.**
  - Set user env `OLLAMA_HOST=0.0.0.0:11434`, then restart the Ollama app.
  - Loopback users (Otto) keep working on `127.0.0.1`.
- [ ] **Step 3: Add the firewall rule.** `New-NetFirewallRule -DisplayName "Ollama from laptop" -Direction Inbound -Protocol TCP -LocalPort 11434 -RemoteAddress 10.10.10.2 -Action Allow`
- [ ] **Step 4: Verify reachability.**
  - From the laptop: `curl -s http://10.10.10.1:11434/api/tags` lists the models.
  - From any other device on Wi-Fi the same URL must time out.
- [ ] **Step 5: Update the laptop env.**
  - In `/etc/v4ult-hub.env`, replace the three `ORGANISE_` testing lines with:
    - `ORGANISE_MODE=plan`
    - `ORGANISE_URL=http://10.10.10.1:11434`
    - `ORGANISE_MODEL=<eval winner>`
    - `ORGANISE_NUM_GPU=99`
    - `ORGANISE_BUDGET_S=60`
  - Then the user runs `sudo systemctl restart v4ult-hub`.
- [ ] **Step 6: Check in the dashboard.**
  - Organise a real note: the preview arrives in under 10 s.
  - Quit Ollama on the desktop and Organise again: the result says it used the rules within about 5 s.

---

## Phase B: Inbox, a single writer for memory

### Task 3: Staged memory store

**Files:**
- Create: `hub/src/v4ult_hub/inbox.py`
- Test: `hub/tests/test_inbox.py`

**Interfaces:**
- Consumes: `MemoryWriter.apply(ops: list[MemoryOp]) -> WriteMemoryResponse` (`writer.py:284`).
- Produces:
  - `class Staged(BaseModel)`, with fields:
    - `id: str`, the first 16 hex characters of the sha256 of `op.model_dump_json()` without `source`;
    - `received_at: str`, ISO 8601 with offset;
    - `op: MemoryOp`.
  - `class Inbox`:
    - `__init__(self, path: Path, writer: MemoryWriter, clock=time.time)`. The path is `data_dir/inbox.json`.
    - `stage(ops: list[MemoryOp]) -> list[str]` returns the ids.
    - `pending() -> list[Staged]`, oldest first.
    - `accept(ids: list[str]) -> list[Result]`. It reuses `cleanup.Result`, with status `applied`, `stale` (unknown id) or `failed`.
    - `reject(ids: list[str]) -> None`.
  - Writes go to a temp file followed by `os.replace`, under one `threading.Lock`.

- [ ] **Step 1: Write the failing tests**

```python
def test_stage_then_pending(inbox, op):          # op: upsert person "Alex" fact "likes tea" source "claude-code"
    (sid,) = inbox.stage([op])
    assert [s.id for s in inbox.pending()] == [sid]

def test_staging_the_same_op_twice_keeps_one(inbox, op):
    inbox.stage([op]); inbox.stage([op.model_copy(update={"source": "codex"})])
    assert len(inbox.pending()) == 1

def test_accept_applies_through_the_writer(inbox, op, writer):
    (sid,) = inbox.stage([op])
    assert [r.status for r in inbox.accept([sid])] == ["applied"]
    assert writer.applied == [[op]] and inbox.pending() == []

def test_accept_keeps_a_deferred_op(inbox, op, writer):
    writer.next_status = "deferred"              # what MemoryWriter reports when the note is busy
    (sid,) = inbox.stage([op])
    assert inbox.accept([sid])[0].status == "failed" and len(inbox.pending()) == 1

def test_reject_and_unknown_ids(inbox, op):
    (sid,) = inbox.stage([op]); inbox.reject([sid])
    assert inbox.pending() == [] and inbox.accept([sid])[0].status == "stale"

def test_survives_restart(tmp_path, op, writer):
    Inbox(tmp_path / "inbox.json", writer).stage([op])
    assert len(Inbox(tmp_path / "inbox.json", writer).pending()) == 1
```

The `writer` fixture is a fake with `apply()` recording ops. It returns a `WriteMemoryResponse` whose per-op status comes from `next_status`. Before writing the fake, check the real response shape in `va_contracts.hub.WriteMemoryResponse`.

- [ ] **Step 2: Run them and see them fail.** `uv run pytest tests/test_inbox.py -v`. Expected: ImportError.
- [ ] **Step 3: Implement `inbox.py`** with the interface above. Map `WriteMemoryResponse` per-op statuses as follows: written or unchanged becomes `applied` and the entry is dropped; anything else becomes `failed` and the entry is kept.
- [ ] **Step 4: Run the hub checks.** Expected: pass.
- [ ] **Step 5: Commit.** `git commit -m "feat(hub): an inbox that holds agents' memory writes until the user accepts them"`

### Task 4: MCP routes memory writes to the inbox, plus `add_to_inbox`

**Files:**
- Modify: `hub/src/v4ult_hub/config.py` (`agent_inbox: bool = True`)
- Modify: `hub/src/v4ult_hub/core.py` (build `Inbox` next to `MemoryWriter`, at line 86)
- Modify: `hub/src/v4ult_hub/mcp_server.py:159-162` and a new tool
- Modify: `hub/README.md` (MCP tools)
- Test: `hub/tests/test_mcp.py`

**Interfaces:**
- Consumes: `Inbox.stage` from Task 3, and `documents.create(DocumentCreate)`.
- Produces:
  - When `agent_inbox` is on, `write_memory(ops)` returns `{"staged": [ids], "note": "Waiting for the user to accept in the dashboard."}`.
  - `add_to_inbox(title: str, text: str, source: str) -> dict` creates `Inbox/<YYYY-MM-DD> <title>.md` through `documents.create`, with `type="inbox"`, `body=text` and `source`. An existing title gets ` 2`, ` 3` and so on, retried on `FileExistsError` up to 9 times.
  - `core.inbox: Inbox`.

- [ ] **Step 1: Write the failing tests**
  - `test_write_memory_is_staged`: call the tool. The entity note does not exist and `core.inbox.pending()` has 1 entry.
  - `test_write_memory_direct_when_inbox_off`: settings `agent_inbox=False`. The old behaviour is unchanged.
  - `test_add_to_inbox_creates_a_dated_note`: the frozen clock is 2026-12-07. Result path `Inbox/2026-12-07 Day.md` and the body is the given text.
  - `test_add_to_inbox_same_title_twice`: second path `Inbox/2026-12-07 Day 2.md`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** The tool docstrings tell agents that memory goes to the inbox and that `add_to_inbox` is for anything they learned that does not fit one fact.
- [ ] **Step 4: Run the hub checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(hub): agents' memory writes wait in the inbox; add_to_inbox files a dated note"`

### Task 5: Inbox in the dashboard

**Files:**
- Modify: `hub/src/v4ult_hub/dashboard_api.py` (include the router)
- Modify: `hub/src/v4ult_hub/inbox.py` (`inbox_router(inbox, route_class) -> APIRouter`, prefix `/inbox`)
- Modify: `web/src/lib/api.ts` (next to `getCleanup`, line 119)
- Modify: `web/src/features/cleanup/Cleanup.tsx`
- Modify: `web/src/styles/screens.css` only if the existing Cleanup row styles do not fit
- Test: `hub/tests/test_inbox.py` (routes), and `web/src/features/cleanup/Cleanup.dom.test.ts`

**Interfaces:**
- Routes:
  - `GET /app/v1/inbox` returns `{"items": [Staged]}`.
  - `POST /app/v1/inbox/accept {ids}` returns `{"results": [Result]}`.
  - `POST /app/v1/inbox/reject {ids}` returns 204.
- Web functions:
  - `getInbox(): Promise<Staged[]>`
  - `acceptInbox(ids: string[]): Promise<CleanupResult[]>`
  - `rejectInbox(ids: string[]): Promise<void>`

- [ ] **Step 1: Write the failing tests**
  - Hub: `test_inbox_routes`, which runs stage, GET, accept and GET-empty in turn, and rejects an unknown id with 204.
  - Web: `shows a staged fact as text`. The fact `likes [[Tea]]` renders literally, as "Alex · person: likes [[Tea]] · from claude-code".
  - Web: `accept removes the row`.
  - Web: `reject removes the row`.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
  - Add a "From your assistants" group at the top of Cleanup, shown only when there are items.
  - Each row has Accept and Reject buttons using the existing Cleanup button classes.
  - Add an "Accept all" action.
  - Fetch on screen open, like the Cleanup report.
  - Keep to the AGENTS.md design rules (graphite widgets, short entrances).
- [ ] **Step 4: Run the hub and web checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(web): accept or reject what agents want to remember, in Cleanup"`

---

## Phase C: Nightly day summary

### Task 6: Desktop job that files the day into the inbox

**Files:**
- Create: `tools/day-summary/run.ps1`
- Create: `tools/day-summary/prompt.md`
- Create: `tools/day-summary/README.md` (setup: MCP config, the token location, and the `schtasks` line)

**Interfaces:**
- Consumes: the MCP tool `add_to_inbox` from Task 4, reached at `http://10.10.10.2:8766` with the hub's MCP token. The token is read from a file outside the repo, `%USERPROFILE%\.v4ult\mcp.json`, and never committed.

- [ ] **Step 1: Write `run.ps1`.**
  - For each repo in `$Repos`, which defaults to every git repo directly under `D:\Projects`, collect `git log --since=midnight --author=<git user.name> --name-only --format="%h %s"`.
  - If all are empty, exit 0 without calling anything.
  - Otherwise pipe the collected text into `claude -p (Get-Content prompt.md -Raw) --mcp-config $env:USERPROFILE\.v4ult\mcp.json --allowedTools mcp__v4ult__add_to_inbox`.
  - Log to `%LOCALAPPDATA%\v4ult\day-summary.log`.
- [ ] **Step 2: Write `prompt.md`.**
  - The output is one note, titled "Day summary", containing:
    - what was built, per repo;
    - decisions;
    - open threads.
  - Write in plain sentences, under 200 words, and quote no code.
  - Call `add_to_inbox` exactly once, with source `day-summary`.
- [ ] **Step 3: Run it by hand.** `pwsh tools/day-summary/run.ps1`. Expected: `Inbox/2026-12-07 Day summary.md` appears in the vault, and the log has one line.
- [ ] **Step 4: Register the task** after the user approves: `schtasks /Create /TN "V4ULT day summary" /SC DAILY /ST 22:00 /TR "pwsh -NoProfile -File D:\Projects\V4ULT\tools\day-summary\run.ps1"`. Then turn on "Run task as soon as possible after a scheduled start is missed" in Task Scheduler. `schtasks` cannot set it.
- [ ] **Step 5: Commit.** `git commit -m "feat(tools): nightly day summary from the day's commits, filed in the inbox"`

---

## Phase D: Check-up

### Task 7: Duplicate facts and waiting inbox items in Cleanup

**Files:**
- Modify: `hub/src/v4ult_hub/cleanup.py`
  - `Kind` at line 41: add `"duplicate_fact"` and `"inbox_waiting"`.
  - `check_note` at line 231.
  - The run that builds the report.
- Modify: `web/src/features/cleanup/Cleanup.tsx` (labels for the two kinds)
- Test: `hub/tests/test_cleanup.py`

**Interfaces:**
- Consumes:
  - `writer.normalize_fact(fact: str) -> str` (`writer.py:72`)
  - `writer._FOLDERS` values and `_PROFILE`
  - `Inbox.pending()` from Task 3
- Produces:
  - In People/, Places/, Preferences/, Events/ and `Assistant/Profile.md`, a bullet whose normalised fact equals an earlier bullet's in the same note becomes one `duplicate_fact` item. The item is fixable; the fix splices out exactly that line and its line ending.
  - `inbox_waiting` is one item when any staged op or any `Inbox/*.md` note is older than 7 days. It is not fixable, and its detail is the count.

- [ ] **Step 1: Write the failing tests**
  - `test_duplicate_fact_found_and_fixed`: the text is `"---\ntype: person\n---\n- likes tea\n- Likes  tea\n- runs\n"`. Expect one item, and the fixed text equals the input with exactly the line `- Likes  tea\n` removed.
  - `test_duplicate_fact_keeps_crlf`: the same test with `\r\n`. The fix removes `- Likes  tea\r\n` only.
  - `test_duplicates_outside_entity_folders_ignored`: the same text in `Notes/x.md` gives no item.
  - `test_inbox_waiting`: staged at `clock - 8 days` gives one item; at `clock - 6 days` none.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.** Bullets inside fences are skipped by reusing `_fenced` (line 169). The id detail is the normalised fact, not a line number, following the `Item.detail` comment.
- [ ] **Step 4: Run the hub and web checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(hub): Cleanup finds repeated facts and inbox items left waiting"`

### Task 8: Conflicting facts, a weekly model pass

**Files:**
- Create: `hub/src/v4ult_hub/conflicts.py`
- Modify: `hub/src/v4ult_hub/cleanup.py` (`Kind` gets `"fact_conflict"`; the run calls `conflicts.find` on Sundays)
- Modify: `hub/src/v4ult_hub/server.py` / `core.py` (pass the organiser `Labeller` from Task 1 into `Cleanup`)
- Modify: `web/src/features/cleanup/Cleanup.tsx` (label)
- Test: `hub/tests/test_conflicts.py`

**Interfaces:**
- Consumes: `Labeller.ask_json(system, user, schema, *, num_ctx, num_predict, deadline) -> dict | None` (`labels.py:121`). Check the exact signature there before use.
- Produces:
  - `find(labeller, notes: dict[str, list[str]], cache: Path) -> list[tuple[str, str, str]]`. The input maps a path to its facts. It returns (path, fact_a, fact_b) for every pair the model calls contradictory.
  - The JSON schema is `{"pairs": [[int, int]]}`, with indices into the numbered facts.
  - Results are cached per (model, sha256 of the facts), so unchanged notes are never asked again.
  - Each pair becomes one `fact_conflict` item. It is not fixable, and its detail is `"<fact_a> / <fact_b>"`.

- [ ] **Step 1: Write the failing tests** (fake labeller)
  - `test_conflict_pair_reported`: the facts are `["lives in Penang", "lives in Kuala Lumpur", "likes tea"]` and the fake returns `{"pairs": [[0, 1]]}`. Expect one tuple, with the facts in the order given.
  - `test_out_of_range_and_self_pairs_dropped`: the fake returns `[[0, 0], [1, 9]]`, giving `[]`.
  - `test_model_unavailable_gives_nothing`: the fake returns None, giving `[]` and no exception.
  - `test_unchanged_note_not_asked_twice`: run twice and expect one fake call.
  - `test_notes_with_one_fact_skipped`: expect zero calls.
- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
  - System prompt: "Here are facts about one person, place or thing. List pairs that cannot both be true now. Different times are not a conflict when the facts say so."
  - Use `num_ctx 4096`, `num_predict 256`, and a deadline of 20 s per note.
  - Cap the pass at 300 s in total; the remaining notes go to next week.
- [ ] **Step 4: Run the hub and web checks.**
- [ ] **Step 5: Commit.** `git commit -m "feat(hub): weekly check marks facts that contradict each other"`

---

After all tasks: run `graphify update .` if graphify is on PATH. Deploy as in earlier rounds: push after approval, pull and build on the laptop, then the user restarts the hub.
