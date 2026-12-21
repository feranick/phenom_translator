<#
probe_phenom_ui_write.ps1 - interactive, operator-confirmed UI Automation write probe for the Phenom Pure
(planning.md, "The Phenom Pure without PyPhenom"). Companion to the strictly read-only tools/probe_phenom_ui.ps1.

Runs ONE explicit action at a time after your Enter confirmation ([Enter] run, [s] skip, [q] quit), records
before/after UIA state and whether PhenomUserInterface needed foreground focus, and restores each setting afterward.

Run in the interactive desktop session where PhenomUserInterface is open (at the PC or Remote Desktop, SEM live view
with a sample loaded and safe magnification; NOT over SSH). Nothing to install (Windows PowerShell 5.1 + .NET
UIAutomationClient).

    powershell -NoProfile -ExecutionPolicy Bypass -File tools\probe_phenom_ui_write.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\probe_phenom_ui_write.ps1 -GalleryDir "C:\Users\...\Pictures"
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\probe_phenom_ui_write.ps1 -Steps W0,W1,W2
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\probe_phenom_ui_write.ps1 -TestWD

Steps:
  W0  Read-only inventory of databar Edits, settings CheckBoxes, and action Buttons (open/closed state)
  W1  Databar ValuePattern.SetValue on FW and Magnification (and optional +0.02 mm WD only with -TestWD),
      testing without focus first, optional Enter commit if needed, then restoring original values
  W2  Settings drawer Toggle/Invoke on fast harmless presets (averaging / acquireSize / detector All<->Topo)
      while PowerShell keeps focus (checks whether UIA works without stealing desktop focus), then restoring
  W3  Action buttons via UIA Invoke (Auto C/B, AutoFocus, AcquireButton) + live UI polling for completion signals
      and Cancel/Abort buttons + auto-discovery of where AcquireButton writes its .tiff (and FeiImage XML check)
  W4  Optional local Win32 SendInput Ctrl+Right / Ctrl+Left (bypasses macOS RDP Ctrl+Arrow interception)

Outputs (written to -Out, default Desktop\phenom_ui_probe):
  write_<PC>_<time><tag>.txt    live human-readable transcript
  write_<PC>_<time><tag>.json   structured summary of every step
#>
param(
    [string]$Process = 'PhenomUserInterface',
    [string]$Match = 'Phenom',
    [string]$Tag = '',
    [string]$Out = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'phenom_ui_probe'),
    [string]$GalleryDir = '',
    [string]$Steps = 'W0,W1,W2,W3,W4',
    [switch]$TestWD,
    [int]$MaxNodes = 5000
)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes

$script:Utf8NoBom = New-Object System.Text.UTF8Encoding $false
$script:StartedAt = Get-Date
$script:StampText = $script:StartedAt.ToString('yyyyMMdd_HHmmss')
$script:PcName = $env:COMPUTERNAME
$script:LabelPart = if ($Tag) { "_$($Tag -replace '[^A-Za-z0-9_-]', '_')" } else { '' }
New-Item -ItemType Directory -Force -Path $Out | Out-Null

$script:LogTxt = Join-Path $Out "write_${script:PcName}_${script:StampText}${script:LabelPart}.txt"
$script:LogJson = Join-Path $Out "write_${script:PcName}_${script:StampText}${script:LabelPart}.json"

$script:StepSet = @{}
foreach ($tok in ($Steps -split ',')) {
    $cleanTok = $tok.Trim().ToUpperInvariant()
    if ($cleanTok) { $script:StepSet[$cleanTok] = $true }
}

$script:Report = [ordered]@{
    probe = 'phnt tools/probe_phenom_ui_write.ps1'
    pc = $script:PcName
    user = $env:USERNAME
    started = $script:StartedAt.ToString('s')
    os = [Environment]::OSVersion.VersionString
    powershell = $PSVersionTable.PSVersion.ToString()
    requested_steps = @($script:StepSet.Keys)
    steps = [ordered]@{}
}

# ---- Win32 helpers (foreground check + 64-bit safe SendInput with full INPUT union) ---------------------------------
if (-not ('PhntWriteProbe.Win32' -as [type])) {
    $win32Code = @'
using System;
using System.Runtime.InteropServices;

namespace PhntWriteProbe {
    public static class Win32 {
        [DllImport("user32.dll")]
        public static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

        [DllImport("user32.dll")]
        [return: MarshalAs(UnmanagedType.Bool)]
        public static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        public static extern uint MapVirtualKey(uint uCode, uint uMapType);

        [DllImport("user32.dll", SetLastError = true)]
        public static extern uint SendInput(uint nInputs, INPUT[] pInputs, int cbSize);

        public const uint INPUT_KEYBOARD = 1;
        public const uint KEYEVENTF_EXTENDEDKEY = 0x0001;
        public const uint KEYEVENTF_KEYUP = 0x0002;

        [StructLayout(LayoutKind.Sequential)]
        public struct MOUSEINPUT {
            public int dx;
            public int dy;
            public uint mouseData;
            public uint dwFlags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct KEYBDINPUT {
            public ushort wVk;
            public ushort wScan;
            public uint dwFlags;
            public uint time;
            public IntPtr dwExtraInfo;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct HARDWAREINPUT {
            public uint uMsg;
            public ushort wParamL;
            public ushort wParamH;
        }

        [StructLayout(LayoutKind.Explicit)]
        public struct InputUnion {
            [FieldOffset(0)] public MOUSEINPUT mi;
            [FieldOffset(0)] public KEYBDINPUT ki;
            [FieldOffset(0)] public HARDWAREINPUT hi;
        }

        [StructLayout(LayoutKind.Sequential)]
        public struct INPUT {
            public uint type;
            public InputUnion U;
        }

        private static INPUT KeyEvent(ushort vk, bool keyUp, bool extended) {
            INPUT inp = new INPUT();
            inp.type = INPUT_KEYBOARD;
            inp.U.ki.wVk = vk;
            inp.U.ki.wScan = (ushort)MapVirtualKey(vk, 0);
            uint flags = 0;
            if (extended) flags |= KEYEVENTF_EXTENDEDKEY;
            if (keyUp) flags |= KEYEVENTF_KEYUP;
            inp.U.ki.dwFlags = flags;
            return inp;
        }

        public static int LastSendError = 0;

        public static int InputStructSize() {
            return Marshal.SizeOf(typeof(INPUT));
        }

        public static uint SendKey(ushort vk, bool extended) {
            INPUT[] inputs = new INPUT[] {
                KeyEvent(vk, false, extended),
                KeyEvent(vk, true, extended)
            };
            LastSendError = 0;
            uint sent = SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(INPUT)));
            if (sent != (uint)inputs.Length) LastSendError = Marshal.GetLastWin32Error();
            return sent;
        }

        public static uint SendCtrlKey(ushort vk, bool extended) {
            const ushort VK_CONTROL = 0x11;
            INPUT[] inputs = new INPUT[] {
                KeyEvent(VK_CONTROL, false, false),
                KeyEvent(vk, false, extended),
                KeyEvent(vk, true, extended),
                KeyEvent(VK_CONTROL, true, false)
            };
            LastSendError = 0;
            uint sent = SendInput((uint)inputs.Length, inputs, Marshal.SizeOf(typeof(INPUT)));
            if (sent != (uint)inputs.Length) LastSendError = Marshal.GetLastWin32Error();
            return sent;
        }

        public static uint ForegroundPid() {
            IntPtr h = GetForegroundWindow();
            if (h == IntPtr.Zero) return 0;
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            return pid;
        }
    }
}
'@
    Add-Type -TypeDefinition $win32Code -Language CSharp
}

