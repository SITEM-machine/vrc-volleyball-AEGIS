"""AEGIS を一つしか起動させない（ADR 0196）。

起動中の AEGIS は名前付きミューテックスを持ち続け、インストーラー・アンインストーラーにも
起動中であることを知らせる（packaging/installer.iss の AppMutex）。
2 つ目に起動したプロセスは、先に開いている AEGIS へローカルソケットで知らせてウィンドウを前に出させ、
自分は何もせずに終わる。
"""
from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

APP_MUTEX = "AEGISAppMutex"  # インストーラー（packaging/installer.iss の AppMutex）と同じ名前
ACTIVATE_SERVER = "AEGIS-activate"
_ERROR_ALREADY_EXISTS = 183
_ASFW_ANY = -1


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


def ask_running_to_activate(server: str = ACTIVATE_SERVER, timeout_ms: int = 1000) -> bool:
    """先に起動中の AEGIS にウィンドウを前に出すよう頼む。届いたら True。"""
    if sys.platform == "win32":
        import ctypes

        # 今ユーザーが起動したこのプロセスは前面に出る権利を持つので、それを先の AEGIS に譲る。
        ctypes.windll.user32.AllowSetForegroundWindow(_ASFW_ANY)
    sock = QLocalSocket()
    sock.connectToServer(server)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write(b"activate\n")
    sock.flush()
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    return True


class ActivationServer(QObject):
    """後から起動された AEGIS からの「前に出して」を受ける。"""

    activate = Signal()

    def __init__(self, name: str = ACTIVATE_SERVER, parent: QObject | None = None):
        super().__init__(parent)
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._on_connection)
        # 前の AEGIS が落ちて残った名前があっても、ミューテックスを持てた今は自分のものとして作り直す。
        QLocalServer.removeServer(name)
        self._server.listen(name)

    def is_listening(self) -> bool:
        return self._server.isListening()

    def close(self) -> None:
        self._server.close()

    def _on_connection(self) -> None:
        while (sock := self._server.nextPendingConnection()) is not None:
            sock.disconnected.connect(sock.deleteLater)
            self.activate.emit()


def bring_to_front(w) -> None:
    """最小化されていても元に戻して前に出す。"""
    from PySide6.QtCore import Qt

    if w.windowState() & Qt.WindowState.WindowMinimized:
        w.setWindowState(w.windowState() & ~Qt.WindowState.WindowMinimized)
    w.show()
    w.raise_()
    w.activateWindow()
