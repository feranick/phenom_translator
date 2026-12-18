; phnt.nsi - the Windows installer of phenom-translator (phnt). Built by installer/build_installer.py:
;   makensis /DVERSION=<version> /DSTAGE=<staged files> /DOUTFILE=<setup exe> phnt.nsi
; STAGE holds python\ (the embeddable Python 3.12 with every package in Lib\site-packages), bin\ (launchers), docs\,
; examples\. Per machine (2026.12.03.17, phase 2c step 4, as ls6t's): an administrator installs it in
; C:\Program Files\phnt for every account; the facility folder C:\ProgramData\phnt (the instrument's state, the
; policy, live\ where users may write) is set up, with the admins from the Admins page; phnt and phnt-mcp on the
; machine's PATH (every account, SSH logins); Start menu for every account (phnt session for users; phnt admin and
; Uninstall for administrators only); the firewall rule for sessions (TCP 8773, every network, phnt's Python). A per-user phnt of before is removed
; first (its data kept, and copied into the facility folder).
; Python does the rest (phenom_translator.winsetup --machine): checks, PyPhenom, the facility folder, PATH,
; connect.txt, the folder's permissions (last).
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
!define PORT 8773
!define PY "$INSTDIR\python\python.exe"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$PROGRAMFILES64\phnt"
InstallDirRegKey HKLM "Software\phnt" "InstallDir"
RequestExecutionLevel admin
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
!include "nsDialogs.nsh"

Var Admins
Var AdminsBox

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This installs phnt for every account on this PC: LLM apps read and drive the Thermo Scientific Phenom XL through PyPhenom, with checked limits. Facility users start a session here (Start > phnt > phnt session) and work from their own computers; you set who may run what on the admin page.$\r$\n$\r$\nIt goes to C:\Program Files\phnt, with the instrument's state in C:\ProgramData\phnt. A per-user phnt of before is removed first; its profile and results are kept and copied in. PyPhenom is not part of it: phnt uses the one the Phenom software installed.$\r$\n$\r$\nphnt's running processes are ended for the update (a session is asked to end; a running request is stopped cleanly first). The Phenom software can stay open."
!define MUI_FINISHPAGE_TITLE "phnt is installed"
!define MUI_FINISHPAGE_TEXT "Next steps:$\r$\n$\r$\n1. Start > phnt > phnt admin: allow accounts and set their limits (ADMIN_GUIDE).$\r$\n2. Users: Start > phnt > phnt session, and labt-client on their computer (USER_GUIDE).$\r$\n3. Your own Claude app over SSH: connect.txt (below) has the entry; it is now phnt-mcp."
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
Page custom AdminsPage AdminsLeave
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

Function OpenConnect                                ; in the facility folder ($APPDATA is ProgramData: context all)
  ${If} ${FileExists} "$APPDATA\phnt\connect.txt"
    Exec '"$WINDIR\notepad.exe" "$APPDATA\phnt\connect.txt"'
  ${EndIf}
FunctionEnd

; The Admins page: the policy's admins besides the installing account (every tool, e.g. over SSH). The account is read
; at run time (ReadEnvStr): $%USERNAME% would be the build machine's, fixed at compile time (ls6t's lesson).
Function AdminsPage
  !insertmacro MUI_HEADER_TEXT "Admins" "Who has every tool on this PC"
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ReadEnvStr $R0 USERDOMAIN
  ReadEnvStr $R1 USERNAME
  ${NSD_CreateLabel} 0 0 100% 60u "Your account ($R0\$R1) is an admin. Add other Windows accounts that should have every tool (for example the account your Claude app logs in as over SSH), as DOMAIN\name, separated by ';'.$\r$\n$\r$\nEvery other account is a facility user, with the limits set on the admin page. Admins already in the policy are kept; leave this empty to add none."
  Pop $0
  ${NSD_CreateText} 0 66u 100% 13u "$Admins"
  Pop $AdminsBox
  nsDialogs::Show
FunctionEnd

Function AdminsLeave
  ${NSD_GetText} $AdminsBox $Admins
FunctionEnd

; A per-user phnt of before 2026.12.03.17 (HKCU, %LOCALAPPDATA%\Programs\phnt): its processes ended, its own uninstaller
; run in place (it removes its PATH entry), what is left deleted with its keys and its Start menu and log-in
; shortcuts. Its data (%USERPROFILE%\phnt, phnt_runs) are kept: the setup step copies them into the facility folder.
Function RemovePerUser
  SetShellVarContext current
  ReadRegStr $R5 HKCU "Software\phnt" "InstallDir"
  ${If} $R5 != ""
  ${AndIf} $R5 != $INSTDIR
    DetailPrint "Removing the per-user phnt in $R5 (your profile and results are kept and copied into the facility folder)"
    ${If} ${FileExists} "$R5\python\python.exe"
      InitPluginsDir
      File "/oname=$PLUGINSDIR\phnt-end.ps1" "phnt-end.ps1"
      nsExec::ExecToLog '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\phnt-end.ps1" -InstDir "$R5"'
      Pop $0
    ${EndIf}
    ${If} ${FileExists} "$R5\uninstall.exe"
      ExecWait '"$R5\uninstall.exe" /S _?=$R5' $0
      DetailPrint "the per-user phnt's uninstaller: exit $0"
    ${EndIf}
    RMDir /r "$R5"
    DeleteRegKey HKCU "${UNINSTKEY}"
    DeleteRegKey HKCU "Software\phnt"
    RMDir /r "$SMPROGRAMS\phnt"
    Delete "$SMSTARTUP\phnt panel.lnk"
    Delete "$SMSTARTUP\phnt panel (browser).lnk"
    Delete "$SMSTARTUP\phnt panel (network).lnk"
  ${EndIf}
  SetShellVarContext all
