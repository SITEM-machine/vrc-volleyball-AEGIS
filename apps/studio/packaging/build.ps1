# 配布版 VB Studio をビルドする。結果は apps/studio/dist/VBStudio/VBStudio.exe。
# 依存は専用の仮想環境（apps/studio/.venv-build）に入れ、開発環境の余計なパッケージを混ぜない。
param(
    [switch]$Clean,  # 仮想環境と前回のビルドを消してから作る
    # インストーラーを置く場所（latest.json の url の親）。{version} は版に置き換わる
    [string]$ReleaseBaseUrl = "https://github.com/SITEM-machine/vrc-volleyball-AEGIS/releases/download/v{version}",
    [string]$Notes = ""  # 更新の案内に出す一言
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

    # 第三者ライセンス（ADR 0191）を exe の隣の licenses に置く
    & $py packaging\collect_licenses.py | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "ライセンス文を集められませんでした" }
    Copy-Item -Recurse packaging\licenses dist\VBStudio\licenses

    $exe = Join-Path $studio "dist\VBStudio\VBStudio.exe"
    $size = (Get-ChildItem (Split-Path $exe) -Recurse | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ("できました: {0}（{1:N0} MB）" -f $exe, $size)

    # インストーラー（Inno Setup 6 の ISCC.exe）
    $version = [regex]::Match((Get-Content vbstudio\__init__.py -Raw), '__version__ = "([^"]+)"').Groups[1].Value
    $iscc = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Inno Setup 6\ISCC.exe"),
        (Join-Path $env:ProgramFiles "Inno Setup 6\ISCC.exe")
    ) | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $iscc) { throw "Inno Setup 6 が見つかりません（winget install JRSoftware.InnoSetup）" }
    & $iscc /Q "/DAppVersion=$version" packaging\installer.iss
    if ($LASTEXITCODE -ne 0) { throw "インストーラーを作れませんでした" }
    $setup = Join-Path $studio "dist\VBStudio-Setup-$version.exe"
    Write-Host ("インストーラー: {0}（{1:N0} MB）" -f $setup, ((Get-Item $setup).Length / 1MB))

    # 自動更新が読む latest.json（vbstudio/update.py）。インストーラーと一緒に配布場所へ置く
    $base = $ReleaseBaseUrl.Replace("{version}", $version).TrimEnd("/")
    $manifest = [ordered]@{
        version = $version
        url     = "$base/VBStudio-Setup-$version.exe"
        sha256  = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
        size    = (Get-Item $setup).Length
        notes   = $Notes
    }
    $json = Join-Path $studio "dist\latest.json"
    [IO.File]::WriteAllText($json, ($manifest | ConvertTo-Json), [Text.UTF8Encoding]::new($false))
    Write-Host "更新の情報: $json"
}
finally {
    Pop-Location
}
