# V4ULT Timers for Windows

A tray program that shows a Windows popup with sound, **Done** and **+5 min**, when a timer on the hub ends.
It counts down by itself, so a timer it has seen still rings if the hub is unreachable. The computer must be awake;
one that slept past the end pops up on wake, if at most an hour late.

Needs Windows 10 2004 or later and the .NET 10 SDK to build. Run these from this folder.

## Build and test

    dotnet build -c Release V4ult.Timers
    dotnet run --project V4ult.Timers.Tests

## Run

    $exe = "V4ult.Timers\bin\Release\net10.0-windows10.0.19041.0\V4ult.Timers.exe"
    & $exe --check | Out-String     # does the config parse, does the hub answer
    & $exe --demo                   # one example popup
    & $exe                          # start in the tray

| Option | Default |
| --- | --- |
| `--config <file>` | `%USERPROFILE%\.v4ult\mcp.json`, token at `mcpServers.v4ult.headers.Authorization` |
| `--hub <url>` | `http://10.10.10.2:8765` |

The token is only sent to the `--hub` address.

The tray menu lists running timers (click one to cancel it), starts a new one, and turns **Start with Windows** on or
off (off until you turn it on). The popup buttons work while the program runs. Closing it removes its popups.
If Windows notifications are off, a small always-on-top window is shown instead. Do not disturb settings are
Windows' own.

## Start with Windows

To keep a copy that a rebuild does not touch:

    dotnet publish -c Release V4ult.Timers -o "$env:LOCALAPPDATA\Programs\V4ULT.Timers"

Run `V4ult.Timers.exe` from that folder and tick **Start with Windows**. Do this again if you move it, or change
`--config` or `--hub`.

## Remove

1. Untick **Start with Windows** and choose **Quit**.
2. Delete the folder, and `HKCU\Software\Classes\AppUserModelId\V4ULT.Timers`:

       Remove-Item "HKCU:\Software\Classes\AppUserModelId\V4ULT.Timers"
