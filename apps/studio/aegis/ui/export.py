"""見直した試合を動画に書き出す（ADR 0248）。

1 コマごとに、見直し画面の右側と同じもの（上に 2 画面の映像と検出の印、下に作戦ボードとラリーの情報）を
画面に出さない部品に描き、ffmpeg に渡して mp4 にする。最後に守備の採点（1 人 1 枚）を付けられる。

読む（元の録画）・描く（画面のスレッド）・書く（ffmpeg）を分け、描く側は少しずつ進めて画面を固めない。
書き出しのあいだは、このダイアログを開いたままにして見直しの画面を触れないようにする（描く中身が変わらないように）。
"""
from __future__ import annotations

import logging
import queue
import subprocess
import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, QStandardPaths, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QHBoxLayout, QMessageBox, QProgressBar, QVBoxLayout, QWidget,
)

from .. import export_video as ev
from ..detect import ffmpeg_exe
from ..messages import explain
from ..project import OUTCOME_LABEL, PLAYER_IDS
from . import theme
from .components import Card, button, label
from .grade import GradeDialog
from .widgets import TacticsBoard, VideoView, fmt_time

log = logging.getLogger(__name__)

VIDEO_H = ev.OUT_H // 2  # 上半分: 2 画面の映像（3840×1080 を半分）
BOARD_W = 1000  # 下半分の左: 作戦ボード。右の残りにラリーの情報
GRADE_SIZE = QSize(1280, 720)  # 採点のダイアログはこの大きさで描いて、動画の大きさに引き伸ばす（文字を大きく見せる）
BUDGET_S = 0.05  # 画面のスレッドで 1 回に描く時間の目安（これを超えたら一度画面に返す）


def _team(pid: str | None) -> str | None:
    return pid.split("-")[0] if pid else None


