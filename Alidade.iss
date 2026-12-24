#define MyAppName "Alidade"
#define VersionFile FileOpen("alidade\__init__.py")
#define VersionLine FileRead(VersionFile)
#expr FileClose(VersionFile)
#define MyAppVersion Copy(VersionLine, Pos('"', VersionLine) + 1, RPos('"', VersionLine) - Pos('"', VersionLine) - 1)
#ifndef AppSource
  #define AppSource "dist\Alidade"
#endif
#define LibrariesFile FileOpen(AppSource + "\_internal\libraries.txt")
#define Libraries Trim(FileRead(LibrariesFile))
#expr FileClose(LibrariesFile)
#define MyAppPublisher "Alidade"
#define MyAppExeName "Alidade.exe"

[Setup]
AppId={{711834A4-B7D6-4E6E-A31C-C9DA6F6A6FCA}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\Alidade
DefaultGroupName=Alidade
DisableProgramGroupPage=yes
DisableReadyPage=yes
OutputDir=installer
#ifdef Small
OutputBaseFilename=Alidade-Update-{#MyAppVersion}-{#Libraries}
#else
OutputBaseFilename=Alidade-Setup-{#MyAppVersion}
#endif
SetupIconFile=alidade\resources\alidade.ico
WizardStyle=modern dark windows11
WizardBackColor=#11110F
WizardImageBackColor=#11110F
WizardSmallImageBackColor=#11110F
WizardImageFile=dev_tools\installer_164.png,dev_tools\installer_328.png
WizardSmallImageFile=dev_tools\installer_58.png,dev_tools\installer_116.png
Compression=lzma2
SolidCompression=yes
LZMAUseSeparateProcess=yes
LZMANumBlockThreads=3
LZMADictionarySize=65536
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes
UninstallDisplayIcon={app}\{#MyAppExeName}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "menu"; Description: "Add “Convert with Alidade” to the File Explorer right-click menu"
Name: "startup"; Description: "Start with Windows, so the wheel is ready when you drag files"
Name: "desktop"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

#ifndef Small
[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
#endif

[Files]
#ifdef Small
Source: "{#AppSource}\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#AppSource}\_internal\alidade\*"; DestDir: "{app}\_internal\alidade"; Excludes: "*.onnx"; Flags: ignoreversion recursesubdirs
#else
Source: "{#AppSource}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
#endif
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktop

[Registry]
Root: HKCU; Subkey: "Software\Classes\*\shell\Alidade"; ValueType: string; ValueData: "Convert with Alidade"; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\*\shell\Alidade"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExeName}"; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\*\shell\Alidade"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\*\shell\Alidade\command"; ValueType: string; ValueData: """{app}\{#MyAppExeName}"" --shell ""%1"""; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Alidade"; ValueType: string; ValueData: "Convert with Alidade"; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Alidade"; ValueType: string; ValueName: "Icon"; ValueData: "{app}\{#MyAppExeName}"; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Alidade"; ValueType: string; ValueName: "MultiSelectModel"; ValueData: "Player"; Tasks: menu
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Alidade\command"; ValueType: string; ValueData: """{app}\{#MyAppExeName}"" --shell ""%1"""; Tasks: menu
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Alidade"; ValueData: """{app}\{#MyAppExeName}"" --background"; Tasks: startup
Root: HKCU; Subkey: "Software\Classes\*\shell\Alidade"; ValueType: none; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\Classes\Directory\shell\Alidade"; ValueType: none; Flags: dontcreatekey uninsdeletekey
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Alidade"; Flags: dontcreatekey uninsdeletevalue

[Messages]
WizardSelectDir=Where to install
SelectDirDesc=The suggested folder is fine for almost everyone.
WizardSelectTasks=How do you want to use it?
SelectTasksDesc=You can change all of this later, in Settings.
SelectTasksLabel2=Leave these on to have Alidade at hand everywhere in Windows:
FinishedHeadingLabel=Alidade is ready
ClickFinish=
FinishedLabel=Drop your files on its window or, anywhere in Windows, drag them and shake the mouse: the wheel opens with everything you can do.

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Open Alidade"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExeName}"; Parameters: "{param:REOPEN|--background}"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{app}\{#MyAppExeName}"; Parameters: "--quit"; RunOnceId: "Close"; Flags: runhidden

[UninstallDelete]
Type: filesandordirs; Name: "{userappdata}\Alidade\engines"
Type: filesandordirs; Name: "{userappdata}\Alidade\updates"
Type: filesandordirs; Name: "{userappdata}\Alidade\libreoffice-profile"
Type: files; Name: "{userappdata}\Alidade\search.db*"
Type: files; Name: "{userappdata}\Alidade\diary.txt"
Type: files; Name: "{userappdata}\Alidade\last_problem.txt"

[Code]
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpSelectTasks then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  AppPath: String;
#ifdef Small
  Installed: AnsiString;
#endif
begin
#ifdef Small
  if not LoadStringFromFile(ExpandConstant('{app}\_internal\libraries.txt'), Installed) or (Trim(String(Installed)) <> '{#Libraries}') then
  begin
    Result := 'This small update is for another version of Alidade. Download Alidade-Setup instead: it works for everyone.';
    exit;
  end;
#endif
  AppPath := ExpandConstant('{app}\{#MyAppExeName}');
  if FileExists(AppPath) then
    Exec(AppPath, '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Kept: String;
begin
  Kept := ExpandConstant('{userappdata}\Alidade');
  if (CurUninstallStep = usPostUninstall) and DirExists(Kept) and not UninstallSilent then
    if MsgBox('Delete your settings, history, signature and binders too?' + #13#10#13#10 + 'Keep them if you may install Alidade again. The PDFs and files you converted stay either way.',
              mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Kept, True, True, True);
end;