# ---- Logging & prompts ----------------------------------------------------------------------------------------------
function Write-Log {
    param([string]$Message, [string]$Color = '')
    $tsLine = (Get-Date).ToString('HH:mm:ss.fff') + '  ' + $Message
    if ($Color) { Write-Host $tsLine -ForegroundColor $Color }
    else { Write-Host $tsLine }
    [IO.File]::AppendAllText($script:LogTxt, $tsLine + "`r`n", $script:Utf8NoBom)
}

function Save-Report {
    try {
        [IO.File]::WriteAllText($script:LogJson, ($script:Report | ConvertTo-Json -Depth 10), $script:Utf8NoBom)
    } catch {
        Write-Log "WARN: failed to save JSON report: $($_.Exception.Message)" 'Yellow'
    }
}

function Get-ForegroundInfo {
    $fgPid = [int][PhntWriteProbe.Win32]::ForegroundPid()
    $fgName = ''
    if ($fgPid -gt 0) {
        try { $fgName = (Get-Process -Id $fgPid -ErrorAction Stop).ProcessName } catch { }
    }
    return [ordered]@{ pid = $fgPid; process = $fgName; is_self = ($fgPid -eq $PID) }
}

function Ask-Action {
    param([string]$Heading, [string]$Detail)
    Write-Host ''
    Write-Host "=== $Heading ===" -ForegroundColor Cyan
    if ($Detail) { Write-Host $Detail }
    $ans = Read-Host 'Action: [Enter]=run, [s]=skip, [q]=quit'
    $trimmed = if ($null -eq $ans) { 'q' } else { $ans.Trim().ToLowerInvariant() }
    if ($trimmed -eq 'q') {
        Write-Log "User quit before: $Heading" 'Yellow'
        throw 'USER_QUIT'
    }
    if ($trimmed -eq 's' -or $trimmed -eq 'n') {
        Write-Log "Skipped: $Heading" 'Yellow'
        return $false
    }
    Write-Log "Confirmed: $Heading" 'Green'
    return $true
}

function Clip-Text {
    param([object]$TextObj, [int]$Limit = 160)
    if ($null -eq $TextObj) { return $null }
    $strVal = [string]$TextObj
    if ($strVal.Length -gt $Limit) { return $strVal.Substring(0, $Limit) + '...' }
    return $strVal
}

# ---- UI Automation helpers ------------------------------------------------------------------------------------------
function Find-PhenomWindow {
    $aeType = [System.Windows.Automation.AutomationElement]
    $tops = $aeType::RootElement.FindAll(
        [System.Windows.Automation.TreeScope]::Children,
        [System.Windows.Automation.Condition]::TrueCondition
    )
    $seen = New-Object System.Collections.ArrayList
    foreach ($topWin in $tops) {
        try {
            $cur = $topWin.Current
            $pName = ''
            try { $pName = (Get-Process -Id $cur.ProcessId -ErrorAction Stop).ProcessName } catch { }
            [void]$seen.Add([ordered]@{ title = (Clip-Text $cur.Name 100); process = $pName; pid = $cur.ProcessId })
            $procMatch = (-not $Process) -or ($pName -match $Process)
            $titleMatch = ($cur.Name -match $Match) -or ($pName -match $Match)
            if ($procMatch -and $titleMatch) {
                return [ordered]@{
                    element = $topWin
                    title = $cur.Name
                    process = $pName
                    pid = $cur.ProcessId
                    hwnd = [IntPtr]$cur.NativeWindowHandle
                    framework = $cur.FrameworkId
                }
            }
        } catch { }
    }
    Write-Log "No window found matching Process='$Process' and Match='$Match'. Windows seen:" 'Red'
    foreach ($item in $seen) {
        Write-Log ("  '{0}' (process={1}, pid={2})" -f $item.title, $item.process, $item.pid)
    }
    return $null
}

function Strip-QmlSuffix {
    param([string]$ClassName)
    if (-not $ClassName) { return '' }
    return ($ClassName -replace '_QMLTYPE_\d+$', '')
}

function Read-Node {
    param($Elem, [int]$Depth, [string]$Ancestry)
    $cur = $Elem.Current
    $rectObj = $cur.BoundingRectangle
    $rectArr = $null
    if (-not $rectObj.IsEmpty -and -not [double]::IsInfinity($rectObj.Width) -and -not [double]::IsInfinity($rectObj.X)) {
        $rectArr = @([int]$rectObj.X, [int]$rectObj.Y, [int]$rectObj.Width, [int]$rectObj.Height)
    }
    $patList = @()
    try {
        $patList = @($Elem.GetSupportedPatterns() | ForEach-Object {
            $_.ProgrammaticName -replace 'PatternIdentifiers\.Pattern$', ''
        })
    } catch { }
    $valText = $null
    $valRO = $null
    $togState = $null
    $rngInfo = $null
    foreach ($patName in $patList) {
        try {
            switch ($patName) {
                'Value' {
                    $vp = $Elem.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current
                    $valText = Clip-Text $vp.Value 160
                    $valRO = $vp.IsReadOnly
                }
                'Toggle' {
                    $togState = [string]$Elem.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Current.ToggleState
                }
                'RangeValue' {
                    $rp = $Elem.GetCurrentPattern([System.Windows.Automation.RangeValuePattern]::Pattern).Current
                    $rngInfo = [ordered]@{ value = $rp.Value; min = $rp.Minimum; max = $rp.Maximum; readonly = $rp.IsReadOnly }
                }
            }
        } catch { }
    }
    $clsStr = Clip-Text $cur.ClassName 120
    return [ordered]@{
        el = $Elem
        depth = $Depth
        ancestry = $Ancestry
        type = ($cur.ControlType.ProgrammaticName -replace '^ControlType\.', '')
        name = (Clip-Text $cur.Name 160)
        id = (Clip-Text $cur.AutomationId 120)
        class = $clsStr
        class_base = (Strip-QmlSuffix $clsStr)
        enabled = [bool]$cur.IsEnabled
        offscreen = [bool]$cur.IsOffscreen
        focusable = [bool]$cur.IsKeyboardFocusable
        rect = $rectArr
        patterns = $patList
        value = $valText
        value_readonly = $valRO
        toggle = $togState
        range = $rngInfo
    }
}

function Walk-PhenomTree {
    param($TopElem)
    $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
    $nodes = New-Object System.Collections.ArrayList
    $stack = New-Object System.Collections.Stack
    $stack.Push(@($TopElem, 0, ''))
    while ($stack.Count -gt 0 -and $nodes.Count -lt $MaxNodes) {
        $frame = $stack.Pop()
        $elCur = $frame[0]
        $dep = [int]$frame[1]
        $anc = [string]$frame[2]
        try {
            $nd = Read-Node $elCur $dep $anc
            [void]$nodes.Add($nd)
            $seg = "$($nd.type).$($nd.class_base)"
            if ($nd.id) { $seg += "#$($nd.id)" }
            $nextAnc = if ($anc) { "$anc/$seg" } else { $seg }
        } catch {
            continue
        }
        $kids = New-Object System.Collections.ArrayList
        try {
            $child = $walker.GetFirstChild($elCur)
            while ($null -ne $child) {
                [void]$kids.Add($child)
                $child = $walker.GetNextSibling($child)
            }
        } catch { }
        for ($idx = $kids.Count - 1; $idx -ge 0; $idx--) {
            $stack.Push(@($kids[$idx], ($dep + 1), $nextAnc))
        }
    }
    return $nodes
}

