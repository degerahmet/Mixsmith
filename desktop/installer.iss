; The Windows installer. desktop/build.py calls ISCC with Version, Bundle, and Output defined.

[Setup]
; Never change AppId: Windows finds the installed version by it.
AppId={{6E0B0C52-6B0B-4C1F-9A35-5D0C5F1C7A11}
AppName=Mixsmith
AppVersion={#Version}
AppPublisher=Mixsmith
AppPublisherURL=https://github.com/degerahmet/mixsmith
AppMutex=MixsmithDesktop
DefaultDirName={autopf}\Mixsmith
DisableProgramGroupPage=yes
DisableDirPage=auto
; For the current user only, so no administrator is needed.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
LicenseFile={#Bundle}\LICENSE
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\icon.ico
OutputDir={#Output}
OutputBaseFilename=Mixsmith-{#Version}-Windows-Setup
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; Files of an older version that the new one no longer has. Projects are never in here.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\separator-python"
Type: filesandordirs; Name: "{app}\backend"
Type: filesandordirs; Name: "{app}\web"
Type: filesandordirs; Name: "{app}\models"

[Files]
Source: "{#Bundle}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Mixsmith"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m app.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; AppUserModelID: "Mixsmith.Desktop"
Name: "{autodesktop}\Mixsmith"; Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m app.desktop"; WorkingDir: "{app}"; IconFilename: "{app}\icon.ico"; AppUserModelID: "Mixsmith.Desktop"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-I -m app.desktop"; WorkingDir: "{app}"; Description: "{cm:LaunchProgram,Mixsmith}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
