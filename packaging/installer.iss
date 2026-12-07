; Inno Setup script for the HarvWave desktop app.
;
;   packaging\build.ps1
;
; or by hand, with ISCC from wherever Inno Setup landed - winget puts it in
; %LOCALAPPDATA%\Programs\Inno Setup 6, not Program Files:
;
;   "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" packaging\installer.iss
;
; Run packaging\harvwave.spec through PyInstaller first: this only wraps what
; is already in dist\HarvWave.

#define AppName "HarvWave"
#define AppVersion "0.1.0"
#define AppPublisher "GNBiggles"
#define AppURL "https://github.com/GNBiggles/HarvWave"
#define AppExe "HarvWave.exe"

[Setup]
AppId={{8F3A9C21-4D7E-4B96-9E42-5C1B7A0D6E38}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
; Installs for the one person, into their own profile, so it never asks for an
; administrator and never needs one.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\dist\installer
OutputBaseFilename={#AppName}-{#AppVersion}-Setup
SetupIconFile=harvwave.ico
UninstallDisplayIcon={app}\{#AppExe}
; Without these, Explorer shows the installer with no version at all in
; its Properties, which looks like something built by accident.
VersionInfoVersion={#AppVersion}
VersionInfoProductVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Setup
WizardStyle=modern
; ffmpeg and ffprobe are two large, nearly identical static binaries, so
; compressing the whole thing as one solid block saves far more than packing
; them separately would.
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\HarvWave\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName} now"; Flags: nowait postinstall skipifsilent

; Settings and the record of what has been converted live in .harvwave in the
; user's profile, not in here. Uninstalling deliberately leaves them: someone
; removing the app still owns their music and their history, and reinstalling
; picks up exactly where they left off.