function Node-Summary {
    param($NodeItem)
    return [ordered]@{
        type = $NodeItem.type
        name = $NodeItem.name
        id = $NodeItem.id
        class_base = $NodeItem.class_base
        enabled = $NodeItem.enabled
        offscreen = $NodeItem.offscreen
        patterns = $NodeItem.patterns
        value = $NodeItem.value
        value_readonly = $NodeItem.value_readonly
        toggle = $NodeItem.toggle
        rect = $NodeItem.rect
        ancestry = $NodeItem.ancestry
    }
}

function Get-DatabarSnapshot {
    param([object[]]$TreeNodes)
    if ($null -eq $TreeNodes) { $TreeNodes = @() }
    $edits = New-Object System.Collections.ArrayList
    $texts = New-Object System.Collections.ArrayList
    foreach ($nd in $TreeNodes) {
        if ($nd.type -eq 'Edit') {
            [void]$edits.Add([ordered]@{
                id = $nd.id; class_base = $nd.class_base; name = $nd.name; value = $nd.value
                readonly = $nd.value_readonly; enabled = $nd.enabled; offscreen = $nd.offscreen
                in_databar = ($nd.ancestry -match 'Databar')
            })
        } elseif ($nd.type -eq 'Text' -and $nd.ancestry -match 'Databar' -and $nd.name) {
            [void]$texts.Add($nd.name)
        }
    }
    return [ordered]@{ edits = @($edits); databar_texts = @($texts) }
}

function Get-SliderSnapshot {
    param([object[]]$TreeNodes)
    if ($null -eq $TreeNodes) { $TreeNodes = @() }
    $sliders = New-Object System.Collections.ArrayList
    foreach ($nd in $TreeNodes) {
        if ($null -ne $nd.range) {
            [void]$sliders.Add([ordered]@{
                type = $nd.type; class_base = $nd.class_base; name = $nd.name; id = $nd.id
                value = $nd.range.value; min = $nd.range.min; max = $nd.range.max
            })
        }
    }
    return @($sliders)
}

function Format-NodeShort {
    param($NodeItem)
    $s = "$($NodeItem.type) .$($NodeItem.class_base)"
    if ($NodeItem.id) { $s += " #$($NodeItem.id)" }
    if ($NodeItem.name) { $s += " '$($NodeItem.name)'" }
    if ($null -ne $NodeItem.value) { $s += " = '$($NodeItem.value)'" }
    if ($null -ne $NodeItem.toggle) { $s += " [toggle=$($NodeItem.toggle)]" }
    if (-not $NodeItem.enabled) { $s += ' (disabled)' }
    if ($NodeItem.offscreen) { $s += ' (offscreen)' }
    if ($NodeItem.patterns.Count -gt 0) { $s += ' {' + ($NodeItem.patterns -join ',') + '}' }
    return $s
}

# ---- Gallery / TIFF discovery helpers -------------------------------------------------------------------------------
function Get-CandidateGalleryDirs {
    $dirs = New-Object System.Collections.ArrayList
    if ($GalleryDir) {
        if (Test-Path -LiteralPath $GalleryDir) { [void]$dirs.Add($GalleryDir) }
        return @($dirs)
    }
    $roots = @(
        [Environment]::GetFolderPath('MyPictures'),
        [Environment]::GetFolderPath('MyDocuments'),
        [Environment]::GetFolderPath('Desktop'),
        'C:\Users\Public\Pictures',
        'C:\Users\Public\Documents',
        'C:\Phenom',
        'C:\PhenomData',
        'C:\PhenomImages',
        'C:\Data',
        'C:\Images',
        $env:USERPROFILE,
        $env:LOCALAPPDATA,
        $env:ProgramData,
        'D:\'
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -Unique
    foreach ($rt in $roots) {
        if ($rt -eq $env:ProgramData -or $rt -eq $env:LOCALAPPDATA -or $rt -eq $env:USERPROFILE -or $rt -eq 'D:\') {
            foreach ($sub in @(Get-ChildItem -LiteralPath $rt -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'Phenom|Thermo|FEI|Archive|Gallery|Images|SEM' })) {
                [void]$dirs.Add($sub.FullName)
            }
        } else {
            [void]$dirs.Add($rt)
        }
    }
    return @($dirs | Select-Object -Unique)
}

function Find-NewTiffs {
    param([string[]]$SearchRoots, [datetime]$Since)
    $hits = New-Object System.Collections.ArrayList
    foreach ($rt in $SearchRoots) {
        try {
            $files = @(Get-ChildItem -LiteralPath $rt -Recurse -File -Filter '*.tif*' -ErrorAction SilentlyContinue | Where-Object {
                ($_.Extension -match '^\.tiff?$') -and ($_.LastWriteTime -ge $Since)
            })
            foreach ($fi in $files) {
                [void]$hits.Add($fi)
            }
        } catch { }
    }
    return @($hits | Sort-Object LastWriteTime -Descending)
}

function Inspect-FeiTiff {
    param([string]$FilePath)
    $info = [ordered]@{ path = $FilePath; bytes = 0; has_fei_xml = $false; sample_position = $null; beam_shift = $null; pixel_width = $null; wd = $null; hv = $null }
    try {
        $fi = Get-Item -LiteralPath $FilePath -ErrorAction Stop
        $info.bytes = [long]$fi.Length
        # Read head + tail (FeiImage XML tag 34683 sits near the start or end of the TIFF)
        $fs = [IO.File]::Open($FilePath, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]'ReadWrite, Delete')
        try {
            $chunkLen = [int][math]::Min([long]$fs.Length, [long]262144)
            $headBuf = New-Object byte[] $chunkLen
            [void]$fs.Read($headBuf, 0, $chunkLen)
            $text = [Text.Encoding]::UTF8.GetString($headBuf)
            if ($fs.Length -gt $chunkLen) {
                $tailStart = [math]::Max([long]0, [long]($fs.Length - 262144))
                [void]$fs.Seek($tailStart, [IO.SeekOrigin]::Begin)
                $tailBuf = New-Object byte[] ([int]($fs.Length - $tailStart))
                [void]$fs.Read($tailBuf, 0, $tailBuf.Length)
                $text = $text + "`n" + [Text.Encoding]::UTF8.GetString($tailBuf)
            }
        } finally {
            $fs.Dispose()
        }
        if ($text -match '<FeiImage\b') {
            $info.has_fei_xml = $true
            if ($text -match '<samplePosition[^>]*>[\s\S]{0,200}?</samplePosition>') { $info.sample_position = Clip-Text ($Matches[0] -replace '\s+', ' ') 160 }
            if ($text -match '<beamShift[^>]*>[\s\S]{0,200}?</beamShift>') { $info.beam_shift = Clip-Text ($Matches[0] -replace '\s+', ' ') 160 }
            if ($text -match '<pixelWidth[^>]*>[^<]+</pixelWidth>') { $info.pixel_width = $Matches[0] }
            if ($text -match '<workingDistance[^>]*>[^<]+</workingDistance>') { $info.wd = $Matches[0] }
            if ($text -match '<highVoltage[^>]*>[^<]+</highVoltage>') { $info.hv = $Matches[0] }
        }
    } catch {
        $info.error = $_.Exception.Message
    }
    return $info
}

