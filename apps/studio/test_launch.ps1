# AEGIS を手元のソースからテスト起動する（動作確認用）。リポジトリ直下の test_launch.bat から呼ぶ。
#   引数なし        : メニューから選ぶ
#   run            : テスト用データで起動
#   run real       : ふだんの試合・設定（%LOCALAPPDATA%\AEGIS）で起動
#   test           : テストを走らせ、通れば起動
#   pytest         : テストだけ
#   reinstall      : 依存を入れ直す
#   build          : 配布版をビルド（packaging\build.ps1）
# 依存は apps\studio\.venv-dev に、CI・配布版と同じ固定版（packaging\requirements-lock.txt）で入れる。
# テスト用データは %LOCALAPPDATA%\AEGIS-dev（AEGIS_HOME が付いていればそちら）。ふだんの試合や設定には触れない。
# PowerShell 5.1 が日本語を読み違えないよう、このファイルは BOM 付き UTF-8 で保存する。
param([string]$Mode = "", [string]$Data = "")

# 終了コードは $LASTEXITCODE で見る（Stop だと、Python などが stderr に書いただけで止まる）
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

$studio = $PSScriptRoot
$venv = Join-Path $studio ".venv-dev"
$py = Join-Path $venv "Scripts\python.exe"
$lock = Join-Path $studio "packaging\requirements-lock.txt"
$stamp = Join-Path $venv "installed-lock.txt"
$interactive = $Mode -eq ""

function Fail([string]$msg) {
    Write-Host ""
    Write-Host $msg -ForegroundColor Red
    Write-Host ""
    Read-Host "Enter で閉じる" | Out-Null
    exit 1
}

# 固定版の依存（numpy 2.2 など）が揃う Python 3.10〜3.13 を探す
function Find-BasePython {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in "3.12", "3.11", "3.13", "3.10") {
            & py "-$v" -c "pass" 2>$null
            if ($LASTEXITCODE -eq 0) { return @("py", "-$v") }
        }
    }
    if (Get-Command python -ErrorAction SilentlyContinue) {
        & python -c "import sys; sys.exit(not (3, 10) <= sys.version_info[:2] <= (3, 13))" 2>$null
        if ($LASTEXITCODE -eq 0) { return @("python") }
    }
    return $null
}

function Initialize-Venv {
    if (-not (Test-Path $py)) {
        $base = Find-BasePython
        if (-not $base) { Fail "Python 3.10〜3.13 が見つかりません。https://www.python.org/ から入れて、もう一度実行してください。" }
        Write-Host "仮想環境を作っています（$venv）…"
        $exe = $base[0]
        $rest = @($base | Select-Object -Skip 1)
        & $exe @rest -m venv $venv
        if ($LASTEXITCODE -ne 0) { Fail "仮想環境を作れませんでした。" }
    }
    if ((Test-Path $stamp) -and ((Get-FileHash $lock).Hash -eq (Get-FileHash $stamp).Hash)) { return }
    Write-Host "依存ライブラリを入れています（初回や更新後だけ。数分かかります）…"
    & $py -m pip install --disable-pip-version-check -q -r $lock
    if ($LASTEXITCODE -ne 0) { Fail "依存を入れられませんでした。ネットにつながっているか、Python の版が 3.10〜3.13 かを確かめてください。" }
    Copy-Item $lock $stamp -Force
}

# ffmpeg / ffprobe: 環境変数 → PATH → ビルド用に取った写し → インストール版の同梱物
function Set-Ffmpeg {
    if ($env:AEGIS_FFMPEG) { return }
    if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { return }
    $dirs = @((Join-Path $studio "packaging\ffmpeg"), (Join-Path $env:LOCALAPPDATA "Programs\AEGIS\_internal\ffmpeg"))
    foreach ($d in $dirs) {
        if ((Test-Path (Join-Path $d "ffmpeg.exe")) -and (Test-Path (Join-Path $d "ffprobe.exe"))) {
            $env:AEGIS_FFMPEG = Join-Path $d "ffmpeg.exe"
            $env:AEGIS_FFPROBE = Join-Path $d "ffprobe.exe"
            Write-Host "ffmpeg: $env:AEGIS_FFMPEG"
            return
        }
    }
    Write-Host "注意: ffmpeg が見つかりません。取り込みと解析は動きません（winget install Gyan.FFmpeg で入れられます）。" -ForegroundColor Yellow
}

function Invoke-Tests {
    Write-Host ""
    Write-Host "テストを走らせています…"
    & $py -m pytest -q tests
    if ($LASTEXITCODE -ne 0) { Fail "テストが通りませんでした。上の結果を見てください。" }
}

function Start-Aegis {
    if (Get-Process -Name AEGIS -ErrorAction SilentlyContinue) {
        Fail "インストール版の AEGIS が起動中です。AEGIS は一つしか開けないので、閉じてからもう一度実行してください。"
    }
    Set-Ffmpeg
    if ($Data -ne "real" -and -not $env:AEGIS_HOME) { $env:AEGIS_HOME = Join-Path $env:LOCALAPPDATA "AEGIS-dev" }
    $home_ = if ($env:AEGIS_HOME) { $env:AEGIS_HOME } else { Join-Path $env:LOCALAPPDATA "AEGIS" }
    Write-Host "データの置き場: $home_"
    Write-Host "AEGIS を起動します。このウィンドウにはログとエラーが出ます。"
    & $py run_studio.py
    if ($LASTEXITCODE -ne 0) { Fail "AEGIS がエラーで終わりました。上の出力と $home_\logs\aegis.log を見てください。" }
}

if ($interactive) {
    Write-Host ""
    Write-Host "  AEGIS テスト起動"
    Write-Host "  ----------------------------------------"
    Write-Host "  1  起動する（テスト用データ）"
    Write-Host "  2  テストを走らせて、通れば起動する"
    Write-Host "  3  テストだけ走らせる"
    Write-Host "  4  起動する（ふだんの試合・設定を使う）"
    Write-Host "  5  依存を入れ直す"
    Write-Host "  6  配布版をビルドする"
    Write-Host "  0  やめる"
    Write-Host ""
    switch ((Read-Host "番号を入れて Enter").Trim()) {
        "1" { $Mode = "run" }
        "2" { $Mode = "test" }
        "3" { $Mode = "pytest" }
        "4" { $Mode = "run"; $Data = "real" }
        "5" { $Mode = "reinstall" }
        "6" { $Mode = "build" }
        default { exit 0 }
    }
}

Set-Location $studio
switch ($Mode.ToLower()) {
    "build" {
        & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $studio "packaging\build.ps1")
        if ($LASTEXITCODE -ne 0) { Fail "ビルドが失敗しました。上の出力を見てください。" }
        Write-Host "できたもの: $(Join-Path $studio 'dist')"
    }
    "reinstall" {
        if (Test-Path $venv) { Remove-Item -Recurse -Force $venv }
        Initialize-Venv
    }
    "pytest" { Initialize-Venv; Invoke-Tests }
    "test" { Initialize-Venv; Invoke-Tests; Start-Aegis }
    "run" { Initialize-Venv; Start-Aegis }
    default { Fail "知らない指定です: $Mode（使えるもの: run / run real / test / pytest / reinstall / build）" }
}
if ($interactive) { Read-Host "Enter で閉じる" | Out-Null }
exit 0
