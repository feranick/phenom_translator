; phnt.nsi - the Windows installer of phenom-translator (phnt). Built by installer/build_installer.py:
;   makensis /DVERSION=<version> /DSTAGE=<staged files> /DOUTFILE=<setup exe> phnt.nsi
; STAGE holds python\ (the embeddable Python 3.12 with every package in Lib\site-packages), bin\ (launchers), docs\,
; examples\. Per-user install (no administrator rights): %LOCALAPPDATA%\Programs\phnt.
; Python does the rest (phenom_translator.winsetup): checks, PyPhenom, PATH, connect.txt.
; Modelled on ls6t's installer; no LLM app is connected on this PC (the Claude app does not run on Windows 10):
; the app on another computer starts phnt here over SSH (connect.txt, INSTALL.md).

Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true

!ifndef VERSION
  !error "VERSION is not defined: build with installer/build_installer.py"
!endif
!ifndef STAGE
  !error "STAGE is not defined: build with installer/build_installer.py"
!endif
!ifndef OUTFILE
  !define OUTFILE "phnt-setup-${VERSION}.exe"
!endif
!ifdef NSIS_WIN32_MAKENSIS
  !define STAGEFILES "${STAGE}\*"
!else
  !define STAGEFILES "${STAGE}/*"
!endif

!define APP "phnt"
!define APPNAME "phenom-translator (phnt)"
!define PUBLISHER "Nicola Ferralis"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\phnt"
!define PY "$INSTDIR\python\python.exe"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\phnt"
InstallDirRegKey HKCU "Software\phnt" "InstallDir"
RequestExecutionLevel user
BrandingText "${APPNAME} ${VERSION}"
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${VERSION}"
VIAddVersionKey "ProductName" "${APPNAME}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "${APPNAME} installer"
VIAddVersionKey "CompanyName" "${PUBLISHER}"
VIAddVersionKey "LegalCopyright" "MIT license"

!include "MUI2.nsh"
!include "x64.nsh"
!include "FileFunc.nsh"
!include "LogicLib.nsh"
!include "Sections.nsh"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This installs phnt, which lets an LLM app (the Claude desktop app) read and, in later versions, drive a Thermo Scientific Phenom XL through PyPhenom, with checked limits.$\r$\n$\r$\nEverything is installed for your Windows account only (no administrator rights): a private Python and the phnt commands. PyPhenom is not part of it: phnt uses the one the Phenom software installed (C:\Program Files\Python312\DLLs).$\r$\n$\r$\nInstall it with the Windows account that the Claude app on your other computer will log in as over SSH.$\r$\n$\r$\nphnt's running processes are ended for the update (the Claude app's phnt connection, panels; a running request is stopped cleanly first): open the Claude app and the panel again afterwards. The Phenom software can stay open."
!define MUI_FINISHPAGE_TITLE "phnt is installed"
!define MUI_FINISHPAGE_TEXT "Next steps (INSTALL.md):$\r$\n$\r$\n1. Start > phnt > phnt PowerShell, then: phnt instrument status.$\r$\n2. From the Claude app on another computer: connect.txt (below) has its entry."
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Show how to connect from another computer"
!define MUI_FINISHPAGE_RUN_FUNCTION OpenConnect
!define MUI_FINISHPAGE_SHOWREADME ""
!define MUI_FINISHPAGE_SHOWREADME_TEXT "Show the installation guide"
!define MUI_FINISHPAGE_SHOWREADME_FUNCTION OpenGuide
!define MUI_FINISHPAGE_SHOWREADME_NOTCHECKED

!define MUI_CUSTOMFUNCTION_ABORT PhntAbort
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

; ------------------------------------------------------------------------------------------------ helpers

; Opens a file through Explorer, a process of its own (ls6t, 2026-11-23: ExecShell from the installer, which exits
; right after, showed nothing)
!macro OpenWithExplorer path
  ${If} ${FileExists} "${path}"
    Exec '"$WINDIR\explorer.exe" "${path}"'
  ${EndIf}
!macroend

Function OpenGuide
  !insertmacro OpenWithExplorer "$INSTDIR\docs\INSTALL.html"
FunctionEnd

Function OpenConnect
  ${If} ${FileExists} "$PROFILE\phnt\connect.txt"
    Exec '"$WINDIR\notepad.exe" "$PROFILE\phnt\connect.txt"'
  ${EndIf}
FunctionEnd

