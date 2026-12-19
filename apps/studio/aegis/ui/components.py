"""画面で使い回す部品: カード、チップの折り返し並び、選択ボタン列、ラリーのタイムライン、範囲付きスライダー、サムネイル。"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import QByteArray, QEvent, QMimeData, QObject, QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDrag, QImage, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QLabel, QLayout, QPushButton, QSizePolicy, QSlider, QStyle,
    QStyleOptionSlider, QVBoxLayout, QWidget,
)

from . import icons, motion, theme


def label(text: str = "", role: str | None = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if role:
        lb.setProperty("role", role)
    lb.setWordWrap(wrap)
    return lb


# ボタンの種類ごとの、アイコンの色（文字の色に合わせる）
_ICON_COLOR = {"primary": "white", "danger": "white", "round": "white", "ghost": theme.SUB,
               "help": theme.ACCENT_DARK}


def button(text: str, kind: str | None = None, slot=None, tip: str | None = None,
           icon: str | None = None, icon_right: bool = False) -> QPushButton:
    """ボタン。icon は assets/icons/ の名前（"arrow-left" など）で、文字の左（icon_right なら右）に出す。"""
    b = QPushButton(text)
    if kind:
        b.setProperty("kind", kind)
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    if kind == "round":
        b.setFixedSize(theme.ROUND, theme.ROUND)
    if icon:
        set_icon(b, icon)
    if icon_right:
        # 「次へ →」のように、アイコンを文字の右に置く
        b.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def set_icon(b: QPushButton, name: str, color: str | None = None) -> None:
    """ボタンのアイコンを替える。色を言わなければボタンの種類に合わせる。"""
    kind = b.property("kind")
    n = 22 if kind == "round" else 18
    b.setIcon(icons.icon(name, color or _ICON_COLOR.get(kind, theme.TEXT), n))
    b.setIconSize(icons.size(n))


def set_loading(b: QPushButton, text: str | None) -> None:
    """ボタンの上に回る輪と text を出し、押せなくする。None で元の文字に戻して押せるようにする。

    まだ押せない理由が「裏で処理が進んでいるから」のとき（録画を受け取っている途中など）に使う。
    """
    box = b.findChild(QWidget, "loading")
    if text is None:
        if box is not None and not box.isHidden():
            box.hide()
            b.setText(b.property("idle_text") or "")
            b.setMinimumWidth(b.property("idle_min_width") or 0)
            b.setEnabled(True)
        return
    if box is None:
        box = QWidget(b)
        box.setObjectName("loading")
        box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay = QHBoxLayout(box)
        lay.setContentsMargins(16, 0, 16, 0)
        lay.setSpacing(8)
        lay.addStretch(1)
        lay.addWidget(motion.Spinner(14, theme.SIGNAL))
        tx = QLabel()
        tx.setObjectName("loading_text")
        tx.setStyleSheet(f"color: {theme.SUB}; font-size: 14px; background: transparent;")
        lay.addWidget(tx)
        lay.addStretch(1)
        box.hide()

        class _Fit(QObject):
            def eventFilter(self, obj, e):
                if e.type() == QEvent.Type.Resize:
                    box.setGeometry(obj.rect())
                return False
        b._loading_fit = _Fit(b)
        b.installEventFilter(b._loading_fit)
    if box.isHidden():
        b.setProperty("idle_text", b.text())
        b.setProperty("idle_min_width", b.minimumWidth())
        b.setText("")
        b.setEnabled(False)
    box.findChild(QLabel, "loading_text").setText(text)
    b.setMinimumWidth(max(b.property("idle_min_width") or 0, box.layout().sizeHint().width()))
    box.setGeometry(b.rect())
    box.show()


def is_loading(b: QPushButton) -> bool:
    box = b.findChild(QWidget, "loading")
    return box is not None and not box.isHidden()


def set_playing(b: QPushButton, playing: bool) -> None:
    """再生ボタンの見た目を、再生中なら停止、止まっていれば再生のアイコンにする。"""
    set_icon(b, "pause" if playing else "play")


def icon_label(name: str, color: str, size: int) -> QLabel:
    """アイコンだけの印（絵文字の代わり）。"""
    lb = QLabel()
    lb.setPixmap(icons.pixmap(name, color, size))
    lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lb


class HelpPopover(QWidget):
    """ヘルプの印から出す説明の吹き出し。白いカードに、題と「いつ・どこ・位置どおり」のような短い行を並べる。

    クリックで開いたままにし、ほかの場所をクリックするか Esc で閉じる（Qt のポップアップ）。
    """

    closed = Signal()
    ARROW = 8
    SHADOW = 10
    WIDTH = 400  # 吹き出しの中身の幅（影を除く）
    KEY_W = 84  # 「いつ」「どこ」「位置どおり」の札の幅

    def __init__(self, title: str, rows: list[tuple[str, str]], parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.NoDropShadowWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.closed_at = 0.0
        self._tip_x = 24.0
        m = self.SHADOW
        lay = QVBoxLayout(self)
        lay.setContentsMargins(m + theme.CARD_PAD[0] - 4, m + self.ARROW + theme.CARD_PAD[1] - 4,
                               m + theme.CARD_PAD[2] - 4, m + theme.CARD_PAD[3] - 4)
        lay.setSpacing(10)
        head = QLabel(title)
        head.setObjectName("helpTitle")
        head.setStyleSheet(f"color: {theme.TEXT}; font-size: 15px; font-weight: 700; background: transparent;")
        lay.addWidget(head)
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for i, (key, text) in enumerate(rows):
            k = QLabel(key)
            k.setObjectName("helpKey")
            k.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            k.setStyleSheet(f"color: {theme.ACCENT_DARK}; background: {theme.BG}; border-radius: 6px;"
                            " font-size: 12px; font-weight: 700; padding: 2px 8px;")
            v = QLabel(text)
            v.setObjectName("helpText")
            v.setWordWrap(True)
            v.setStyleSheet(f"color: {theme.TEXT}; font-size: 13px; background: transparent;")
            k.setFixedWidth(self.KEY_W)
            # 折り返しの高さが正しく出るよう、本文の幅を決めておく
            v.setFixedWidth(self.WIDTH - (theme.CARD_PAD[0] + theme.CARD_PAD[2] - 8) - self.KEY_W - 12)
            grid.addWidget(k, i, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(v, i, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)
        self.setFixedWidth(self.WIDTH + 2 * m)

    def open_below(self, anchor: QWidget) -> None:
        """anchor の真下に、矢印で anchor を指して出す。画面からはみ出す分は内側へ寄せる。"""
        self.adjustSize()
        a = anchor.mapToGlobal(QPoint(anchor.width() // 2, anchor.height()))
        x = a.x() - self.SHADOW - 24
        screen = anchor.screen().availableGeometry() if anchor.screen() else None
        if screen is not None:
            x = max(screen.left() + 4, min(x, screen.right() - self.width() - 4))
        self._tip_x = float(a.x() - x)
        self.move(x, a.y() + 2 - self.SHADOW)
        self.show()

    def hideEvent(self, e) -> None:
        self.closed_at = time.monotonic()
        self.closed.emit()
        super().hideEvent(e)

    def paintEvent(self, _e) -> None:
        pa = QPainter(self)
        pa.setRenderHint(QPainter.RenderHint.Antialiasing)
        m = self.SHADOW
        body = QRectF(m, m + self.ARROW, self.width() - 2 * m, self.height() - 2 * m - self.ARROW)
        # やわらかい影（少しずつ広げた角丸を薄く重ねる）
        for i in range(m, 0, -2):
            sh = QPainterPath()
            sh.addRoundedRect(body.adjusted(-i, -i + 3, i, i + 3), theme.RADIUS_CARD + i, theme.RADIUS_CARD + i)
            pa.fillPath(sh, theme.qcolor(theme.TEXT, max(2, 14 - i)))
        path = QPainterPath()
        path.addRoundedRect(body, theme.RADIUS_CARD, theme.RADIUS_CARD)
        tx = min(max(m + 18.0, self._tip_x), self.width() - m - 18.0)
        tri = QPainterPath()
        tri.addPolygon(QPolygonF([QPointF(tx - self.ARROW, m + self.ARROW + 1), QPointF(tx, m),
                                  QPointF(tx + self.ARROW, m + self.ARROW + 1)]))
        path = path.united(tri)
        pa.setPen(QPen(theme.qcolor(theme.LINE), 1))
        pa.setBrush(theme.qcolor(theme.CARD))
        pa.drawPath(path)


class HelpMark(QLabel):
    """見出しの右に置くヘルプの印（？の丸のアイコン）。クリックで説明の吹き出し（HelpPopover）を開いたままにし、
    もう一度クリックするか、ほかの場所をクリックすると閉じる。"""

    def __init__(self, title: str, rows: list[tuple[str, str]], size: int = 16, parent: QWidget | None = None):
        super().__init__(parent)
        self._normal = icons.pixmap("circle-question-mark", theme.SUB, size)
        self._hover = icons.pixmap("circle-question-mark", theme.ACCENT_DARK, size)
        self.setPixmap(self._normal)
        self.setFixedSize(size + 6, size + 6)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"{title}の説明")
        self.popover = HelpPopover(title, rows, self)
        self.popover.closed.connect(lambda: self.setPixmap(self._hover if self.underMouse() else self._normal))

    def enterEvent(self, e) -> None:
        self.setPixmap(self._hover)
        super().enterEvent(e)

    def leaveEvent(self, e) -> None:
        if not self.popover.isVisible():
            self.setPixmap(self._normal)
        super().leaveEvent(e)

    def mousePressEvent(self, e) -> None:
        # 開いているときに印を押すと、ポップアップはその押下で閉じる。同じ押下でまた開かないようにする
        if self.popover.isVisible() or time.monotonic() - self.popover.closed_at < 0.25:
            self.popover.hide()
            return
        self.setPixmap(self._hover)
        self.popover.open_below(self)


def restyle(w: QWidget) -> None:
    w.style().unpolish(w)
    w.style().polish(w)
    w.update()


def page_root(w: QWidget) -> QVBoxLayout:
    """画面の外枠。ふちの余白と、見出しの帯から中身までの間をきまりの値にする。"""
    root = QVBoxLayout(w)
    root.setContentsMargins(*theme.PAGE_MARGINS)
    root.setSpacing(theme.HEAD_GAP)
    return root


class PageHeader(QWidget):
    """画面のいちばん上の帯。どの画面も同じ形にする:
    左から「← 戻る先」（あれば）・題・（右へ寄せて）操作ボタン。題の下に一行の説明（あれば）。
    戻るボタンは self.back、説明は self.sub。"""

    def __init__(self, title: str, sub: str = "", back: tuple[str, object] | None = None,
                 actions: list[QWidget] | None = None, parent=None, lead: QWidget | None = None):
        super().__init__(parent)
        # 説明は題の真下（戻るボタンの右）にそろえる
        g = QGridLayout(self)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(8)
        g.setVerticalSpacing(8 if lead else 2)
        self.back: QPushButton | None = None
        if back:
            self.back = button(back[0], "ghost", back[1], icon="arrow-left")
            g.addWidget(self.back, 0, 0)
        self.title = label(title, "title")
        g.addWidget(lead or self.title, 0, 1)  # lead: 題の代わりに置くもの（ホームの AEGIS のマーク）
        acts = QHBoxLayout()
        acts.setContentsMargins(0, 0, 0, 0)
        acts.setSpacing(8)
        for a in actions or []:
            acts.addWidget(a)
        g.addLayout(acts, 0, 3)
        g.setColumnStretch(2, 1)
        self.sub = label(sub, "sub", wrap=True)
        self.sub.setVisible(bool(sub))
        g.addWidget(self.sub, 1, 1, 1, 3)


def brand_mark(size: int = 40) -> QWidget:
    """AEGIS のマークと名前（ホームの左上）。起動の演出と同じしるしを、明るい地の色で置く。"""
    w = QWidget()
    row = QHBoxLayout(w)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(12)
    mark = QLabel()
    pm = QPixmap(str(Path(__file__).resolve().parent.parent / "assets" / "mark_light_96.png"))
    ratio = mark.devicePixelRatioF() or 1.0
    pm = pm.scaled(int(size * ratio), int(size * ratio), Qt.AspectRatioMode.KeepAspectRatio,
                   Qt.TransformationMode.SmoothTransformation)
    pm.setDevicePixelRatio(ratio)
    mark.setPixmap(pm)
    mark.setFixedSize(size, size)
    row.addWidget(mark)
    col = QVBoxLayout()
    col.setSpacing(0)
    col.addWidget(label("AEGIS", "brand"))
    col.addWidget(label("DEFENSE ANALYSIS SYSTEM", "brandsub"))
    row.addLayout(col)
    w.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return w


def card_row(card: QFrame, vertical: bool = False) -> QHBoxLayout | QVBoxLayout:
    """カードの中の並び。内側の余白と間をきまりの値にする。"""
    lay = QVBoxLayout(card) if vertical else QHBoxLayout(card)
    lay.setContentsMargins(*theme.CARD_PAD)
    lay.setSpacing(theme.GAP)
    return lay


class StepBadge(QLabel):
    """手順の番号の丸。todo（オレンジ）・blocked（灰色）・done（緑に ✓）。"""

    SIZE = 28

    def __init__(self, number: int, parent=None):
        super().__init__(parent)
        self.number = number
        self.setFixedSize(self.SIZE, self.SIZE)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_state("todo")

    def set_state(self, state: str) -> None:
        """todo（オレンジ）・blocked（灰色）・live（録画中の赤）・done（緑に ✓）。"""
        r = self.SIZE // 2
        if state == "done":
            self.setText("")
            self.setPixmap(icons.pixmap("check", "white", 16))
            self.setStyleSheet(f"background: {theme.GREEN}; border-radius: {r}px;")
            return
        self.setPixmap(QPixmap())
        self.setText(str(self.number))
        bg = {"blocked": "#C3C7D1", "live": theme.RED}.get(state, theme.ACCENT)
        self.setStyleSheet(f"background: {bg}; color: white; border-radius: {r}px; font-size: 14px; font-weight: 800;")


def step_title(number: int, text: str, stretch: bool = True) -> tuple[QHBoxLayout, StepBadge, QLabel]:
    """番号の丸 + 見出し（手順のカードの頭）。"""
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(10)
    badge = StepBadge(number)
    row.addWidget(badge)
    t = label(text, "h2")
    row.addWidget(t)
    if stretch:
        row.addStretch(1)
    return row, badge, t


class Card(QFrame):
    clicked = Signal()

    def __init__(self, clickable: bool = False, parent=None):
        super().__init__(parent)
        self.setProperty("role", "card")
        self.setProperty("clickable", "true" if clickable else "false")
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.lift = motion.HoverLift(self)  # 乗ると少し浮く

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", "true" if on else "false")
        restyle(self)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mouseReleaseEvent(e)



GAP_TONE = {"ok": theme.GREEN, "off": theme.ACCENT_DARK, "muted": theme.SUB}


def gap_tone(text: str) -> str:
    """ギャップの文字の色分け。位置通りは緑、ずれはオレンジ、写っていないは灰色。"""
    if text == "位置通り":
        return "ok"
    if text == "写っていない" or text == "—":
        return "muted"
    return "off"


class GapCard(QFrame):
    """1 枠の中を左右に分け、左に攻撃側、右に守る側の「理想位置とのギャップ」を 1 行ずつ並べるカード。
    rows は (見出し, 値, 色分け None/"ok"/"off"/"muted") のリスト。押すと clicked。"""
    clicked = Signal()

    def __init__(self, attack_team: str | None, defend_team: str | None,
                 left: list[tuple], right: list[tuple], parent=None):
        super().__init__(parent)
        self.setObjectName("gapCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setStyleSheet(
            f"QFrame#gapCard {{ background: {theme.CARD}; border: 1px solid {theme.LINE}; border-radius: {theme.RADIUS_CTRL}px; }}"
            f"QFrame#gapCard:hover {{ border-color: {theme.ACCENT}; }}"
            f"QFrame#gapCard QLabel {{ background: transparent; border: none; }}"
            f"QFrame#gapDivider {{ background: {theme.LINE}; border: none; }}"
        )
        g = QGridLayout(self)
        g.setContentsMargins(14, 10, 14, 10)
        g.setHorizontalSpacing(14)
        g.setVerticalSpacing(4)
        g.addWidget(self._head("攻撃側", attack_team), 0, 0)
        g.addWidget(self._head("理想位置とのギャップ", defend_team), 0, 2)
        for i, row in enumerate(left):
            g.addWidget(self._row(*row), i + 1, 0)
        for i, row in enumerate(right):
            g.addWidget(self._row(*row), i + 1, 2)
        n = max(len(left), len(right))
        div = QFrame()
        div.setObjectName("gapDivider")
        div.setFixedWidth(1)
        g.addWidget(div, 0, 1, n + 1, 1)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(2, 1)

    @staticmethod
    def _head(text: str, team: str | None) -> QLabel:
        color = theme.TEAM.get(team or "", theme.SUB)
        lb = QLabel(f"{icons.img_tag('circle', color, 9)}&nbsp;{text}")
        lb.setStyleSheet(f"color: {theme.SUB}; font-size: 12px; font-weight: 700; padding-bottom: 2px;")
        return lb

    @staticmethod
    def _row(key: str, value: str, tone: str | None = None) -> QLabel:
        color = GAP_TONE.get(tone or "", theme.TEXT)
        lb = QLabel(f"<span style='color:{theme.SUB}'>{key}：</span>"
                    f"<span style='color:{color}; font-weight:700'>{value}</span>")
        lb.setStyleSheet("font-size: 14px;")
        lb.setWordWrap(True)
        return lb

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class Callout(QWidget):
    """画面の部品を上から指す吹き出し（例: チュートリアルを終えたあと「ここからもう一度見られます」）。

    親の上に重ねて出し、「わかった」を押すか、親の画面を離れるか、しばらくすると消える。
    """

    ARROW = 12
    STAY_MS = 30000

    def __init__(self, parent: QWidget, text: str):
        super().__init__(parent)
        self._anchor: QWidget | None = None
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 12 + self.ARROW, 12, 12)
        lay.setSpacing(12)
        self.text = QLabel(text)
        self.text.setStyleSheet("color: white; font-size: 14px; font-weight: 700; background: transparent;")
        lay.addWidget(self.text)
        ok = QPushButton("わかった")
        ok.setCursor(Qt.CursorShape.PointingHandCursor)
        ok.setStyleSheet("QPushButton { background: white; color: %s; border: none; border-radius: %dpx;"
                         " padding: 6px 12px; min-height: 0; font-weight: 700; } QPushButton:hover { background: %s; }"
                         % (theme.ACCENT_DARK, theme.RADIUS_CTRL, theme.BG))
        ok.clicked.connect(self.dismiss)
        lay.addWidget(ok)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        parent.installEventFilter(self)
        self.hide()

    def point_at(self, w: QWidget) -> None:
        self._anchor = w
        self.adjustSize()
        self._place()
        self.show()
        self.raise_()
        self._timer.start(self.STAY_MS)

    def dismiss(self) -> None:
        self._anchor = None
        self._timer.stop()
        self.hide()

    def _place(self) -> None:
        if self._anchor is None:
            return
        p = self.parentWidget()
        a = self._anchor.mapTo(p, QPoint(self._anchor.width() // 2, self._anchor.height()))
        x = min(max(8, a.x() - self.width() // 2), p.width() - self.width() - 8)
        self.move(x, a.y() + 4)
        self._tip_x = a.x() - x
        self.update()

    def eventFilter(self, obj, e):
        if obj is self.parentWidget():
            if e.type() == QEvent.Type.Resize:
                self._place()
            elif e.type() == QEvent.Type.Hide:
                self.dismiss()
        return False

    def paintEvent(self, _e):
        pa = QPainter(self)
        pa.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(0, self.ARROW, self.width(), self.height() - self.ARROW)
        path = QPainterPath()
        path.addRoundedRect(body, 12, 12)
        tx = float(min(max(20, getattr(self, "_tip_x", self.width() / 2)), self.width() - 20))
        tri = QPainterPath()
        tri.addPolygon(QPolygonF([QPointF(tx - self.ARROW, self.ARROW + 1), QPointF(tx, 0),
                                  QPointF(tx + self.ARROW, self.ARROW + 1)]))
        pa.fillPath(path.united(tri), QColor(theme.ACCENT))


class FlowLayout(QLayout):
    """横に並べ、入らなければ折り返す。"""

    def __init__(self, parent=None, spacing: int = 8):
        super().__init__(parent)
        self._items = []
        self._sp = spacing
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, w):
        return self._do(QRect(0, 0, w, 0), True)

    def setGeometry(self, r):
        super().setGeometry(r)
        self._do(r, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        s = QSize()
        for it in self._items:
            s = s.expandedTo(it.minimumSize())
        return s

    def _do(self, r: QRect, test: bool) -> int:
        x, y, line = r.x(), r.y(), 0
        for it in self._items:
            hint = it.sizeHint()
            nx = x + hint.width() + self._sp
            if nx - self._sp > r.right() and line > 0:
                x = r.x()
                y += line + self._sp
                nx = x + hint.width() + self._sp
                line = 0
            if not test:
                it.setGeometry(QRect(QPoint(x, y), hint))
            x = nx
            line = max(line, hint.height())
        return y + line - r.y()

    def clear(self):
        while self._items:
            it = self._items.pop()
            w = it.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()


CHIP_MIME = "application/x-aegis-chip"


class DragChip(QPushButton):
    """押すと clicked、少し動かすとドラッグで並べ替えられる枠。ReorderBox の中に、並び順の index 付きで置く。"""

    def __init__(self, text: str, index: int, parent=None):
        super().__init__(text, parent)
        self.index = index
        self._press: QPoint | None = None

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position().toPoint()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._press = None
        super().mouseReleaseEvent(e)

    def mouseMoveEvent(self, e):
        if (self._press is None or not (e.buttons() & Qt.MouseButton.LeftButton)
                or (e.position().toPoint() - self._press).manhattanLength() < QApplication.startDragDistance()):
            super().mouseMoveEvent(e)
            return
        hot, self._press = self._press, None
        self.setDown(False)  # ドラッグしたときは「押した」ことにしない（場面へは飛ばない）
        mime = QMimeData()
        mime.setData(CHIP_MIME, QByteArray(str(self.index).encode()))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.setHotSpot(hot)
        self.setProperty("dragging", "true")
        restyle(self)
        drag.exec(Qt.DropAction.MoveAction)
        try:
            self.setProperty("dragging", "false")
            restyle(self)
        except RuntimeError:  # 落としたあと、並べ直しで枠が作り直されていた
            pass


class ReorderBox(QWidget):
    """DragChip を FlowLayout で並べ、ドラッグで並べ替える箱。落とした所に印を出し、moved(元, 先) を出す。"""

    moved = Signal(int, int)

    def __init__(self, parent=None, spacing: int = 6):
        super().__init__(parent)
        self.flow = FlowLayout(self, spacing=spacing)
        self.setAcceptDrops(True)
        self._mark = QFrame(self)
        self._mark.setStyleSheet(f"background: {theme.ACCENT}; border-radius: 2px;")
        self._mark.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._mark.hide()

    def chips(self) -> list[DragChip]:
        out = []
        for i in range(self.flow.count()):
            w = self.flow.itemAt(i).widget()
            if isinstance(w, DragChip):
                out.append(w)
        return out

    def drop_index(self, pos: QPoint) -> int:
        """pos に落としたとき、何番目の前に入るか（0 〜 枠の数）。"""
        chips = self.chips()
        for i, c in enumerate(chips):
            g = c.geometry()
            if pos.y() < g.top() or (pos.y() <= g.bottom() and pos.x() < g.center().x()):
                return i
        return len(chips)

    def _source(self, e) -> DragChip | None:
        src = e.source()
        if isinstance(src, DragChip) and src.parent() is self and e.mimeData().hasFormat(CHIP_MIME):
            return src
        return None

    def _show_mark(self, at: int) -> None:
        chips = self.chips()
        if not chips:
            return
        if at < len(chips):
            g = chips[at].geometry()
            prev = chips[at - 1].geometry() if at > 0 else None
            x = (prev.right() + g.left()) // 2 if prev is not None and prev.top() == g.top() else g.left() - 4
        else:
            g = chips[-1].geometry()
            x = g.right() + 4
        self._mark.setGeometry(x - 2, g.top(), 4, g.height())
        self._mark.show()
        self._mark.raise_()

    def dragEnterEvent(self, e):
        if self._source(e) is not None:
            e.acceptProposedAction()
            self._show_mark(self.drop_index(e.position().toPoint()))

    def dragMoveEvent(self, e):
        if self._source(e) is not None:
            e.acceptProposedAction()
            self._show_mark(self.drop_index(e.position().toPoint()))

    def dragLeaveEvent(self, e):
        self._mark.hide()

    def dropEvent(self, e):
        self._mark.hide()
        src = self._source(e)
        if src is None:
            return
        e.acceptProposedAction()
        at = self.drop_index(e.position().toPoint())
        dst = at - 1 if at > src.index else at
        if dst != src.index:
            # 箱の中身は受け手が作り直すので、ドロップの処理が終わってから知らせる
            QTimer.singleShot(0, lambda a=src.index, b=dst: self.moved.emit(a, b))


class Choice(QWidget):
    """排他の選択ボタン列。changed(value) を出す。"""

    changed = Signal(object)

    def __init__(self, options: list[tuple[str, object]], team_of=None, parent=None, wrap: bool = True):
        super().__init__(parent)
        self._lay = FlowLayout(self) if wrap else QHBoxLayout(self)
        if not wrap:
            self._lay.setContentsMargins(0, 0, 0, 0)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._values: list[object] = []
        self._team_of = team_of
        self._silent = False
        self._group.idClicked.connect(self._clicked)
        self.set_options(options)

    def set_options(self, options: list[tuple[str, object]]) -> None:
        for b in self._group.buttons():
            self._group.removeButton(b)
            b.hide()
            b.setParent(None)
            b.deleteLater()
        while self._lay.count():
            self._lay.takeAt(0)
        self._values = []
        for i, (text, value) in enumerate(options):
            b = button(text, "toggle")
            b.setCheckable(True)
            if self._team_of:
                t = self._team_of(value)
                if t:
                    b.setProperty("team", t)
            self._group.addButton(b, i)
            self._lay.addWidget(b)
            self._values.append(value)

    def set_value(self, value) -> None:
        self._silent = True
        found = False
        for i, v in enumerate(self._values):
            b = self._group.button(i)
            if v == value and not found:
                b.setChecked(True)
                found = True
        if not found:
            self._group.setExclusive(False)
            for b in self._group.buttons():
                b.setChecked(False)
            self._group.setExclusive(True)
        self._silent = False

    def _clicked(self, i: int):
        if not self._silent:
            self.changed.emit(self._values[i])


class Timeline(QWidget):
    """試合全体の帯。ラリーを得点チームの色で塗り、いまの位置を示す。クリックでその位置へ。"""

    seek = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.total = 1
        self.pos = 0
        self.segments: list[tuple[int, int, str | None, bool, int]] = []  # start, end, scorer, provisional, number
        self.selected: int | None = None
        self.setMinimumHeight(38)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drag = False

    def _x(self, f: int) -> float:
        return 8 + (self.width() - 16) * f / max(1, self.total - 1)

    def _f(self, x: float) -> int:
        return int(round((x - 8) / max(1, self.width() - 16) * (self.total - 1)))

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = self.height()
        bar = QRectF(8, h / 2 - 9, self.width() - 16, 18)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.LINE))
        p.drawRoundedRect(bar, 9, 9)
        for s, e, scorer, prov, num in self.segments:
            c = theme.qcolor(theme.TEAM.get(scorer or "", theme.SUB), 150 if prov else 235)
            if self.selected == num:
                c = c.darker(120)
            x0, x1 = self._x(s), max(self._x(e), self._x(s) + 2)
            p.setBrush(c)
            p.drawRoundedRect(QRectF(x0, bar.top() + 2, x1 - x0, bar.height() - 4), 3, 3)
        x = self._x(self.pos)
        p.setPen(QPen(theme.qcolor(theme.TEXT), 2))
        p.drawLine(int(x), 2, int(x), h - 2)
        p.setBrush(theme.qcolor(theme.TEXT))
        p.drawEllipse(QRectF(x - 5, 0, 10, 10))

    def _rally_at(self, f: int) -> int | None:
        for s, e, _sc, _p, num in self.segments:
            if s <= f <= e:
                return num
        return None

    def mousePressEvent(self, e):
        self._drag = True
        self.seek.emit(max(0, min(self.total - 1, self._f(e.position().x()))))

    def mouseMoveEvent(self, e):
        f = max(0, min(self.total - 1, self._f(e.position().x())))
        if self._drag:
            self.seek.emit(f)
        n = self._rally_at(f)
        self.setToolTip(f"ラリー {n}" if n else "")

    def mouseReleaseEvent(self, _e):
        self._drag = False


class RangeSlider(QSlider):
    """横スライダー。はじまり〜終わりの範囲を溝の上に色で塗る。

    スタイルシートのスライダーはつまみだけを描き直せない（溝ごと塗り直す）ので、
    溝・範囲・つまみをここで全部描く。つまみの位置と大きさはスタイルから受け取る。
    """

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._lo = 0
        self._hi = 0

    def set_range_marks(self, lo: int, hi: int) -> None:
        self._lo, self._hi = lo, hi
        self.update()

    def paintEvent(self, _e):
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        style = self.style()
        groove = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderGroove, self)
        handle = style.subControlRect(QStyle.ComplexControl.CC_Slider, opt, QStyle.SubControl.SC_SliderHandle, self)
        # つまみの中心が動ける幅に合わせて位置を出す（溝の両端はつまみの半分ずつ余る）
        left = groove.left() + handle.width() / 2
        span = max(1.0, groove.width() - handle.width())
        rng = max(1, self.maximum() - self.minimum())

        def x(v: int) -> float:
            return left + span * (v - self.minimum()) / rng

        cy = handle.center().y() + 0.5
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(theme.qcolor(theme.LINE))
        p.drawRoundedRect(QRectF(groove.left(), cy - 3, groove.width(), 6), 3, 3)
        if self._hi > self._lo:
            x0, x1 = x(self._lo), max(x(self._hi), x(self._lo) + 2)
            p.setBrush(theme.qcolor(theme.ACCENT, 120))
            p.drawRoundedRect(QRectF(x0, cy - 3, x1 - x0, 6), 3, 3)
            p.setBrush(theme.qcolor(theme.ACCENT_DARK))  # 両端の目印
            for xx in (x0, x1):
                p.drawRoundedRect(QRectF(xx - 1.5, cy - 7, 3, 14), 1.5, 1.5)
        p.setBrush(theme.qcolor(theme.ACCENT))
        r = min(handle.width(), handle.height()) / 2
        p.drawEllipse(QRectF(handle.center().x() + 0.5 - r, cy - r, 2 * r, 2 * r))


# ---------------------------------------------------------------- サムネイル

def bgr_to_pixmap(img: np.ndarray) -> QPixmap:
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w = rgb.shape[:2]
    return QPixmap.fromImage(QImage(rgb.data, w, h, w * 3, QImage.Format.Format_RGB888).copy())


def match_thumbnail(video: str, frame: int, out: Path) -> Path | None:
    """試合のカード用に、見下ろし（左半分）の 1 コマを保存する。"""
    if out.exists():
        return out
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_FRAMES, frame)
    ok, img = cap.read()
    cap.release()
    if not ok:
        return None
    h, w = img.shape[:2]
    ov = img[:, : w // 2]
    thumb = cv2.resize(ov, (480, int(480 * ov.shape[0] / ov.shape[1])), interpolation=cv2.INTER_AREA)
    # cv2.imwrite は Windows で日本語などを含む場所に書けない（黙って失敗する）ので、バイト列にしてから書く
    ok, buf = cv2.imencode(".jpg", thumb)
    if not ok:
        return None
    out.write_bytes(buf.tobytes())
    return out


class Thumbnailer(QObject):
    """別スレッドでサムネイルを作り、できたら ready(key, path) を出す。"""

    ready = Signal(str, str)

    def __init__(self):
        super().__init__()
        self._running: set[str] = set()
        self._lock = threading.Lock()

    def request(self, key: str, fn) -> None:
        # 同じサムネイルを作っているあいだは、重ねて作らない（4K の録画を読むので重い）
        with self._lock:
            if key in self._running:
                return
            self._running.add(key)

        def run():
            try:
                p = fn()
            except Exception:  # noqa: BLE001
                p = None
            finally:
                with self._lock:
                    self._running.discard(key)
            if p:
                self.ready.emit(key, str(p))

        threading.Thread(target=run, daemon=True).start()


def player_crops(video: str, players: np.ndarray, start_frame: int, frames: list[int], scale: float) -> dict[int, np.ndarray]:
    """プレイヤーごとに、写っているコマからアバターの切り抜きを作る。scale は見下ろし FHD→元映像。"""
    out: dict[int, np.ndarray] = {}
    cap = cv2.VideoCapture(video)
    for f in frames:
        need = [s for s in range(players.shape[1]) if s not in out and not np.isnan(players[f, s, 0])]
        if not need:
            continue
        cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame + f)
        ok, img = cap.read()
        if not ok:
            continue
        r = int(70 * scale)
        pad = cv2.copyMakeBorder(img, r, r, r, r, cv2.BORDER_CONSTANT, value=(240, 240, 240))
        for s in need:
            x, y = players[f, s] * scale
            x, y = int(x) + r, int(y) + r
            out[s] = cv2.resize(pad[y - r : y + r, x - r : x + r], (128, 128), interpolation=cv2.INTER_AREA)
        if len(out) == players.shape[1]:
            break
    cap.release()
    return out


__all__ = [
    "Card", "Choice", "FlowLayout", "Timeline", "Thumbnailer", "bgr_to_pixmap", "button", "label",
    "match_thumbnail", "player_crops", "restyle", "QColor", "QSizePolicy",
]