FunctionEnd

; Shortcuts only administrators see: their permissions without Users (well-known SIDs: any Windows language)
!macro AdminsOnly LNK
  nsExec::Exec 'icacls "${LNK}" /inheritance:r /grant:r *S-1-5-32-544:F *S-1-5-18:F'
  Pop $0
!macroend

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
  Call RemovePerUser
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
  Delete "$SMSTARTUP\phnt panel.lnk"                 ; no log-in options any more: a session and the network panel
  Delete "$SMSTARTUP\phnt panel (browser).lnk"       ; share port ${PORT}
  Delete "$SMSTARTUP\phnt panel (network).lnk"
  File /r "${STAGEFILES}"
  Call RemoveMarker
  RMDir /r "$INSTDIR\.old"                         ; what is still held stays until the next installation
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKLM "Software\phnt" "InstallDir" "$INSTDIR"
  WriteRegStr HKLM "Software\phnt" "Version" "${VERSION}"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKLM "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKLM "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKLM "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKLM "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKLM "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKLM "${UNINSTKEY}" "URLInfoAbout" "https://github.com/feranick/phenom_translator"
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKLM "${UNINSTKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD HKLM "${UNINSTKEY}" "EstimatedSize" "$0"
SectionEnd

Section "Add phnt to every account's PATH" SecPath
SectionEnd

Section "Start menu for every account" SecMenu
  CreateDirectory "$SMPROGRAMS\phnt"
!ifdef HAS_TK
  CreateShortcut "$SMPROGRAMS\phnt\phnt session.lnk" "$INSTDIR\python\pythonw.exe" "-m phenom_translator.cli session" \
    "$INSTDIR\python\pythonw.exe" 0
  CreateShortcut "$SMPROGRAMS\phnt\phnt panel.lnk" "$INSTDIR\python\pythonw.exe" "-m phenom_translator.cli panel" \
    "$INSTDIR\python\pythonw.exe" 0
  ; the view window beside the session (labt 2026.12.17.2; phnt 2026.12.17.4): the newest EDS spectrum
  CreateShortcut "$SMPROGRAMS\phnt\phnt view.lnk" "$INSTDIR\python\pythonw.exe" "-m phenom_translator.cli view" \
    "$INSTDIR\python\pythonw.exe" 0
!else
  CreateShortcut "$SMPROGRAMS\phnt\phnt session.lnk" "$INSTDIR\python\python.exe" "-m phenom_translator.cli session --no-window" \
    "$INSTDIR\python\python.exe" 0
!endif
  CreateShortcut "$SMPROGRAMS\phnt\phnt PowerShell.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" \
    '-NoExit -NoLogo -ExecutionPolicy Bypass -File "$INSTDIR\bin\phnt-shell.ps1"' "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" 0
  CreateShortcut "$SMPROGRAMS\phnt\phnt panel (browser).lnk" "$INSTDIR\python\python.exe" "-m phenom_translator.cli panel --web" \
    "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED
  CreateShortcut "$SMPROGRAMS\phnt\phnt guides.lnk" "$INSTDIR\docs"
  ; administrators only
  CreateShortcut "$SMPROGRAMS\phnt\phnt admin.lnk" "$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" \
    "-WindowStyle Hidden -Command $\"Start-Process -FilePath '$INSTDIR\bin\phnt.cmd' -ArgumentList 'admin' -Verb RunAs$\"" \
    "$INSTDIR\python\python.exe" 0
  CreateShortcut "$SMPROGRAMS\phnt\phnt panel (network).lnk" "$INSTDIR\python\python.exe" \
    "-m phenom_translator.cli panel --web --network" "$INSTDIR\python\python.exe" 0 SW_SHOWMINIMIZED
  CreateShortcut "$SMPROGRAMS\phnt\Connect from another computer (SSH).lnk" "$APPDATA\phnt\connect.txt"
  CreateShortcut "$SMPROGRAMS\phnt\Uninstall phnt.lnk" "$INSTDIR\uninstall.exe"
  !insertmacro AdminsOnly "$SMPROGRAMS\phnt\phnt admin.lnk"
  !insertmacro AdminsOnly "$SMPROGRAMS\phnt\phnt panel (network).lnk"
  !insertmacro AdminsOnly "$SMPROGRAMS\phnt\Connect from another computer (SSH).lnk"
  !insertmacro AdminsOnly "$SMPROGRAMS\phnt\Uninstall phnt.lnk"
SectionEnd