; phnt's own processes end first (phnt-end.ps1: a running request gets STOP and 30 s to stop cleanly; then the MCP
; servers the Claude app started over SSH, panel feeds and panels from this folder end): nobody has to find which app
; keeps phnt running (2026-12-01)
!macro EndPhnt
  ${If} ${FileExists} "$INSTDIR\python\python.exe"
    InitPluginsDir
    File "/oname=$PLUGINSDIR\phnt-end.ps1" "phnt-end.ps1"
    DetailPrint "Ending phnt's running processes (a running request is stopped cleanly first)"
    nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\phnt-end.ps1" -InstDir "$INSTDIR"'
    Pop $0
    DetailPrint "phnt-end.ps1: exit code $0 (0: none left)"
  ${EndIf}
!macroend

; python.exe still in use after that: its files cannot be replaced. $2 = "1" while it is.
!macro PhntLocked
  StrCpy $2 "0"
  ${If} ${FileExists} "$INSTDIR\python\python.exe"
    ClearErrors
    FileOpen $0 "$INSTDIR\python\python.exe" a
    ${If} ${Errors}
      StrCpy $2 "1"
    ${Else}
      FileClose $0
    ${EndIf}
  ${EndIf}
!macroend

; Up to 15 s of grace (Windows frees python.exe a moment after its last process ends). Still in use: processes this
; account cannot end, such as those Windows' SSH server started elevated for an administrator account (2026-12-01:
; the Claude app's server over SSH, from a phnt older than 2026.12.01.18 that does not read phnt-exit): the installer
; offers to run phnt-end.ps1 again as an administrator (a UAC prompt; not in a silent install), then the Retry question.
!macro WaitUnlocked
  StrCpy $1 0
  ${Do}
    !insertmacro PhntLocked
    ${If} $2 == "0"
    ${OrIf} $1 > 30
      ${ExitDo}
    ${EndIf}
    IntOp $1 $1 + 1
    Sleep 500
  ${Loop}
  ${If} $2 == "1"
  ${AndIfNot} ${Silent}
    MessageBox MB_YESNO|MB_ICONQUESTION "phnt is still running from $INSTDIR in processes this Windows account cannot end: most likely the Claude app's connection over SSH, which Windows runs with administrator rights.$\r$\n$\r$\nEnd them as an administrator now? (Windows asks for permission.)" IDNO phnt_no_elevate
    DetailPrint "Ending phnt's processes as an administrator"
    ExecShellWait "runas" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" '-NoProfile -ExecutionPolicy Bypass -File "$PLUGINSDIR\phnt-end.ps1" -InstDir "$INSTDIR" -RunnerWaitS 10' SW_SHOWMINIMIZED
    StrCpy $1 0
    ${Do}
      !insertmacro PhntLocked
      ${If} $2 == "0"
      ${OrIf} $1 > 20
        ${ExitDo}
      ${EndIf}
      IntOp $1 $1 + 1
      Sleep 500
    ${Loop}
    phnt_no_elevate:
  ${EndIf}
  ${Do}
    !insertmacro PhntLocked
    ${If} $2 == "0"
      ${ExitDo}
    ${EndIf}
    MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "A phnt process from $INSTDIR could not be ended (another Windows user's, or one with administrator rights).$\r$\n$\r$\nEnd it (Task Manager, Details: python.exe from $INSTDIR\python; turn on the Elevated column to see which), then press Retry." /SD IDCANCEL IDRETRY +2
    Abort "phnt is still running: nothing was changed."
  ${Loop}
!macroend

; The previous version's folder moved aside, not deleted in place: a file deleted while something still has it open
; (Windows Defender scanning it, a phnt the Claude app started again over SSH a moment before) stays "delete
; pending", and the new file of the same name cannot be written ("Error opening file for writing: ...\_bz2.pyd",
; 2026-12-02, Retry worked a moment later). Moved aside, the new files go to fresh paths; the old ones are deleted
; afterwards, and what cannot be yet at the next installation.
!macro MoveAside NAME
  ${If} ${FileExists} "$INSTDIR\${NAME}\*.*"
    StrCpy $1 0
    ${Do}
      ClearErrors
      Rename "$INSTDIR\${NAME}" "$INSTDIR\.old\${NAME}-$3"
      ${IfNot} ${Errors}
        ${ExitDo}
      ${EndIf}
      IntOp $1 $1 + 1
      ${If} $1 == 4
      ${OrIf} $1 == 12
        !insertmacro EndPhnt                       ; a phnt started again meanwhile (the Claude app reconnecting)
      ${EndIf}
      ${If} $1 > 20
        DetailPrint "${NAME} could not be moved aside: deleted in place"
        RMDir /r "$INSTDIR\${NAME}"
        ${ExitDo}
      ${EndIf}
      Sleep 500
    ${Loop}
  ${EndIf}
