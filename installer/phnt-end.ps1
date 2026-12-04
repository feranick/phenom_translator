# phnt-end.ps1 - run by phnt-setup (and the uninstaller) before it replaces phnt's files: ends phnt's own processes,
# so nobody has to find which app keeps phnt running (2026-12-01: the Claude app on another computer over SSH, the
# panel on the Mac, an old server left by a dropped connection).
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File phnt-end.ps1 -InstDir <install folder> [-RunnerWaitS 30]
#
# 0. The request to end, which needs no access to the processes: `python\phnt-exit` (lifecycle.py). Every phnt
#    process started before it (from 2026.12.01.18 on) ends by itself within a second or two, the MCP server and the
#    panels too, also when this account cannot see or end them: processes Windows' SSH server started elevated, as it
#    does for an administrator account (2026-12-01: "no phnt process is running", yet python.exe stayed in use).
#    A runner treats it as STOP.
# 0b. A facility session (C:\ProgramData\phnt\live\session.json, its process alive; 2026.12.03.17) is asked to end
#    the way the admin page does (session_end.json, written as UTF-8 without a BOM: Windows PowerShell's -Encoding
#    UTF8 writes one, which Python's json refuses), so it records its own end in the usage log; up to 15 s. Its
#    running request is not stopped by this (step 1 does that, as for any request).
# 1. A request not finished gets STOP (its folder's 'stop' file, as the cancel tool and the panel's STOP) and up to
#    RunnerWaitS s to stop cleanly: the runner puts kV, spot, field width and WD back and releases the instrument.
#    A runner is never ended before it was asked to stop.
# 2. Then every process whose executable is THIS installation's Python (python.exe or pythonw.exe) ends: MCP servers,
#    panel feeds, panels, leftovers. Found through Win32_Process (CIM), which reads the path of processes in other
#    logon sessions too, such as those started over SSH; Get-Process could not, so they were missed and the setup
#    stopped at "phnt is still running" (fixed 2026.12.01.17, as ls6t-end.ps1). Up to 10 s for them to exit.
#    Nothing else is touched: not the Phenom software, not other Pythons.
# 3. Exit code 0: none left and python.exe free; 2: some could not be ended, or python.exe is still in use (elevated
#    processes from an older phnt, or another Windows user's): the installer then offers to end them as an
#    administrator (this script again, elevated), or shows its Retry message.

param(
    [Parameter(Mandatory = $true)][string]$InstDir,
    [int]$RunnerWaitS = 30
)

$ErrorActionPreference = 'Continue'
function Say([string]$m) { Write-Output "phnt: $m" }

$FINAL = @('done', 'failed', 'stopped', 'refused', 'not_confirmed', 'interrupted')
$pyExes = @('python\python.exe', 'python\pythonw.exe') | ForEach-Object {
    try { [IO.Path]::GetFullPath((Join-Path $InstDir $_)).ToLowerInvariant() } catch { $null }
} | Where-Object { $_ }

function Get-PhntProcesses {
    Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and ($pyExes -contains $_.ExecutablePath.ToLowerInvariant()) }
}

function Read-Json([string]$path) {
    try { if (Test-Path -LiteralPath $path) { return (Get-Content -LiteralPath $path -Raw | ConvertFrom-Json) } } catch { }
    return $null
}

function Get-State([string]$folder) {
    $s = Read-Json (Join-Path $folder 'state.json')
    if ($s) { return [string]$s.state } else { return '' }
}

function Get-RunnerPid([string]$folder) {
    $s = Read-Json (Join-Path $folder 'state.json')
    if ($s -and $s.pid) { return [int]$s.pid }
    return $null
}

function Test-Free {
    # python.exe can be replaced: no process has it open (the installer's own check, FileOpen for append)
    $exe = Join-Path $InstDir 'python\python.exe'
    if (-not (Test-Path -LiteralPath $exe)) { return $true }
    try { $f = [IO.File]::Open($exe, 'Open', 'ReadWrite', 'None'); $f.Close(); return $true } catch { return $false }
}

