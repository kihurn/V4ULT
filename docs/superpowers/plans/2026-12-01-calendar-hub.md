# iCloud Calendar (hub, Module 8) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (native, this session). TDD: write the test, see it fail, implement, see it pass.

**Goal:** The hub syncs iCloud calendars read-only, serves them to the dashboard and agents, and nags deadlines by push.

**Architecture:** One module, `v4ult_hub/calendar.py`. A thin fetch callable returns raw ICS per calendar; everything else (expansion, storage, rules, nags) is plain code tested with ICS fixtures. `HubCore` owns the `ICloudCalendar`; the dashboard, `/vault/v1`, MCP and the push scheduler read it from there.

**Tech Stack:** `caldav==3.7.0` over `requests` (niquests excluded by a uv override), `recurring-ical-events`, `icalendar`, SQLite.

**Spec:** `docs/superpowers/specs/2026-12-01-cleanup-push-ollama-design.md`, Module 8 + 9.

## Global Constraints

- Read-only: only GET, OPTIONS, PROPFIND and REPORT reach iCloud, and only over https to `*.icloud.com`.
- Credentials: `V4ULT_HUB_ICLOUD_USER`, `V4ULT_HUB_ICLOUD_APP_PASSWORD` (both `SecretStr`). Never logged or returned. Logs hold exception type names only; API errors are fixed strings.
- Sync every 15 minutes, window 30 days back to 90 days ahead.
- Zone Asia/Kuala_Lumpur (fixed +08:00, as in `push.py`).
- No credentials: `error: "not configured"`, no state file, hub unaffected.
- Do not touch `web/`.

## Decisions (calls where the spec is silent)

- State in `<data_dir>/calendar.sqlite`, not `index.sqlite`: that one is deleted to rebuild, while overrides and completions cannot be rebuilt.
- `key`: 32 hex characters of SHA-256 over uid and occurrence start. A moved occurrence gets a new key.
- API times: timed `YYYY-MM-DDTHH:MM:SS+08:00`; all-day `YYYY-MM-DD` with `end` exclusive. Floating times are Kuala Lumpur.
- Nag reference time: a timed item's start; an all-day item's midnight after its last day.
- Nag slots: D-24h, then every 2 h from D-12h to D+72h. Only the latest slot due is sent. A slot in 23:00-08:00 moves to 08:00; past D+72h it is dropped.
- Quiet hours apply to nags only. An `event` push (30 min before) goes at any hour, never after the start.
- `nag` = category is deadline or urgent, and notify is on.
- Dedupe: `Push.send_once(sent, key, at, payload)`, extracted from `tick`; `Push.sources` are extra `now -> (at, name, payload)` callables.
- A calendar that cannot be read keeps its old rows and the sync reports an error. No calendar at all is an error and changes nothing.
- Disabled: `GET` answers 200 with `error`; `PATCH` and `POST sync` answer 503.

## Review Focus

- Wrong app password: `error` says so, old events stay, nothing quotes the password (Task 2).
- One calendar or one event unreadable: the others still sync, old rows are kept, the error shows (Task 2).
- Hub restart or first sync with overdue deadlines: one push each, no burst (Task 3).
- An event deleted in iCloud disappears; its override and completion do no harm (Task 2).
- A credential never travels to a non-iCloud host or follows a redirect (Task 4).

## Tasks

### Task 1: expansion and rules

**Files:** create `hub/src/v4ult_hub/calendar.py`, `hub/tests/test_calendar.py`.

**Produces:** `category_of(title: str, calendar: str) -> str`; `occurrences(ics: str, start: datetime, end: datetime) -> list[Occurrence]` (`uid, start: date | datetime, end, title, location`).

- [ ] Tests: rule table including order and whole words; recurring with moved and excluded instances; all-day; UTC, TZID and floating to Kuala Lumpur; cancelled skipped. Red, implement, green, commit.

### Task 2: sync, storage, overrides

**Produces:** `Found(id: str, name: str, objects: list[str] | None)`; `ICloudCalendar(db_path, fetch: Callable[[datetime, datetime], list[Found]] | None, clock)`; `.enabled`, `.sync()`, `.listing(start, end, category) -> dict`, `.change(key, category=None, notify=None, completed=None) -> dict | None`.

- [ ] Tests: persisted across instances; re-sync drops deleted events and keeps overrides and completion; override by uid, completion by occurrence; sign-in and other failures set a fixed `error` and keep rows; partial failure; disabled writes no file. Red, implement, green, commit.

### Task 3: nags

**Files:** also modify `hub/src/v4ult_hub/push.py`.

**Produces:** `.due(now: float) -> Iterator[tuple[float, str, dict]]`; payload `{title, path: "", remind, due, tag: "calendar:<key>", calendar_key}`.

- [ ] Tests through `Push.tick` with a fake sender: one day before; 2-hourly; quiet hours and a single 08:00 catch-up; 3-day cap; completion and notify off stop it; event and holiday timing; a restart sends one; existing push tests unchanged. Red, implement, green, commit.

### Task 4: iCloud client, routes, MCP, wiring, docs

**Files:** modify `config.py`, `core.py`, `server.py`, `dashboard_api.py`, `vault_api.py`, `mcp_server.py`, `README.md`, `deploy/v4ult-hub.env.example`; tests `test_calendar_api.py`, `test_mcp.py`.

**Produces:** `icloud_fetch(user: str, password: str) -> Fetch`; `ICloudCalendar.from_settings(settings)`; `.run(stop)`, `.wake()`; `router(calendar)`; `GET /vault/v1/calendar`; MCP `calendar_events(start, end, category?)`.

- [ ] Tests: the real `caldav` client against a fake HTTP session (discovery, partition host, VEVENT calendars only, 401, foreign host refused); routes; MCP; the server starts and stops the sync thread. Red, implement, green.
- [ ] `uv run pytest -m "not slow"`, `uv run ruff check .`, `uv run ruff format --check .`; commit.
