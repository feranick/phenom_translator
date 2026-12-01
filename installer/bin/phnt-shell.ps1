# phnt-shell.ps1 - a PowerShell window with the phnt commands (Start menu: "phnt PowerShell"; installed by phnt-setup)
$bin = Split-Path -Parent $MyInvocation.MyCommand.Path
$env:Path = "$bin;" + $env:Path
Set-Location $HOME
$host.UI.RawUI.WindowTitle = "phnt"
Write-Host "phnt (phenom-translator)" -ForegroundColor Cyan
& "$bin\phnt.cmd" --version
Write-Host ""
Write-Host "  phnt status                     versions, settings, whether PyPhenom is found"
Write-Host "  phnt instrument status          the Phenom now (read only)"
Write-Host "  phnt report --watch 180         a test session in two files (TESTING.md)"
Write-Host "  phnt connect                    how the Claude app on another computer reaches phnt here (SSH)"
Write-Host "  phnt connect check              starts the MCP server here and lists its tools"
Write-Host "  phnt --help                     every command"
Write-Host ""
Write-Host "Guides: $bin\..\docs   Your data: $HOME\phnt   Results: $HOME\phnt_runs"
Write-Host ""
