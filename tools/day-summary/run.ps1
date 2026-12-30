# Files today's commits into the vault's Log folder as one "Day summary" note via claude -p.
# Sends only repo folder names, commit subjects, short hashes and changed file names.
# Works on Windows PowerShell 5.1 and pwsh.
param(
    [string[]]$Repos,
    [datetime]$Since,   # default: last successful run, else midnight today
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = $OutputEncoding = New-Object System.Text.UTF8Encoding($false)

$dir = Join-Path $env:LOCALAPPDATA 'v4ult'
$log = Join-Path $dir 'day-summary.log'
$lastFile = Join-Path $dir 'day-summary.last'
function Write-Log($msg) {
    if ($DryRun) { return }
    New-Item -ItemType Directory -Force $dir | Out-Null
    Add-Content -Path $log -Value ('{0} {1}' -f (Get-Date -Format 's'), $msg)
}

try {
    $started = Get-Date
    if (-not $PSBoundParameters.ContainsKey('Since')) {
        $Since = $started.Date
        if (Test-Path $lastFile) {
            $t = [datetime]::MinValue
            if ([datetime]::TryParse((Get-Content $lastFile -Raw).Trim(), [ref]$t)) { $Since = $t }
        }
    }
    $sinceArg = $Since.ToString('yyyy-MM-ddTHH:mm:ss')

    if (-not $Repos) {
        $Repos = Get-ChildItem 'D:\Projects' -Directory | Where-Object { Test-Path (Join-Path $_.FullName '.git') } | ForEach-Object FullName
    }
    $author = (git config --global user.name)
    if (-not $author) { Write-Log 'git user.name is empty'; Write-Output 'git user.name is empty'; exit 1 }

    $parts = foreach ($r in $Repos) {
        $ErrorActionPreference = 'Continue'   # one bad repo is logged and skipped
        $out = git -c core.quotepath=false -C $r log "--since=$sinceArg" "--author=$author" --name-only '--format=%h %s' 2>&1
        $code = $LASTEXITCODE
        $ErrorActionPreference = 'Stop'
        if ($code -ne 0) { Write-Log "git failed in ${r}: $(($out | Out-String).Trim())"; continue }
        if ($out) { "== $(Split-Path $r -Leaf) ==`n" + ($out -join "`n") }
    }
    if (-not $parts) { Write-Log "no commits since $sinceArg, nothing filed"; Write-Output 'no commits'; exit 0 }
    $text = $parts -join "`n`n"

    $mcp = Join-Path $env:USERPROFILE '.v4ult\mcp.json'
    $prompt = (Get-Content (Join-Path $PSScriptRoot 'prompt.md') -Raw).Replace('{{DATE}}', $started.ToString('yyyy-MM-dd'))
    $flags = @('-p', '--strict-mcp-config', '--mcp-config', $mcp, '--allowedTools', 'mcp__v4ult__create_document', '--max-turns', '5')

    if ($DryRun) {
        Write-Output $text
        Write-Output "--- $($text.Length) chars ---"
        Write-Output "(prompt.md + commit text on stdin) | claude $($flags -join ' ')"
        exit 0
    }

    if (-not (Test-Path $mcp)) { Write-Log "missing $mcp"; Write-Output "missing $mcp"; exit 1 }
    $ErrorActionPreference = 'Continue'   # native stderr must not throw
    $res = ($prompt + "`n`n" + $text) | claude @flags 2>&1
    $code = $LASTEXITCODE
    $ErrorActionPreference = 'Stop'
    $tail = ((($res | Out-String) -replace '\s+', ' ').Trim())
    if ($tail.Length -gt 200) { $tail = $tail.Substring(0, 200) }
    if ($code -ne 0) { Write-Log "claude failed: exit $code $tail"; exit 1 }
    New-Item -ItemType Directory -Force $dir | Out-Null   # first run: nothing has logged yet
    $started.ToString('s') | Set-Content $lastFile
    Write-Log "filed day summary from $($parts.Count) repo(s): $tail"
} catch {
    Write-Log "error: $($_.Exception.Message)"
    exit 1
}