# ---- Step W0: Baseline Inventory (Read-Only) ------------------------------------------------------------------------
function Run-StepW0 {
    param($Win)
    $nodes = @(Walk-PhenomTree $Win.element)
    $edits = @($nodes | Where-Object { $_.type -eq 'Edit' })
    $presets = @($nodes | Where-Object { $_.id -match '^(highTensionButton|spotSizeButton|detectorModeButton|averagingButton|acquireSizeButton)' })
    $actBtns = @($nodes | Where-Object {
        $_.type -eq 'Button' -and (
            $_.class_base -match 'Acquire|Focus|Contrast|Magnify|MoveTo|Eject|Settings|Filter|Cancel|Stop|Abort|Probar' -or
            $_.name -match 'Cancel|Stop|Abort|Acquire|Focus|NavCam|SEM|Eject'
        )
    })
    $databar = Get-DatabarSnapshot $nodes
    Write-Log "W0 inventory: $($nodes.Count) nodes | $($edits.Count) Edits | $($presets.Count) preset controls | $($actBtns.Count) action buttons" 'Cyan'
    Write-Log ('  Databar texts: ' + ($databar.databar_texts -join ' | '))
    for ($i = 0; $i -lt $edits.Count; $i++) {
        $eNd = $edits[$i]
        Write-Log ("  Edit[{0}]: {1}  (in_databar={2}, readonly={3})" -f $i, (Format-NodeShort $eNd), ($eNd.ancestry -match 'Databar'), $eNd.value_readonly)
    }
    foreach ($pNd in $presets) {
        Write-Log ("  Preset:  {0}" -f (Format-NodeShort $pNd))
    }
    foreach ($bNd in $actBtns) {
        Write-Log ("  Button:  {0}" -f (Format-NodeShort $bNd))
    }
    $script:Report.steps['W0'] = [ordered]@{
        node_count = $nodes.Count
        databar = $databar
        edits = @($edits | ForEach-Object { Node-Summary $_ })
        presets = @($presets | ForEach-Object { Node-Summary $_ })
        buttons = @($actBtns | ForEach-Object { Node-Summary $_ })
    }
    return $nodes
}

# ---- Step W1: Databar SetValue (FW, Mag, optional WD) ---------------------------------------------------------------
function Test-EditSetValue {
    param($Win, [string]$Label, [int]$EditIndex, [string]$NewValue)
    $nodesBefore = @(Walk-PhenomTree $Win.element)
    $editsBefore = @($nodesBefore | Where-Object { $_.type -eq 'Edit' })
    if ($EditIndex -lt 0 -or $EditIndex -ge $editsBefore.Count) {
        Write-Log "W1 ${Label}: Edit index $EditIndex out of range (have $($editsBefore.Count))" 'Red'
        return [ordered]@{ label = $Label; error = 'edit index out of range' }
    }
    $target = $editsBefore[$EditIndex]
    $origVal = [string]$target.value
    $dbBefore = Get-DatabarSnapshot $nodesBefore
    $res = [ordered]@{
        label = $Label
        edit_index = $EditIndex
        orig_value = $origVal
        new_value = $NewValue
        before = $dbBefore
        setvalue_ok = $false
        setvalue_error = $null
        fg_after_setvalue = $null
        after_setvalue = $null
        enter_tested = $false
        after_enter = $null
        restored = $false
        after_restore = $null
    }
    Write-Log ("W1 {0}: Edit[{1}] '{2}' -> '{3}' via ValuePattern.SetValue (PowerShell keeps focus)" -f $Label, $EditIndex, $origVal, $NewValue)
    try {
        $vp = $target.el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        $vp.SetValue($NewValue)
        $res.setvalue_ok = $true
    } catch {
        $res.setvalue_error = $_.Exception.Message
        Write-Log "W1 ${Label}: SetValue FAILED: $($res.setvalue_error)" 'Red'
        return $res
    }
    Start-Sleep -Milliseconds 1500
    $res.fg_after_setvalue = Get-ForegroundInfo
    $nodesAfter = @(Walk-PhenomTree $Win.element)
    $res.after_setvalue = Get-DatabarSnapshot $nodesAfter
    $editsAfter = @($nodesAfter | Where-Object { $_.type -eq 'Edit' })
    $gotVal = if ($EditIndex -lt $editsAfter.Count) { [string]$editsAfter[$EditIndex].value } else { '<missing>' }
    Write-Log ("W1 {0}: after SetValue -> Edit[{1}]='{2}' | fg={3} | databar edits={4}" -f $Label, $EditIndex, $gotVal, $res.fg_after_setvalue.process, (($res.after_setvalue.edits | ForEach-Object { $_.value }) -join ', '))

    if (Ask-Action "W1 ($Label) optional Enter commit" "Did the live image change from SetValue alone? Press [Enter] to test SetFocus + SendInput(Enter) on Edit[$EditIndex] to see if Qt commits on Enter, or [s] to skip straight to restore.") {
        $res.enter_tested = $true
        try {
            $editsNow = @(Walk-PhenomTree $Win.element | Where-Object { $_.type -eq 'Edit' })
            [void][PhntWriteProbe.Win32]::SetForegroundWindow($Win.hwnd)
            Start-Sleep -Milliseconds 150
            $editsNow[$EditIndex].el.SetFocus()
            Start-Sleep -Milliseconds 150
            $sent = [PhntWriteProbe.Win32]::SendKey(0x0D, $false)   # VK_RETURN
            $errCode = [PhntWriteProbe.Win32]::LastSendError
            Write-Log "W1 ${Label}: sent Enter (SendInput=$sent, win32_err=$errCode)"
        } catch {
            Write-Log "W1 ${Label}: Enter send error: $($_.Exception.Message)" 'Yellow'
        }
        Start-Sleep -Milliseconds 1500
        $res.after_enter = Get-DatabarSnapshot @(Walk-PhenomTree $Win.element)
        Write-Log ("W1 {0}: after Enter -> databar edits={1}" -f $Label, (($res.after_enter.edits | ForEach-Object { $_.value }) -join ', '))
    }

    # Restore original value
    Write-Log "W1 ${Label}: restoring Edit[$EditIndex] -> '$origVal'"
    try {
        $editsRes = @(Walk-PhenomTree $Win.element | Where-Object { $_.type -eq 'Edit' })
        $vpRes = $editsRes[$EditIndex].el.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern)
        $vpRes.SetValue($origVal)
        if ($res.enter_tested) {
            [void][PhntWriteProbe.Win32]::SetForegroundWindow($Win.hwnd)
            Start-Sleep -Milliseconds 150
            $editsRes[$EditIndex].el.SetFocus()
            Start-Sleep -Milliseconds 150
            [void][PhntWriteProbe.Win32]::SendKey(0x0D, $false)
        }
        Start-Sleep -Milliseconds 1200
        $res.after_restore = Get-DatabarSnapshot @(Walk-PhenomTree $Win.element)
        $res.restored = $true
        Write-Log ("W1 {0}: after restore -> databar edits={1}" -f $Label, (($res.after_restore.edits | ForEach-Object { $_.value }) -join ', '))
    } catch {
        Write-Log "W1 ${Label}: restore error: $($_.Exception.Message)" 'Red'
    }
    return $res
}

function Ask-EditIndex {
    param([string]$StepLabel, [int]$GuessedIndex)
    $rawAns = Read-Host "$StepLabel Edit index (guessed [$GuessedIndex]; [Enter]=use guessed, index number, [s]=skip, [q]=quit)"
    $tok = if ($null -eq $rawAns) { 'q' } else { $rawAns.Trim().ToLowerInvariant() }
    if ($tok -eq 'q') {
        Write-Log "User quit before: $StepLabel" 'Yellow'
        throw 'USER_QUIT'
    }
    if ($tok -eq 's' -or $tok -eq 'n') { return -2 }
    if ($tok -match '^\d+$') { return [int]$tok }
    return $GuessedIndex
}

