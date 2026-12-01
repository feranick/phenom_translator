# phnt-end.ps1 - run by phnt-setup (and the uninstaller) before it replaces phnt's files: ends phnt's own processes,
# so nobody has to find which app keeps phnt running (2026-12-01: the Claude app on another computer over SSH, the
# panel on the Mac, an old server left by a dropped connection).
#   1. a request holding the instrument gets STOP (as `phnt stop`) and up to 30 s to stop cleanly: the runner puts
#      kV, spot, field width and WD back and releases the instrument;
#   2. every other process running phnt's Python from this installation ends (MCP servers, panel feeds, panels):
#      they hold nothing on the instrument. Nothing else is touched (not the Phenom software, not other Pythons).
param([Parameter(Mandatory = $true)][string]$InstDir)

$ErrorActionPreference = "SilentlyContinue"
$py = (Join-Path $InstDir "python") + "\"
$home_ = if ($env:PHNT_HOME) { $env:PHNT_HOME } else { Join-Path $env:USERPROFILE "phnt" }
$lock = Join-Path $home_ "instrument.lock"

function PhntProcs { Get-Process python, pythonw | Where-Object { $_.Path -and $_.Path.StartsWith($py, "OrdinalIgnoreCase") } }

if (Test-Path $lock) {
    $l = Get-Content $lock -Raw | ConvertFrom-Json
    $runner = if ($l.pid) { Get-Process -Id $l.pid } else { $null }
    if ($runner) {
        Write-Output "a request holds the instrument ($($l.request)): STOP, then up to 30 s for it to stop cleanly"
        $panel = Join-Path $home_ "panel"
        New-Item -ItemType Directory -Force -Path $panel | Out-Null
        $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
        @{ request = $l.request; by = "installer"; time = $now } | ConvertTo-Json -Compress |
            Set-Content -Encoding ascii (Join-Path $panel "stop")
        for ($i = 0; $i -lt 60 -and -not $runner.HasExited; $i++) { Start-Sleep -Milliseconds 500; $runner.Refresh() }
        if ($runner.HasExited) { Write-Output "the request stopped" } else { Write-Output "the request did not stop in 30 s: ending it" }
    }
}

$procs = @(PhntProcs)
if ($procs.Count -gt 0) {
    Write-Output "ending $($procs.Count) phnt process(es): $(($procs | ForEach-Object { $_.Id }) -join ', ')"
    $procs | Stop-Process -Force
    Start-Sleep -Milliseconds 500
}
$left = @(PhntProcs)
if ($left.Count -gt 0) { Write-Output "still running: $(($left | ForEach-Object { $_.Id }) -join ', ')"; exit 1 }
Write-Output "no phnt process running"
exit 0
