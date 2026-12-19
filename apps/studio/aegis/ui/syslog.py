"""撮影の準備と終わりの進み具合を、AEGIS のシステムのログのように出す（ADR 0229・0251）。

黒地（起動の演出・知らせと同じ INK）の小さな板に、1 行ずつ「経過時間・印・文」を流す。
- 新しい行は短く打ち出す（1 行 0.25 秒まで）。進行中の最後の行には点滅する印を付ける。
- 途中の行（録画サーバーの「〜しています」）は、次の行が来たら OK に変わる。
- 右上に今の状態（RUNNING / READY / DONE / CHECK / FAILED）と経過時間を出す。
- ① 準備は「PREP SEQUENCE」、③ 撮影を終えるは「SHUTDOWN SEQUENCE」として同じ板を使う。

動くのは準備のあいだだけで、終われば時計はすべて止まる。録画のあいだ（motion.suspend）は打ち出しも点滅もせず、
すぐ最後の形にする（ADR 0215・0226 の軽量化を崩さない）。
"""
from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import capture
from . import motion, theme

RUNNING, READY, DONE, CHECK, FAILED = "running", "ready", "done", "check", "failed"
SYS = "sys"   # AEGIS 自身の行（始め・終わり）
PENDING = "pending"  # 進行中の行

TYPE_MS = 250   # 1 行を打ち出す長さの上限
CHAR_MS = 14    # 1 文字あたり
GAP_MS = 70     # 行と行のあいだ
FRAME_MS = 33
BLINK_MS = 500

DIM = "#6B7686"
TEXT = "#D5DCE6"
FAINT = "#3A4553"
_TAG = {
    capture.OK: ("OK", theme.SIGNAL_BRIGHT),
    capture.WARN: ("WARN", "#F5B83D"),
    capture.NG: ("FAIL", "#FF6B61"),
    SYS: ("SYS", "#A9B4C4"),
    PENDING: ("RUN", theme.SIGNAL_BRIGHT),
}
_STATE = {
    RUNNING: ("RUNNING", theme.SIGNAL_BRIGHT),
    READY: ("READY", theme.SIGNAL_BRIGHT),
    DONE: ("DONE", theme.SIGNAL_BRIGHT),
    CHECK: ("CHECK", "#F5B83D"),
    FAILED: ("FAILED", "#FF6B61"),
}


def _elapsed(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}"


def _mono(size: int, color: str, weight: int = 600, spacing: float = 1.0) -> str:
    return (f"color: {color}; font-family: '{theme.NUM_FONT}', '{theme.FONT_JA}'; font-size: {size}px; "
            f"font-weight: {weight}; letter-spacing: {spacing}px; background: transparent;")


class _Row(QWidget):
    def __init__(self, at: str, level: str, text: str):
        super().__init__()
        self.level, self.text, self.shown = level, text, 0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        self.at = QLabel(at)
        self.at.setStyleSheet(_mono(12, DIM, 500))
        self.at.setFixedWidth(40)
        self.tag = QLabel()
        self.tag.setFixedWidth(40)
        self.tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body = QLabel()
        self.body.setWordWrap(True)
        self.body.setTextFormat(Qt.TextFormat.PlainText)
        self.body.setStyleSheet(f"color: {TEXT}; font-size: 13px; background: transparent;")
        for w in (self.at, self.tag):
            lay.addWidget(w, 0, Qt.AlignmentFlag.AlignTop)
        lay.addWidget(self.body, 1)
        self.set_level(level)

    def set_level(self, level: str) -> None:
        self.level = level
        name, color = _TAG.get(level, _TAG[capture.OK])
        self.tag.setText(name)
        self.tag.setStyleSheet(_mono(11, color, 700) + f"border: 1px solid {color}; border-radius: 3px; padding: 0 2px;")
        self.body.setStyleSheet(f"color: {DIM if level == SYS else TEXT}; font-size: 13px; background: transparent;")

    def reveal(self, n: int | None = None, cursor: bool = False) -> None:
        self.shown = len(self.text) if n is None else min(n, len(self.text))
        self.body.setText(self.text[:self.shown] + ("▌" if cursor else ""))

    @property
    def done(self) -> bool:
        return self.shown >= len(self.text)