function Run-StepW1 {
    param($Win)
    $nodes = @(Walk-PhenomTree $Win.element)
    $edits = @($nodes | Where-Object { $_.type -eq 'Edit' })
    if ($edits.Count -eq 0) {
        Write-Log 'W1: no Edit controls found' 'Yellow'
        $script:Report.steps['W1'] = [ordered]@{ skipped = 'no Edit controls found' }
        return
    }
    $dbInit = Get-DatabarSnapshot $nodes
    Write-Host ''
    Write-Log ('W1 databar texts: ' + ($dbInit.databar_texts -join ' | ')) 'Cyan'
    Write-Log 'W1 available Edit controls:' 'Cyan'
    for ($i = 0; $i -lt $edits.Count; $i++) {
        Write-Log ("  [{0}] val='{1}' readonly={2} in_databar={3} ({4})" -f $i, $edits[$i].value, $edits[$i].value_readonly, ($edits[$i].ancestry -match 'Databar'), (Format-NodeShort $edits[$i]))
    }

    # Guess Mag, FW, WD indices among databar edits (operator confirms/overrides each)
    $magIdx = -1; $fwIdx = -1; $wdIdx = -1
    for ($i = 0; $i -lt $edits.Count; $i++) {
        if (-not ($edits[$i].ancestry -match 'Databar')) { continue }
        $v = [string]$edits[$i].value
        if ($magIdx -lt 0 -and $v -match '^\s*\d+(\.\d+)?\s*[xX\u00D7]?\s*$') {
            $num = [double]($v -replace '[^0-9.]', '')
            if ($num -ge 50 -and $v -notmatch 'mm|um|\u00B5m|\u03BCm') { $magIdx = $i; continue }
        }
        if ($fwIdx -lt 0 -and $v -match '^\s*\d+(\.\d+)?\s*(mm|um|\u00B5m|\u03BCm)?\s*$') {
            $fwIdx = $i; continue
        }
        if ($wdIdx -lt 0 -and $v -match '^\s*\d+\.\d+\s*(mm)?\s*$') {
            $wdIdx = $i; continue
        }
    }

    $w1Out = [ordered]@{}
    # FW test
    $useFw = Ask-EditIndex 'W1a FW' $fwIdx
    if ($useFw -ge 0 -and $useFw -lt $edits.Count) {
        $rawFw = [string]$edits[$useFw].value
        $numMatch = [regex]::Match($rawFw, '\d+(\.\d+)?')
        if ($numMatch.Success) {
            $vNum = [double]$numMatch.Value
            $decPlaces = if ($numMatch.Value -match '\.') { 2 } else { 0 }
            $vNew = [math]::Round($vNum * 1.10, [int]$decPlaces)
            if ($vNew -eq $vNum) { $vNew = $vNum + 10 }
            $newStr = $rawFw.Substring(0, $numMatch.Index) + $vNew.ToString([Globalization.CultureInfo]::InvariantCulture) + $rawFw.Substring($numMatch.Index + $numMatch.Length)
            if (Ask-Action "W1a Databar FW SetValue" "Set Edit[$useFw] '$rawFw' -> '$newStr' (+10%) and restore.") {
                $w1Out['fw'] = Test-EditSetValue $Win 'FW' $useFw $newStr
            }
        }
    }

    # Mag test
    $nodes2 = @(Walk-PhenomTree $Win.element)
    $edits2 = @($nodes2 | Where-Object { $_.type -eq 'Edit' })
    $useMag = Ask-EditIndex 'W1b Mag' $magIdx
    if ($useMag -ge 0 -and $useMag -lt $edits2.Count) {
        $rawMag = [string]$edits2[$useMag].value
        $numMatch = [regex]::Match($rawMag, '\d+(\.\d+)?')
        if ($numMatch.Success) {
            $vNum = [double]$numMatch.Value
            $vNew = [math]::Round($vNum * 0.90, 0)
            if ($vNew -eq $vNum) { $vNew = $vNum + 20 }
            $newStr = $rawMag.Substring(0, $numMatch.Index) + $vNew.ToString([Globalization.CultureInfo]::InvariantCulture) + $rawMag.Substring($numMatch.Index + $numMatch.Length)
            if (Ask-Action "W1b Databar Mag SetValue" "Set Edit[$useMag] '$rawMag' -> '$newStr' (-10%) and restore.") {
                $w1Out['mag'] = Test-EditSetValue $Win 'Mag' $useMag $newStr
            }
        }
    }

    # Optional WD test (only with -TestWD)
    if ($TestWD) {
        $nodes3 = @(Walk-PhenomTree $Win.element)
        $edits3 = @($nodes3 | Where-Object { $_.type -eq 'Edit' })
        $useWd = Ask-EditIndex 'W1c WD' $wdIdx
        if ($useWd -ge 0 -and $useWd -lt $edits3.Count) {
            $rawWd = [string]$edits3[$useWd].value
            $numMatch = [regex]::Match($rawWd, '\d+(\.\d+)?')
            if ($numMatch.Success) {
                $vNum = [double]$numMatch.Value
                $vNew = [math]::Round($vNum + 0.02, 3)
                $newStr = $rawWd.Substring(0, $numMatch.Index) + $vNew.ToString('F3', [Globalization.CultureInfo]::InvariantCulture) + $rawWd.Substring($numMatch.Index + $numMatch.Length)
                if (Ask-Action "W1c Databar WD SetValue (+0.02 mm)" "Set Edit[$useWd] '$rawWd' -> '$newStr' (+0.02 mm) and restore.") {
                    $w1Out['wd'] = Test-EditSetValue $Win 'WD' $useWd $newStr
                }
            }
        }
    }

    $script:Report.steps['W1'] = $w1Out
}

# ---- Step W2: Settings Presets Toggle/Invoke without Stealing Focus -------------------------------------------------
function Invoke-OrToggle {
    param($Elem, [string[]]$Patterns)
    if ($Patterns -contains 'Toggle') {
        $Elem.GetCurrentPattern([System.Windows.Automation.TogglePattern]::Pattern).Toggle()
        return 'Toggle'
    }
    if ($Patterns -contains 'Invoke') {
        $Elem.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        return 'Invoke'
    }
    throw "Neither Toggle nor Invoke pattern supported ($($Patterns -join ','))"
}

