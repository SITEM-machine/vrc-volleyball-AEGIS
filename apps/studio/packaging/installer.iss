; VB Studio のインストーラー（Inno Setup 6）。packaging\build.ps1 から AppVersion を渡して作る。
; - ユーザー単位で入れ（管理者権限なし）、「アプリの追加と削除」に登録する（ADR 0046）
; - アンインストールでは試合フォルダをすべて残すか、すべて消すかを一度だけ選ぶ（ADR 0047〜0051・0075）
; - アプリ設定とログはいつも消す（ADR 0080・0081）
#ifndef AppVersion
  #error AppVersion を /DAppVersion=x.y.z で渡してください
#endif

[Setup]
; AppId は変えない（変えると別のアプリとして入り、更新・アンインストールが分かれる）
AppId={{F363DD30-4407-4685-8136-F9F78C3F16E1}
AppName=VB Studio
AppVersion={#AppVersion}
AppVerName=VB Studio {#AppVersion}
AppPublisher=SITEM
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\VB Studio
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\VBStudio.exe
UninstallDisplayName=VB Studio
OutputDir=..\dist
OutputBaseFilename=VBStudio-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupLogging=yes

[Languages]
Name: "ja"; MessagesFile: "compiler:Languages\Japanese.isl"

[Tasks]
Name: "desktopicon"; Description: "デスクトップにアイコンを作る"; Flags: unchecked

[InstallDelete]
; 版を上げたときに古い版の部品が残らないよう、入れ直す前に消す
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\VBStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\VB Studio"; Filename: "{app}\VBStudio.exe"
Name: "{autodesktop}\VB Studio"; Filename: "{app}\VBStudio.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\VBStudio.exe"; Description: "VB Studio を起動する"; Flags: nowait postinstall skipifsilent
; アプリからの自動更新（/UPDATE=1）では、終わったら黙って開き直す
Filename: "{app}\VBStudio.exe"; Flags: nowait; Check: IsUpdate

[Code]
const
  { 起動中の VB Studio が持つ名前付きミューテックス（vbstudio/ui/app.py の APP_MUTEX） }
  AppMutexName = 'VBStudioAppMutex';

var
  DeleteMatches: Boolean;

function IsUpdate(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

{ VB Studio が閉じるまで待つ。Wait 秒たっても閉じなければ、人に閉じてもらう（サイレントなら諦める） }
function WaitAppClosed(WaitSeconds: Integer; Silent: Boolean): Boolean;
var
  i: Integer;
begin
  for i := 1 to WaitSeconds * 2 do
  begin
    if not CheckForMutexes(AppMutexName) then
    begin
      Result := True;
      Exit;
    end;
    Sleep(500);
  end;
  while CheckForMutexes(AppMutexName) do
  begin
    if Silent then
    begin
      Result := False;
      Exit;
    end;
    if MsgBox('VB Studio が起動しています。閉じてから「再試行」を押してください。', mbError, MB_RETRYCANCEL) = IDCANCEL then
    begin
      Result := False;
      Exit;
    end;
  end;
  Result := True;
end;

function InitializeSetup(): Boolean;
begin
  { 自動更新ではアプリが閉じかけているので少し待つ。手で入れるときは待たずに聞く }
  if IsUpdate() then
    Result := WaitAppClosed(150, WizardSilent())
  else
    Result := WaitAppClosed(0, WizardSilent());
end;

function DataDir(): String;
begin
  { アプリの app_home() と同じ場所（vbstudio/paths.py）。/VBSTUDIODATA= は検証用に別の場所を指すときだけ使う }
  Result := ExpandConstant('{param:VBSTUDIODATA|{localappdata}\VBStudio}');
end;

{ アプリが書いた印（match.json）がある試合フォルダだけを集める（ADR 0048・0078） }
procedure ListMatchFolders(List: TStringList);
var
  FR: TFindRec;
  Base: String;
begin
  Base := DataDir() + '\matches';
  if FindFirst(Base + '\*', FR) then
  try
    repeat
      if ((FR.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0) and (FR.Name <> '.') and (FR.Name <> '..') then
        if FileExists(Base + '\' + FR.Name + '\match.json') then
          List.Add(Base + '\' + FR.Name);
    until not FindNext(FR);
  finally
    FindClose(FR);
  end;
end;

function InitializeUninstall(): Boolean;
var
  L: TStringList;
  i: Integer;
  S: String;
begin
  Result := WaitAppClosed(0, UninstallSilent());
  if not Result then
    Exit;
  { 黙って消すことはしない。サイレント時は残す。/DELETEMATCHES=1 を付けたときだけ聞かずに消す }
  DeleteMatches := ExpandConstant('{param:DELETEMATCHES|0}') = '1';
  L := TStringList.Create;
  try
    ListMatchFolders(L);
    if (L.Count > 0) and not UninstallSilent() and not DeleteMatches then
    begin
      S := '';
      for i := 0 to L.Count - 1 do
        if i < 15 then
          S := S + '　・' + ExtractFileName(L[i]) + #13#10;
      if L.Count > 15 then
        S := S + '　ほか ' + IntToStr(L.Count - 15) + ' 件' + #13#10;
      DeleteMatches := MsgBox(
        '取り込んだ試合（コピーした録画と、手で直した内容）も消しますか？' + #13#10#13#10 +
        '試合 ' + IntToStr(L.Count) + ' 件:' + #13#10 + S + #13#10 +
        '「はい」: すべて消します。元に戻せません。' + #13#10 +
        '「いいえ」: すべて残します。入れ直すと試合一覧に戻ります。' + #13#10#13#10 +
        '場所: ' + DataDir() + '\matches',
        mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
    end;
  finally
    L.Free;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  L: TStringList;
  i: Integer;
  Failed: String;
begin
  if CurUninstallStep <> usPostUninstall then
    Exit;
  { アプリ設定とログは、試合を残すときも消す }
  DeleteFile(DataDir() + '\settings.json');
  DeleteFile(DataDir() + '\settings.tmp');
  DelTree(DataDir() + '\logs', True, True, True);
  if DeleteMatches then
  begin
    Failed := '';
    L := TStringList.Create;
    try
      { 消す直前に数え直す。すでに無いフォルダは数に入らないので飛ばされる（ADR 0050） }
      ListMatchFolders(L);
      for i := 0 to L.Count - 1 do
      begin
        DelTree(L[i], True, True, True);
        if DirExists(L[i]) then
          Failed := Failed + '　' + L[i] + #13#10;
      end;
    finally
      L.Free;
    end;
    RemoveDir(DataDir() + '\matches');
    { 消せなかったフォルダは残し、アンインストールは終える（ADR 0051） }
    if (Failed <> '') and not UninstallSilent() then
      MsgBox('次の試合フォルダは消せませんでした（使用中か、権限がありません）。' + #13#10 +
        'VB Studio のアンインストールは終わっています。必要なら手で消してください。' + #13#10#13#10 + Failed,
        mbInformation, MB_OK);
  end;
  RemoveDir(DataDir());
end;