!macroend

; While the files are replaced, phnt-installing in the folder: a phnt started meanwhile (the Claude app reconnects
; over SSH as soon as its server ends, and that Python held the files being written) ends at once, on importing the
; package, before it loads anything else (from 2026.12.02.9 on; older ones are ended by EndPhnt again). Removed when
; the files are in, and if the installation fails or is cancelled; ignored when older than 15 minutes.
Function RemoveMarker
  Delete "$INSTDIR\phnt-installing"
FunctionEnd

Function .onInstFailed
  Call RemoveMarker
FunctionEnd

Function PhntAbort                                  ; MUI's own .onUserAbort calls it (MUI_CUSTOMFUNCTION_ABORT)
  Call RemoveMarker
FunctionEnd

; ------------------------------------------------------------------------------------------------ sections

Section "phnt (required)" SecCore
  SectionIn RO
  CreateDirectory "$INSTDIR"
  FileOpen $0 "$INSTDIR\phnt-installing" w
  FileWrite $0 "phnt ${VERSION} is being installed$\r$\n"
  FileClose $0
  !insertmacro EndPhnt
  !insertmacro WaitUnlocked
  SetOutPath "$INSTDIR"
  DetailPrint "Moving the previous version's program files aside (your profile and results are kept)"
  RMDir /r "$INSTDIR\.old"
  CreateDirectory "$INSTDIR\.old"
  System::Call "kernel32::GetTickCount() i .r3"
  !insertmacro MoveAside python
  !insertmacro MoveAside bin
  !insertmacro MoveAside docs
  !insertmacro MoveAside examples
  Delete "$SMSTARTUP\phnt panel.lnk"                 ; the log-in options are set again by this installation's ticks
  Delete "$SMSTARTUP\phnt panel (browser).lnk"
  Delete "$SMSTARTUP\phnt panel (network).lnk"
  File /r "${STAGEFILES}"
  Call RemoveMarker
  RMDir /r "$INSTDIR\.old"                         ; what is still held stays until the next installation
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\phnt" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\phnt" "Version" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKCU "${UNINSTKEY}" "URLInfoAbout" "https://github.com/feranick/phenom_translator"
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKCU "${UNINSTKEY}" "EstimatedSize" "$0"
SectionEnd

Section "Add phnt to PATH" SecPath
SectionEnd

Section "Start menu shortcuts" SecMenu
  CreateDirectory "$SMPROGRAMS\phnt"
  CreateShortcut "$SMPROGRAMS\phnt\phnt PowerShell.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" \
    '-NoExit -NoLogo -ExecutionPolicy Bypass -File "$INSTDIR\bin\phnt-shell.ps1"' "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" 0
  CreateShortcut "$SMPROGRAMS\phnt\Connect from another computer.lnk" "$PROFILE\phnt\connect.txt"
  CreateShortcut "$SMPROGRAMS\phnt\phnt panel (browser).lnk" "$INSTDIR\python\python.exe" "-m phenom_translator.cli panel --web" \
    "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED
  CreateShortcut "$SMPROGRAMS\phnt\phnt panel (network).lnk" "$INSTDIR\python\python.exe" \
    "-m phenom_translator.cli panel --web --network" "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED
!ifdef HAS_TK
  CreateShortcut "$SMPROGRAMS\phnt\phnt panel.lnk" "$INSTDIR\python\pythonw.exe" "-m phenom_translator.cli panel" \
    "$INSTDIR\python\pythonw.exe" 0
!endif
  CreateShortcut "$SMPROGRAMS\phnt\phnt guides.lnk" "$INSTDIR\docs"
  CreateShortcut "$SMPROGRAMS\phnt\Uninstall phnt.lnk" "$INSTDIR\uninstall.exe"
SectionEnd

!ifdef HAS_TK
Section /o "Start the operator panel when you log in" SecPanel
  CreateShortcut "$SMSTARTUP\phnt panel.lnk" "$INSTDIR\python\pythonw.exe" "-m phenom_translator.cli panel" \
    "$INSTDIR\python\pythonw.exe" 0
SectionEnd
!endif

