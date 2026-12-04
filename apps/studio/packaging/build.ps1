# 配布版 VB Studio をビルドする。結果は apps/studio/dist/VBStudio/VBStudio.exe。
# 依存は専用の仮想環境（apps/studio/.venv-build）に入れ、開発環境の余計なパッケージを混ぜない。
param(
    [switch]$Clean  # 仮想環境と前回のビルドを消してから作る
)
$ErrorActionPreference = "Stop"
$env:PYTHONUTF8 = "1"  # 日本語を含む requirements や spec を cp932 で読まないように
$studio = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $studio ".venv-build"
$py = Join-Path $venv "Scripts\python.exe"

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

    & $py -m pytest -q tests
    if ($LASTEXITCODE -ne 0) { throw "テストが通りません" }

    & $py -m PyInstaller --noconfirm --clean --distpath dist --workpath build packaging\vbstudio.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller が失敗しました" }

    $exe = Join-Path $studio "dist\VBStudio\VBStudio.exe"
    $size = (Get-ChildItem (Split-Path $exe) -Recurse | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ("できました: {0}（{1:N0} MB）" -f $exe, $size)
}
finally {
    Pop-Location
}
