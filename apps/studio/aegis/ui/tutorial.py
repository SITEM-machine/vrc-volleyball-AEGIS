"""チュートリアル画面。ページ送りで使い方を紹介する（中身は aegis/tutorial.py）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import obs, settings
from .. import tutorial as content
from . import theme
from .components import Card, button, label


class TutorialPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.index = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 36, 28)
        head = QHBoxLayout()
        head.addWidget(label("チュートリアル", "title"))
        head.addStretch()
        self.skip = button("スキップ", "ghost", self._finish)
        head.addWidget(self.skip)
        root.addLayout(head)
        root.addStretch(1)

        card = Card()
        card.setMaximumWidth(760)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(48, 40, 48, 32)
        cl.setSpacing(14)
        self.icon = QLabel()
        self.icon.setStyleSheet("font-size: 54px;")
        self.icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title = label("", "h2")
        self.title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body = label("", wrap=True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setStyleSheet("font-size: 14px; line-height: 150%;")
        self.body.setMinimumHeight(200)
        self.body.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        cl.addWidget(self.icon)
        cl.addWidget(self.title)
        cl.addWidget(self.body, 1)
        self.page_action = button("撮影の準備を開く", None, self._open_setup)
        cl.addWidget(self.page_action, 0, Qt.AlignmentFlag.AlignCenter)

        nav = QHBoxLayout()
        self.back = button("← 戻る", "ghost", lambda: self._go(self.index - 1))
        nav.addWidget(self.back)
        nav.addStretch()
        self.dots = label("")
        nav.addWidget(self.dots)
        nav.addStretch()
        self.next = button("次へ →", "primary", self._next)
        nav.addWidget(self.next)
        cl.addLayout(nav)

        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(card, 1)
        row.addStretch()
        root.addLayout(row)
        root.addStretch(2)

    def start(self) -> None:
        self._go(0)

    def _go(self, i: int) -> None:
        pages = content.PAGES
        self.index = max(0, min(i, len(pages) - 1))
        p = pages[self.index]
        self.icon.setText(p.icon)
        self.title.setText(p.title)
        self.body.setText(p.body)
        self.page_action.setVisible(p.action == "setup")
        self.back.setVisible(self.index > 0)
        self.dots.setText("  ".join(
            f'<span style="color:{theme.ACCENT if j == self.index else theme.LINE}; font-size:18px;">●</span>'
            for j in range(len(pages))))
        last = self.index == len(pages) - 1
        if last:
            self.next.setText("撮影の準備へ進む" if obs.readiness().remaining else "はじめる")
        else:
            self.next.setText("次へ →")

    def _next(self) -> None:
        if self.index < len(content.PAGES) - 1:
            self._go(self.index + 1)
        elif obs.readiness().remaining:
            self._open_setup()
        else:
            self._finish()

    def _mark_seen(self) -> None:
        settings.set_flag(content.SEEN_FLAG, True)

    def _open_setup(self) -> None:
        self._mark_seen()
        self.win.show_setup()

    def _finish(self) -> None:
        self._mark_seen()
        self.win.show_home()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Right:
            self._next()
        elif e.key() == Qt.Key.Key_Left:
            self._go(self.index - 1)
        elif e.key() == Qt.Key.Key_Escape:
            self._finish()
        else:
            super().keyPressEvent(e)
