# Files today's commits into the vault inbox as one "Day summary" note via claude -p.
# Sends only commit subjects, short hashes and changed file names. Works on Windows PowerShell 5.1 and pwsh.
param(
    [string[]]$Repos,
    [datetime]$Since = (Get-Date).Date,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = $OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$logDir = Join-Path $env:LOCALAPPDATA 'v4ult'
$log = Join-Path $logDir 'day-summary.log'
function Write-Log($msg) {
    if ($DryRun) { return }
    New-Item -ItemType Directory -Force $logDir | Out-Null
    Add-Content -Path $log -Value ('{0} {1}' -f (Get-Date -Format 's'), $msg)
}

if (-not $Repos) {
    $Repos = Get-ChildItem 'D:\Projects' -Directory | Where-Object { Test-Path (Join-Path $_.FullName '.git') } | ForEach-Object FullName
}
$author = (git config --global user.name)
$since = $Since.ToString('yyyy-MM-ddTHH:mm:ss')

$parts = foreach ($r in $Repos) {
    $out = git -C $r log "--since=$since" "--author=$author" --name-only '--format=%h %s' 2>$null
    if ($out) { "== $(Split-Path $r -Leaf) ==`n" + ($out -join "`n") }
}
if (-not $parts) { Write-Log 'no commits, nothing filed'; Write-Output 'no commits'; exit 0 }
$text = $parts -join "`n`n"

$mcp = Join-Path $env:USERPROFILE '.v4ult\mcp.json'
$prompt = Get-Content (Join-Path $PSScriptRoot 'prompt.md') -Raw
$cmdLine = "claude -p <prompt.md> --mcp-config `"$mcp`" --allowedTools mcp__v4ult__add_to_inbox  (stdin: commit text)"

if ($DryRun) {
    Write-Output $text
    Write-Output "--- $($text.Length) chars ---"
    Write-Output $cmdLine
    exit 0
}

if (-not (Test-Path $mcp)) { Write-Log "missing $mcp"; Write-Error "missing $mcp"; exit 1 }
$text | claude -p $prompt --mcp-config $mcp --allowedTools mcp__v4ult__add_to_inbox
if ($LASTEXITCODE -ne 0) { Write-Log "claude failed: exit $LASTEXITCODE"; exit $LASTEXITCODE }
Write-Log "filed day summary from $($parts.Count) repo(s)"
