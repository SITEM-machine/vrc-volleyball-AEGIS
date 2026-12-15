; AEGIS 録画係のインストーラー（Inno Setup 6、ADR 0242）。packaging\build.ps1 -Target recorder から AppVersion を渡して作る。
; - 利用者の AEGIS（installer.iss）とは別のアプリとして入る（AppId・入れ先・版が別）
; - ユーザー単位で入れる（管理者権限なし）。録画係は VRChat と OBS をログインしている人の画面で動かすため
; - 入れ替えの前に、動いている録画係（見張り役と serve、どちらも AEGIS-Recorder.exe）を止め、入れたあと自動起動のタスクを動かし直す
; - アンインストールでは自動起動を解除し、合言葉と Google のサインイン（%LOCALAPPDATA%\AEGIS\recorder の鍵）を消す
#ifndef AppVersion
  #error AppVersion を /DAppVersion=x.y.z で渡してください
#endif

[Setup]
; AppId は変えない（変えると別のアプリとして入り、更新・アンインストールが分かれる）
AppId={{26E72EDE-9A22-46F5-B5D3-2C834ED08AAF}
AppName=AEGIS 録画係
AppVersion={#AppVersion}
AppVerName=AEGIS 録画係 {#AppVersion}
AppPublisher=SITEM
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\AEGIS Recorder
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\AEGIS-Recorder.exe
SetupIconFile=aegis.ico
UninstallDisplayName=AEGIS 録画係
OutputDir=..\dist
OutputBaseFilename=AEGIS-Recorder-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=2
LZMAUseSeparateProcess=yes
WizardStyle=modern
SetupLogging=yes

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\AEGIS-Recorder\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\AEGIS 録画係"; Filename: "{app}\AEGIS-Recorder.exe"

[Run]
; 自動起動のタスクが登録されていれば動かし直す（登録が無ければ何もしない）。タスクの中身は exe の場所を指すので、入れ替えても同じ
Filename: "{sys}\schtasks.exe"; Parameters: "/Run /TN ""AEGIS 録画係"""; Flags: runhidden nowait; Check: TaskRegistered
Filename: "{app}\AEGIS-Recorder.exe"; Description: "設定画面を開く"; Flags: nowait postinstall skipifsilent
Filename: "{app}\AEGIS-Recorder.exe"; Flags: nowait; Check: IsUpdate

[UninstallRun]
Filename: "{sys}\schtasks.exe"; Parameters: "/End /TN ""AEGIS 録画係"""; Flags: runhidden; RunOnceId: "EndTask"
Filename: "{sys}\schtasks.exe"; Parameters: "/Delete /TN ""AEGIS 録画係"" /F"; Flags: runhidden; RunOnceId: "DeleteTask"
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM AEGIS-Recorder.exe"; Flags: runhidden; RunOnceId: "KillRecorder"

[Code]
function IsUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

function TaskRegistered(): Boolean;
var
  Code: Integer;
begin
  Result := Exec(ExpandConstant('{sys}\schtasks.exe'), '/Query /TN "AEGIS 録画係"', '', SW_HIDE,
                 ewWaitUntilTerminated, Code) and (Code = 0);
end;

{ 動いている録画係を止める。見張り役（タスク）を先に止めないと、serve を止めてもすぐ動かし直される }
procedure StopRecorder();
var
  Code: Integer;
begin
  Exec(ExpandConstant('{sys}\schtasks.exe'), '/End /TN "AEGIS 録画係"', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM AEGIS-Recorder.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Sleep(1000);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopRecorder();
  Result := '';
end;

function DataDir(): String;
begin
  Result := ExpandConstant('{param:AEGISDATA|{localappdata}\AEGIS}');
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  { 録画係の鍵（中継の合言葉・Google の更新用トークン）は残さない。利用者の AEGIS のデータには触れない }
  DeleteFile(DataDir() + '\recorder\token.txt');
  DeleteFile(DataDir() + '\recorder\google.json');
  DeleteFile(DataDir() + '\recorder\autostart.xml');
  DeleteFile(DataDir() + '\recorder\serve.lock');
end;