function Wait-Free([int]$seconds) {
    $t0 = Get-Date
    do {
        if (Test-Free) { return $true }
        Start-Sleep -Milliseconds 500
    } while (((Get-Date) - $t0).TotalSeconds -lt $seconds)
    return (Test-Free)
}

function Test-Running([string]$folder) {
    $rp = Get-RunnerPid $folder
    return ($FINAL -notcontains (Get-State $folder)) -and $rp -and (Get-Process -Id $rp -ErrorAction SilentlyContinue)
}

# ---- 0. the request to end, read by phnt's processes themselves
$exitFile = Join-Path $InstDir 'python\phnt-exit'
if (Test-Path -LiteralPath (Join-Path $InstDir 'python')) {
    try {
        Set-Content -LiteralPath $exitFile -Value ([DateTimeOffset]::UtcNow.ToUnixTimeSeconds()) -Encoding ascii
        Say "asked phnt's processes to end ($exitFile)"
    } catch { Say "could not write $exitFile : $_" }
}

# ---- 0b. a facility session: asked to end as the admin page does
$facility = if ($env:PHNT_FACILITY) { $env:PHNT_FACILITY } else { Join-Path $env:ProgramData 'phnt' }
$facilityOn = Test-Path -LiteralPath (Join-Path $facility 'facility.json')
if ($facilityOn) {
    $sessFile = Join-Path $facility 'live\session.json'
    $s = Read-Json $sessFile
    if ($s -and $s.pid -and -not $s.ended -and (Get-Process -Id ([int]$s.pid) -ErrorAction SilentlyContinue)) {
        $json = @{ by = '(the phnt installer, for an update)'; time = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0;
                   stop_request = $false; pid = [int]$s.pid } | ConvertTo-Json -Compress
        $end = Join-Path $facility 'session_end.json'
        try {
            [IO.File]::WriteAllText("$end.tmp", $json, (New-Object System.Text.UTF8Encoding $false))
            Move-Item -Force -LiteralPath "$end.tmp" -Destination $end
            Say "asked the session of $($s.user) to end, for the update"
            $t0 = Get-Date
            do {
                Start-Sleep -Milliseconds 500
                $s2 = Read-Json $sessFile
                if (-not $s2 -or $s2.ended -or -not (Get-Process -Id ([int]$s.pid) -ErrorAction SilentlyContinue)) { break }
            } while (((Get-Date) - $t0).TotalSeconds -lt 15)
            $s2 = Read-Json $sessFile
            if ($s2 -and $s2.ended) { Say "the session ended: $($s2.ended)" } else { Say "the session did not end by itself within 15 s: its process is ended next" }
        } catch { Say "could not ask the session to end: $_" }
    }
}

# ---- 1. requests not finished: asked to stop first
$homeDir = if ($env:PHNT_HOME) { $env:PHNT_HOME } else { Join-Path $env:USERPROFILE 'phnt' }
$outDir = if ($env:PHNT_OUT) { $env:PHNT_OUT } else { Join-Path $env:USERPROFILE 'phnt_runs' }
$folders = New-Object System.Collections.Generic.List[string]

function Add-Folder([string]$f) {
    if ($f -and (Test-Path -LiteralPath (Join-Path $f 'request.json'))) { $folders.Add($f) }
}

