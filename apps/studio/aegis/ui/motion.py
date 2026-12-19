"""画面の動き（演出）。押したとき・終わったときにだけ短く動かし、手応えを出す（ADR 0226）。

- 画面の切り替え: 前の画面の絵を薄めながら、新しい画面を少し下から浮かせて出す（0.22 秒）。
  切り替えのあいだは前後の画面の「絵」を 1 枚の重ね板に描くだけで、画面の部品そのものは動かさない。
- カードのホバー: 押せるカードに乗ると、影を付けて少し浮いたように見せる。
- 通知（トースト）: 下の真ん中に小さく出して、数秒で消える。
- 光らせる: 解析が終わったカードや、確認OKにしたラリーの枠を一瞬光らせる。
- 数え上げ: 点数を 0 から数え上げて出す。
- 処理中の印: 裏で処理が動いているあいだ、回る輪（Spinner）や、解析中の試合のサムネイルを上から下へ
  なぞる光の帯（ScanOverlay）で「動いている」ことを見せる。数字（%）は出さない（進み具合は下端の帯だけ、ADR 0230）。
  どれも 1 つの共有の時計（約 30 回／秒）で描き直し、見えている印が無いときは時計も止める。

録画のあいだ（「試合を録画する」で録画中・始める／止める途中）は suspend() で止め、どの動きも
すぐ最後の形にする。VRChat と OBS に力を回すため（ADR 0215 の軽量化を崩さない）。
"""
from __future__ import annotations

import math

from PySide6.QtCore import (
    QCoreApplication, QEasingCurve, QElapsedTimer, QEvent, QObject, QPointF, QRectF, Qt, QTimer, QVariantAnimation,
)
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QStackedWidget, QWidget

from . import icons, theme

SWITCH_MS = 220
TOAST_MS = 2600
FLASH_MS = 900
COUNT_MS = 600

_suspended = False


def suspend(on: bool) -> None:
    """録画のあいだは演出を止める（すぐ最後の形にする）。処理中の印も止まった形で描き直す。"""
    global _suspended
    _suspended = bool(on)
    _ticker.sync()


def enabled() -> bool:
    return not _suspended


def _anim(parent: QObject, ms: int, on_value, on_done=None, curve=QEasingCurve.Type.OutCubic) -> QVariantAnimation:
    a = QVariantAnimation(parent)
    a.setStartValue(0.0)
    a.setEndValue(1.0)
    a.setDuration(ms)
    a.setEasingCurve(curve)
    a.valueChanged.connect(lambda v: on_value(float(v)))
    if on_done:
        a.finished.connect(on_done)
    a.start(QVariantAnimation.DeletionPolicy.DeleteWhenStopped)
    return a


# ---------------------------------------------------------------- 画面の切り替え

class _SwitchOverlay(QWidget):
    """切り替えのあいだだけ、前後の画面の絵を重ねて描く板。"""

    def __init__(self, parent: QWidget, old: QPixmap, new: QPixmap):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.old, self.new, self.t = old, new, 0.0
        self.setGeometry(parent.rect())

    def set_t(self, t: float) -> None:
        self.t = t
        self.update()

    def finish(self) -> None:
        self.hide()
        self.deleteLater()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(theme.BG))
        p.setOpacity(1.0 - self.t)
        p.drawPixmap(0, 0, self.old)
        p.setOpacity(self.t)
        p.drawPixmap(QPointF(0, 14 * (1.0 - self.t)), self.new)


def switch(stack: QStackedWidget, page: QWidget) -> None:
    """stack の画面を page に替える。替わるのはすぐ（currentWidget はすぐ page になる）で、見た目だけ遅れて追う。"""
    old = stack.currentWidget()
    if old is page or old is None or not enabled() or not stack.isVisible():
        stack.setCurrentWidget(page)
        return
    before = old.grab()
    stack.setCurrentWidget(page)
    after = page.grab()
    for prev in stack.findChildren(_SwitchOverlay):  # 切り替えの途中でまた切り替えたとき
        prev.hide()
        prev.deleteLater()
    ov = _SwitchOverlay(stack, before, after)
    ov.show()
    ov.raise_()
    # 閉じた関数に stack を持たせない（重ね板より先に stack が消えても、ここから触らない）
    _anim(ov, SWITCH_MS, ov.set_t, ov.finish)


