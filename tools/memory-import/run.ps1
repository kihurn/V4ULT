# Sends Claude Code and Codex memory files to claude -p, which stages the durable facts
# (write_memory) and files per-project context (add_to_inbox) in the hub for review.
# The text of every memory file leaves the machine. Works on Windows PowerShell 5.1 and pwsh.
param(
    [string[]]$Paste,   # extra files to import
    [switch]$PasteOnly, # import only the -Paste files, not Claude Code or Codex memory
    [string]$Vault = (Join-Path $env:USERPROFILE 'Vault'),   # synced vault: its memory notes are sent as already saved
    [switch]$DryRun,
    [string]$CodexDb    # test hook: alternate Codex sqlite file
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = $OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$dir = Join-Path $env:LOCALAPPDATA 'v4ult'
$log = Join-Path $dir 'memory-import.log'
function Write-Log($msg) {
    if ($DryRun) { return }
    New-Item -ItemType Directory -Force $dir | Out-Null
    Add-Content -Path $log -Value ('{0} {1}' -f (Get-Date -Format 's'), $msg)
}

# two-space indent keeps file text from forging a section header
function Add-Indent($t) { (($t.Trim() -split '\r?\n') | ForEach-Object { '  ' + $_ }) -join "`n" }

$bundle = $null
try {
    foreach ($p in $Paste) {
        if (-not (Test-Path -LiteralPath $p -PathType Leaf)) { Write-Log "missing paste file: $p"; Write-Output "missing paste file: $p"; exit 1 }
    }
    $utf8 = New-Object System.Text.UTF8Encoding($false)
    $sections = New-Object System.Collections.Generic.List[string]
    $counts = [ordered]@{ 'claude-code' = 0; 'codex' = 0; 'paste' = 0 }

    $projects = Join-Path $env:USERPROFILE '.claude\projects'
    if (-not $PasteOnly -and (Test-Path $projects)) {
        $files = Get-ChildItem $projects -Directory | ForEach-Object {
            $m = Join-Path $_.FullName 'memory'
            if (Test-Path $m) { Get-ChildItem $m -Filter '*.md' -File | Where-Object Name -ne 'MEMORY.md' }
        }
        foreach ($f in $files) {
            $sections.Add("== claude-code: $($f.Directory.Parent.Name) ==`n" + (Add-Indent ([IO.File]::ReadAllText($f.FullName, $utf8))))
            $counts['claude-code']++
        }
    }

    $db = if ($CodexDb) { $CodexDb } else { Join-Path $env:USERPROFILE '.codex\memories_1.sqlite' }
    if (-not $PasteOnly -and (Test-Path $db)) {
        if (Get-Command python -ErrorAction SilentlyContinue) {
            $py = @'
import sys, json, sqlite3, pathlib
try:
    con = sqlite3.connect(pathlib.Path(sys.argv[1]).as_uri() + '?mode=ro', uri=True)
    rows = con.execute('select rollout_slug, raw_memory, rollout_summary from stage1_outputs').fetchall()
    out = [{'slug': r[0], 'raw': r[1], 'summary': r[2]} for r in rows]
except Exception as e:
    out = {'error': str(e)}
sys.stdout.buffer.write(json.dumps(out).encode('utf-8'))
'@
            $json = & python -I -c $py $db
            $data = if ($LASTEXITCODE -eq 0 -and $json) { $json | ConvertFrom-Json } else { [pscustomobject]@{ error = "python exit $LASTEXITCODE" } }
            if ($data.PSObject.Properties['error']) { Write-Output "codex skipped: $($data.error)" }
            else {
                # PS 5.1 emits a JSON array as one object; ForEach-Object { $_ } unrolls it
                foreach ($r in @($data | ForEach-Object { $_ })) {
                    $sections.Add("== codex: $($r.slug) ==`n" + (Add-Indent (($r.raw, $r.summary | Where-Object { $_ }) -join "`n")))
                    $counts['codex']++
                }
            }
        } else { Write-Output 'codex skipped: python not found' }
    }

    foreach ($p in $Paste) {
        $sections.Add("== paste: $(Split-Path $p -Leaf) ==`n" + (Add-Indent ([IO.File]::ReadAllText((Resolve-Path -LiteralPath $p).ProviderPath, $utf8))))
        $counts['paste']++
    }

    # What the vault already holds, so claude can skip facts it would only repeat. Read only.
    $saved = New-Object System.Collections.Generic.List[string]
    if (Test-Path -LiteralPath $Vault) {
        $notes = @(Get-Item -LiteralPath (Join-Path $Vault 'me\me.md') -ErrorAction SilentlyContinue) +
            @('people', 'places', 'preferences', 'events' | ForEach-Object {
                $f = Join-Path $Vault $_
                if (Test-Path -LiteralPath $f) { Get-ChildItem -LiteralPath $f -Filter '*.md' -File -Recurse }
            })
        foreach ($n in $notes) {
            $rel = $n.FullName.Substring($Vault.TrimEnd('\').Length + 1) -replace '\\', '/'
            $saved.Add("== saved: $rel ==`n" + (Add-Indent ([IO.File]::ReadAllText($n.FullName, $utf8))))
        }
    }
    $counts['saved'] = $saved.Count

    $text = (@($saved) + @($sections)) -join "`n`n"
    $bundle = Join-Path $env:TEMP ('v4ult-memory-import-{0}.txt' -f ([guid]::NewGuid().ToString('N')))
    [IO.File]::WriteAllText($bundle, $text, $utf8)
    $summary = ($counts.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ' '

    $mcp = Join-Path $env:USERPROFILE '.v4ult\mcp.json'
    $prompt = Get-Content (Join-Path $PSScriptRoot 'prompt.md') -Raw -Encoding UTF8
    # 40 turns: ~16 files, one write_memory batch and one add_to_inbox each, plus slack
    $flags = @('-p', '--strict-mcp-config', '--mcp-config', $mcp, '--allowedTools', 'mcp__v4ult__write_memory,mcp__v4ult__add_to_inbox', '--max-turns', '40')

    if ($DryRun) {
        Write-Output "bundle: $bundle"
        Write-Output "--- $($text.Length) chars; $summary ---"
        Write-Output "(prompt.md + bundle on stdin) | claude $($flags -join ' ')"
        $bundle = $null   # kept for inspection
        exit 0
    }

    if (-not $sections.Count) { Write-Log 'nothing to import'; Write-Output 'nothing to import'; exit 0 }
    if (-not (Test-Path $mcp)) { Write-Log "missing $mcp"; Write-Output "missing $mcp"; exit 1 }
    $ErrorActionPreference = 'Continue'   # native stderr must not throw
    $res = ($prompt + "`n`n" + $text) | claude @flags 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    $tail = ((($res | Out-String) -replace '\s+', ' ').Trim())
    if ($tail.Length -gt 200) { $tail = $tail.Substring(0, 200) }
    if ($code -ne 0) { Write-Log "claude failed: exit $code $tail"; exit 1 }
    Write-Log "imported ($summary): $tail"
} catch {
    Write-Log "error: $($_.Exception.Message)"
    exit 1
} finally {
    if ($bundle -and (Test-Path $bundle)) { Remove-Item $bundle -Force }
}
