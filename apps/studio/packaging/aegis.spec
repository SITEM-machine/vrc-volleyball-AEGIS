# PyInstaller の設定。配布版 AEGIS を onedir（フォルダ）で作る。
# 使い方: packaging\build.ps1 から呼ぶ（直接なら apps/studio で `pyinstaller packaging/aegis.spec`）。
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

STUDIO = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (STUDIO / "aegis" / "__init__.py").read_text(encoding="utf-8")).group(1)
NUMS = tuple(int(x) for x in re.findall(r"\d+", VERSION)[:3]) + (0,)
FFMPEG = Path(SPECPATH) / "ffmpeg"

datas = [(str(STUDIO / "aegis" / "slot_templates.json"), "aegis")]
# ウィンドウとタスクバーのアイコン（docs/logo/build_logo.py で作る）
datas += [(str(p), "aegis/assets") for p in sorted((STUDIO / "aegis" / "assets").glob("icon_*.png"))]
datas += [(str(STUDIO / "aegis" / "assets" / "chevron_down.png"), "aegis/assets")]  # 選択欄の矢印（theme.py）
datas += [(str(STUDIO / "aegis" / "assets" / "mark_light_96.png"), "aegis/assets")]  # ホームの AEGIS のマーク
# 画面のアイコン（docs/icons/build_icons.py で Lucide の SVG から作る。絵文字は使わない）
datas += [(str(p), "aegis/assets/icons") for p in sorted((STUDIO / "aegis" / "assets" / "icons").glob("*.png"))]
# 録画係が VRChat の画面を見比べる見本（aegis/remote/camera_open.py）
datas += [(str(p), "aegis/assets/remote") for p in sorted((STUDIO / "aegis" / "assets" / "remote").glob("*.bgra"))]
# チュートリアルで流す実際の画面の絵と、押す場所の枠（docs/tutorial/build_tutorial_shots.py で撮る）
TUTORIAL = STUDIO / "aegis" / "assets" / "tutorial"
datas += [(str(p), str(Path("aegis/assets/tutorial") / p.parent.relative_to(TUTORIAL))) for p in sorted(TUTORIAL.rglob("*"))
          if p.is_file() and p.suffix in (".png", ".jpg", ".json")]
# OBS に入れる録画の設定（リポジトリ直下の obs/、ADR 0197）
OBS = STUDIO.parent.parent / "obs"
datas += [(str(p), str(Path("obs") / p.parent.relative_to(OBS))) for p in sorted(OBS.rglob("*"))
          if p.is_file() and p.suffix in (".ini", ".json")]
# VRChat のカメラドリーに読み込ませる 2 視点のパス（リポジトリ直下の vrchat/、ADR 0202）
datas += [(str(p), "vrchat") for p in sorted((STUDIO.parent.parent / "vrchat").glob("*.json"))]
binaries = []
if (FFMPEG / "ffmpeg.exe").is_file():
    # shared 版: exe と同じフォルダの DLL（avcodec など）を使うので、まとめて ffmpeg/ に置く。
    # binaries に入れると PyInstaller が exe の依存を辿って同じ DLL を _internal 直下にも写す（約 160 MB 増える）ため、
    # 依存を辿らない datas として置く。
    datas += [(str(p), "ffmpeg") for p in sorted(FFMPEG.glob("*.exe")) + sorted(FFMPEG.glob("*.dll"))]
    datas += [(str(p), "ffmpeg") for p in FFMPEG.glob("*.txt")]  # ライセンス文と取り先・ソースの案内
else:
    print("警告: packaging/ffmpeg/ffmpeg.exe が無いので ffmpeg を同梱しません（PATH の ffmpeg を使う版になります）")

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMS, prodvers=NUMS),
    kids=[
        StringFileInfo([StringTable("041104B0", [
            StringStruct("CompanyName", "SITEM"),
            StringStruct("FileDescription", "AEGIS"),
            StringStruct("FileVersion", VERSION),
            StringStruct("ProductName", "AEGIS"),
            StringStruct("ProductVersion", VERSION),
            StringStruct("OriginalFilename", "AEGIS.exe"),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0411, 0x04B0])]),
    ],
)

a = Analysis(
    [str(STUDIO / "run_studio.py")],
    pathex=[str(STUDIO)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[],
    excludes=[
        "tkinter", "matplotlib", "IPython", "pytest", "PIL",
        "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf",
        "PySide6.QtOpenGL", "PySide6.QtSvg", "PySide6.QtDBus",
    ],
    noarchive=False,
)
# PyInstaller 6 は datas の中の exe/dll も依存を辿り、ffmpeg の DLL（avcodec など、約 160 MB）を
# _internal 直下にも写す。ffmpeg.exe は自分の隣（ffmpeg/）の DLL を使い、Python 側は使わないので、直下の写しは外す。
_FFMPEG_DLL = re.compile(r"^(avcodec|avdevice|avfilter|avformat|avutil|postproc|swresample|swscale)-\d+\.dll$", re.I)
a.binaries = [b for b in a.binaries if not _FFMPEG_DLL.match(b[0])]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="AEGIS",
    console=False,
    upx=False,
    version=version_info,
    icon=str(Path(SPECPATH) / "aegis.ico"),
)
coll = COLLECT(exe, a.binaries, a.datas, name="AEGIS", upx=False)