function Test-PresetGroup {
    param($Win, [string]$GroupName, [string]$IdRegex, [string]$PreferTargetRegex = '')
    $nodes = @(Walk-PhenomTree $Win.element)
    $group = @($nodes | Where-Object { $_.id -match $IdRegex -and $_.enabled -and ($_.patterns -contains 'Toggle' -or $_.patterns -contains 'Invoke') })
    if ($group.Count -lt 2) {
        Write-Log "W2 ${GroupName}: fewer than 2 enabled controls matching '$IdRegex' (found $($group.Count))" 'Yellow'
        return [ordered]@{ group = $GroupName; skipped = "found $($group.Count) enabled controls" }
    }
    $curOn = @($group | Where-Object { $_.toggle -eq 'On' }) | Select-Object -First 1
    $offList = @($group | Where-Object { $_.toggle -ne 'On' })
    $targetOff = $null
    if ($PreferTargetRegex -and $offList.Count -gt 0) {
        $targetOff = @($offList | Where-Object { $_.id -match $PreferTargetRegex }) | Select-Object -First 1
    }
    if (-not $targetOff) {
        $targetOff = $offList | Select-Object -First 1
    }
    if (-not $targetOff) {
        Write-Log "W2 ${GroupName}: no OFF option found to toggle" 'Yellow'
        return [ordered]@{ group = $GroupName; skipped = 'no OFF option' }
    }
    $origId = if ($curOn) { $curOn.id } else { $null }
    $promptText = "Toggle '$($targetOff.id)' (currently $($targetOff.toggle), offscreen=$($targetOff.offscreen)) while PowerShell keeps focus, then restore '$origId'."
    if (-not (Ask-Action "W2 ($GroupName) background preset toggle" $promptText)) {
        return [ordered]@{ group = $GroupName; skipped = 'user skipped' }
    }
    $groupRes = [ordered]@{
        group = $GroupName
        orig_id = $origId
        target_id = $targetOff.id
        target_offscreen_before = $targetOff.offscreen
        fg_before = (Get-ForegroundInfo)
        method = $null
        error = $null
        fg_after = $null
        states_after = $null
        databar_after = $null
        restored = $false
        states_restored = $null
    }
    try {
        $freshTarget = @(Walk-PhenomTree $Win.element | Where-Object { $_.id -eq $targetOff.id }) | Select-Object -First 1
        if (-not $freshTarget) { throw "control '$($targetOff.id)' vanished before toggle" }
        $groupRes.method = Invoke-OrToggle $freshTarget.el $freshTarget.patterns
        Start-Sleep -Milliseconds 800
        $groupRes.fg_after = Get-ForegroundInfo
        $nodesAfter = @(Walk-PhenomTree $Win.element)
        $grpAfter = @($nodesAfter | Where-Object { $_.id -match $IdRegex })
        $groupRes.states_after = @($grpAfter | ForEach-Object { [ordered]@{ id = $_.id; toggle = $_.toggle; enabled = $_.enabled; offscreen = $_.offscreen } })
        $groupRes.databar_after = (Get-DatabarSnapshot $nodesAfter).databar_texts
        Write-Log ("W2 {0}: {1}('{2}') -> fg={3} | states={4}" -f $GroupName, $groupRes.method, $targetOff.id, $groupRes.fg_after.process, (($groupRes.states_after | ForEach-Object { "$($_.id)=$($_.toggle)" }) -join ', '))
    } catch {
        $groupRes.error = $_.Exception.Message
        Write-Log "W2 ${GroupName}: FAILED: $($groupRes.error)" 'Red'
        return $groupRes
    }
    if ($origId) {
        try {
            $nodesBack = @(Walk-PhenomTree $Win.element)
            $origNode = @($nodesBack | Where-Object { $_.id -eq $origId }) | Select-Object -First 1
            if ($origNode) {
                [void](Invoke-OrToggle $origNode.el $origNode.patterns)
                Start-Sleep -Milliseconds 800
                $grpBack = @(Walk-PhenomTree $Win.element | Where-Object { $_.id -match $IdRegex })
                $groupRes.states_restored = @($grpBack | ForEach-Object { [ordered]@{ id = $_.id; toggle = $_.toggle } })
                $groupRes.restored = $true
                Write-Log ("W2 {0}: restored '{1}' -> states={2}" -f $GroupName, $origId, (($groupRes.states_restored | ForEach-Object { "$($_.id)=$($_.toggle)" }) -join ', '))
            }
        } catch {
            Write-Log "W2 ${GroupName}: restore error: $($_.Exception.Message)" 'Red'
        }
    }
    return $groupRes
}

function Run-StepW2 {
    param($Win)
    $nodes = @(Walk-PhenomTree $Win.element)
    $presetNodes = @($nodes | Where-Object { $_.id -match '^(highTensionButton|spotSizeButton|detectorModeButton|averagingButton|acquireSizeButton)' })
    $w2 = [ordered]@{
        presets_present_initially = $presetNodes.Count
        presets_offscreen_initially = @($presetNodes | Where-Object { $_.offscreen }).Count
        drawer_opened_manually = $false
        tests = [ordered]@{}
    }
    Write-Log "W2: presets currently in tree=$($w2.presets_present_initially) (offscreen=$($w2.presets_offscreen_initially))" 'Cyan'
    if ($presetNodes.Count -eq 0) {
        Write-Log 'W2: settings drawer appears closed (preset checkboxes absent from tree).' 'Yellow'
        if (Ask-Action 'W2 Open settings drawer' 'Please open the operational settings panel in the Phenom UI (press O/T or click the settings icon), then click back into this PowerShell window and press [Enter] (or [s] to skip W2).') {
            $w2.drawer_opened_manually = $true
        } else {
            $script:Report.steps['W2'] = $w2
            return
        }
    }
    $w2.tests['averaging'] = Test-PresetGroup $Win 'averaging' '^averagingButton\(' 'Live|Medium'
    $w2.tests['acquire_size'] = Test-PresetGroup $Win 'acquire_size' '^acquireSizeButton\(' '960|1920'
    $w2.tests['detector'] = Test-PresetGroup $Win 'detector' '^detectorModeButton\((All|Topo)\)'
    $script:Report.steps['W2'] = $w2
}

