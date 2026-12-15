# PyInstaller の設定。録画サーバーに入れる「AEGIS 録画係」を onedir（フォルダ）で作る（ADR 0242）。
# 使い方: packaging\build.ps1 -Target recorder から呼ぶ（直接なら apps/studio で `pyinstaller packaging/recorder.spec`）。
# 利用者の AEGIS（aegis.spec）とは別の配布物で、版も別に数える（aegis/recorder/__init__.py の __version__）。
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

STUDIO = Path(SPECPATH).parent
ASSETS = STUDIO / "aegis" / "assets"
VERSION = re.search(r'__version__ = "([^"]+)"',
                    (STUDIO / "aegis" / "recorder" / "__init__.py").read_text(encoding="utf-8")).group(1)
NUMS = tuple(int(x) for x in re.findall(r"\d+", VERSION)[:3]) + (0,)
FFMPEG = Path(SPECPATH) / "ffmpeg"

datas = [(str(STUDIO / "aegis" / "slot_templates.json"), "aegis")]  # テスト撮影の診断がスコア表示を読む
# 画面の部品（設定画面は利用者の AEGIS と同じ見た目の部品を使う）
datas += [(str(p), "aegis/assets") for p in sorted(ASSETS.glob("icon_*.png"))]
datas += [(str(ASSETS / "chevron_down.png"), "aegis/assets")]
datas += [(str(ASSETS / "mark_light_96.png"), "aegis/assets")]
datas += [(str(p), "aegis/assets/icons") for p in sorted((ASSETS / "icons").glob("*.png"))]
# VRChat の画面を見比べる見本（aegis/recorder/vrc_input.py）と、同梱の Google の OAuth クライアント
# （build.ps1 がシークレット AEGIS_RECORDER_GOOGLE_CLIENT_JSON から書き出す。リポジトリには置かない）
datas += [(str(p), "aegis/assets/recorder") for p in sorted((ASSETS / "recorder").glob("*.bgra"))]
CLIENT = ASSETS / "recorder" / "google_client.json"
if CLIENT.is_file():
    datas += [(str(CLIENT), "aegis/assets/recorder")]
else:
    print("警告: Google の OAuth クライアントが無いので同梱しません（設定画面で JSON を選ぶ版になります）")
# OBS に入れる録画の設定と、VRChat のカメラドリーのパス（利用者の AEGIS と同じもの）
OBS = STUDIO.parent.parent / "obs"
datas += [(str(p), str(Path("obs") / p.parent.relative_to(OBS))) for p in sorted(OBS.rglob("*"))
          if p.is_file() and p.suffix in (".ini", ".json")]
datas += [(str(p), "vrchat") for p in sorted((STUDIO.parent.parent / "vrchat").glob("*.json"))]
if (FFMPEG / "ffmpeg.exe").is_file():
    # テスト撮影の診断に使う。aegis.spec と同じく、依存を辿らない datas として ffmpeg/ に置く
    datas += [(str(p), "ffmpeg") for p in sorted(FFMPEG.glob("*.exe")) + sorted(FFMPEG.glob("*.dll"))]
    datas += [(str(p), "ffmpeg") for p in FFMPEG.glob("*.txt")]
else:
    print("警告: packaging/ffmpeg/ffmpeg.exe が無いので ffmpeg を同梱しません")

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMS, prodvers=NUMS),
    kids=[
        StringFileInfo([StringTable("041104B0", [
            StringStruct("CompanyName", "SITEM"),
            StringStruct("FileDescription", "AEGIS 録画係"),
            StringStruct("FileVersion", VERSION),
            StringStruct("ProductName", "AEGIS 録画係"),
            StringStruct("ProductVersion", VERSION),
            StringStruct("OriginalFilename", "AEGIS-Recorder.exe"),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0411, 0x04B0])]),
    ],
)

a = Analysis(
    [str(STUDIO / "run_recorder.py")],
    pathex=[str(STUDIO)],
    binaries=[],
    datas=datas,
    # 命令ごとに読み込む部品（service が serve のときに読む recorder など）も入れる
    hiddenimports=["aegis.recorder.app", "aegis.recorder.service", "aegis.recorder.autostart",
                   "aegis.recorder.recorder"],
    excludes=[
        "tkinter", "matplotlib", "IPython", "pytest", "PIL",
        "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf",
        "PySide6.QtOpenGL", "PySide6.QtSvg", "PySide6.QtDBus",
    ],
    noarchive=False,
)
_FFMPEG_DLL = re.compile(r"^(avcodec|avdevice|avfilter|avformat|avutil|postproc|swresample|swscale)-\d+\.dll$", re.I)
a.binaries = [b for b in a.binaries if not _FFMPEG_DLL.match(b[0])]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AEGIS-Recorder",
    console=False,  # 窓なし。serve の出力は見張り役がファイル（logs/serve.out・serve.err）へ向ける
    upx=False,
    version=version_info,
    icon=str(Path(SPECPATH) / "aegis.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="AEGIS-Recorder", upx=False)
