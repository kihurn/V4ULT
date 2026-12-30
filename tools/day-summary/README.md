# Day summary

`run.ps1` collects today's commits from every git repo directly under `D:\Projects` (override with `-Repos`), then asks `claude -p` to file one "Day summary" note into the vault's `Log` folder through the hub's MCP tool `create_document` (the only tool it may use). Only repo folder names, commit subjects, short hashes and changed file names leave the machine. The prompt and the commit text go to claude on stdin.

Options: `-Repos <paths>`, `-Since <datetime>` (default: time of the last successful run, kept in `%LOCALAPPDATA%\v4ult\day-summary.last`, so a missed night is caught up; midnight today if none), `-DryRun` (prints the collected text, its size and the claude command line; calls nothing). No commits means exit 0 with nothing called.

## Setup

1. Create `%USERPROFILE%\.v4ult\mcp.json` (Claude Code `--mcp-config` format). Never commit it: it holds the hub token.

   ```json
   {
     "mcpServers": {
       "v4ult": {
         "type": "http",
         "url": "http://10.10.10.2:8766/mcp",
         "headers": { "Authorization": "Bearer <token>" }
       }
     }
   }
   ```

   The server name `v4ult` makes the tool id `mcp__v4ult__create_document`.
2. Try it: `powershell -NoProfile -File tools\day-summary\run.ps1 -DryRun`, then without `-DryRun`. Expect `Log/<date> Day summary.md` in the vault and one line in `%LOCALAPPDATA%\v4ult\day-summary.log`.
3. Register the nightly task (changes system state; run it yourself):

   ```
   schtasks /Create /TN "V4ULT day summary" /SC DAILY /ST 22:00 /TR "powershell -NoProfile -File D:\Projects\V4ULT\tools\day-summary\run.ps1"
   ```

   Then in Task Scheduler open the task, Settings tab, and turn on "Run task as soon as possible after a scheduled start is missed". `schtasks` cannot set it.
