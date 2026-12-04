; phnt-client.nsi - the Windows installer of the phnt client (2026.12.03.16), for a facility user's own computer.
;   makensis /DVERSION=<version> /DEXE=<phnt-client-windows-x64.exe> /DOUTFILE=<phnt-client-setup.exe> phnt-client.nsi
; It installs one file, phnt-client.exe (the client built with Node into one executable: no Node.js needed), for this
; Windows account only (no administrator rights), and runs `phnt-client.exe install --no-copy`, which adds phnt to
; every chat app it finds (ChatGPT desktop / Codex, Gemini CLI, LM Studio, LM Studio Bionic, Claude Code, Cursor) and
; prints what it did. The uninstaller runs `phnt-client.exe uninstall` first. Claude desktop: phnt-client.mcpb.
; Not the PC's installer (phnt.nsi): this one never touches the microscope.

Unicode true
SetCompressor /SOLID lzma
ManifestDPIAware true

!ifndef VERSION
  !error "VERSION is not defined"
!endif
!ifndef EXE
  !error "EXE is not defined: the built phnt-client-windows-x64.exe"
!endif
!ifndef OUTFILE
  !define OUTFILE "phnt-client-setup.exe"
!endif

!define APPNAME "phnt client"
!define PUBLISHER "Nicola Ferralis"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\phnt-client"

Name "${APPNAME} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\phnt-client"
InstallDirRegKey HKCU "Software\phnt-client" "InstallDir"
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
!include "LogicLib.nsh"

!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "${APPNAME} ${VERSION}"
!define MUI_WELCOMEPAGE_TEXT "This connects your chat apps to the shared Phenom XL SEM (phnt).$\r$\n$\r$\nIt installs one program for your Windows account (no administrator rights, nothing else needed) and adds phnt to the chat apps it finds: ChatGPT desktop / Codex, Gemini CLI, LM Studio, LM Studio Bionic, Claude Code, Cursor. For the Claude desktop app, install phnt-client.mcpb instead.$\r$\n$\r$\nQuit those chat apps now (LM Studio Bionic especially): they read their settings when they start."
!define MUI_FINISHPAGE_TITLE "The phnt client is installed"
!define MUI_FINISHPAGE_TEXT "Open your chat app again and start a new chat: the phnt tools are listed.$\r$\n$\r$\nThen, at the Phenom PC, start 'phnt session' and type the line its window shows in the chat (USER_GUIDE.md).$\r$\n$\r$\nTo add phnt to an app installed later: run this installer again."

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

Section "phnt client" SecMain
  SectionIn RO
  ; a chat app may be running the client: it cannot be replaced while it runs (the app starts it again when reopened)
  nsExec::Exec 'taskkill /F /IM phnt-client.exe'
  Pop $0
  Sleep 500
  SetOutPath "$INSTDIR"
  File "/oname=phnt-client.exe" "${EXE}"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\phnt-client" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APPNAME}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "${PUBLISHER}"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${UNINSTKEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
  DetailPrint "Adding phnt to your chat apps:"
  nsExec::ExecToLog '"$INSTDIR\phnt-client.exe" install --no-copy'
  Pop $0
  ${If} $0 != 0
    DetailPrint "Some apps were not changed (above, with the reason); the others are done."
  ${EndIf}
SectionEnd

Section "Uninstall"
  nsExec::ExecToLog '"$INSTDIR\phnt-client.exe" uninstall'
  Pop $0
  nsExec::Exec 'taskkill /F /IM phnt-client.exe'
  Pop $0
  Sleep 500
  Delete "$INSTDIR\phnt-client.exe"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  DeleteRegKey HKCU "Software\phnt-client"
  ; ~\.phnt-client (the session's token, the PCs' fingerprints) is kept: it is the user's
SectionEnd