# the lock's holder (the XL's, and the simulators'); on a facility PC the lock is the facility's, and its request may
# be another account's: looked for in every account's phnt_runs (this script runs elevated there)
$locks = @((Join-Path $homeDir 'instrument.lock'), (Join-Path $outDir 'sim_instrument.lock'))
if ($facilityOn) { $locks += @((Join-Path $facility 'live\instrument.lock'), (Join-Path $facility 'live\sim_instrument.lock')) }
$profiles = @(Get-ChildItem -LiteralPath (Split-Path $env:PUBLIC -Parent) -Directory -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
foreach ($lock in $locks) {
    $l = Read-Json $lock
    if ($l -and $l.request) {
        $r = [string]$l.request
        if (Test-Path -LiteralPath (Join-Path $r 'request.json')) { Add-Folder $r; continue }
        Add-Folder (Join-Path $outDir $r)
        foreach ($p in $profiles) { Add-Folder (Join-Path (Join-Path $p 'phnt_runs') $r) }
    }
}
# runners of this installation, wherever their PHNT_HOME / PHNT_OUT point (an app's MCP settings)
foreach ($p in Get-PhntProcesses) {
    $cl = [string]$p.CommandLine
    if ($cl -match 'run-request\s+"?([^"]+?)"?\s*$') { Add-Folder $Matches[1].Trim() }
}
# and the latest requests not finished (queued ones too)
if (Test-Path -LiteralPath $outDir) {
    Get-ChildItem -LiteralPath $outDir -Directory -Filter 'run_*' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | Select-Object -First 30 | ForEach-Object {
            $st = Get-State $_.FullName
            if ($st -and ($FINAL -notcontains $st)) { Add-Folder $_.FullName }
        }
}
$folders = @($folders | Select-Object -Unique | Where-Object { Test-Running $_ })

if ($folders.Count -gt 0) {
    $now = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000.0
    foreach ($f in $folders) {
        Say "STOP for the request $(Split-Path $f -Leaf) (state $(Get-State $f)), as the cancel tool does"
        try {
            @{ by = 'installer'; time = $now } | ConvertTo-Json -Compress |
                Set-Content -Encoding ascii -LiteralPath (Join-Path $f 'stop')
        } catch { Say "could not ask it to stop: $_" }
    }
    $t0 = Get-Date
    do {
        $left = @($folders | Where-Object { Test-Running $_ })
        if ($left.Count -eq 0) { break }
        Start-Sleep -Milliseconds 500
    } while (((Get-Date) - $t0).TotalSeconds -lt $RunnerWaitS)
    foreach ($f in $folders) {
        $st = Get-State $f
        if ($FINAL -contains $st) { Say "request $(Split-Path $f -Leaf) ended ($st)" }
        else { Say "request $(Split-Path $f -Leaf) did not stop within $RunnerWaitS s (state $st): its runner is ended next" }
    }
}

# ---- 2. every process of this installation's Python that this account can see
Start-Sleep -Seconds 3                     # step 0's processes end by themselves within ~2 s
$procs = @(Get-PhntProcesses)
if ($procs.Count -eq 0) {
    Say "no phnt process this account can see is running from $InstDir"
    if (Wait-Free 10) { Say "python.exe is free"; exit 0 }
    $hidden = @(Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object { -not $_.ExecutablePath })
    Say "python.exe is still in use: $($hidden.Count) Python process(es) this account cannot inspect (elevated, e.g. started over SSH as an administrator, or another user's): $(($hidden | ForEach-Object { $_.ProcessId }) -join ', ')"
    exit 2
}
foreach ($p in $procs) {
    $what = ([string]$p.CommandLine) -replace '^.*?python(w)?\.exe"?\s*', ''
    if ($what.Length -gt 90) { $what = $what.Substring(0, 90) + '...' }
    Say "ending phnt process $($p.ProcessId) ($what)"
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
}
$t0 = Get-Date
do {
    $left = @(Get-PhntProcesses)
    if ($left.Count -eq 0) { break }
    Start-Sleep -Milliseconds 300
} while (((Get-Date) - $t0).TotalSeconds -lt 10)

if ($left.Count -gt 0) {
    foreach ($p in $left) { Say "could not end process $($p.ProcessId) (another Windows user's, or an elevated one?)" }
    exit 2
}
Say "ended $($procs.Count) phnt process(es)"
if (Wait-Free 10) { exit 0 }
Say "python.exe is still in use by a process this account cannot see (elevated, or another user's)"
exit 2
