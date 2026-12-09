"""ファイルの場所をエクスプローラーで開く（そのファイルを選んだ状態で）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def explorer_command(path: Path) -> str:
    """explorer.exe に渡す 1 行。/select, の後ろは引用符で囲む（空白や日本語を含む場所でも選べるように）。

    リスト渡しにすると Python が "/select,C:\\..." 全体を引用符で囲み、explorer が読み違えて
    ドキュメントを開いてしまうので、1 行の文字列で渡す。
    """
    return f'explorer /select,"{path}"'


def reveal(path: Path) -> None:
    """path をエクスプローラーで選んだ状態にして開く。Windows 以外ではフォルダだけを開く。

    explorer.exe は開けても終了コード 1 を返すことがあるので、終わりを待たず結果も見ない。
    """
    path = Path(path)
    if sys.platform == "win32":
        subprocess.Popen(explorer_command(path))  # noqa: S603
        return
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def reveal_folder(folder: Path) -> None:
    """フォルダそのものを開く（ファイルが無くなっていて選べないとき）。"""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