# ---------------------------------------------------------------- カードのホバー

class HoverLift(QObject):
    """押せるカードに乗ったとき、影を付けて少し浮かせる。離れたら影を外す（常に付けておかない）。"""

    def __init__(self, w: QWidget):
        super().__init__(w)
        self.w = w
        self.t = 0.0
        self._a: QVariantAnimation | None = None
        w.installEventFilter(self)

    def eventFilter(self, obj, e):
        et = e.type()
        if et == QEvent.Type.Enter:
            self._go(1.0)
        elif et in (QEvent.Type.Leave, QEvent.Type.Hide):
            self._go(0.0)
        return False

    def _apply(self, t: float) -> None:
        self.t = t
        eff = self.w.graphicsEffect()
        if t <= 0.01:
            if isinstance(eff, QGraphicsDropShadowEffect):
                self.w.setGraphicsEffect(None)
            return
        if not isinstance(eff, QGraphicsDropShadowEffect):
            if eff is not None:  # ほかの効果を付けている部品には触らない
                return
            eff = QGraphicsDropShadowEffect(self.w)
            self.w.setGraphicsEffect(eff)
        eff.setBlurRadius(4 + 20 * t)
        eff.setOffset(0, 1 + 4 * t)
        eff.setColor(theme.qcolor(theme.TEXT, int(46 * t)))

    def _go(self, to: float) -> None:
        if self._a is not None:
            self._a.stop()
            self._a = None
        if not enabled() or not self.w.isVisible():
            self._apply(to)
            return
        frm = self.t
        a = QVariantAnimation(self)
        a.setStartValue(frm)
        a.setEndValue(to)
        a.setDuration(160)
        a.setEasingCurve(QEasingCurve.Type.OutCubic)
        a.valueChanged.connect(lambda v: self._apply(float(v)))
        a.start()
        self._a = a


# ---------------------------------------------------------------- 光らせる

class _Flash(QWidget):
    def __init__(self, target: QWidget, color: str, radius: float):
        super().__init__(target)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.color, self.radius, self.t = QColor(color), radius, 0.0
        self.setGeometry(target.rect())

    def paintEvent(self, _e):
        a = math.sin(math.pi * min(1.0, self.t * 1.6)) if self.t < 0.625 else 0.0
        a = max(a, 1.0 - self.t) * (1.0 - self.t)
        if a <= 0:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(1.5, 1.5, -1.5, -1.5)
        path = QPainterPath()
        path.addRoundedRect(r, self.radius, self.radius)
        fill = QColor(self.color)
        fill.setAlphaF(0.10 * a)
        p.fillPath(path, fill)
        pen = QColor(self.color)
        pen.setAlphaF(min(1.0, 0.9 * a))
        p.setPen(QPen(pen, 3))
        p.drawPath(path)


def flash(w: QWidget, color: str = theme.SIGNAL, radius: float = theme.RADIUS_CARD) -> None:
    """w の枠を一瞬光らせる（解析が終わった・確認OKにした、など）。"""
    if not enabled() or not w.isVisible():
        return
    f = _Flash(w, color, radius)
    f.show()
    f.raise_()

    def step(t: float) -> None:
        f.t = t
        f.update()

    _anim(f, FLASH_MS, step, f.deleteLater, QEasingCurve.Type.Linear)


# ---------------------------------------------------------------- 通知（トースト）

class Toast(QWidget):
    """下の真ん中に出る小さな知らせ。押すと消える。"""

    def __init__(self, host: QWidget, text: str, icon: str = "circle-check-big", color: str = theme.SIGNAL_BRIGHT):
        super().__init__(host)
        self.host = host
        self.opacity = 0.0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 10, 20, 10)
        lay.setSpacing(10)
        ic = QLabel()
        ic.setPixmap(icons.pixmap(icon, color, 18))
        ic.setStyleSheet("background: transparent;")
        lay.addWidget(ic)
        tx = QLabel(text)
        tx.setStyleSheet("background: transparent; color: white; font-weight: 700; font-size: 14px;")
        lay.addWidget(tx)
        self.adjustSize()
        self._place()
        host.installEventFilter(self)

    def _place(self) -> None:
        # 窓の下端にステータスの帯があるときは、その上に出す（帯を隠さない）
        bottom = getattr(self.host, "toast_bottom", 28)
        self.move((self.host.width() - self.width()) // 2,
                  self.host.height() - self.height() - bottom + int(8 * (1 - self.opacity)))

    def eventFilter(self, obj, e):
        if obj is self.host and e.type() == QEvent.Type.Resize:
            self._place()
        return False

    def mousePressEvent(self, _e):
        self.close_now()

    def close_now(self) -> None:
        self.hide()
        self.deleteLater()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setOpacity(self.opacity)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), self.height() / 2, self.height() / 2)
        p.fillPath(path, QColor(theme.INK))

    def set_opacity(self, v: float) -> None:
        self.opacity = v
        for c in self.findChildren(QLabel):
            eff = c.graphicsEffect()
            if eff is None:
                from PySide6.QtWidgets import QGraphicsOpacityEffect
                eff = QGraphicsOpacityEffect(c)
                c.setGraphicsEffect(eff)
            eff.setOpacity(v)
        self._place()
        self.update()


