"""進行中の作業のステータス（窓のいちばん下の帯、ADR 0230）。

裏で進んでいる作業（解析・録画の受け取り・撮影の準備・更新の確認・お問い合わせの送信など）は、
どの画面にいても見えるよう、この帯 1 か所にだけ出す。ボタンやカードの中には同じ進み具合を重ねて出さない。
帯は画面の切り替えやスクロールで隠れないよう、画面の束（QStackedWidget）の外の下端に固定する。
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QLinearGradient, QPainter, QPainterPath
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QWidget

from . import icons, motion, theme

HEIGHT = 34

# 並び順（左から）。いま撮影に関わるものほど左に出す
ORDER = ("capture", "receive", "analysis", "update", "inquiry")


class SweepBar(QProgressBar):
    """進み具合のバー。AEGIS の色で、進んだ部分に光の筋がゆっくり流れる（読んでいる感じを出す）。
    筋は見えているあいだだけ動かし、録画中（演出を止めているとき）は動かさない。"""

    def __init__(self, height: int = 8):
        super().__init__()
        self.setProperty("tone", "signal")
        self.setRange(0, 1000)
        self.setTextVisible(False)
        self.setFixedHeight(height)
        self._t = QTimer(self)
        self._t.setInterval(40)
        self._t.timeout.connect(self._tick)

    def _tick(self):
        if motion.enabled():
            self.update()

    def showEvent(self, e):
        self._t.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._t.stop()
        super().hideEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if not motion.enabled() or self.maximum() <= 0:
            return
        w = self.width() * self.value() / self.maximum()
        if w < 6:
            return
        x = -40 + (w + 80) * motion.sweep_phase()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, w, self.height()), 4, 4)
        p.setClipPath(clip)
        g = QLinearGradient(x - 40, 0, x + 40, 0)
        g.setColorAt(0, theme.qcolor("#FFFFFF", 0))
        g.setColorAt(0.5, theme.qcolor("#FFFFFF", 150))
        g.setColorAt(1, theme.qcolor("#FFFFFF", 0))
        p.fillRect(QRectF(x - 40, 0, 80, self.height()), g)


@dataclass(frozen=True)
class Item:
    text: str
    progress: float | None = None  # 0〜1。None ならバーを出さない
    icon: str = "radio-tower"
    tone: str = "signal"  # signal（進行中）/ warn（やり直し中・休み中など、気にしてほしいもの）
    spin: bool = False  # いま処理が動いている（印の代わりに回る輪を出す。待ち・休み・失敗では出さない）


class _Entry(QWidget):
    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.ic = QLabel()
        self.ic.setFixedSize(14, 14)
        lay.addWidget(self.ic)
        self.spinner = motion.Spinner(13)
        self.spinner.setVisible(False)
        lay.addWidget(self.spinner)
        self.tx = QLabel()
        self.tx.setStyleSheet(f"color: {theme.TEXT}; font-size: 12px;")
        lay.addWidget(self.tx)
        self.bar = SweepBar(6)
        self.bar.setFixedWidth(110)
        lay.addWidget(self.bar)
        self.item: Item | None = None

    def show_item(self, it: Item) -> None:
        if it == self.item:
            return
        old, self.item = self.item, it
        color = theme.WARN if it.tone == "warn" else theme.SIGNAL
        if old is None or (old.icon, old.tone) != (it.icon, it.tone):
            self.ic.setPixmap(icons.pixmap(it.icon, color, 14))
        if old is None or old.spin != it.spin:
            self.ic.setVisible(not it.spin)
            self.spinner.setVisible(it.spin)
        self.tx.setText(it.text)
        self.setToolTip(it.text)
        self.bar.setVisible(it.progress is not None)
        if it.progress is not None:
            self.bar.setValue(int(max(0.0, min(1.0, it.progress)) * 1000))


class StatusStrip(QFrame):
    """窓の下端の帯。set(key, Item) で出し、clear(key) で消す。何も無いときは「待機中」とだけ出す。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName("statusStrip")
        self.setFixedHeight(HEIGHT)
        self.setStyleSheet(f"QFrame#statusStrip {{ background: {theme.CARD}; border-top: 1px solid {theme.LINE}; }}"
                           "QFrame#statusStrip QLabel { background: transparent; }")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(theme.PAGE_MARGINS[0], 0, theme.PAGE_MARGINS[2], 0)
        lay.setSpacing(22)
        self.idle = QLabel("進行中の作業はありません")
        self.idle.setStyleSheet(f"color: {theme.SUB}; font-size: 12px;")
        lay.addWidget(self.idle)
        self._entries: dict[str, _Entry] = {}
        for key in ORDER:
            e = _Entry()
            e.setVisible(False)
            self._entries[key] = e
            lay.addWidget(e)
        lay.addStretch()

    def set(self, key: str, item: Item | None) -> None:
        if item is None:
            self.clear(key)
            return
        e = self._entries[key]
        e.show_item(item)
        if e.isHidden():
            e.setVisible(True)
        self._idle()

    def clear(self, key: str) -> None:
        e = self._entries[key]
        if not e.isHidden():
            e.setVisible(False)
            e.item = None
        self._idle()

    def text(self, key: str) -> str:
        """出している文（出していなければ空）。"""
        e = self._entries[key]
        return "" if e.isHidden() or e.item is None else e.item.text

    def item(self, key: str) -> Item | None:
        e = self._entries[key]
        return None if e.isHidden() else e.item

    def _idle(self) -> None:
        busy = any(not e.isHidden() for e in self._entries.values())
        if self.idle.isHidden() != busy:
            self.idle.setVisible(not busy)
