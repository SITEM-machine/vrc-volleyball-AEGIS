"""アプリが使う場所。

- app_home()   : %LOCALAPPDATA%/AEGIS（試合・設定・ログの親。AEGIS_HOME で差し替え可）
- bundle_dir() : 配布版（PyInstaller で固めたもの）の同梱物の置き場。開発中は None
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def _local_appdata() -> str:
    return os.environ.get("LOCALAPPDATA", str(Path.home()))


def app_home() -> Path:
    base = os.environ.get("AEGIS_HOME") or os.path.join(_local_appdata(), "AEGIS")
    return Path(base)


def migrate_legacy_home() -> Path | None:
    """旧名（VB Studio）の %LOCALAPPDATA%/VBStudio を、新しい場所がまだ無ければ移す。

    試合フォルダの録画は相対パスで持つので、フォルダごと移せばそのまま開ける。
    AEGIS_HOME を指定しているとき・移せなかったときは何もしない。移した先を返す。
    """
    if os.environ.get("AEGIS_HOME"):
        return None
    old = Path(_local_appdata()) / "VBStudio"
    new = app_home()
    if not old.is_dir() or new.exists():
        return None
    try:
        old.rename(new)
    except OSError:
        return None
    old_log = new / "logs" / "vbstudio.log"
    if old_log.is_file():
        try:
            old_log.rename(old_log.with_name("aegis.log"))
        except OSError:
            pass
    return new


def bundle_dir() -> Path | None:
    if not getattr(sys, "frozen", False):
        return None
    return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