_toasts: dict[int, Toast] = {}


def toast(host: QWidget, text: str, icon: str = "circle-check-big", color: str = theme.SIGNAL_BRIGHT) -> Toast:
    """host（ふつうはメインウィンドウ）の下の真ん中に、短い知らせを出す。前の知らせは置き換える。"""
    old = _toasts.pop(id(host), None)
    if old is not None:
        try:
            old.close_now()
        except RuntimeError:  # もう消えている
            pass
    t = Toast(host, text, icon, color)
    _toasts[id(host)] = t
    t.show()
    t.raise_()
    if not enabled():
        t.set_opacity(1.0)
        QTimer.singleShot(TOAST_MS, t.close_now)
        return t
    _anim(t, 180, t.set_opacity)

    def fade_out() -> None:
        try:
            _anim(t, 320, lambda v: t.set_opacity(1.0 - v), t.close_now)
        except RuntimeError:
            pass
    QTimer.singleShot(TOAST_MS, t, fade_out)
    return t


# ---------------------------------------------------------------- 数え上げ

def count_up(lb: QLabel, value: float, fmt, start: float = 0.0, ms: int = COUNT_MS) -> None:
    """lb に fmt(value) を出す。動きがあるときは start から 0.5 刻みで数え、最後はちょうど value で止まる。
    まだ画面に出ていない部品（出る前に作った・試験）には、すぐ最後の値を出す。"""
    if not enabled() or not lb.isVisible() or value == start:
        lb.setText(fmt(value))
        return
    lb.setText(fmt(start))
    _anim(lb, ms, lambda t: lb.setText(fmt(value if t >= 1 else round((start + (value - start) * t) * 2) / 2)))


# ---------------------------------------------------------------- 解析中のバーの光の筋

_clock = QElapsedTimer()
_clock.start()


def sweep_phase(period_ms: int = 1600) -> float:
    """解析中のバーを流れる光の位置（0〜1）。作り直されたバーでも途切れないよう、時計で決める。"""
    return (_clock.elapsed() % period_ms) / period_ms


# ---------------------------------------------------------------- 処理中の印

class _Ticker:
    """処理中の印を描き直す共有の時計。見えている印があり、演出を止めていないときだけ動く。

    時計（QTimer）はアプリ（QApplication）の子にして、アプリと一緒に Qt が片付ける。モジュールの
    変数に QObject を持たせると、終了時にアプリより後で消えて落ちることがある（Windows）。"""

    INTERVAL_MS = 33

    def __init__(self):
        self._widgets: set[QWidget] = set()
        self._timer: QTimer | None = None

    def _ensure_timer(self) -> QTimer | None:
        if self._timer is not None:
            try:
                self._timer.isActive()
                return self._timer
            except RuntimeError:  # アプリと一緒に消えた
                self._timer = None
        app = QCoreApplication.instance()
        if app is None:
            return None
        t = QTimer(app)
        t.setInterval(self.INTERVAL_MS)
        t.timeout.connect(self._tick)
        self._timer = t
        return t

    def add(self, w: QWidget) -> None:
        self._widgets.add(w)
        self.sync()

    def remove(self, w: QWidget) -> None:
        self._widgets.discard(w)
        self.sync()

    def running(self) -> bool:
        try:
            return self._timer is not None and self._timer.isActive()
        except RuntimeError:
            self._timer = None
            return False

    def sync(self) -> None:
        want = bool(self._widgets) and enabled()
        if want and not self.running():
            t = self._ensure_timer()
            if t is not None:
                t.start()
        elif not want and self.running():
            self._timer.stop()
        if not enabled():  # 止めた形で 1 度だけ描き直す
            for w in list(self._widgets):
                try:
                    w.update()
                except RuntimeError:
                    self._widgets.discard(w)

    def _tick(self) -> None:
        for w in list(self._widgets):
            try:
                w.update()
            except RuntimeError:  # もう消えている
                self._widgets.discard(w)
        if not self._widgets and self.running():
            self._timer.stop()


