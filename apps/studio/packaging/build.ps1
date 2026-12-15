# 配布版 AEGIS をビルドする。結果は apps/studio/dist/AEGIS/AEGIS.exe。
# -Target recorder なら録画サーバーに入れる「AEGIS 録画係」を作る（dist/AEGIS-Recorder/AEGIS-Recorder.exe、ADR 0242）。
# 依存は専用の仮想環境（apps/studio/.venv-build）に入れ、開発環境の余計なパッケージを混ぜない。
param(
    [switch]$Clean,  # 仮想環境と前回のビルドを消してから作る
    [ValidateSet("aegis", "recorder")]
    [string]$Target = "aegis",
    # インストーラーを置く場所（latest.json の url の親）。{version} は版に置き換わる。省くと Target ごとの既定
    [string]$ReleaseBaseUrl = "",
    [string]$Notes = ""  # 更新の案内に出す一言
)
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"  # 日本語を含む requirements や spec を cp932 で読まないように
$studio = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $studio ".venv-build"
$py = Join-Path $venv "Scripts\python.exe"
$releases = "https://github.com/SITEM-machine/vrc-volleyball-AEGIS/releases/download"
if ($Target -eq "recorder") {
    $spec = "packaging\recorder.spec"; $name = "AEGIS-Recorder"; $iss = "packaging\installer-recorder.iss"
    $versionFile = "aegis\recorder\__init__.py"; $setupPrefix = "AEGIS-Recorder-Setup-"; $manifestName = "recorder-latest.json"
    if (-not $ReleaseBaseUrl) { $ReleaseBaseUrl = "$releases/recorder-v{version}" }
} else {
    $spec = "packaging\aegis.spec"; $name = "AEGIS"; $iss = "packaging\installer.iss"
    $versionFile = "aegis\__init__.py"; $setupPrefix = "AEGIS-Setup-"; $manifestName = "latest.json"
    if (-not $ReleaseBaseUrl) { $ReleaseBaseUrl = "$releases/v{version}" }
}

Push-Location $studio
try {
    if ($Clean) {
        foreach ($d in @($venv, "build", "dist")) {
            if (Test-Path $d) { Remove-Item -Recurse -Force $d }
        }
    }
    if (-not (Test-Path $py)) {
        python -m venv $venv
        if ($LASTEXITCODE -ne 0) { throw "仮想環境を作れませんでした" }
    }
    & $py -m pip install --disable-pip-version-check -q -r packaging\requirements-lock.txt
    if ($LASTEXITCODE -ne 0) { throw "依存を入れられませんでした" }

    if (-not (Test-Path (Join-Path $PSScriptRoot "ffmpeg\ffmpeg.exe"))) {
        & (Join-Path $PSScriptRoot "fetch_ffmpeg.ps1")
    }

    # テストは別のプロセスで走らせ、PyInstaller と同時に進める（ビルドを短くする）。インストーラーを作る前に結果を待つ
    $testLog = Join-Path ([IO.Path]::GetTempPath()) "aegis-build-pytest-$PID"
    $tests = Start-Process -FilePath $py -ArgumentList "-m", "pytest", "-q", "tests" -WorkingDirectory $studio `
        -NoNewWindow -PassThru -RedirectStandardOutput "$testLog.out" -RedirectStandardError "$testLog.err"
    $null = $tests.Handle  # これを読んでおかないと、終わったあとの ExitCode が取れない

    # 録画係に同梱する Google の OAuth クライアント（デスクトップ アプリ）。シークレットから書き出し、リポジトリには置かない
    $client = Join-Path $studio "aegis\assets\recorder\google_client.json"
    if ($Target -eq "recorder" -and $env:AEGIS_RECORDER_GOOGLE_CLIENT_JSON) {
        [IO.File]::WriteAllText($client, $env:AEGIS_RECORDER_GOOGLE_CLIENT_JSON, [Text.UTF8Encoding]::new($false))
        # 形が違うと新しい PC でサインインできない版になるので、中身は出さずに読めるかだけ確かめる
        & $py -c "import sys; from aegis.recorder.drive import read_client; read_client(sys.argv[1])" $client
        if ($LASTEXITCODE -ne 0) {
            Remove-Item $client
            throw "シークレット AEGIS_RECORDER_GOOGLE_CLIENT_JSON の形が違います。{""installed"":{""client_id"":…,""client_secret"":…}} にしてください"
        }
        Write-Host "Google の OAuth クライアントを同梱します"
    }

    & $py -m PyInstaller --noconfirm --clean --distpath dist --workpath build $spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller が失敗しました" }

    # 第三者ライセンス（ADR 0191）を exe の隣の licenses に置く
    & $py packaging\collect_licenses.py | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "ライセンス文を集められませんでした" }
    Copy-Item -Recurse packaging\licenses "dist\$name\licenses"

    $exe = Join-Path $studio "dist\$name\$name.exe"
    $size = (Get-ChildItem (Split-Path $exe) -Recurse | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ("できました: {0}（{1:N0} MB）" -f $exe, $size)

    $tests.WaitForExit()
    Get-Content "$testLog.out", "$testLog.err" -ErrorAction SilentlyContinue | Write-Host
    if ($tests.ExitCode -ne 0) { throw "テストが通りません" }
    $tests = $null

    # インストーラー（Inno Setup 6 の ISCC.exe）
    $version = [regex]::Match((Get-Content $versionFile -Raw), '__version__ = "([^"]+)"').Groups[1].Value
    $iscc = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { throw "Inno Setup 6 が見つかりません（winget install JRSoftware.InnoSetup）" }
    & $iscc /Q "/DAppVersion=$version" $iss
    if ($LASTEXITCODE -ne 0) { throw "インストーラーを作れませんでした" }
    $setup = Join-Path $studio "dist\$setupPrefix$version.exe"
    Write-Host ("インストーラー: {0}（{1:N0} MB）" -f $setup, ((Get-Item $setup).Length / 1MB))

    # 自動更新が読む latest.json（aegis/update.py）。インストーラーと一緒に配布場所へ置く
    $base = $ReleaseBaseUrl.Replace("{version}", $version).TrimEnd("/")
    $manifest = [ordered]@{
        version = $version
        url     = "$base/$setupPrefix$version.exe"
        sha256  = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
        size    = (Get-Item $setup).Length
        notes   = $Notes
    }
    $json = Join-Path $studio "dist\$manifestName"
    [IO.File]::WriteAllText($json, ($manifest | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Write-Host "更新の情報: $json"
}
finally {
    # 途中で止まったときは、走っているテストも止める
    if ($tests -and -not $tests.HasExited) { Stop-Process -Id $tests.Id -Force }
    # 書き出した OAuth クライアントは、ビルドのあとに残さない
    if ($client -and $env:AEGIS_RECORDER_GOOGLE_CLIENT_JSON -and (Test-Path $client)) { Remove-Item $client }
    Pop-Location
}