; The session on the common desktop (Public Desktop: SetShellVarContext all, in .onInit), so every account that logs
; on finds it there (Nicola, 2026-12-15; as labt 2026.12.15.4's template). The uninstaller removes it.
Section "Session on every account's desktop" SecDesktop
!ifdef HAS_TK
  CreateShortcut "$DESKTOP\phnt session.lnk" "$INSTDIR\python\pythonw.exe" "-m phenom_translator.cli session" \
    "$INSTDIR\python\pythonw.exe" 0
!else
  CreateShortcut "$DESKTOP\phnt session.lnk" "$INSTDIR\python\python.exe" "-m phenom_translator.cli session --no-window" \
    "$INSTDIR\python\python.exe" 0
!endif
SectionEnd

; The session's rule, as labt's tls.firewall_commands and its admin page's "For users" (labt 2026.12.18.2; phnt
; 2026.12.18.1): TCP ${PORT} inbound on every network (Public too: a PC on a Public network refused users' chats with a
; rule for domain and private networks), for this installation's two interpreters (the shortcuts run pythonw.exe,
; `phnt session` in phnt PowerShell python.exe), whose earlier inbound rules go first: a Cancel on Windows' own question
; about one adds a block rule, which wins over an allow rule; a rule for the program keeps Windows from asking again.
Section "Allow sessions through the Windows firewall (TCP ${PORT})" SecFirewall
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\pythonw.exe"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\python.exe"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall delete rule name="phnt session"'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall add rule name="phnt session" dir=in action=allow program="$INSTDIR\python\pythonw.exe" protocol=TCP localport=${PORT} profile=any'
  Pop $0
  nsExec::ExecToLog 'netsh advfirewall firewall add rule name="phnt session" dir=in action=allow program="$INSTDIR\python\python.exe" protocol=TCP localport=${PORT} profile=any'
  Pop $1
  DetailPrint "firewall rule 'phnt session' (TCP ${PORT}, every network, pythonw.exe and python.exe): exit $0 and $1"
SectionEnd

Section "-setup" SecSetup
  StrCpy $1 "--compile --machine"
  ${If} ${SectionIsSelected} ${SecPath}
    StrCpy $1 "$1 --path"
  ${EndIf}
  DetailPrint "Setting up (checks, PyPhenom, precompiling, the facility folder, PATH, permissions): a minute or two"
  nsExec::ExecToLog '"${PY}" -m phenom_translator.winsetup install $1 --admins "$Admins"'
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
  !insertmacro MUI_DESCRIPTION_TEXT ${SecCore} "The phnt commands, the MCP server, a private Python with every package (not PyPhenom: the Phenom software's own is used), the guides; the facility folder C:\ProgramData\phnt with its permissions."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecPath} "phnt and phnt-mcp for every account, also over SSH (the Claude app's entry is then simply phnt-mcp)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecMenu} "Every account: phnt session, phnt panel, phnt view (the newest EDS spectrum), phnt PowerShell, the guides. Administrators only: phnt admin, the network panel, Connect from another computer, Uninstall."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecDesktop} "phnt session on the common desktop: every account that logs on to this PC sees it (removed by the uninstaller)."
  !insertmacro MUI_DESCRIPTION_TEXT ${SecFirewall} "Lets users' computers reach a session here: TCP ${PORT} on every network (domain, private and public), for phnt's own Python; earlier rules for it (a block rule left by a Cancel) go first (rule 'phnt session'; removed by the uninstaller)."
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_OK|MB_ICONSTOP "phnt needs 64-bit Windows (10 or 11)." /SD IDOK
    Abort
  ${EndIf}
  SetShellVarContext all
  SetRegView 64
  ; /ADMINS=DOMAIN\a;DOMAIN\b: the Admins page's box (silent installs)
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/ADMINS=" $Admins
  ${If} ${Errors}
    StrCpy $Admins ""
  ${EndIf}
FunctionEnd
; ------------------------------------------------------------------------------------------------ uninstall

Function un.onInit
  SetShellVarContext all
  SetRegView 64
FunctionEnd

Section "Uninstall"
  !insertmacro EndPhnt
  !insertmacro WaitUnlocked
  ${If} ${FileExists} "${PY}"
    DetailPrint "Removing the PATH entries"
    nsExec::ExecToLog '"${PY}" -m phenom_translator.winsetup uninstall --machine'
    Pop $0
  ${EndIf}
  nsExec::Exec 'netsh advfirewall firewall delete rule name="phnt session"'
  Pop $0
  nsExec::Exec 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\pythonw.exe"'
  Pop $0
  nsExec::Exec 'netsh advfirewall firewall delete rule name=all dir=in program="$INSTDIR\python\python.exe"'
  Pop $0
  RMDir /r "$SMPROGRAMS\phnt"
  Delete "$DESKTOP\phnt session.lnk"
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
  DeleteRegKey HKLM "${UNINSTKEY}"
  DeleteRegKey HKLM "Software\phnt"
  DetailPrint "Kept: the facility folder $APPDATA\phnt (the instrument's state, the policy, the usage log) and every account's phnt_runs (results)."
SectionEnd