class SystemLog(QFrame):
    """準備・終わりのログの板。begin() → set_lines()（何度でも、それまでの全行を渡す）→ end()。"""

    def __init__(self, title: str = "PREP SEQUENCE"):
        super().__init__()
        self.setObjectName("syslog")
        self.setStyleSheet(f"QFrame#syslog {{ background: {theme.INK}; border-radius: {theme.RADIUS_CTRL}px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 12)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        brand = QLabel(f"AEGIS<span style='color:{DIM};'>&nbsp;//&nbsp;{title}</span>")
        brand.setTextFormat(Qt.TextFormat.RichText)
        brand.setStyleSheet(_mono(12, theme.SIGNAL_BRIGHT, 700, 2.5))
        head.addWidget(brand)
        head.addStretch()
        self.clock = QLabel("T+00:00")
        self.clock.setStyleSheet(_mono(12, DIM, 500))
        self.state_label = QLabel()
        head.addWidget(self.clock)
        head.addWidget(self.state_label)
        lay.addLayout(head)
        rule = QFrame()
        rule.setFixedHeight(1)
        rule.setStyleSheet(f"background: {FAINT};")
        lay.addWidget(rule)
        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(5)
        lay.addLayout(self.rows_box)

        self.state = READY
        self._t0 = time.monotonic()
        self._rows: list[_Row] = []
        self._fed = 0         # set_lines で受け取った行の数
        self._queue: list[_Row] = []  # 打ち出し待ち
        self._typing: _Row | None = None
        self._type_t = 0.0
        self._blink_on = True
        self._end: tuple[str, str] | None = None  # 打ち出しが済んでから出す終わりの行
        self._frame = QTimer(self)
        self._frame.setInterval(FRAME_MS)
        self._frame.timeout.connect(self._step)
        self._blink = QTimer(self)
        self._blink.setInterval(BLINK_MS)
        self._blink.timeout.connect(self._toggle)
        self._set_state(READY)

    # -------------------------------------------------------------- 外から
    def begin(self, first: str) -> None:
        self.clear()
        self._t0 = time.monotonic()
        self._set_state(RUNNING)
        self._push(SYS, first)
        self._blink.start()

    def set_lines(self, lines) -> None:
        """それまでの全行（(OK/WARN/NG, 文) の並び）。増えた分だけ流す。進行中は最後の行を RUN にする。"""
        lines = [(lv if lv in (capture.OK, capture.WARN, capture.NG) else capture.OK, t) for lv, t in lines]
        for level, text in lines[self._fed:]:
            if self.state == RUNNING:
                # 前の進行中の行は、次の行が来たので済んだことにする
                for r in self._rows[1:]:
                    if r.level == PENDING:
                        r.set_level(capture.OK)
                level = PENDING if level == capture.OK else level
            self._push(level, text)
        self._fed = max(self._fed, len(lines))

    def end(self, state: str, text: str, lines=None) -> None:
        """終わり。lines があれば、それを正として残りを流す（最後の報告）。"""
        if lines is not None:
            lines = list(lines)
            # 途中で流した行は報告の印に合わせ直し、まだの行を足す
            body = [r for r in self._rows if r.level != SYS]
            for r, (level, _t) in zip(body, lines):
                r.set_level(level if level in _TAG else capture.OK)
            extra = lines[len(body):] if len(body) <= len(lines) else []
            self._fed = len(body)
            for level, t in extra:
                self._push(level if level in _TAG else capture.OK, t)
            self._fed = max(self._fed, len(lines))
        for r in self._rows:
            if r.level == PENDING:
                r.set_level(capture.OK if state != FAILED else capture.NG)
        self._set_state(state)
        self._blink.stop()
        self._end = (SYS, text)
        if not self._busy_typing():
            self._finish()

    def clear(self) -> None:
        self._frame.stop()
        self._blink.stop()
        for r in self._rows:
            r.setParent(None)
            r.deleteLater()
        self._rows, self._queue, self._typing, self._fed, self._end = [], [], None, 0, None
        self.clock.setText("T+00:00")

    def has_lines(self) -> bool:
        return bool(self._rows)

    def lines(self) -> list[tuple[str, str]]:
        """出している行（テスト用）。"""
        return [(r.level, r.text) for r in self._rows]

    # -------------------------------------------------------------- 中
    def _set_state(self, state: str) -> None:
        self.state = state
        name, color = _STATE[state]
        dot = "●&nbsp;" if state == RUNNING else ""
        self.state_label.setTextFormat(Qt.TextFormat.RichText)
        self.state_label.setText(f"{dot}{name}")
        self.state_label.setStyleSheet(_mono(12, color, 700, 2.0))

    def _now(self) -> str:
        return _elapsed(time.monotonic() - self._t0)

    def _push(self, level: str, text: str) -> None:
        if self._rows and self._rows[-1].done:
            self._rows[-1].reveal()  # 前の行の点滅の印を外す
        row = _Row(self._now(), level, text)
        self._rows.append(row)
        self.rows_box.addWidget(row)
        if not motion.enabled():
            row.reveal()
            return
        row.reveal(0)
        self._queue.append(row)
        if not self._frame.isActive():
            self._type_t = time.monotonic()
            self._frame.start()

    def _busy_typing(self) -> bool:
        return bool(self._queue) or self._typing is not None

    def _step(self) -> None:
        if not motion.enabled():  # 途中で録画が始まったら、すぐ最後の形にする
            for r in self._queue:
                r.reveal()
            self._queue = []
            self._typing = None
        now = time.monotonic()
        if self._typing is None and self._queue:
            if now - self._type_t < GAP_MS / 1000:
                return
            self._typing, self._type_t = self._queue.pop(0), now
        r = self._typing
        if r is not None:
            total = min(TYPE_MS, CHAR_MS * max(1, len(r.text))) / 1000
            k = (now - self._type_t) / total
            if k >= 1:
                r.reveal()
                self._typing, self._type_t = None, now
            else:
                r.reveal(int(len(r.text) * k), cursor=True)
        if not self._busy_typing():
            self._frame.stop()
            self._refresh_cursor()
            if self._end is not None:
                self._finish()

    def _finish(self) -> None:
        level, text = self._end
        self._end = None
        self.clock.setText(f"T+{self._now()}")
        self._push(level, text)
        # 終わりの一文は状態の色にする
        self._rows[-1].body.setStyleSheet(f"color: {_STATE[self.state][1]}; font-size: 13px; font-weight: 700; "
                                          "background: transparent;")

    def _toggle(self) -> None:
        self._blink_on = not self._blink_on
        self.clock.setText(f"T+{self._now()}")
        if motion.enabled():
            self._refresh_cursor()

    def _refresh_cursor(self) -> None:
        """進行中の最後の行に、点滅する印を付ける。"""
        if self._busy_typing() or not self._rows:
            return
        last = self._rows[-1]
        on = self.state == RUNNING and self._blink_on and motion.enabled()
        last.body.setText(last.text + ("  ▌" if on else ""))
