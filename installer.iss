; Inno Setup 7 script for TaroKit Disk Inspector
; IMPORTANT: Never change AppId so version upgrades cleanly replace previous versions
; while preserving user data in %LOCALAPPDATA%\TaroKit\DiskInspector.

#ifndef AppVersion
  #define AppVersion "0.3.11"
#endif

#ifndef BundleDir
  #define BundleDir "dist\TaroKitDiskInspector"
#endif

#define AppName "TaroKit Disk Inspector"
#define AppPublisher "TaroKit"
#define AppURL "https://tarokit.com/"
#define AppExeName "TaroKitDiskInspector.exe"

[Setup]
AppId={{8E7B4F2A-6C3D-4F1E-9A5B-2D8C1E7F4A90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}
DefaultDirName={autopf}\TaroKit Disk Inspector
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=release
OutputBaseFilename=TaroKit-DiskInspector-Setup-{#AppVersion}
SetupIconFile=assets\disk-inspector.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
ShowLanguageDialog=yes

[Languages]
Name: "zhtw"; MessagesFile: "installer-langs\ChineseTraditional.isl"
Name: "zhhk"; MessagesFile: "installer-langs\ChineseHongKong.isl"
Name: "zhcn"; MessagesFile: "installer-langs\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#BundleDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
; The app's one-click update (selfupdate.py) runs Setup silently with /RELAUNCH=1 and then closes itself.
Filename: "{app}\{#AppExeName}"; Flags: nowait runasoriginaluser; Check: IsOneClickUpdate

[Code]
var
  Installed: Boolean;

function IsOneClickUpdate: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// An AI program keeps TaroDiskMCP.exe running, which locks the files being replaced. It holds no unsaved work,
// so end the copies started from this folder; the AI program starts the new version next time.
procedure StopMcpServers;
var
  Locator, Service, Found, Item: Variant;
  Index: Integer;
  Path: String;
begin
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\cimv2');
    Found := Service.ExecQuery('SELECT * FROM Win32_Process WHERE Name = "TaroDiskMCP.exe"');
    for Index := 0 to Found.Count - 1 do
    begin
      Item := Found.ItemIndex(Index);
      if not VarIsNull(Item.ExecutablePath) then
      begin
        Path := Item.ExecutablePath;
        if CompareText(Path, ExpandConstant('{app}\TaroDiskMCP.exe')) = 0 then
          Item.Terminate(0);
      end;
    end;
    if Found.Count > 0 then
      Sleep(500);
  except
    Log('Could not stop TaroDiskMCP: ' + GetExceptionMessage);
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopMcpServers;
  Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    StopMcpServers;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    Installed := True;
end;

// A one-click update that stopped early must still give the user their app back.
procedure DeinitializeSetup;
var
  App: String;
  Code: Integer;
begin
  if Installed or not IsOneClickUpdate then
    Exit;
  try
    App := ExpandConstant('{app}\{#AppExeName}');
    if FileExists(App) then
      ExecAsOriginalUser(App, '', '', SW_SHOWNORMAL, ewNoWait, Code);
  except
    Log('Could not reopen the app: ' + GetExceptionMessage);
  end;
end;
