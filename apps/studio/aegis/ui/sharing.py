"""共有ファイル（.aegis）の書き出し・読み込みの画面側（ADR 0249）。中身の読み書きは aegis/share.py。

録画ごと入れるので数 GB になる。別スレッドで動かし、進み具合と取りやめをダイアログに出す。
ホーム（試合カードのメニュー・読み込みボタン・ドラッグ）と見直し画面（その他の操作）から使う。
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog, QWidget

from .. import reveal, settings, share
from ..messages import explain
from ..project import CopyCancelled, Match
from . import motion
from .status import SweepBar

KEY_DIR = "share_dir"  # 最後に共有ファイルを書き出した・読み込んだフォルダ
_threads: set[QThread] = set()  # 終わるまで参照を持つ


def start_dir() -> str:
    d = settings.load().get(KEY_DIR)
    if d and Path(d).is_dir():
        return str(d)
    dl = Path.home() / "Downloads"
    return str(dl if dl.is_dir() else Path.home())


def _remember_dir(path: str) -> None:
    d = settings.load()
    d[KEY_DIR] = str(Path(path).parent)
    settings.save(d)


class _ShareThread(QThread):
    progressed = Signal(int)
    failed = Signal(str)

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.cancelled = False
        self.result = None
        self.ok = False

    def run(self):
        def progress(x: float):
            self.progressed.emit(int(x * 1000))
            return not self.cancelled
        try:
            self.result = self.job(progress)
            self.ok = True
        except CopyCancelled:
            pass
        except share.ShareError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).exception("共有ファイルの読み書きに失敗")
            self.failed.emit(explain(e))


def run_job(parent: QWidget, title: str, text: str, job, on_done) -> None:
    """job(progress) を別スレッドで動かし、進み具合をダイアログに出す。うまくいったら on_done(結果)。"""
    th = _ShareThread(job)
    dlg = QProgressDialog(text, "取りやめる", 0, 1000, parent)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModality.WindowModal)
    dlg.setMinimumDuration(0)
    dlg.setBar(SweepBar(8))  # AEGIS の色で、光の筋が流れるバー
    dlg.setAutoClose(False)
    dlg.setAutoReset(False)
    dlg.canceled.connect(lambda: setattr(th, "cancelled", True))
    th.progressed.connect(dlg.setValue)
    th.failed.connect(lambda msg: QMessageBox.warning(parent, title, msg))

    def finished():
        dlg.close()
        _threads.discard(th)
        if th.ok:
            on_done(th.result)

    th.finished.connect(finished)
    _threads.add(th)
    th.start()


def export_with_dialog(parent: QWidget, win: QWidget, m: Match) -> None:
    """保存先を選んで、解析と確認の状態ごと 1 つのファイルに書き出す。"""
    title = "共有ファイルに書き出す"
    why = share.can_export(m)
    if why:
        QMessageBox.information(parent, title, why)
        return
    start = str(Path(start_dir()) / share.default_file_name(m))
    path, _ = QFileDialog.getSaveFileName(parent, title, start, f"AEGIS の共有ファイル (*{share.EXT})")
    if not path:
        return
    if not path.lower().endswith(share.EXT):
        path += share.EXT
    _remember_dir(path)

    def done(_):
        motion.toast(win, f"「{m.name}」を書き出しました。このファイルを渡すと、相手の AEGIS でそのまま見直せます")
        reveal.reveal(Path(path))

    run_job(parent, title, "試合を共有ファイルに書き出しています…（録画ごと入れるので少しかかります）",
            lambda progress: share.export_match(m, Path(path), progress), done)


def import_with_dialog(parent: QWidget, path: str, on_done) -> None:
    """共有ファイルを読み込む。共有ファイルでないものは、コピーを始める前に断る。"""
    title = "共有ファイルを読み込む"
    try:
        share.read_manifest(Path(path))
    except share.ShareError as e:
        QMessageBox.warning(parent, title, str(e))
        return
    _remember_dir(path)
    run_job(parent, title, "共有された試合を読み込んでいます…",
            lambda progress: share.import_match(Path(path), progress), on_done)