; the browser panel at log-in: its console window (which keeps it running and shows the page's address) minimized;
; the network one includes the local page, so it replaces it when both are ticked
Section /o "Start the browser panel, also for other computers, when you log in" SecNetPanel
  CreateShortcut "$SMSTARTUP\phnt panel (network).lnk" "$INSTDIR\python\python.exe" \
    "-m phenom_translator.cli panel --web --network" "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED
SectionEnd

Section /o "Start the browser panel when you log in" SecWebPanel
  ${IfNot} ${SectionIsSelected} ${SecNetPanel}
    CreateShortcut "$SMSTARTUP\phnt panel (browser).lnk" "$INSTDIR\python\python.exe" "-m phenom_translator.cli panel --web" \
      "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED
  ${EndIf}
SectionEnd

Section "-setup" SecSetup
  StrCpy $1 "--compile"
  ${If} ${SectionIsSelected} ${SecPath}
    StrCpy $1 "$1 --path"
  ${EndIf}
  DetailPrint "Setting up (checks, PyPhenom, precompiling, PATH): this takes a minute"
  nsExec::ExecToLog '"${PY}" -m phenom_translator.winsetup install $1'
  Pop $0
  ${If} $0 == "1"
    MessageBox MB_OK|MB_ICONSTOP "The setup check failed: see the details above and $INSTDIR\install.log." /SD IDOK
    Abort "Setup check failed"
  ${ElseIf} $0 == "2"
    MessageBox MB_OK|MB_ICONEXCLAMATION "phnt is installed, with warnings: see the details above (also in $INSTDIR\install.log)." /SD IDOK
  ${ElseIf} $0 != "0"
    MessageBox MB_OK|MB_ICONSTOP "The setup step could not run ($0): see $INSTDIR\install.log." /SD IDOK
    Abort "Setup step failed"
  ${EndIf}
SectionEnd

!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} "The phnt commands, the MCP server, a private Python with every package (not PyPhenom: the Phenom software's own is used), the guides."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPath} "Lets any new PowerShell window run phnt and phnt-mcp."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMenu} "Start menu: phnt PowerShell, phnt panel (window and browser), Connect from another computer, the guides, Uninstall."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecNetPanel} "As below, and reachable from other computers' browsers: HTTPS on port 8773, opened with a one-time link from the chat (ask Claude for panel access). Windows' firewall must allow the port once (INSTALL.md)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecWebPanel} "The operator panel opens in your browser when you log in to this PC (its small window, minimized, keeps it running and shows its address). Also: Start > phnt > phnt panel (browser)."
!ifdef HAS_TK
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPanel} "The operator panel (the SEM's state, the request, STOP, Yes/No) opens when you log in to this PC (also: Start > phnt > phnt panel)."
!endif
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "phnt needs 64-bit Windows (10 or 11)." /SD IDOK
    Abort
  ${EndIf}
  ; silent installs: /WEBPANEL ticks "Start the browser panel when you log in"
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/WEBPANEL" $R1
  ${IfNot} ${Errors}
    !insertmacro SelectSection ${SecWebPanel}
  ${EndIf}
  ; /NETPANEL: the browser panel also for other computers, at log-in
  ClearErrors
  ${GetOptions} $R0 "/NETPANEL" $R1
  ${IfNot} ${Errors}
    !insertmacro SelectSection ${SecNetPanel}
  ${EndIf}
FunctionEnd

; ------------------------------------------------------------------------------------------------ uninstall

Section "Uninstall"
  !insertmacro EndPhnt
  !insertmacro WaitUnlocked
  ${If} ${FileExists} "${PY}"
    DetailPrint "Removing the PATH entry"
    nsExec::ExecToLog '"${PY}" -m phenom_translator.winsetup uninstall'
    Pop $0
  ${EndIf}
  RMDir /r "$SMPROGRAMS\phnt"
  Delete "$SMSTARTUP\phnt panel.lnk"
  Delete "$SMSTARTUP\phnt panel (browser).lnk"
  Delete "$SMSTARTUP\phnt panel (network).lnk"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\bin"
  RMDir /r "$INSTDIR\docs"
  RMDir /r "$INSTDIR\examples"
  RMDir /r "$INSTDIR\.old"
  Delete "$INSTDIR\phnt-installing"
  Delete "$INSTDIR\install.log"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\phnt"
  DetailPrint "Kept: $PROFILE\phnt (profile, discoveries, connect.txt) and $PROFILE\phnt_runs (results)."
SectionEnd
