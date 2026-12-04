# PyInstaller の設定。配布版 VB Studio を onedir（フォルダ）で作る。
# 使い方: packaging\build.ps1 から呼ぶ（直接なら apps/studio で `pyinstaller packaging/vbstudio.spec`）。
import re
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

STUDIO = Path(SPECPATH).parent
VERSION = re.search(r'__version__ = "([^"]+)"', (STUDIO / "vbstudio" / "__init__.py").read_text(encoding="utf-8")).group(1)
NUMS = tuple(int(x) for x in re.findall(r"\d+", VERSION)[:3]) + (0,)
FFMPEG = Path(SPECPATH) / "ffmpeg"

datas = [(str(STUDIO / "vbstudio" / "slot_templates.json"), "vbstudio")]
binaries = []
if (FFMPEG / "ffmpeg.exe").is_file():
    binaries += [(str(FFMPEG / "ffmpeg.exe"), "ffmpeg"), (str(FFMPEG / "ffprobe.exe"), "ffmpeg")]
    datas += [(str(p), "ffmpeg") for p in FFMPEG.glob("*.txt")]  # ライセンス文と取り先・ソースの案内
else:
    print("警告: packaging/ffmpeg/ffmpeg.exe が無いので ffmpeg を同梱しません（PATH の ffmpeg を使う版になります）")
licenses = Path(SPECPATH) / "licenses"
if licenses.is_dir():
    datas.append((str(licenses), "licenses"))

version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=NUMS, prodvers=NUMS),
    kids=[
        StringFileInfo([StringTable("041104B0", [
            StringStruct("CompanyName", "SITEM"),
            StringStruct("FileDescription", "VB Studio"),
            StringStruct("FileVersion", VERSION),
            StringStruct("ProductName", "VB Studio"),
            StringStruct("ProductVersion", VERSION),
            StringStruct("OriginalFilename", "VBStudio.exe"),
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
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="VBStudio",
    console=False,
    upx=False,
    version=version_info,
)
coll = COLLECT(exe, a.binaries, a.datas, name="VBStudio", upx=False)
