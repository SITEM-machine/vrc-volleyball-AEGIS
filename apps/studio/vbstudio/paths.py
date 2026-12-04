"""アプリが使う場所。

- app_home()   : %LOCALAPPDATA%/VBStudio（試合・設定・ログの親。VBSTUDIO_HOME で差し替え可）
- bundle_dir() : 配布版（PyInstaller で固めたもの）の同梱物の置き場。開発中は None
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def app_home() -> Path:
    base = os.environ.get("VBSTUDIO_HOME") or os.path.join(
        os.environ.get("LOCALAPPDATA", str(Path.home())), "VBStudio"
    )
    return Path(base)


def bundle_dir() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
