"""AEGIS を一つしか起動させない（ADR 0196）。

起動中の AEGIS は名前付きミューテックスを持ち続け、インストーラー・アンインストーラーにも
起動中であることを知らせる（packaging/installer.iss の AppMutex）。
2 つ目に起動したプロセスは、何もせずに終わる。
"""
from __future__ import annotations

import sys

APP_MUTEX = "AEGISAppMutex"  # インストーラー（packaging/installer.iss の AppMutex）と同じ名前
_ERROR_ALREADY_EXISTS = 183


def acquire_app_mutex(name: str = APP_MUTEX):
    """名前付きミューテックスを作る。返り値は (ハンドル, 先に起動中の AEGIS があるか)。

    ハンドルは閉じるまで持ち続ける（プロセスが終われば Windows が離す）。Windows 以外では止めない。
    """
    if sys.platform != "win32":
        return None, False
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    handle = kernel32.CreateMutexW(None, False, name)
    return handle, ctypes.get_last_error() == _ERROR_ALREADY_EXISTS


def release_app_mutex(handle) -> None:
    if handle and sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(handle))
