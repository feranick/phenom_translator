<#
probe_phenom_ui.ps1 - what Windows UI Automation can see of the Phenom UI on this PC, read only (planning.md, "The
Phenom Pure without PyPhenom"). Written 2026-12-19 for the Pure while its PPI license is awaited; first run there
2026-12-20.

It answers one question before any UI route is built: does the Phenom UI expose its controls (named buttons, fields
with their values, sliders with their ranges, status texts), or is it one window that draws its own controls, which
UI Automation cannot see into? The first makes a reduced phnt adapter over the UI realistic; the second ends the idea.

Run it where the Phenom UI is open, in that desktop session: at the PC, or in a Remote Desktop session of the same
account. Not over SSH: an SSH session has no desktop and sees no windows. Nothing to install (Windows PowerShell 5.1
and .NET's UIAutomationClient, part of Windows); no admin needed.

    powershell -NoProfile -ExecutionPolicy Bypass -File probe_phenom_ui.ps1 -Tag start
    powershell -NoProfile -ExecutionPolicy Bypass -File probe_phenom_ui.ps1 -Tag sem_live
    powershell -NoProfile -ExecutionPolicy Bypass -File probe_phenom_ui.ps1 -Tag navcam
    powershell -NoProfile -ExecutionPolicy Bypass -File probe_phenom_ui.ps1 -Tag sem_live -Raw

Once per state of the UI worth seeing (its start or standby screen; SEM live view with the settings shown; NavCam),
and once with -Raw if the default view shows little. Each run writes, in -Out (default: Desktop\phenom_ui_probe):

    ui_<PC>_<time>_<tag>.json   everything: this PC, every top-level window, the Phenom UI's process (path, version,
                                the libraries it loaded: Qt, WPF, WinForms, a browser engine), and each element of
                                its windows (type, name, id, class, framework, enabled, on screen, position, the
                                patterns it supports, and its value where it has one: text, number with its range,
                                on/off)
    ui_<PC>_<time>_<tag>.txt    the same elements as an indented outline, one per line, for reading
and prints a short summary with a first verdict (readable or opaque).

Read only: it reads the properties UI Automation reports and the current values of the Value, RangeValue, Toggle,
SelectionItem and ExpandCollapse patterns. It never invokes, sets, toggles, selects, expands, scrolls, focuses or
moves anything, sends no keys or clicks, and does not touch PyPhenom or the instrument. The outline can hold any text
the Phenom UI shows (sample, folder and user names): look at the files before passing them on.

Options: -Match <regex> (default 'Phenom'): which windows to walk, by window title, process name or path.
         -Process <regex>: and only windows of a process so named (e.g. PhenomUserInterface: a browser whose tab
         title says "phenom" is then left out).
         -MaxDepth 30, -MaxNodes 20000, -MaxSeconds 180: limits per window (the summary says if one was reached).
         -Raw: UI Automation's raw view (every element) instead of its control view (the ones meant for users).
Exit code: 0 a window matched and was walked; 1 none matched (the summary lists every top-level window seen).

Watch mode (2026-12-20: what changes while a person works the UI, e.g. clicks on parts of the sample in SEM mode):

    powershell -NoProfile -ExecutionPolicy Bypass -File probe_phenom_ui.ps1 -Watch 180 -Tag clicks

For -Watch seconds it reads the Phenom UI's elements every -Every seconds (default 0.5; a read takes ~0.6 s) and
records each change: '~ old -> new' (a value, a state, a text), '+' an element that appeared, '-' one that went. It
also follows the log files modified in the last two days under %ProgramData%, %LOCALAPPDATA% and %APPDATA%, in
folders whose name matches -Logs (default 'Phenom|Thermo|FEI'), and records the lines added to them while it
watches (read only, shared with the program writing them). Written as it goes to ui_<PC>_<time>_<tag>_watch.txt in
-Out. -Process defaults to PhenomUserInterface here. Ctrl+C ends early, the record so far kept.

Marks and notes. Press F9 anywhere, the Phenom UI included, to put 'MARK n' (numbered from 1) in the record: press it
right after each action and say afterwards what each mark was. F9 is only read (the key goes on to the window that
has it; it is not among the Phenom UI's shortcuts). In the probe's own window, type any other key to write a note
('click top left'); click that window first, as keys typed in the Phenom UI go to the UI (its arrow keys move the
field). The reads pause while a note is typed.

An element is known by its ancestry: type, class and id of it and of each element above it, and its order among
like siblings (same type, class and id), not by its place among all its children; its name and value are what is
compared. So a part of the UI that is rebuilt with the same content records nothing, and a changed text, value or
state is one '~' line. A read with more than -Burst (default 40) elements added or removed prints one line per part
of the window ('+12 -0 under Pane.Databar_QMLTYPE_395'); every line still goes to the record.

Read only, as above: it never clicks, sets, focuses, sends a key or writes anything but its own record.
#>
param(
    [string]$Match = 'Phenom',
    [string]$Tag = '',
    [string]$Out = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'phenom_ui_probe'),
    [int]$MaxDepth = 30,
    [int]$MaxNodes = 20000,
    [int]$MaxSeconds = 180,
    [switch]$Raw,
    [string]$Process = '',
    [int]$Watch = 0,
    [double]$Every = 0.5,
    [string]$Logs = 'Phenom|Thermo|FEI',
    [int]$Burst = 40
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$AE = [System.Windows.Automation.AutomationElement]
$Utf8 = New-Object System.Text.UTF8Encoding $false
$started = Get-Date
$stamp = $started.ToString('yyyyMMdd_HHmmss')
$pc = $env:COMPUTERNAME
$label = if ($Tag) { "_$($Tag -replace '[^A-Za-z0-9_-]', '_')" } else { '' }
New-Item -ItemType Directory -Force -Path $Out | Out-Null

function Clip([object]$s, [int]$n = 200) {
    if ($null -eq $s) { return $null }
    $t = [string]$s
    if ($t.Length -gt $n) { return $t.Substring(0, $n) + '...' }
    return $t
}

function Proc-Info([int]$procId) {
    # The window's process: name, path, version and the libraries it loaded (which say how the UI is drawn).
    $info = [ordered]@{ pid = $procId; name = $null; path = $null; product = $null; product_version = $null;
                        file_version = $null; ui_libraries = @(); modules_readable = $false }
    try { $p = Get-Process -Id $procId -ErrorAction Stop } catch { return $info }
    $info.name = $p.ProcessName
    try { $info.path = $p.Path } catch { }
    try {
        $v = $p.MainModule.FileVersionInfo
        $info.product = $v.ProductName; $info.product_version = $v.ProductVersion; $info.file_version = $v.FileVersion
    } catch { }
    try {
        $mods = @($p.Modules | ForEach-Object { $_.ModuleName })
        $info.modules_readable = $true
        $hints = '^(Qt\d*\w*|PresentationFramework.*|PresentationCore.*|wpfgfx.*|System\.Windows\.Forms.*|' +
                 'libcef|chrome_elf|msedgewebview2|WebView2Loader|d3d\d+|opengl32|dxgi|UIAutomationCore|' +
                 'mscorlib|clr|coreclr|System\.Private\.CoreLib)\.(dll|ni\.dll)$'
        $info.ui_libraries = @($mods | Where-Object { $_ -match $hints } | Sort-Object -Unique)
    } catch { }
    return $info
}

function Element-Info($el, [int]$depth) {
    # Every property and pattern value read, none set. An element that vanished mid-read gives what was read.
    $c = $el.Current
    $r = $c.BoundingRectangle
    $node = [ordered]@{
        depth = $depth; type = $c.ControlType.ProgrammaticName -replace '^ControlType\.', ''; name = (Clip $c.Name)
        id = (Clip $c.AutomationId 120); class = (Clip $c.ClassName 120); framework = $c.FrameworkId
        enabled = $c.IsEnabled; offscreen = $c.IsOffscreen; focusable = $c.IsKeyboardFocusable
        help = (Clip $c.HelpText); rect = $null; patterns = @()
    }
    if (-not $r.IsEmpty -and -not [double]::IsInfinity($r.Width) -and -not [double]::IsInfinity($r.X)) {
        $node.rect = @([int]$r.X, [int]$r.Y, [int]$r.Width, [int]$r.Height)
    }
    try {
        $node.patterns = @($el.GetSupportedPatterns() | ForEach-Object {
            $_.ProgrammaticName -replace 'PatternIdentifiers\.Pattern$', '' })
    } catch { }
    foreach ($pn in $node.patterns) {
        try {
            switch ($pn) {
                'Value' {
                    $v = $el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current
                    $node.value = (Clip $v.Value); $node.value_readonly = $v.IsReadOnly
                }
                'RangeValue' {
                    $v = $el.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).Current
                    $node.range = [ordered]@{ value = $v.Value; min = $v.Minimum; max = $v.Maximum;
                                              small_step = $v.SmallChange; readonly = $v.IsReadOnly }
                }
                'Toggle' {
                    $node.toggle = [string]$el.GetCurrentPattern(
                        [System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState
                }
                'SelectionItem' {
                    $node.selected = $el.GetCurrentPattern(
                        [System.Windows.Automation.SelectionItemPattern]::Pattern).Current.IsSelected
                }
                'ExpandCollapse' {
                    $node.expand = [string]$el.GetCurrentPattern(
                        [System.Windows.Automation.ExpandCollapsePattern]::Pattern).Current.ExpandCollapseState
                }
            }
        } catch { }
    }
    return $node
}

function Walk($top, $walker) {
    # Depth first, without recursion; children in their order. Stops at -MaxDepth, -MaxNodes or -MaxSeconds.
    $nodes = New-Object System.Collections.ArrayList
    $limits = New-Object System.Collections.ArrayList
    $t0 = Get-Date
    $stack = New-Object System.Collections.Stack
    $stack.Push(@($top, 0))
    while ($stack.Count -gt 0) {
        if ($nodes.Count -ge $MaxNodes) { [void]$limits.Add("MaxNodes $MaxNodes"); break }
        if (((Get-Date) - $t0).TotalSeconds -ge $MaxSeconds) { [void]$limits.Add("MaxSeconds $MaxSeconds"); break }
        $item = $stack.Pop(); $el = $item[0]; $d = $item[1]
        try { [void]$nodes.Add((Element-Info $el $d)) } catch { [void]$nodes.Add([ordered]@{ depth = $d; error = (Clip $_.Exception.Message) }); continue }
        if ($d -ge $MaxDepth) { if (-not ($limits -contains "MaxDepth $MaxDepth")) { [void]$limits.Add("MaxDepth $MaxDepth") }; continue }
        $kids = New-Object System.Collections.ArrayList
        try {
            $ch = $walker.GetFirstChild($el)
            while ($null -ne $ch) { [void]$kids.Add($ch); $ch = $walker.GetNextSibling($ch) }
        } catch { }
        for ($i = $kids.Count - 1; $i -ge 0; $i--) { $stack.Push(@($kids[$i], $d + 1)) }
    }
    return @{ nodes = $nodes; limits = @($limits); seconds = [math]::Round(((Get-Date) - $t0).TotalSeconds, 1) }
}

function Outline-Line($n) {
    if ($n.Contains('error')) { return ('  ' * $n.depth) + "! $($n.error)" }
    $s = ('  ' * $n.depth) + $n.type
    if ($n.name) { $s += " '$($n.name)'" }
    if ($n.id) { $s += " #$($n.id)" }
    if ($n.class) { $s += " .$($n.class)" }
    if ($n.patterns.Count) { $s += " {" + ($n.patterns -join ',') + "}" }
    if ($n.Contains('value')) { $s += " = '$($n.value)'" }
    if ($n.Contains('range')) { $s += " = $($n.range.value) [$($n.range.min)..$($n.range.max)]" }
    if ($n.Contains('toggle')) { $s += " = $($n.toggle)" }
    if (-not $n.enabled) { $s += " (disabled)" }
    if ($n.offscreen) { $s += " (offscreen)" }
    return $s
}

# ---- this PC and session -------------------------------------------------------------------------------------------
$me = Get-Process -Id $PID
$explorer = @(Get-Process explorer -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -eq $me.SessionId })
$session = [ordered]@{ pc = $pc; user = $env:USERNAME; session_id = $me.SessionId; desktop = ($explorer.Count -gt 0);
                       os = [Environment]::OSVersion.VersionString; powershell = $PSVersionTable.PSVersion.ToString();
                       time = $started.ToString('s'); tag = $Tag; match = $Match; view = $(if ($Raw) { 'raw' } else { 'control' }) }

# ---- every top-level window -------------------------------------------------------------------------------------------
$root = $AE::RootElement
$tops = $root.FindAll([System.Windows.Automation.TreeScope]::Children, [System.Windows.Automation.Condition]::TrueCondition)
$procs = @{}
$windows = New-Object System.Collections.ArrayList
foreach ($w in $tops) {
    try {
        $c = $w.Current
        if (-not $procs.ContainsKey($c.ProcessId)) { $procs[$c.ProcessId] = Proc-Info $c.ProcessId }
        $p = $procs[$c.ProcessId]
        $hit = ($c.Name -match $Match) -or ($p.name -match $Match) -or ($p.path -and $p.path -match $Match)
        if ($Watch -gt 0 -and -not $Process) { $Process = 'PhenomUserInterface' }
        if ($Process -and -not ($p.name -match $Process)) { $hit = $false }
        [void]$windows.Add([ordered]@{ title = (Clip $c.Name); class = $c.ClassName; framework = $c.FrameworkId;
                                      pid = $c.ProcessId; process = $p.name; matched = [bool]$hit; element = $w })
    } catch { }
}

$walker = if ($Raw) { [System.Windows.Automation.TreeWalker]::RawViewWalker } else { [System.Windows.Automation.TreeWalker]::ControlViewWalker }

# ---- watch mode: what changes while a person works the UI ----------------------------------------------------------
function Snapshot($top) {
    # Every element as one outline line, keyed by its ancestry: 'Type.Class#id:k' for it and each element above it,
    # k its order among the siblings with the same type, class and id. Not its index among all its children (one
    # element inserted above would renumber every later one) and not its name (a label's text is its value).
    $map = [ordered]@{}
    $order = @{}
    $stack = New-Object System.Collections.Stack
    $stack.Push(@($top, ''))
    $count = 0
    while ($stack.Count -gt 0 -and $count -lt $MaxNodes) {
        $item = $stack.Pop(); $el = $item[0]; $parent = [string]$item[1]
        $count++
        try { $n = Element-Info $el 0 } catch { continue }
        $like = "$($n.type).$($n.class)"
        if ($n.id) { $like += "#$($n.id)" }
        $slot = "$parent|$like"
        $k = 0
        if ($order.ContainsKey($slot)) { $k = $order[$slot] + 1 }
        $order[$slot] = $k
        $key = if ($parent) { "$parent/${like}:$k" } else { "${like}:$k" }
        $map[$key] = (Outline-Line $n).Trim()
        $kids = New-Object System.Collections.ArrayList
        try {
            $ch = $walker.GetFirstChild($el)
            while ($null -ne $ch) { [void]$kids.Add($ch); $ch = $walker.GetNextSibling($ch) }
        } catch { }
        for ($i = $kids.Count - 1; $i -ge 0; $i--) { $stack.Push(@($kids[$i], $key)) }
    }
    return $map
}

function Part-Of([string]$key) {
    # The part of the window an element is in: its ancestor just below the window ('Pane.Databar_QMLTYPE_395').
    $parts = $key -split '/'
    if ($parts.Count -lt 2) { return 'the window' }
    return ($parts[1] -replace ':\d+$', '')
}

function Read-Added([string]$path, [long]$from) {
    # The bytes added to a log since `from` (at most 64 KB a read), read without locking it: @(new offset, text).
    $fs = $null
    try {
        $fs = [IO.File]::Open($path, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
        if ($fs.Length -lt $from) { $from = 0 }                    # rotated or truncated: from its start
        $n = [int][math]::Min([long]($fs.Length - $from), [long]65536)
        if ($n -le 0) { return @($fs.Length, '') }
        [void]$fs.Seek($from, [IO.SeekOrigin]::Begin)
        $buf = New-Object byte[] $n
        $got = $fs.Read($buf, 0, $n)
        return @(($from + $got), [Text.Encoding]::UTF8.GetString($buf, 0, $got))
    } catch {
        return @($from, '')
    } finally {
        if ($fs) { $fs.Dispose() }
    }
}

if ($Watch -gt 0) {
    $w = @($windows | Where-Object { $_.matched }) | Select-Object -First 1
    if (-not $w) {
        Write-Output "no window of process '$Process' matching '$Match' to watch. The windows seen:"
        foreach ($x in $windows) { Write-Output ("  '{0}'  process {1}" -f $x.title, $x.process) }
        exit 1
    }
    $events = Join-Path $Out "ui_${pc}_${stamp}${label}_watch.txt"
    function Say-Event([string]$s, [switch]$FileOnly) {
        $line = (Get-Date).ToString('HH:mm:ss.fff') + '  ' + $s
        if (-not $FileOnly) { Write-Host $line }
        [IO.File]::AppendAllText($events, $line + "`r`n", $Utf8)
    }
    # F9 read without taking it (GetAsyncKeyState): a mark from any window. A failure here leaves notes only.
    $marksOk = $true
    try {
        if (-not ('PhntProbe.Keys' -as [type])) {
            Add-Type -Namespace PhntProbe -Name Keys -MemberDefinition '[DllImport("user32.dll")] public static extern short GetAsyncKeyState(int vKey);'
        }
    } catch { $marksOk = $false }
    $script:markDown = $false
    $script:marks = 0
    function Check-Mark {
        if (-not $marksOk) { return }
        try { $ks = [int][PhntProbe.Keys]::GetAsyncKeyState(0x78) } catch { return }   # 0x78: F9
        $down = ($ks -band 0x8000) -ne 0
        if (-not $script:markDown -and ($down -or ($ks -band 1) -ne 0)) {
            $script:marks++
            Say-Event "MARK $($script:marks)"
        }
        $script:markDown = $down
    }
    $logRoots = @($env:ProgramData, $env:LOCALAPPDATA, $env:APPDATA) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }
    $since = (Get-Date).AddDays(-2)
    $followed = @{}
    foreach ($r in $logRoots) {
        foreach ($d in @(Get-ChildItem -LiteralPath $r -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match $Logs })) {
            $found = @(Get-ChildItem -LiteralPath $d.FullName -Recurse -File -ErrorAction SilentlyContinue |
                       Where-Object { $_.Extension -match '^\.(log|txt)$' -and $_.LastWriteTime -gt $since } |
                       Sort-Object LastWriteTime -Descending | Select-Object -First 50)
            foreach ($f in $found) { $followed[$f.FullName] = [long]$f.Length }
        }
    }
    Say-Event "phnt UI probe, watch: '$($w.title)' ($($w.process)), $pc, for $Watch s, a read every $Every s, view $($session.view)"
    Say-Event "log files followed: $($followed.Count) (modified since $($since.ToString('s')), folders matching '$Logs' under $($logRoots -join ', '))"
    foreach ($k in @($followed.Keys | Sort-Object)) { Say-Event "  log: $k ($($followed[$k]) bytes)" }
    if ($marksOk) { Say-Event "press F9 after each action (in any window) for a numbered MARK; in this window, type a note; Ctrl+C ends early (the record so far is kept)" }
    else { Say-Event "F9 marks unavailable here; in this window, type a note after each action; Ctrl+C ends early (the record so far is kept)" }
    $prev = Snapshot $w.element
    Say-Event "start: $($prev.Count) elements"
    foreach ($k in $prev.Keys) { [IO.File]::AppendAllText($events, "      = $($prev[$k])`r`n", $Utf8) }
    $t0 = Get-Date
    $polls = 0
    $keysOk = $true
    while (((Get-Date) - $t0).TotalSeconds -lt $Watch) {
        $tp = Get-Date
        try {
            if ($keysOk -and [Console]::KeyAvailable) {
                $kp = [Console]::ReadKey($true)
                if ($kp.Key -ne [ConsoleKey]::F9) {
                    $first = if ([char]::IsControl($kp.KeyChar)) { '' } else { [string]$kp.KeyChar }
                    $rest = Read-Host "note: $first"
                    Say-Event "NOTE: $first$rest"
                }
            }
        } catch { $keysOk = $false }
        Check-Mark
        $now = Snapshot $w.element
        $polls++
        Check-Mark
        $added = New-Object System.Collections.ArrayList
        $gone = New-Object System.Collections.ArrayList
        foreach ($k in $now.Keys) {
            if (-not $prev.Contains($k)) { [void]$added.Add($k) }
            elseif ($prev[$k] -ne $now[$k]) { Say-Event "~ $($prev[$k])  ->  $($now[$k])" }
        }
        foreach ($k in $prev.Keys) { if (-not $now.Contains($k)) { [void]$gone.Add($k) } }
        $many = ($added.Count + $gone.Count) -gt $Burst
        foreach ($k in $added) { Say-Event "+ $($now[$k])" -FileOnly:$many }
        foreach ($k in $gone) { Say-Event "- $($prev[$k])" -FileOnly:$many }
        if ($many) {
            $byPart = [ordered]@{}
            foreach ($k in $added) { $pt = Part-Of $k; if (-not $byPart.Contains($pt)) { $byPart[$pt] = @(0, 0) }; $byPart[$pt][0]++ }
            foreach ($k in $gone) { $pt = Part-Of $k; if (-not $byPart.Contains($pt)) { $byPart[$pt] = @(0, 0) }; $byPart[$pt][1]++ }
            foreach ($pt in $byPart.Keys) { Say-Event ("+{0} -{1} under {2}" -f $byPart[$pt][0], $byPart[$pt][1], $pt) }
        }
        $prev = $now
        foreach ($f in @($followed.Keys)) {
            $res = Read-Added $f $followed[$f]
            $followed[$f] = [long]$res[0]
            if ($res[1]) {
                foreach ($ln in ($res[1] -split "`r?`n")) {
                    if ($ln.Trim()) { Say-Event ("log " + (Split-Path $f -Leaf) + ": " + (Clip $ln 300)) }
                }
            }
        }
        do {
            Check-Mark
            $left = $Every - ((Get-Date) - $tp).TotalSeconds
            if ($left -gt 0) { Start-Sleep -Milliseconds ([int][math]::Min(50, [math]::Max(1, $left * 1000))) }
        } while ($left -gt 0)
    }
    Say-Event "end: $polls reads in $([math]::Round(((Get-Date) - $t0).TotalSeconds, 1)) s, $($script:marks) marks"
    Write-Host "record: $events"
    exit 0
}
$targets = New-Object System.Collections.ArrayList
foreach ($w in ($windows | Where-Object { $_.matched })) {
    $walk = Walk $w.element $walker
    $nodes = $walk.nodes
    $real = @($nodes | Where-Object { -not $_.Contains('error') })
    $named = @($real | Where-Object { $_.name })
    $byType = [ordered]@{}; $real | Group-Object { $_.type } | Sort-Object Count -Descending | ForEach-Object { $byType[$_.Name] = $_.Count }
    $byFw = [ordered]@{}; $real | Group-Object { $_.framework } | Sort-Object Count -Descending | ForEach-Object { $byFw[[string]$_.Name] = $_.Count }
    $values = @($real | Where-Object { $_.Contains('value') -or $_.Contains('range') -or $_.Contains('toggle') })
    $buttons = @($real | Where-Object { $_.type -eq 'Button' -and $_.name } | ForEach-Object { $_.name } | Select-Object -Unique)
    $verdict = if ($real.Count -le 5 -or $named.Count -le 3) {
        'opaque: UI Automation sees almost nothing inside this window (the UI draws its own controls); try -Raw once'
    } elseif ($values.Count -eq 0) {
        "partly readable: $($named.Count) named elements, but no value, range or on/off state readable"
    } else {
        "readable: $($named.Count) named elements, $($values.Count) with a value, range or on/off state"
    }
    [void]$targets.Add([ordered]@{
        title = $w.title; pid = $w.pid; process = $procs[$w.pid]; elements = $real.Count; named = $named.Count;
        with_values = $values.Count; by_type = $byType; by_framework = $byFw; buttons = @($buttons | Select-Object -First 60);
        limits_reached = $walk.limits; seconds = $walk.seconds; verdict = $verdict; nodes = $nodes })
}

# ---- files ----------------------------------------------------------------------------------------------------------
$base = Join-Path $Out "ui_${pc}_${stamp}${label}"
$all = [ordered]@{
    probe = 'phnt tools/probe_phenom_ui.ps1 (read only)'; session = $session
    windows = @($windows | ForEach-Object { [ordered]@{ title = $_.title; class = $_.class; framework = $_.framework;
                                                        pid = $_.pid; process = $_.process; matched = $_.matched } })
    targets = $targets
}
[IO.File]::WriteAllText("$base.json", ($all | ConvertTo-Json -Depth 8), $Utf8)
$lines = New-Object System.Collections.ArrayList
[void]$lines.Add("phnt probe_phenom_ui.ps1, $pc, $($started.ToString('s')), tag '$Tag', view $($session.view), match '$Match'")
foreach ($t in $targets) {
    [void]$lines.Add('')
    [void]$lines.Add("=== '$($t.title)' (process $($t.process.name), pid $($t.pid)): $($t.verdict)")
    foreach ($n in $t.nodes) { [void]$lines.Add((Outline-Line $n)) }
}
[IO.File]::WriteAllText("$base.txt", ($lines -join "`r`n"), $Utf8)

# ---- summary ----------------------------------------------------------------------------------------------------------
Write-Output "phnt UI probe: $pc, session $($session.session_id), desktop $(if ($session.desktop) { 'yes' } else { 'NO (over SSH? run it at the PC or in Remote Desktop)' }), view $($session.view)"
Write-Output "top-level windows: $($windows.Count); matching '$Match': $(@($windows | Where-Object { $_.matched }).Count)"
if ($targets.Count -eq 0) {
    Write-Output "no window matched '$Match'. The windows seen:"
    foreach ($w in $windows) { Write-Output ("  '{0}'  process {1}  class {2}  framework {3}" -f $w.title, $w.process, $w.class, $w.framework) }
    Write-Output "files: $base.json, $base.txt"
    exit 1
}
foreach ($t in $targets) {
    $p = $t.process
    Write-Output ""
    Write-Output "window '$($t.title)': $($p.name) $($p.product_version) ($($p.path))"
    if ($p.ui_libraries.Count) { Write-Output ("  libraries: " + ($p.ui_libraries -join ', ')) }
    Write-Output ("  elements {0}, named {1}, with a value {2}, {3} s{4}" -f $t.elements, $t.named, $t.with_values, $t.seconds,
                  $(if ($t.limits_reached.Count) { "; limit reached: " + ($t.limits_reached -join ', ') } else { '' }))
    Write-Output ("  frameworks: " + (($t.by_framework.GetEnumerator() | ForEach-Object { "$($_.Key) $($_.Value)" }) -join ', '))
    Write-Output ("  types: " + (($t.by_type.GetEnumerator() | Select-Object -First 12 | ForEach-Object { "$($_.Key) $($_.Value)" }) -join ', '))
    if ($t.buttons.Count) { Write-Output ("  buttons: " + (($t.buttons | Select-Object -First 25) -join ' | ')) }
    Write-Output "  verdict: $($t.verdict)"
}
Write-Output ""
Write-Output "files: $base.json, $base.txt"
exit 0
