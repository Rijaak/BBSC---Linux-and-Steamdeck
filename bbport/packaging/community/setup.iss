; Yharnam Together community build: the Windows starter (Inno Setup 6.1 or newer).
; It asks which system the install is for and fetches only that package from the release page:
;   Windows: downloads the Windows package, unpacks it into the chosen folder, makes shortcuts.
;   Linux / Steam Deck: downloads the Linux package and install.sh into the chosen folder, to carry over.
;
;   ISCC /DAppVersion=1.5.0.5 /DBaseUrl=<release download URL> /DWindowsFile=.. /DWindowsSha=..
;        /DLinuxFile=.. /DLinuxSha=.. /DInstallShFile=.. /DInstallShSha=.. /DIconFile=<ico> /DOutputDir=<dir> setup.iss
; For tests and scripts: /SYSTEM=windows|linux picks the system, /SOURCE=<url> another place to fetch from.

#define AppName "Yharnam Together (community build)"
#define ShortName "Yharnam Together Community"

[Setup]
AppId={{B2D4E9A7-5C31-4F0E-8D26-7A1F3C9E5B40}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Rijaak (unofficial community build)
AppPublisherURL=https://github.com/Rijaak/BBSC---Linux-and-Steamdeck
AppSupportURL=https://github.com/Rijaak/BBSC---Linux-and-Steamdeck/issues
DefaultDirName={code:DefaultInstallDir}
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=YharnamTogether-{#AppVersion}-setup
SetupIconFile={#IconFile}
UninstallDisplayIcon={app}\BLauncher.exe
UninstallDisplayName={#AppName}
Uninstallable=ForWindows
CreateUninstallRegKey=ForWindows
WizardStyle=modern
DisableWelcomePage=no
Compression=lzma2
SolidCompression=yes
; The package is downloaded: about 200 MB, 410 MB unpacked, and room for the shader cache and saves.
ExtraDiskSpaceRequired=1610612736
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This installs the unofficial community build {#AppVersion} of Yharnam Together: Bloodborne Seamless Co-op.%n%nNo game files are included: you need your own copy of Bloodborne.%n%nThe next page asks which system the install is for. Only that system's package is downloaded.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Check: ForWindows

[Icons]
Name: "{autoprograms}\{#ShortName}"; Filename: "{app}\BLauncher.exe"; WorkingDir: "{app}"; Check: ForWindows
Name: "{autodesktop}\{#ShortName}"; Filename: "{app}\BLauncher.exe"; WorkingDir: "{app}"; Tasks: desktopicon; Check: ForWindows

[Run]
Filename: "{app}\BLauncher.exe"; Description: "Start the launcher"; Flags: nowait postinstall skipifsilent; Check: ForWindows

[UninstallDelete]
; What the package unpacked. The saves, settings and logs in user\ stay.
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\backend"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\fsr4_shaders"
Type: filesandordirs; Name: "{app}\launcher"
Type: filesandordirs; Name: "{app}\licenses"
Type: filesandordirs; Name: "{app}\patches"
Type: filesandordirs; Name: "{app}\scripts"
Type: filesandordirs; Name: "{app}\server"
Type: filesandordirs; Name: "{app}\tools"
Type: files; Name: "{app}\BLauncher.exe"
Type: files; Name: "{app}\Bloodborne.exe"
Type: files; Name: "{app}\CREDITS.txt"
Type: files; Name: "{app}\event-reference.json"
Type: files; Name: "{app}\LICENSE"
Type: files; Name: "{app}\READ ME FIRST.txt"
Type: files; Name: "{app}\README-Windows.txt"
Type: files; Name: "{app}\README.md"
Type: files; Name: "{app}\run.py"
Type: files; Name: "{app}\VERSION.txt"
Type: dirifempty; Name: "{app}"

[Code]
var
  SystemPage: TInputOptionWizardPage;
  DownloadPage: TDownloadWizardPage;
  Fetched: Boolean;

function Param(const Name: String): String;
begin
  Result := ExpandConstant('{param:' + Name + '|}');
end;

function ForWindows: Boolean;
begin
  if Param('SYSTEM') <> '' then
    Result := CompareText(Param('SYSTEM'), 'linux') <> 0
  else
    Result := (SystemPage = nil) or (SystemPage.SelectedValueIndex = 0);
end;

function BaseUrl: String;
begin
  Result := Param('SOURCE');
  if Result = '' then
    Result := '{#BaseUrl}';
end;

function DefaultInstallDir(Param: String): String;
begin
  { D:\Games, or C:\Games without a fixed D: drive, as the official setup does: not Program Files,
    which needs an administrator. }
  if DirExists('D:\') then
    Result := 'D:\Games\{#ShortName}'
  else
    Result := ExpandConstant('{sd}\Games\{#ShortName}');
end;

procedure InitializeWizard;
begin
  SystemPage := CreateInputOptionPage(wpWelcome, 'Which system is this install for?',
    'Only the package for the system you choose is downloaded.',
    'Choose the system, then click Next.', True, False);
  SystemPage.Add('Windows (this PC): download, install and make shortcuts');
  SystemPage.Add('Linux or Steam Deck: download the Linux package and its installer into a folder, to copy to that device');
  SystemPage.SelectedValueIndex := 0;
  DownloadPage := CreateDownloadPage('Downloading', 'The package is fetched from the release page.', nil);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpSelectDir then
  begin
    if ForWindows then
      WizardForm.SelectDirLabel.Caption := 'The game''s launcher and files are installed into this folder.'
    else
      WizardForm.SelectDirLabel.Caption := 'The Linux package and install.sh are saved into this folder. Copy both to the Linux PC or Steam Deck and run: bash {#InstallShFile}';
  end;
  if (CurPageID = wpFinished) and not ForWindows then
  begin
    WizardForm.FinishedHeadingLabel.Caption := 'The Linux package is ready';
    WizardForm.FinishedLabel.Caption := 'Saved into:' + #13#10 + ExpandConstant('{app}') + #13#10#13#10 +
      'Nothing was installed on this PC. Copy {#LinuxFile} and {#InstallShFile} to the Linux PC or Steam Deck, ' +
      'keep them in one folder, and run:' + #13#10 + 'bash {#InstallShFile}';
  end;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := ((PageID = wpSelectTasks) and not ForWindows) or
            ((SystemPage <> nil) and (PageID = SystemPage.ID) and (Param('SYSTEM') <> ''));
end;

function Fetch: Boolean;
begin
  Result := True;
  if Fetched then
    exit;
  DownloadPage.Clear;
  if ForWindows then
    DownloadPage.Add(BaseUrl + '/{#WindowsFile}', '{#WindowsFile}', '{#WindowsSha}')
  else
  begin
    DownloadPage.Add(BaseUrl + '/{#LinuxFile}', '{#LinuxFile}', '{#LinuxSha}');
    DownloadPage.Add(BaseUrl + '/{#InstallShFile}', '{#InstallShFile}', '{#InstallShSha}');
  end;
  DownloadPage.Show;
  try
    try
      DownloadPage.Download;
      Fetched := True;
    except
      if DownloadPage.AbortedByUser then
        Log('Download aborted by the user.')
      else
        SuppressibleMsgBox('The download failed:' + #13#10 + AddPeriod(GetExceptionMessage), mbCriticalError, MB_OK, IDOK);
      Result := False;
    end;
  finally
    DownloadPage.Hide;
  end;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if CurPageID = wpReady then
    Result := Fetch;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  { A silent install shows no Ready page: fetch here. }
  Result := '';
  if not Fetch then
    Result := 'The package could not be downloaded.';
end;

procedure Unpack;
var
  Code: Integer;
  Zip, Target: String;
begin
  Zip := ExpandConstant('{tmp}\{#WindowsFile}');
  Target := ExpandConstant('{app}');
  ForceDirectories(Target);
  WizardForm.StatusLabel.Caption := 'Unpacking the package...';
  { Windows' own tar (since Windows 10 1803) reads zip files; the package's top folder is dropped. }
  if not Exec(ExpandConstant('{sys}\tar.exe'), '-xf "' + Zip + '" -C "' + Target + '" --strip-components=1', '',
              SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
    RaiseException('Unpacking failed (tar.exe, code ' + IntToStr(Code) + ').');
  if not FileExists(Target + '\BLauncher.exe') then
    RaiseException('The package did not unpack as expected: no BLauncher.exe in ' + Target);
  { An installed copy, not a portable one (the package is the portable zip). }
  DeleteFile(Target + '\portable.txt');
end;

procedure SaveLinux;
var
  Target: String;
begin
  Target := ExpandConstant('{app}');
  ForceDirectories(Target);
  if not FileCopy(ExpandConstant('{tmp}\{#LinuxFile}'), Target + '\{#LinuxFile}', False) or
     not FileCopy(ExpandConstant('{tmp}\{#InstallShFile}'), Target + '\{#InstallShFile}', False) then
    RaiseException('Could not save the Linux package into ' + Target);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssInstall then
  begin
    if ForWindows then
      Unpack
    else
      SaveLinux;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  if ForWindows then
    Result := 'System: Windows (this PC)' + NewLine + NewLine + MemoDirInfo + NewLine + NewLine +
              'Download: {#WindowsFile} (about 200 MB)'
  else
    Result := 'System: Linux or Steam Deck' + NewLine + NewLine + 'Saved into:' + NewLine + Space +
              ExpandConstant('{app}') + NewLine + NewLine + 'Download: {#LinuxFile} (about 55 MB) and {#InstallShFile}' +
              NewLine + NewLine + 'Nothing is installed on this PC. Copy both files to the Linux PC or Steam Deck and run:' +
              NewLine + Space + 'bash {#InstallShFile}';
  if MemoTasksInfo <> '' then
    Result := Result + NewLine + NewLine + MemoTasksInfo;
end;