class RallyInfo(QWidget):
    """下半分の右: ラリーの番号・始まる前のスコア・どちらの得点か（決まり手）と、プレーの流れ（いまのプレーを AEGIS シアンで囲む）。"""

    def __init__(self):
        super().__init__()
        self.title = ""
        self.score: tuple[int, int] | None = None
        self.outcome = ""
        self.plays: list[tuple[str, str, str | None]] = []  # (種類, 名前, チーム)
        self.now: int | None = None
        self.time = ""

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.BG))
        card = QRectF(self.rect()).adjusted(16, 16, -16, -16)
        p.setPen(QPen(QColor(theme.LINE), 1))
        p.setBrush(QColor(theme.CARD))
        p.drawRoundedRect(card, theme.RADIUS_CARD, theme.RADIUS_CARD)
        x, y = card.left() + 28, card.top() + 20
        f = QFont(self.font())
        f.setPixelSize(40)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor(theme.TEXT))
        p.drawText(QPointF(x, y + 40), self.title)
        if self.score is not None:
            fx = x + p.fontMetrics().horizontalAdvance(self.title) + 32
            for text, color in ((str(self.score[0]), theme.BLUE), (" - ", theme.SUB), (str(self.score[1]), theme.RED)):
                p.setPen(QColor(color))
                p.drawText(QPointF(fx, y + 40), text)
                fx += p.fontMetrics().horizontalAdvance(text)
        f.setPixelSize(22)
        f.setBold(False)
        p.setFont(f)
        p.setPen(QColor(theme.SUB))
        if self.outcome:
            p.drawText(QPointF(x, y + 82), self.outcome)
        if self.time:
            w = p.fontMetrics().horizontalAdvance(self.time)
            p.drawText(QPointF(card.right() - 28 - w, y + 40), self.time)

        # プレーの流れ: 2 列で上から並べる
        f.setPixelSize(21)
        p.setFont(f)
        top = y + 108
        row_h, gap = 46, 8
        col_w = (card.width() - 56 - 12) / 2
        rows = max(1, int((card.bottom() - 16 - top) // (row_h + gap)))
        for k, (kind, name, team) in enumerate(self.plays[: rows * 2]):
            col, row = divmod(k, rows)
            r = QRectF(x + col * (col_w + 12), top + row * (row_h + gap), col_w, row_h)
            now = k == self.now
            p.setBrush(QColor(theme.TEAM_SOFT.get(team or "", theme.BG)))
            p.setPen(QPen(QColor(theme.SIGNAL if now else theme.TEAM.get(team or "", theme.LINE)), 3 if now else 1))
            p.drawRoundedRect(r, theme.RADIUS_CTRL, theme.RADIUS_CTRL)
            p.setPen(QColor(theme.SUB))
            p.drawText(r.adjusted(14, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f"{k + 1}")
            p.setPen(QColor(theme.TEXT))
            p.drawText(r.adjusted(48, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                       f"{kind}　{name}".strip())
        if len(self.plays) > rows * 2:
            p.setPen(QColor(theme.SUB))
            p.drawText(QPointF(card.right() - 120, card.bottom() - 10), f"ほか {len(self.plays) - rows * 2} 件")


def _offscreen(w: QWidget, size: QSize) -> QWidget:
    """画面に出さずに描ける部品にする（render で絵にする）。"""
    w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    w.resize(size)
    w.show()
    return w


class FrameComposer:
    """見直し画面の右側と同じ並びの 1 コマ（1920×1080 の QImage）を描く。"""

    def __init__(self, page, shown: dict[str, bool]):
        self.page = page
        self.shown = shown
        self.view = _offscreen(VideoView(), QSize(ev.OUT_W, VIDEO_H))
        self.view.show_overlay = bool(shown.get("overlay"))
        self.board = _offscreen(TacticsBoard(), QSize(BOARD_W, ev.OUT_H - VIDEO_H))
        self.info = _offscreen(RallyInfo(), QSize(ev.OUT_W - BOARD_W, ev.OUT_H - VIDEO_H))
        self.scores = None

    def close(self) -> None:
        for w in (self.view, self.board, self.info):
            w.close()
            w.deleteLater()

    def frame(self, f: int, rgb: np.ndarray, title: bool = False, rally: int | None = None) -> QImage:
        """rally: 書き出しているラリー。開始の前・終了の後の余裕のコマも、そのラリーとして描く。"""
        page, m = self.page, self.page.m
        h, w = rgb.shape[:2]
        img = QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888)
        self.view.set_image(img)
        self.view.resize(ev.OUT_W, VIDEO_H)  # set_image が高さの上限を付け直すので、大きさを戻す
        sc = page.scene(f, self.shown, rally)
        page.apply_scene(sc, self.view, self.board)
        i = sc["rally"]
        rallies = page.data["rallies"]
        if self.scores is None:
            from ..analyze import score_after
            self.scores = score_after(rallies)
        info = self.info
        info.title, info.score, info.outcome, info.plays, info.now = "", None, "", [], None
        info.time = f"{fmt_time(f, m.fps)[:5]}"
        if i is not None:
            r = rallies[i]
            info.title = f"ラリー {i + 1}"
            info.score = self.scores[i - 1] if i > 0 and rallies[i - 1].get("set") == r.get("set") else (0, 0)
            oc = r.get("outcome") or "unknown"
            who = m.player_label(r.get("outcome_player")) if r.get("outcome_player") else ""
            info.outcome = f"{OUTCOME_LABEL.get(oc, '')}　{who}".strip()
            if r.get("scorer") in theme.TEAM_NAME:
                info.outcome = f"{theme.TEAM_NAME[r['scorer']]}の得点（{info.outcome}）"
            plays = sorted(r.get("plays", []), key=lambda p: p["frame"])
            info.plays = [(page._play_name(p), m.player_label(p.get("player")), p.get("team") or _team(p.get("player")))
                          for p in plays]
            info.now = ev.current_play(plays, f)

        out = QImage(ev.OUT_W, ev.OUT_H, QImage.Format.Format_RGB888)
        out.fill(QColor(theme.BG))
        p = QPainter(out)
        self.view.render(p, QPoint(0, 0))
        self.board.render(p, QPoint(0, VIDEO_H))
        self.info.render(p, QPoint(BOARD_W, VIDEO_H))
        if title and i is not None:
            self._title(p, i)
        p.end()
        return out

    def _title(self, p: QPainter, i: int) -> None:
        """ラリーの頭の見出し（映像の上に帯で重ねる）。"""
        rallies = self.page.data["rallies"]
        prev = self.scores[i - 1] if i > 0 and rallies[i - 1].get("set") == rallies[i].get("set") else (0, 0)
        band = QRectF(0, VIDEO_H / 2 - 60, ev.OUT_W, 120)
        p.fillRect(band, QColor(11, 15, 20, 200))
        p.fillRect(QRectF(0, band.top(), 10, band.height()), QColor(theme.SIGNAL_BRIGHT))
        f = QFont()
        f.setPixelSize(56)
        f.setBold(True)
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(band, Qt.AlignmentFlag.AlignCenter, f"ラリー {i + 1}　　青 {prev[0]} - {prev[1]} 赤")


def grade_image(m, grades: dict, pid: str) -> QImage:
    """守備の採点のダイアログ（その人を選んだところ）を 1 枚の絵にする。"""
    d = GradeDialog(m, grades, first=pid, still=True)
    _offscreen(d, GRADE_SIZE)
    d.layout().activate()
    img = d.grab().toImage().scaled(ev.OUT_W, ev.OUT_H, Qt.AspectRatioMode.IgnoreAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
    d.close()
    d.deleteLater()
    return img.convertToFormat(QImage.Format.Format_RGB888)


def _bytes(img: QImage) -> bytes:
    """RGB888 の QImage の中身（行の詰め物なしで ffmpeg にそのまま渡せる形）。"""
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    a = np.frombuffer(img.constBits(), np.uint8, count=bpl * h).reshape(h, bpl)
    return a[:, : w * 3].tobytes()


class FrameSource(threading.Thread):
    """選んだラリーの区間を順に読み、1920 幅に縮めた RGB のコマを渡す（各ラリーの頭に ("rally", 何番目か)）。"""

    def __init__(self, video: str, start_frame: int, spans: list[tuple[int, int]]):
        super().__init__(daemon=True)
        self.video, self.start_frame, self.spans = video, start_frame, spans
        self.q: queue.Queue = queue.Queue(maxsize=32)
        self.stop = threading.Event()
        self.error: str | None = None

    def _put(self, item) -> bool:
        while not self.stop.is_set():
            try:
                self.q.put(item, timeout=0.2)
                return True
            except queue.Full:
                continue
        return False

    def run(self) -> None:
        cap = cv2.VideoCapture(self.video)
        try:
            if not cap.isOpened():
                self.error = "録画を開けませんでした"
                return
            for k, (a, b) in enumerate(self.spans):
                if not self._put(("rally", k)):
                    return
                cap.set(cv2.CAP_PROP_POS_FRAMES, self.start_frame + a)
                for f in range(a, b + 1):
                    ok, img = cap.read()
                    if not ok:
                        break
                    h, w = img.shape[:2]
                    small = cv2.resize(img, (ev.OUT_W, VIDEO_H) if w * VIDEO_H == h * ev.OUT_W else
                                       (ev.OUT_W, int(h * ev.OUT_W / w)), interpolation=cv2.INTER_AREA)
                    if not self._put((f, cv2.cvtColor(small, cv2.COLOR_BGR2RGB))):
                        return
        except Exception as e:  # noqa: BLE001 - 読めなかった理由は書き出しの失敗として出す
            log.exception("書き出し: 録画の読み込みに失敗")
            self.error = explain(e)
        finally:
            cap.release()
            self._put(("end", None))


class FrameSink(threading.Thread):
    """描いたコマを ffmpeg の標準入力へ書く。"""

    def __init__(self, cmd: list[str]):
        super().__init__(daemon=True)
        kw = {"creationflags": 0x08000000} if hasattr(subprocess, "CREATE_NO_WINDOW") else {}
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **kw)
        self.q: queue.Queue = queue.Queue(maxsize=16)
        self.error: str | None = None
        self._err = b""
        threading.Thread(target=self._drain, daemon=True).start()

    def _drain(self) -> None:
        self._err = self.proc.stderr.read() or b""

    def run(self) -> None:
        while True:
            item = self.q.get()
            if item is None:
                break
            data, times = item
            try:
                for _ in range(times):
                    self.proc.stdin.write(data)
            except OSError:
                self.error = "動画を書けませんでした"
                break
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        code = self.proc.wait()
        if code != 0 and self.error is None:
            self.error = "動画を書けませんでした"
        if self.error:
            log.warning("書き出し: ffmpeg が止まりました（%s）: %s", code, self._err.decode("utf-8", "replace")[-800:])

    def kill(self) -> None:
        try:
            self.proc.kill()
        except OSError:
            pass


class ExportDialog(QDialog):
    """書き出す中身（ラリー・ガイド・採点）を選び、そのまま進み具合を出す。"""

    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        from .review import VIEW_TOGGLES  # 循環 import を避ける

        self.page = page
        m = page.m
        self.setWindowTitle("動画に書き出す")
        self.setMinimumWidth(640)
        rallies = page.data["rallies"] if page.data else []
        self.rallies = rallies
        self.n_done = len(ev.pick_rallies(rallies, True))
        self.n_all = len(ev.pick_rallies(rallies, False))

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(label("動画に書き出す", "title"))
        root.addWidget(label("見直し画面の右側（2 画面の映像・作戦ボード・プレーの流れ）を、ラリーごとにつないだ 1 本の mp4 にします。",
                             "sub", wrap=True))

        self.opts = QWidget()
        ol = QVBoxLayout(self.opts)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.setSpacing(12)

        rc = Card()
        rl = QVBoxLayout(rc)
        rl.setContentsMargins(*theme.CARD_PAD)
        rl.addWidget(label("ラリー", "h2"))
        self.only_done = QCheckBox(f"確認済みのラリーだけ（{self.n_done} 本）")
        self.only_done.setToolTip(f"外すと、映像のあるラリー {self.n_all} 本すべてを書き出す")
        self.only_done.setChecked(True)
        self.only_done.toggled.connect(self._update_summary)
        rl.addWidget(self.only_done)
        ol.addWidget(rc)

        gc = Card()
        gl = QVBoxLayout(gc)
        gl.setContentsMargins(*theme.CARD_PAD)
        gl.addWidget(label("ガイド表示", "h2"))
        gl.addWidget(label("最初は、いまの見直し画面と同じものに印が付いています。", "sub", wrap=True))
        self.guides: dict[str, QCheckBox] = {}
        for t in VIEW_TOGGLES:
            cb = QCheckBox(t.label + (f"（{t.when}）" if t.when else ""))
            cb.setToolTip(t.tip)
            cb.setChecked(bool(page.shown.get(t.key)))
            gl.addWidget(cb)
            self.guides[t.key] = cb
        ol.addWidget(gc)

        sc = Card()
        sl = QVBoxLayout(sc)
        sl.setContentsMargins(*theme.CARD_PAD)
        sl.addWidget(label("守備の採点", "h2"))
        self.with_grade = QCheckBox(f"最後に 8 人分の採点を付ける（1 人 {ev.GRADE_SEC:g} 秒ずつ）")
        self.with_grade.setChecked(True)
        self.with_grade.toggled.connect(self._update_summary)
        sl.addWidget(self.with_grade)
        sl.addWidget(label("点数は、書き出すラリーだけで数えます。", "sub", wrap=True))
        ol.addWidget(sc)
        root.addWidget(self.opts)

        self.summary = label("", "sub", wrap=True)
        root.addWidget(self.summary)
        self.bar = QProgressBar()
        self.bar.setVisible(False)
        root.addWidget(self.bar)

        row = QHBoxLayout()
        row.addStretch()
        self.cancel_btn = button("キャンセル", None, self._cancel)
        row.addWidget(self.cancel_btn)
        self.go_btn = button("書き出す", "primary", self._start, icon="download")
        row.addWidget(self.go_btn)
        root.addLayout(row)
        self.job: ExportJob | None = None
        self._update_summary()

    def _picked(self) -> list[int]:
        return ev.pick_rallies(self.rallies, self.only_done.isChecked())

    def _update_summary(self) -> None:
        picked = self._picked()
        fps = self.page.m.fps
        n = ev.frame_total(self.rallies, picked, fps, self.page.m.frame_count,
                           len(PLAYER_IDS) if self.with_grade.isChecked() else 0)
        if not picked:
            self.summary.setText("書き出せるラリーがありません。" + ("確認OKにしたラリーがまだありません。" if self.only_done.isChecked() else ""))
        else:
            self.summary.setText(f"{len(picked)} ラリー、長さ約 {fmt_time(n, fps)[:5]}。")
        self.go_btn.setEnabled(bool(picked))

    def _start(self) -> None:
        m = self.page.m
        start = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation) or str(Path.home())
        path, _ = QFileDialog.getSaveFileName(self, "書き出す先", str(Path(start) / ev.default_name(m.name)), "MP4 (*.mp4)")
        if not path:
            return
        if not path.lower().endswith(".mp4"):
            path += ".mp4"
        shown = {k: cb.isChecked() for k, cb in self.guides.items()}
        self.opts.setEnabled(False)
        self.go_btn.setEnabled(False)
        self.bar.setVisible(True)
        self.bar.setRange(0, 0)
        self.summary.setText("書き出しの準備をしています…")
        self.job = ExportJob(self.page, self._picked(), shown, self.with_grade.isChecked(), path)
        self.job.progress = self._progress
        self.job.finished = self._finished
        self.job.start()

    def _progress(self, done: int, total: int, eta: float | None) -> None:
        self.bar.setRange(0, max(1, total))
        self.bar.setValue(done)
        left = f"　残り約 {int(eta // 60)} 分 {int(eta % 60):02d} 秒" if eta is not None else ""
        self.summary.setText(f"書き出しています… {done * 100 // max(1, total)}%{left}")

    def _finished(self, path: str | None, error: str | None) -> None:
        self.job = None
        if error:
            self.bar.setVisible(False)
            self.opts.setEnabled(True)
            self.go_btn.setEnabled(True)
            self.summary.setText(error)
            return
        if path is None:  # キャンセル
            self.reject()
            return
        from .. import reveal

        self.accept()
        box = QMessageBox(self.parent())
        box.setWindowTitle("動画に書き出す")
        box.setText(f"書き出しました。\n{path}")
        show = box.addButton("フォルダを開く", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is show:
            reveal.reveal(Path(path))

    def _cancel(self) -> None:
        if self.job is not None:
            self.job.cancel()
            return
        self.reject()

    def closeEvent(self, e):
        if self.job is not None:
            self.job.cancel()
            e.ignore()
            return
        super().closeEvent(e)

    def reject(self) -> None:
        if self.job is not None:
            self.job.cancel()
            return
        super().reject()


class ExportJob:
    """書き出しの本体。画面のスレッドのタイマーで少しずつ描き、読む・書くは別スレッド。"""

    def __init__(self, page, picked: list[int], shown: dict[str, bool], with_grade: bool, path: str):
        self.page, self.picked, self.shown, self.with_grade, self.path = page, picked, shown, with_grade, path
        m = page.m
        self.fps = m.fps
        rallies = page.data["rallies"]
        self.total = ev.frame_total(rallies, picked, m.fps, m.frame_count, len(PLAYER_IDS) if with_grade else 0)
        self.spans = ev.spans(rallies, picked, m.fps, m.frame_count)
        self._k = -1  # いま描いているラリー（picked の何番目か）
        self.done = 0
        self.progress = lambda done, total, eta: None
        self.finished = lambda path, error: None
        self._cancel = False
        self._first = True  # 次のコマがラリーの頭か
        self._t0 = 0.0
        self.src: FrameSource | None = None
        self.sink: FrameSink | None = None
        self.comp: FrameComposer | None = None
        self.timer = QTimer()
        self.timer.setInterval(0)
        self.timer.timeout.connect(self._tick)

    def start(self) -> None:
        # エンコーダを試すのに数秒かかることがあるので、別スレッドで選んでから始める
        self._enc = None

        def pick():
            try:
                self._enc = ev.pick_encoder(ffmpeg_exe())
            except Exception as e:  # noqa: BLE001
                self._enc = e
        threading.Thread(target=pick, daemon=True).start()
        self._wait = QTimer()
        self._wait.setInterval(100)
        self._wait.timeout.connect(self._begin)
        self._wait.start()

    def _begin(self) -> None:
        if self._enc is None:
            if self._cancel:
                self._wait.stop()
                self.finished(None, None)
            return
        self._wait.stop()
        if isinstance(self._enc, Exception):
            self.finished(None, "動画を書く部品を用意できませんでした: " + explain(self._enc))
            return
        if self._cancel:
            self.finished(None, None)
            return
        m = self.page.m
        log.info("書き出し: %s（%d ラリー、%d コマ、%s）", self.path, len(self.picked), self.total, self._enc.name)
        try:
            self.sink = FrameSink(ev.ffmpeg_cmd(ffmpeg_exe(), self.path, self.fps, self._enc))
        except OSError as e:
            self.finished(None, "動画を書く部品を起動できませんでした: " + explain(e))
            return
        self.sink.start()
        self.src = FrameSource(m.video, m.start_frame, self.spans)
        self.src.start()
        self.comp = FrameComposer(self.page, self.shown)
        self._t0 = time.perf_counter()
        self.timer.start()

    def cancel(self) -> None:
        self._cancel = True

    def _push(self, img: QImage, times: int = 1) -> bool:
        data = _bytes(img)
        while True:
            if self.sink.error:
                return False
            try:
                self.sink.q.put((data, times), timeout=0.2)
                break
            except queue.Full:
                if self._cancel:
                    return False
        self.done += times
        return True

    def _tick(self) -> None:
        if self._cancel:
            self._stop(cancelled=True)
            return
        t_end = time.perf_counter() + BUDGET_S
        while time.perf_counter() < t_end:
            try:
                item = self.src.q.get(timeout=0.02)
            except queue.Empty:
                break
            if item[0] == "rally":  # 次のラリーの頭
                self._k, self._first = item[1], True
                continue
            if item[0] == "end":
                if self.src.error:
                    self._stop(error=self.src.error)
                    return
                self._grades_and_finish()
                return
            f, rgb = item
            rally = self.picked[self._k]
            if self._first:
                self._first = False
                if not self._push(self.comp.frame(f, rgb, title=True, rally=rally), ev.title_frames(self.fps)):
                    self._stop(error=self.sink.error)
                    return
            if not self._push(self.comp.frame(f, rgb, rally=rally)):
                self._stop(error=self.sink.error)
                return
        el = time.perf_counter() - self._t0
        eta = el / self.done * (self.total - self.done) if self.done > 30 else None
        self.progress(self.done, self.total, eta)

    def _grades_and_finish(self) -> None:
        self.timer.stop()
        if self.with_grade:
            grades = self.page.grades(set(self.picked))
            for pid in PLAYER_IDS:
                if self._cancel:
                    self._stop(cancelled=True)
                    return
                if not self._push(grade_image(self.page.m, grades, pid), ev.grade_frames(self.fps)):
                    self._stop(error=self.sink.error)
                    return
                self.progress(self.done, self.total, None)
        self._stop()

    def _stop(self, cancelled: bool = False, error: str | None = None) -> None:
        self.timer.stop()
        if self.src is not None:
            self.src.stop.set()
        if self.comp is not None:
            self.comp.close()
            self.comp = None
        if self.sink is not None:
            if cancelled or error:
                self.sink.kill()
            else:
                self.sink.q.put(None)
            # ffmpeg が書き終えるのを待つ（mp4 の目次を最後に書くので、途中で切ると開けない）
            self.sink.join(timeout=120)
            error = error or self.sink.error
        if cancelled or error:
            try:
                Path(self.path).unlink(missing_ok=True)
            except OSError:
                pass
        if cancelled:
            log.info("書き出し: キャンセル")
            self.finished(None, None)
        elif error:
            self.finished(None, f"書き出せませんでした: {error}")
        else:
            log.info("書き出し: 終わり %s", self.path)
            self.finished(self.path, None)
