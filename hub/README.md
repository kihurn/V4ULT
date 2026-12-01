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
Assistant/Profile.md
Assistant/Memory/{People,Places,Preferences,Events}/<Entity>.md
Assistant/Sessions/YYYY/MM/<session_id>.md
Assistant/Lexicon.md
Assistant/Changelog.md
Notes/  Lists/  Tasks/  (and any other top-level category folder)
.trash/                 (deleted documents)
```

Documents cannot be created under `Assistant/`. A write to a file a person changed in the last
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
subscribed devices and sent reminders) cannot be rebuilt.

## Links

- Search with `expand_links` also brings in the notes the hits link to, then the notes that
  link to the hits, marked `via_link`, up to `2 * k` hits.
- `related_notes` (MCP) and `GET /vault/v1/related?path=...` list one note's links, backlinks
  and links that name no note.
- When the memory writer adds or replaces a fact under `Assistant/`, it links the names (file
  name or alias, three characters or more) of notes in `Assistant/Memory/`. A name stays plain
  if two of those notes share it, or if any other note in the vault has the same file name.
  A fact is matched as typed first; failing that, links are ignored if only one fact then fits
  and it links no text elsewhere. Notes outside `Assistant/` are never edited.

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

## Push reminders

An open note in `Tasks/` (`status` not `done`) with `remind: YYYY-MM-DDTHH:MM`
(Asia/Kuala_Lumpur) sends a Web Push notification to every subscribed dashboard at that time.

- Checked once a minute. Each time is sent once; changing `remind` makes a new reminder.
  Renaming a note within six hours of its reminder sends it again.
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

## Format cleanup

"Clean up" on a note (`POST /app/v1/format`, `{path, text}`) asks the desktop's Ollama to lay the
text out in point form and returns line changes. It writes nothing. A change is offered only if
the word lock passes: with Markdown marks removed, its words are exactly the old ones, in order.
Frontmatter, code blocks, math, comments and tables are never sent. If the desktop is off the
answer is 503.

Settings: `V4ULT_HUB_OLLAMA_URL` (default `http://10.10.10.1:11434`),
`V4ULT_HUB_OLLAMA_MODEL` (default `gemma4-12b-otto:latest`),
`V4ULT_HUB_OLLAMA_TIMEOUT_S` (default 180).

To let the laptop, and only the laptop, reach the desktop's Ollama over the cable, run on the
desktop. First as yourself, then quit Ollama from the tray and start it again:

```powershell
[Environment]::SetEnvironmentVariable('OLLAMA_HOST','10.10.10.1:11434','User')
```

Then in an administrator PowerShell:

```powershell
New-NetFirewallRule -DisplayName "Ollama from laptop only" -Direction Inbound -Action Allow -Protocol TCP -LocalAddress 10.10.10.1 -LocalPort 11434 -RemoteAddress 10.10.10.2 -Profile Any
```

```powershell
Get-NetFirewallApplicationFilter | Where-Object Program -like '*ollama*' | Get-NetFirewallRule | Format-Table DisplayName,Enabled,Action,Profile
```

Disable any broader allow rule the last command lists, or the new rule limits nothing.

With this binding `127.0.0.1:11434` stops answering, which local clients such as
`scripts/vault_chat.py` use by default. To keep it, leave `OLLAMA_HOST` on `127.0.0.1:11434`
and forward the cable address instead (administrator, needs the IP Helper service); the
firewall steps are the same:

```powershell
netsh interface portproxy add v4tov4 listenaddress=10.10.10.1 listenport=11434 connectaddress=127.0.0.1 connectport=11434
```

To tidy the `Assistant/` notes that changed since the last run (on the laptop, in `hub/`):

```sh
.venv/bin/python scripts/format_assistant.py --vault ~/vault --data-dir ~/.local/share/v4ult-hub
```

The script cannot tell the running hub that a write was its own, so the hub treats the notes it
changed as edited by you for the grace period (`V4ULT_HUB_HUMAN_EDIT_GRACE_S`, 5 s): its own
writes to them wait that long.

Use the hub's own data directory. This is not part of a nightly run yet. `Assistant/Changelog.md`
is left alone, and so are existing list items and `#` titles, which the memory writer matches on.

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
