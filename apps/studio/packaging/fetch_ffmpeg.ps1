# 同梱する ffmpeg / ffprobe（LGPL ビルド、ADR 0191）を packaging/ffmpeg に取ってくる。
# shared 版（ffmpeg.exe と ffprobe.exe が同じ DLL を使う）で、静的版の exe 2 つより約 100 MB 小さい。
# 取り先は本リポジトリの写し（リリース deps-ffmpeg-n8.1.4-shared）、無ければ元の FFmpeg-Builds（旧 BtbN）。
# どちらも同じ zip で、SHA-256 が合わなければ止める。
# 元は古い autobuild を消すので写しを持つ。版を上げるときは、新しい autobuild の lgpl-shared の zip を
# deps-ffmpeg-<版>-shared のリリース（prerelease、latest にしない）に上げ、URL と SHA-256 を書き換える。
$ErrorActionPreference = "Stop"
$urls = @(
    "https://github.com/SITEM-machine/vrc-volleyball-AEGIS/releases/download/deps-ffmpeg-n8.1.4-shared/ffmpeg-n8.1.4-win64-lgpl-shared-8.1.zip",
    "https://github.com/FFmpeg-Builds/FFmpeg-Builds/releases/download/autobuild-2026-12-03-12-48/ffmpeg-n8.1.4-win64-lgpl-shared-8.1.zip"
)
$url = $urls[-1]  # SOURCE.txt に書く元の取り先
$sha256 = "9b5b520180e6b356a4b8d56ec350fb48d6bb648caaedc5a156dfdbba8a0b5f1f"

$dest = Join-Path $PSScriptRoot "ffmpeg"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("aegis-ffmpeg-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
try {
    $zip = Join-Path $tmp "ffmpeg.zip"
    $ProgressPreference = "SilentlyContinue"  # 進み具合の表示で遅くなるのを避ける
    $got = $false
    foreach ($u in $urls) {
        try {
            Write-Host "ffmpeg（LGPL）を取得しています: $u"
            Invoke-WebRequest -Uri $u -OutFile $zip -UseBasicParsing
            $got = $true
            break
        }
        catch { Write-Host "取れませんでした: $($_.Exception.Message)" }
    }
    if (-not $got) { throw "ffmpeg をどこからも取れませんでした" }
    $got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if ($got -ne $sha256) { throw "SHA-256 が合いません（期待 $sha256 / 実際 $got）" }
    Expand-Archive $zip -DestinationPath $tmp
    $top = Get-ChildItem $tmp -Directory | Select-Object -First 1
    $cfg = & (Join-Path $top.FullName "bin\ffmpeg.exe") -hide_banner -buildconf 2>&1 | Out-String
    if ($cfg -match "--enable-gpl|--enable-nonfree") { throw "GPL / nonfree のビルドなので同梱できません" }
    if (Test-Path $dest) { Remove-Item -Recurse -Force $dest }
    New-Item -ItemType Directory $dest | Out-Null
    $bin = Join-Path $top.FullName "bin"
    Copy-Item (Join-Path $bin "ffmpeg.exe"), (Join-Path $bin "ffprobe.exe") $dest  # ffplay は使わない
    Copy-Item (Join-Path $bin "*.dll") $dest
    if (-not (Get-ChildItem $dest -Filter "avcodec-*.dll")) { throw "shared 版の DLL が見つかりません" }
    Copy-Item (Join-Path $top.FullName "LICENSE.txt") (Join-Path $dest "LICENSE-ffmpeg.txt")
    Set-Content (Join-Path $dest "SOURCE.txt") -Encoding UTF8 -Value @(
        "FFmpeg (LGPL build) from $url",
        "SHA-256: $sha256",
        "Source code: https://github.com/FFmpeg/FFmpeg (tag n8.1.4) / build scripts: https://github.com/FFmpeg-Builds/FFmpeg-Builds"
    )
    Write-Host "できました: $dest"
}
finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