# ---- Step W3: Action Buttons + Live UI Polling + Gallery TIFF Watch + Optional Abort --------------------------------
function Watch-ActionButton {
    param($Win, [string]$Label, [string]$ClassPrefix, [int]$MaxWaitSec = 30, [switch]$WatchTiffs)
    $nodes0 = @(Walk-PhenomTree $Win.element)
    $btn = @($nodes0 | Where-Object { $_.type -eq 'Button' -and $_.class_base -eq $ClassPrefix }) | Select-Object -First 1
    if (-not $btn) {
        Write-Log "W3 ${Label}: button '.$ClassPrefix' not found" 'Yellow'
        return [ordered]@{ label = $Label; skipped = "button $ClassPrefix not found" }
    }
    $promptText = "Invoke '.$ClassPrefix' (enabled=$($btn.enabled), patterns=$($btn.patterns -join ',')) via UIA while PowerShell keeps focus, and poll UIA every 250 ms up to ${MaxWaitSec}s."
    if (-not (Ask-Action "W3 ($Label) UIA Invoke" $promptText)) {
        return [ordered]@{ label = $Label; skipped = 'user skipped' }
    }
    $nodes0 = @(Walk-PhenomTree $Win.element)
    $btn = @($nodes0 | Where-Object { $_.type -eq 'Button' -and $_.class_base -eq $ClassPrefix }) | Select-Object -First 1
    if (-not $btn) {
        Write-Log "W3 ${Label}: button '.$ClassPrefix' vanished before Invoke" 'Red'
        return [ordered]@{ label = $Label; error = "button $ClassPrefix vanished before Invoke" }
    }
    $galleryRoots = if ($WatchTiffs) { @(Get-CandidateGalleryDirs) } else { @() }
    $tStart = Get-Date
    $baseBtns = @($nodes0 | Where-Object { $_.type -eq 'Button' } | ForEach-Object { "$($_.class_base)|$($_.name)|$($_.id)" } | Sort-Object -Unique)
    $baseTexts = @($nodes0 | Where-Object { $_.type -eq 'Text' -and $_.name } | ForEach-Object { $_.name } | Sort-Object -Unique)
    $res = [ordered]@{
        label = $Label
        button_class = $ClassPrefix
        fg_before = (Get-ForegroundInfo)
        invoke_ok = $false
        invoke_error = $null
        fg_after_invoke = $null
        events = (New-Object System.Collections.ArrayList)
        buttons_seen_during = @()
        cancel_candidates = @()
        elapsed_s = 0.0
        databar_before = (Get-DatabarSnapshot $nodes0)
        databar_after = $null
        sliders_before = @(Get-SliderSnapshot $nodes0)
        sliders_after = @()
        gallery_roots = $galleryRoots
        new_tiffs = @()
    }
    try {
        $btn.el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
        $res.invoke_ok = $true
        $res.fg_after_invoke = Get-ForegroundInfo
        Write-Log "W3 ${Label}: invoked '.$ClassPrefix' (fg=$($res.fg_after_invoke.process))" 'Green'
    } catch {
        $res.invoke_error = $_.Exception.Message
        Write-Log "W3 ${Label}: Invoke FAILED: $($res.invoke_error)" 'Red'
        return $res
    }

    $seenBusy = $false
    $quietPolls = 0
    $prevSig = ''
    $duringBtns = @{}
    $cancelMap = @{}
    $pollStart = Get-Date
    while (((Get-Date) - $pollStart).TotalSeconds -lt $MaxWaitSec) {
        Start-Sleep -Milliseconds 250
        $elapsed = [math]::Round(((Get-Date) - $pollStart).TotalSeconds, 2)
        $curNodes = @(Walk-PhenomTree $Win.element)
        $curBtn = @($curNodes | Where-Object { $_.type -eq 'Button' -and $_.class_base -eq $ClassPrefix }) | Select-Object -First 1
        $curBtns = @($curNodes | Where-Object { $_.type -eq 'Button' })
        $curTexts = @($curNodes | Where-Object { $_.type -eq 'Text' -and $_.name } | ForEach-Object { $_.name } | Sort-Object -Unique)
        $newTexts = @($curTexts | Where-Object { $baseTexts -notcontains $_ })
        $newBtnDescs = New-Object System.Collections.ArrayList
        foreach ($bItem in $curBtns) {
            $bKey = "$($bItem.class_base)|$($bItem.name)|$($bItem.id)"
            if ($baseBtns -notcontains $bKey) {
                $desc = Format-NodeShort $bItem
                [void]$newBtnDescs.Add($desc)
                $duringBtns[$desc] = $true
                if ($desc -match 'Cancel|Stop|Abort|Close') { $cancelMap[$desc] = (Node-Summary $bItem) }
            }
        }
        $placeholders = @($curNodes | Where-Object { $_.class_base -match 'Placeholder|Busy|Progress' } | ForEach-Object { $_.class_base } | Sort-Object -Unique)
        $btnState = if (-not $curBtn) { 'ABSENT' } elseif (-not $curBtn.enabled) { 'DISABLED' } else { 'ENABLED' }
        $busyTextHits = @($newTexts | Where-Object { $_ -match 'Acquiring|Performing|Auto Focus|Contrast|Moving|Preparing' })
        $isBusyNow = ($btnState -ne 'ENABLED') -or ($busyTextHits.Count -gt 0)
        if ($isBusyNow) { $seenBusy = $true; $quietPolls = 0 }
        else { $quietPolls++ }

        $sig = "$btnState|$($newTexts -join ';')|$($newBtnDescs -join ';')|$($placeholders -join ',')"
        if ($sig -ne $prevSig) {
            $ev = [ordered]@{ t_s = $elapsed; btn = $btnState; new_texts = $newTexts; new_buttons = @($newBtnDescs); indicators = $placeholders }
            [void]$res.events.Add($ev)
            Write-Log ("  t={0,5:F2}s  btn={1}  texts=[{2}]  new_btns=[{3}]  ind=[{4}]" -f $elapsed, $btnState, ($newTexts -join ' | '), ($newBtnDescs -join ' | '), ($placeholders -join ','))
            $prevSig = $sig
        }
        if ($seenBusy -and (-not $isBusyNow) -and $quietPolls -ge 6) {
            break
        }
        if ((-not $seenBusy) -and $elapsed -ge 8.0) {
            Write-Log "  t=${elapsed}s  no busy state detected after 8s; stopping poll" 'Yellow'
            break
        }
    }
    $res.elapsed_s = [math]::Round(((Get-Date) - $pollStart).TotalSeconds, 2)
    $res.buttons_seen_during = @($duringBtns.Keys)
    $res.cancel_candidates = @($cancelMap.Values)
    $nodesEnd = @(Walk-PhenomTree $Win.element)
    $res.databar_after = Get-DatabarSnapshot $nodesEnd
    $res.sliders_after = @(Get-SliderSnapshot $nodesEnd)
    Write-Log ("W3 {0}: done in {1}s | cancel candidates={2}" -f $Label, $res.elapsed_s, $res.cancel_candidates.Count) 'Cyan'
    if ($res.sliders_before.Count -gt 0 -and $res.sliders_after.Count -eq $res.sliders_before.Count) {
        $changedSliders = New-Object System.Collections.ArrayList
        for ($si = 0; $si -lt $res.sliders_before.Count; $si++) {
            $sb = $res.sliders_before[$si]; $sa = $res.sliders_after[$si]
            if ($sb.value -ne $sa.value) {
                [void]$changedSliders.Add(("{0}({1}): {2} -> {3}" -f $sb.class_base, $sb.name, $sb.value, $sa.value))
            }
        }
        if ($changedSliders.Count -gt 0) {
            Write-Log ('  Slider changes: ' + ($changedSliders -join ' | '))
        }
    }

    if ($WatchTiffs) {
        Write-Log ("W3 {0}: scanning for new .tif/.tiff in {1} root(s): {2}" -f $Label, $galleryRoots.Count, ($galleryRoots -join '; '))
        $foundTiffs = @()
        $scanStart = Get-Date
        for ($tryIdx = 0; $tryIdx -lt 6; $tryIdx++) {
            $foundTiffs = @(Find-NewTiffs $galleryRoots ($tStart.AddSeconds(-3)))
            if ($foundTiffs.Count -gt 0) { break }
            if (((Get-Date) - $scanStart).TotalSeconds -ge 15.0) { break }
            Start-Sleep -Milliseconds 1000
        }
        if ($foundTiffs.Count -eq 0) {
            Write-Log "W3 ${Label}: no new TIFF found automatically in default roots. If you know the Pure's save folder, re-run with -GalleryDir <path>." 'Yellow'
        } else {
            $inspected = New-Object System.Collections.ArrayList
            foreach ($tf in ($foundTiffs | Select-Object -First 5)) {
                $sz1 = [long]$tf.Length
                Start-Sleep -Milliseconds 500
                $sz2 = [long](Get-Item -LiteralPath $tf.FullName).Length
                $meta = Inspect-FeiTiff $tf.FullName
                $meta.stable_after_500ms = ($sz1 -eq $sz2)
                $meta.last_write = $tf.LastWriteTime.ToString('s')
                [void]$inspected.Add($meta)
                Write-Log ("  TIFF: {0} ({1} bytes, stable={2}, FeiImage={3}, pos={4}, shift={5})" -f $meta.path, $meta.bytes, $meta.stable_after_500ms, $meta.has_fei_xml, $meta.sample_position, $meta.beam_shift) 'Green'
            }
            $res.new_tiffs = @($inspected)
        }
    }
    $res.events = @($res.events)
    return $res
}

