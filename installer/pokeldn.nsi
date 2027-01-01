Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel user

!include "MUI2.nsh"

!ifdef APP_ROOT
  !define DIST "${APP_ROOT}\dist"
  !define ICON "${APP_ROOT}\dist\pokeforge\_internal\gui\assets\icon.ico"
  !define LICENSE_FILE "${APP_ROOT}\LICENSE"
!else
  !define DIST "../dist"
  !define ICON "../dist/pokeforge/_internal/gui/assets/icon.ico"
  !define LICENSE_FILE "../LICENSE"
!endif

!define APP_NAME "pokeforge"
!searchparse /file "../pokeldn/__init__.py" '__version__ = "' APP_VERSION '"'
!ifndef APP_VERSION
  !error "Could not read __version__ from pokeldn/__init__.py"
!endif
!define APP_PUBLISHER "pokeforge"
!define APP_EXE "pokeforge.exe"
!define APP_REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\pokeforge"

Name "${APP_NAME} ${APP_VERSION}"
OutFile "pokeforge-setup.exe"
InstallDir "$LOCALAPPDATA\Programs\pokeforge"
InstallDirRegKey HKCU "${APP_REGKEY}" "InstallLocation"
BrandingText "pokeforge"
ShowInstDetails show
ShowUninstDetails show

VIProductVersion "${APP_VERSION}.0"
VIAddVersionKey "ProductName" "${APP_NAME}"
VIAddVersionKey "ProductVersion" "${APP_VERSION}"
VIAddVersionKey "FileVersion" "${APP_VERSION}.0"
VIAddVersionKey "CompanyName" "${APP_PUBLISHER}"
VIAddVersionKey "FileDescription" "pokeforge installer"
VIAddVersionKey "LegalCopyright" "AGPLv3"

!define MUI_ABORTWARNING
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_FINISHPAGE_RUN "$INSTDIR\${APP_EXE}"
!define MUI_FINISHPAGE_RUN_TEXT "Run pokeforge"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_LICENSE "${LICENSE_FILE}"
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES

!insertmacro MUI_LANGUAGE "English"
!insertmacro MUI_LANGUAGE "SimpChinese"

Section "pokeforge" SecMain
  SetShellVarContext current
  SetOutPath "$INSTDIR"
  File /r "${DIST}\pokeforge\*"

  IfFileExists "$APPDATA\pokeldn\settings.json" language_ready
    CreateDirectory "$APPDATA\pokeldn"
    FileOpen $0 "$APPDATA\pokeldn\settings.json" w
    FileWrite $0 '{"app_language":"pokeldn-language-zh-hans","plugins":["pokeldn-language-zh-hans"],"lite_defaults":1}'
    FileClose $0
  language_ready:

  SetOutPath "$APPDATA\pokeldn\plugins\pokeldn-language-zh-hans"
  File /r "${DIST}\pokeforge\_internal\language-packs\zh-hans\*"
  SetOutPath "$INSTDIR"

  Delete "$DESKTOP\pokeldn.lnk"
  Delete "$SMPROGRAMS\pokeldn\pokeldn.lnk"
  RMDir "$SMPROGRAMS\pokeldn"
  CreateDirectory "$SMPROGRAMS\pokeforge"
  CreateShortcut "$SMPROGRAMS\pokeforge\pokeforge.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0
  CreateShortcut "$DESKTOP\pokeforge.lnk" "$INSTDIR\${APP_EXE}" "" "$INSTDIR\${APP_EXE}" 0

  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${APP_REGKEY}" "DisplayName" "pokeforge"
  WriteRegStr HKCU "${APP_REGKEY}" "DisplayVersion" "${APP_VERSION}"
  WriteRegStr HKCU "${APP_REGKEY}" "Publisher" "${APP_PUBLISHER}"
  WriteRegStr HKCU "${APP_REGKEY}" "DisplayIcon" "$INSTDIR\${APP_EXE}"
  WriteRegStr HKCU "${APP_REGKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${APP_REGKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${APP_REGKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${APP_REGKEY}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$DESKTOP\pokeforge.lnk"
  Delete "$SMPROGRAMS\pokeforge\pokeforge.lnk"
  RMDir "$SMPROGRAMS\pokeforge"
  RMDir /r "$INSTDIR"
  DeleteRegKey HKCU "${APP_REGKEY}"
SectionEnd