_ticker = _Ticker()


def ticker_running() -> bool:
    """処理中の印のための時計が動いているか（試験・録画中に止まっていることの確かめ用）。"""
    return _ticker.running()


class _Ticking(QWidget):
    """見えているあいだだけ共有の時計に乗る部品。"""

    def showEvent(self, e):
        _ticker.add(self)
        super().showEvent(e)

    def hideEvent(self, e):
        _ticker.remove(self)
        super().hideEvent(e)


def _phase(period_ms: int) -> float:
    return sweep_phase(period_ms) if enabled() else 0.0


class Spinner(_Ticking):
    """回る輪。裏で処理が動いていることを示す。録画中は止まった形（4 分の 3 の弧）で描く。"""

    PERIOD_MS = 900

    def __init__(self, size: int = 14, color: str = theme.SIGNAL, track: str | None = None,
                 parent: QWidget | None = None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(size, size)
        self.color = QColor(color)
        self.track = QColor(track) if track else theme.qcolor(color, 60)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pw = max(1.6, self.width() / 7)
        r = QRectF(self.rect()).adjusted(pw / 2 + 0.5, pw / 2 + 0.5, -pw / 2 - 0.5, -pw / 2 - 0.5)
        p.setPen(QPen(self.track, pw))
        p.drawEllipse(r)
        pen = QPen(self.color, pw)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        if not enabled():
            p.drawArc(r, 90 * 16, -270 * 16)
            return
        t = _phase(self.PERIOD_MS)
        # 弧の長さも少し伸び縮みさせて、ただ回るより「働いている」感じにする
        span = 70 + 160 * (0.5 - 0.5 * math.cos(2 * math.pi * sweep_phase(self.PERIOD_MS * 2)))
        start = 90 - 360 * t
        p.drawArc(r, int(start * 16), int(-span * 16))


class ScanOverlay(_Ticking):
    """解析中の試合のサムネイルに重ねる印。AEGIS の色の光の帯が上から下へなぞり、枠がゆっくり脈打つ。
    録画中は帯を出さず、枠だけを止まった形で描く。"""

    PERIOD_MS = 2200
    PULSE_MS = 1600

    def __init__(self, target: QWidget, radius: float = 10, color: str = theme.SIGNAL_BRIGHT):
        super().__init__(target)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.radius = radius
        self.color = QColor(color)
        self.setGeometry(target.rect())
        target.installEventFilter(self)

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect.adjusted(1, 1, -1, -1), self.radius, self.radius)
        p.fillPath(path, theme.qcolor(theme.INK, 40))  # 少しだけ暗くして、光の帯を見やすくする
        if enabled():
            p.save()
            p.setClipPath(path)
            h = rect.height()
            band = h * 0.45
            y = -band + (h + band) * QEasingCurve(QEasingCurve.Type.InOutSine).valueForProgress(
                _phase(self.PERIOD_MS))
            g = QLinearGradient(0, y, 0, y + band)
            g.setColorAt(0.0, theme.qcolor(self.color.name(), 0))
            g.setColorAt(0.85, theme.qcolor(self.color.name(), 70))
            g.setColorAt(1.0, theme.qcolor(self.color.name(), 0))
            p.fillRect(QRectF(0, y, rect.width(), band), g)
            p.setPen(QPen(theme.qcolor(self.color.name(), 230), 2))
            p.drawLine(QPointF(0, y + band * 0.9), QPointF(rect.width(), y + band * 0.9))
            p.restore()
            a = 0.45 + 0.45 * (0.5 - 0.5 * math.cos(2 * math.pi * _phase(self.PULSE_MS)))
        else:
            a = 0.7
        edge = QColor(self.color)
        edge.setAlphaF(a)
        p.setPen(QPen(edge, 2.5))
        p.drawPath(path)