function Run-StepW3 {
    param($Win)
    $w3 = [ordered]@{}
    $w3['auto_cb'] = Watch-ActionButton $Win 'AutoContrastBrightness' 'SemContrastBrightnessButton' 15
    $w3['auto_focus'] = Watch-ActionButton $Win 'AutoFocus' 'SemFocusButton' 25
    $w3['acquire'] = Watch-ActionButton $Win 'Acquire' 'AcquireButton' 90 -WatchTiffs

    # Optional Abort / STOP check during acquisition
    if (Ask-Action 'W3d Optional Acquire Abort/STOP test' 'Invoke AcquireButton, wait 2 s into acquisition, list any active Cancel/Abort button (and invoke it if found, else test Escape). Tip: best tested at Medium/High averaging so acquisition lasts >3 s; press [s] to skip.') {
        $ab = [ordered]@{ invoked = $false; active_buttons = @(); cancel_clicked = $null; escaped = $false; elapsed_s = 0.0 }
        $nodes0 = @(Walk-PhenomTree $Win.element)
        $acqBtn = @($nodes0 | Where-Object { $_.type -eq 'Button' -and $_.class_base -eq 'AcquireButton' }) | Select-Object -First 1
        if ($acqBtn) {
            $t0 = Get-Date
            $acqBtn.el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
            $ab.invoked = $true
            Start-Sleep -Milliseconds 2000
            $midNodes = @(Walk-PhenomTree $Win.element)
            $midBtns = @($midNodes | Where-Object { $_.type -eq 'Button' })
            $ab.active_buttons = @($midBtns | ForEach-Object { Format-NodeShort $_ })
            Write-Log ("W3d mid-acquire buttons ({0}): {1}" -f $midBtns.Count, ($ab.active_buttons -join ' | '))
            $cancelBtn = @($midBtns | Where-Object {
                ($_.class_base -match 'Cancel|Stop|Abort') -or ($_.name -match 'Cancel|Stop|Abort')
            }) | Select-Object -First 1
            if ($cancelBtn -and ($cancelBtn.patterns -contains 'Invoke')) {
                $cancelBtn.el.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
                $ab.cancel_clicked = Format-NodeShort $cancelBtn
                Write-Log "W3d: invoked cancel button: $($ab.cancel_clicked)" 'Green'
            } else {
                Write-Log 'W3d: no explicit Cancel/Abort button found during acquisition; sending Escape as fallback' 'Yellow'
                [void][PhntWriteProbe.Win32]::SetForegroundWindow($Win.hwnd)
                Start-Sleep -Milliseconds 150
                [void][PhntWriteProbe.Win32]::SendKey(0x1B, $false)   # VK_ESCAPE
                $ab.escaped = $true
            }
            for ($k = 0; $k -lt 40; $k++) {
                Start-Sleep -Milliseconds 250
                $back = @(Walk-PhenomTree $Win.element | Where-Object { $_.type -eq 'Button' -and $_.class_base -eq 'AcquireButton' -and $_.enabled })
                if ($back.Count -gt 0) { break }
            }
            $ab.elapsed_s = [math]::Round(((Get-Date) - $t0).TotalSeconds, 2)
            Write-Log "W3d: AcquireButton returned after $($ab.elapsed_s)s" 'Cyan'
        } else {
            $ab.error = 'AcquireButton not found'
        }
        $w3['abort'] = $ab
    }
    $script:Report.steps['W3'] = $w3
}

# ---- Step W4: Local Win32 SendInput Ctrl+Arrow (Stage U2 check) -----------------------------------------------------
function Run-StepW4 {
    param($Win)
    if (-not (Ask-Action 'W4 Local SendInput Ctrl+Right / Ctrl+Left' 'Briefly focuses PhenomUserInterface, sends Ctrl+Right (expected 10% FW step), asks what you saw on screen, then sends Ctrl+Left back.')) {
        $script:Report.steps['W4'] = [ordered]@{ skipped = 'user skipped' }
        return
    }
    $w4 = [ordered]@{
        input_struct_bytes = [PhntWriteProbe.Win32]::InputStructSize()
        databar_before = (Get-DatabarSnapshot @(Walk-PhenomTree $Win.element))
    }
    $fgOk = [PhntWriteProbe.Win32]::SetForegroundWindow($Win.hwnd)
    Start-Sleep -Milliseconds 250
    $sentRight = [PhntWriteProbe.Win32]::SendCtrlKey(0x27, $true)    # VK_RIGHT (extended)
    $errRight = [PhntWriteProbe.Win32]::LastSendError
    Start-Sleep -Milliseconds 1000
    $w4.focus_ok = $fgOk
    $w4.sendinput_ctrl_right = $sentRight
    $w4.sendinput_ctrl_right_err = $errRight
    Write-Log "W4: SetForegroundWindow=$fgOk, SendCtrlKey(VK_RIGHT)=$sentRight (win32_err=$errRight, INPUT=$($w4.input_struct_bytes)B)" 'Cyan'
    $obs = Read-Host 'W4 observation (did image move ~10% right? type yes/no/note)'
    $w4.observation_right = $obs
    Write-Log "W4 operator saw (Ctrl+Right): $obs"

    if (Ask-Action 'W4 return step (Ctrl+Left)' 'Focus PhenomUserInterface and send Ctrl+Left to return.') {
        [void][PhntWriteProbe.Win32]::SetForegroundWindow($Win.hwnd)
        Start-Sleep -Milliseconds 250
        $sentLeft = [PhntWriteProbe.Win32]::SendCtrlKey(0x25, $true) # VK_LEFT (extended)
        $errLeft = [PhntWriteProbe.Win32]::LastSendError
        Start-Sleep -Milliseconds 1000
        $w4.sendinput_ctrl_left = $sentLeft
        $w4.sendinput_ctrl_left_err = $errLeft
        Write-Log "W4: SendCtrlKey(VK_LEFT)=$sentLeft (win32_err=$errLeft)" 'Cyan'
        $obs2 = Read-Host 'W4 return observation (did image return? type yes/no/note)'
        $w4.observation_left = $obs2
        Write-Log "W4 operator saw (Ctrl+Left): $obs2"
    }
    $script:Report.steps['W4'] = $w4
}

# ---- Main -----------------------------------------------------------------------------------------------------------
Write-Log "phnt UI write probe starting on $script:PcName (PS $($PSVersionTable.PSVersion), PID $PID)" 'Cyan'
Write-Log "Transcript: $script:LogTxt"
Write-Log "JSON:       $script:LogJson"

$meProc = Get-Process -Id $PID
$hasDesktop = @(Get-Process explorer -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -eq $meProc.SessionId }).Count -gt 0
if (-not $hasDesktop) {
    Write-Log 'WARNING: no explorer.exe in this session (running over SSH? UI Automation requires the desktop session).' 'Yellow'
}

$winInfo = Find-PhenomWindow
if (-not $winInfo) {
    Save-Report
    exit 1
}
$script:Report.window = [ordered]@{ title = $winInfo.title; process = $winInfo.process; pid = $winInfo.pid; framework = $winInfo.framework }
Write-Log "Target window: '$($winInfo.title)' (process=$($winInfo.process), pid=$($winInfo.pid), fw=$($winInfo.framework))" 'Green'

try {
    if ($script:StepSet.ContainsKey('W0')) { [void](Run-StepW0 $winInfo) }
    if ($script:StepSet.ContainsKey('W1')) { Run-StepW1 $winInfo }
    if ($script:StepSet.ContainsKey('W2')) { Run-StepW2 $winInfo }
    if ($script:StepSet.ContainsKey('W3')) { Run-StepW3 $winInfo }
    if ($script:StepSet.ContainsKey('W4')) { Run-StepW4 $winInfo }
} catch {
    if ($_.Exception.Message -eq 'USER_QUIT') {
        Write-Log 'Stopped cleanly by user.' 'Yellow'
    } else {
        Write-Log "ERROR: $($_.Exception.Message)" 'Red'
        $script:Report.fatal_error = $_.Exception.Message
    }
} finally {
    $script:Report.finished = (Get-Date).ToString('s')
    Save-Report
    Write-Log "Saved transcript: $script:LogTxt" 'Cyan'
    Write-Log "Saved JSON:       $script:LogJson" 'Cyan'
}
exit 0
