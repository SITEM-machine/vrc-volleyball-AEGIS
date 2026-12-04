"""起動時の演出。本体ウィンドウの上に重ねて AEGIS のマークを組み上げ、最後にマークの中心から
円く開いて、その下の試合一覧を見せる。

マークの形と色は docs/logo/build_logo.py が正本。配布版は QtSvg を入れないので、同じ寸法を QPainter で描き直す。
時間は経過時間で進めるので、裏で重い処理が挟まっても順番は崩れない。クリックかキーで飛ばせる。
"""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QElapsedTimer, QEvent, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QConicalGradient, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient,
)
from PySide6.QtWidgets import QWidget

# build_logo.py の DARK と同じ
BG = "#0B0F14"
STEEL = "#A9B4C4"
GUN = "#3A4553"
SIG = "#3FE0D0"
DIM = "#6B7686"

TOTAL_MS = 2600    # 組み上がって一呼吸置くまで
EXIT_MS = 650      # マークの中心から開いて一覧を見せるまで

_GLYPHS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789#/<>"


def _ease_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 1 - (1 - t) ** 3


def _ease_in_out(t: float) -> float:
    t = min(max(t, 0.0), 1.0)
    return 4 * t ** 3 if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2


def _span(ms: float, start: float, length: float) -> float:
    """start から length ms かけて 0→1。"""
    return min(max((ms - start) / length, 0.0), 1.0)


def _c(hex_: str, a: float = 1.0) -> QColor:
    c = QColor(hex_)
    c.setAlphaF(max(0.0, min(1.0, a)))
    return c


def _mix(a: str, b: str, t: float) -> QColor:
    ca, cb = QColor(a), QColor(b)
    return QColor(
        int(ca.red() + (cb.red() - ca.red()) * t),
        int(ca.green() + (cb.green() - ca.green()) * t),
        int(ca.blue() + (cb.blue() - ca.blue()) * t),
    )


def _pt(r: float, deg: float) -> QPointF:
    a = math.radians(deg)
    return QPointF(100 + r * math.cos(a), 100 + r * math.sin(a))


def _seams(r: float = 58) -> list[QPainterPath]:
    out = []
    for k in range(3):
        a = -135 + 120 * k
        p = QPainterPath(_pt(r, a))
        p.cubicTo(_pt(r * 0.5, a + 30), _pt(r * 0.5, a + 70), _pt(r, a + 100))
        out.append(p)
    return out


def _shield(s: float = 21, cx: float = 100, cy: float = 101) -> QPolygonF:
    pts = [(0, -1.08), (1, -0.75), (1, 0.15), (0, 1.15), (-1, 0.15), (-1, -0.75)]
    return QPolygonF([QPointF(cx + x * s, cy + y * s) for x, y in pts])


def _partial(path: QPainterPath, t: float, n: int = 48) -> QPainterPath:
    """path の頭から t（0〜1）までを折れ線で返す。"""
    out = QPainterPath(path.pointAtPercent(0))
    steps = max(1, int(n * t))
    for i in range(1, steps + 1):
        out.lineTo(path.pointAtPercent(t * i / steps))
    return out


class BootOverlay(QWidget):
    """本体ウィンドウ全面に重ねる起動の演出。start() で動き出し、終わると自分を消して finished を出す。"""

    finished = Signal()

    def __init__(self, parent: QWidget, version: str):
        super().__init__(parent)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.version = version
        self._steps: list[tuple[str, str]] = [
            ("CORE", "OK"), ("VISION ENGINE", "OK"), ("MATCH INDEX", "…"), ("DEFENSE GRID", "ONLINE"),
        ]
        self._clock = QElapsedTimer()
        self._started = False
        self._offset = 0.0  # 飛ばしたときに進める分
        self._rng = random.Random()
        self._seam_paths = _seams()

        self._word = "AEGIS"
        self._word_font = QFont("Bahnschrift")
        self._word_font.setPixelSize(56)
        self._word_font.setWeight(QFont.Weight.DemiBold)
        self._word_font.setStretch(QFont.Stretch.SemiCondensed)
        self._sub_font = QFont("Bahnschrift")
        self._sub_font.setPixelSize(13)
        self._sub_font.setStretch(QFont.Stretch.SemiCondensed)
        self._sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 5.0)
        self._mono = QFont("Consolas")
        self._mono.setPixelSize(12)
        self._mono.setStyleHint(QFont.StyleHint.Monospace)

        self._tick = QTimer(self)
        self._tick.setInterval(16)
        self._tick.timeout.connect(self._on_tick)

        parent.installEventFilter(self)
        self.setGeometry(parent.rect())
        self.raise_()

    # ------------------------------------------------------------------ 外から
    def set_match_count(self, n: int) -> None:
        self._steps[2] = ("MATCH INDEX", f"{n} LOADED")

    def start(self) -> None:
        """時計を動かす（本体が画面に出てから呼ぶと、演出が途中で止まらない）。"""
        self.setFocus()
        self._clock.start()
        self._started = True
        self._tick.start()

    # ------------------------------------------------------------------ 進行
    def eventFilter(self, obj, e):  # noqa: N802
        if obj is self.parent() and e.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def _ms(self) -> float:
        if not self._started:
            return 0.0
        return float(self._clock.elapsed()) + self._offset

    def _on_tick(self) -> None:
        self.update()
        if self._ms() >= TOTAL_MS + EXIT_MS:
            self._tick.stop()
            self.parent().removeEventFilter(self)
            self.hide()
            self.finished.emit()
            self.deleteLater()

    def _skip(self) -> None:
        ms = self._ms()
        if self._started and ms < TOTAL_MS:
            self._offset += TOTAL_MS - ms

    def mousePressEvent(self, e):  # noqa: N802
        self._skip()

    def keyPressEvent(self, e):  # noqa: N802
        self._skip()

    # ------------------------------------------------------------------ 配置
    def _scale(self) -> float:
        """マーク（200×200）の縮尺。ウィンドウの高さに合わせる（960 で 1.4 倍）。"""
        return min(max(self.height() / 960 * 1.4, 0.9), 1.9)

    def _mark_c(self) -> QPointF:
        return QPointF(self.width() / 2, self.height() / 2 - 60 * self._scale())

    # ------------------------------------------------------------------ 描画
    def paintEvent(self, _e):  # noqa: N802
        ms = self._ms()
        ex = _span(ms, TOTAL_MS, EXIT_MS)  # 開いていく割合
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)

        if ex > 0:
            # マークの中心から円く穴を開け、下の一覧を見せる
            mc = self._mark_c()
            far = max(math.hypot(mc.x() - x, mc.y() - y)
                      for x in (0, self.width()) for y in (0, self.height()))
            r = _ease_in_out(ex) * (far + 40)
            clip = QPainterPath()
            clip.addRect(QRectF(self.rect()))
            hole = QPainterPath()
            hole.addEllipse(mc, r, r)
            p.setClipPath(clip.subtracted(hole))
            p.fillRect(self.rect(), _c(BG))
            p.setOpacity(1 - _ease_out(ex * 1.4))
            self._paint_frame(p, ms, with_bg=False)
            self._paint_status(p, ms)
            p.setOpacity(1.0)
            p.setClipping(False)
            # 穴の縁の光
            p.setPen(QPen(_c(SIG, 0.9 * (1 - ex)), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(mc, r, r)
            # マークと文字は手前に膨らみながら消える
            p.setOpacity(1 - _ease_out(ex * 1.8))
            p.save()
            p.translate(mc)
            z = 1 + 0.5 * _ease_in_out(ex)
            p.scale(z, z)
            p.translate(-mc)
            self._paint_mark(p, ms)
            self._paint_word(p, ms)
            p.restore()
        else:
            self._paint_frame(p, ms)
            self._paint_mark(p, ms)
            self._paint_word(p, ms)
            self._paint_status(p, ms)
        p.end()

    def _paint_frame(self, p: QPainter, ms: float, with_bg: bool = True) -> None:
        w, h = self.width(), self.height()
        mc = self._mark_c()
        if with_bg:
            p.fillRect(self.rect(), _c(BG))

        # 点の格子（中心から外へ広がって出る）
        a = _span(ms, 0, 600)
        if a > 0:
            far = math.hypot(w, h) / 2 + 100
            reach = _ease_out(a) * far
            for y in range(24, h - 12, 24):
                for x in range(24, w - 12, 24):
                    d = math.hypot(x - mc.x(), y - mc.y())
                    if d < reach:
                        k = 0.14 * (1 - d / (far + 80))
                        p.setPen(QPen(_c(STEEL, k), 1.3))
                        p.drawPoint(QPointF(x, y))

        # マーク背後の淡い光
        glow = QRadialGradient(mc, 260)
        glow.setColorAt(0, _c(SIG, 0.10 * _ease_out(_span(ms, 1150, 500))))
        glow.setColorAt(1, _c(SIG, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow)
        p.drawRect(QRectF(0, 0, w, h))

        # 四隅の照準枠
        k = _ease_out(_span(ms, 0, 450))
        if k > 0:
            m, L = 22 + (1 - k) * 24, 30
            p.setPen(QPen(_c(SIG, 0.75 * k), 1.8))
            for sx, sy in ((1, 1), (-1, 1), (1, -1), (-1, -1)):
                cx = m if sx > 0 else w - m
                cy = m if sy > 0 else h - m
                p.drawLine(QPointF(cx, cy), QPointF(cx + sx * L, cy))
                p.drawLine(QPointF(cx, cy), QPointF(cx, cy + sy * L))

        # 走査線（上から下へ一度だけ通る）
        s = _span(ms, 150, 1100)
        if 0 < s < 1:
            y = _ease_out(s) * h
            p.setPen(QPen(_c(SIG, 0.22 * (1 - s)), 1))
            p.drawLine(QPointF(18, y), QPointF(w - 18, y))

    def _paint_mark(self, p: QPainter, ms: float) -> None:
        p.save()
        p.translate(self._mark_c())
        p.scale(self._scale(), self._scale())
        p.translate(-100, -100)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # レーダーの掃引（外輪が組み上がる間に一周）
        sw = _span(ms, 200, 1050)
        if 0 < sw < 1:
            ang = 90 - sw * 360
            g = QConicalGradient(QPointF(100, 100), ang)
            g.setColorAt(0.0, _c(SIG, 0.28 * (1 - sw * 0.6)))
            g.setColorAt(0.18, _c(SIG, 0.0))
            g.setColorAt(1.0, _c(SIG, 0.0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(g)
            p.drawEllipse(QPointF(100, 100), 92, 92)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_c(SIG, 0.7), 1.2))
            a = math.radians(-ang)
            p.drawLine(QPointF(100, 100), QPointF(100 + 92 * math.cos(a), 100 + 92 * math.sin(a)))

        # 外の分節リング: 10 片を時計回りに一片ずつ点ける
        seg_gap = math.degrees(10 / 84)
        seg_len = 36 - seg_gap
        ring = QRectF(16, 16, 168, 168)
        for i in range(10):
            k = _span(ms, 200 + i * 75, 160)
            if k <= 0:
                continue
            flash = 1 - _span(ms, 200 + i * 75 + 160, 260)
            col = QColor(_c(GUN)).lighter(100 + int(160 * flash)) if flash > 0 else _c(GUN)
            p.setPen(QPen(col, 6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            start = -(i * 36)  # Qt の角度は反時計回り。SVG と同じく 3 時から時計回り
            p.drawArc(ring, int(start * 16), int(-seg_len * k * 16))

        # 内の輪: 12 時から一筆で回す
        k = _ease_out(_span(ms, 550, 600))
        if k > 0:
            p.setPen(QPen(_c(STEEL), 7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap))
            p.drawArc(QRectF(42, 42, 116, 116), 90 * 16, int(-360 * k * 16))

        # ボールの縫い目
        for i, path in enumerate(self._seam_paths):
            k = _ease_out(_span(ms, 850 + i * 90, 380))
            if k > 0:
                p.setPen(QPen(_c(STEEL), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawPath(_partial(path, k))

        # 十字の目盛り: 外から滑り込む
        k = _ease_out(_span(ms, 1100, 300))
        if k > 0:
            off = (1 - k) * 26
            p.setPen(QPen(_c(SIG, k), 5))
            p.drawLine(QPointF(100, 4 - off), QPointF(100, 22 - off))
            p.drawLine(QPointF(100, 178 + off), QPointF(100, 196 + off))
            p.drawLine(QPointF(4 - off, 100), QPointF(22 - off, 100))
            p.drawLine(QPointF(178 + off, 100), QPointF(196 + off, 100))

        # 盾: 光って着地する
        k = _span(ms, 1250, 280)
        if k > 0:
            e = _ease_out(k)
            p.save()
            p.translate(100, 101)
            sc = 1.6 - 0.6 * e
            p.scale(sc, sc)
            p.translate(-100, -101)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_c(SIG, e))
            p.drawPolygon(_shield())
            p.restore()
            # 着地の波紋
            r = _span(ms, 1450, 500)
            if 0 < r < 1:
                p.save()
                p.translate(100, 101)
                p.scale(1 + r * 1.6, 1 + r * 1.6)
                p.translate(-100, -101)
                p.setPen(QPen(_c(SIG, 0.6 * (1 - r)), 1.6 / (1 + r * 1.6)))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.drawPolygon(_shield())
                p.restore()
        p.restore()

    def _paint_word(self, p: QPainter, ms: float) -> None:
        mc = self._mark_c()
        s = self._scale()
        self._word_font.setPixelSize(round(46 * s))
        self._sub_font.setPixelSize(round(10 * s))
        self._sub_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 3.6 * s)
        # AEGIS: 一文字ずつ乱れた字から確定していく
        fm = QFontMetricsF(self._word_font)
        spacing = 16.0 * s
        widths = [fm.horizontalAdvance(ch) for ch in self._word]
        total = sum(widths) + spacing * (len(widths) - 1)
        x = mc.x() - total / 2
        base = mc.y() + 150 * s
        p.setFont(self._word_font)
        for i, ch in enumerate(self._word):
            t0 = 1350 + i * 70
            lock = t0 + 260
            if ms >= t0:
                if ms >= lock:
                    flash = 1 - _span(ms, lock, 300)
                    col = QColor(_c(STEEL)) if flash <= 0 else _mix(SIG, STEEL, 1 - flash)
                    glyph = ch
                else:
                    col = _c(SIG, 0.85)
                    glyph = self._rng.choice(_GLYPHS)
                p.setPen(col)
                cw = fm.horizontalAdvance(glyph)
                p.drawText(QPointF(x + (widths[i] - cw) / 2, base), glyph)
            x += widths[i] + spacing

        # 副題: 打ち出す
        sub = "DEFENSE ANALYSIS SYSTEM"
        k = _span(ms, 1800, 450)
        if k > 0:
            n = int(len(sub) * k)
            p.setFont(self._sub_font)
            sfm = QFontMetricsF(self._sub_font)
            sw = sfm.horizontalAdvance(sub) - 3.6 * s
            sx = mc.x() - sw / 2
            sy = base + 26 * s
            p.setPen(_c(DIM))
            p.drawText(QPointF(sx, sy), sub[:n])
            if k < 1:
                cx = sx + sfm.horizontalAdvance(sub[:n])
                p.fillRect(QRectF(cx + 2, sy - 9 * s, 5 * s, 10 * s), _c(SIG, 0.9))

    def _paint_status(self, p: QPainter, ms: float) -> None:
        if not self._started:
            return
        w, h = self.width(), self.height()
        p.setFont(self._mono)
        fm = QFontMetricsF(self._mono)
        left, right_x = 40.0, w - 40.0
        y_bar = h - 64
        # 起動の進み（左）: 段ごとに 1 行ずつ出して、最新の 2 行だけ見せる
        times = (150, 600, 1050, 1500)
        shown = [i for i, t in enumerate(times) if ms >= t][-2:]
        for row, i in enumerate(shown):
            name, result = self._steps[i]
            done = ms >= times[i] + 280
            last = row == len(shown) - 1
            y = y_bar - 14 - (len(shown) - 1 - row) * 17
            text = f"> {name} " + "." * (22 - len(name)) + " "
            p.setPen(_c(DIM, 0.9 if last else 0.5))
            p.drawText(QPointF(left, y), text)
            p.setPen(_c(SIG if done else DIM, 0.95 if last else 0.55))
            p.drawText(QPointF(left + fm.horizontalAdvance(text), y), result if done else "··")

        # 版と割合（右）
        prog = _ease_out(min(ms / (TOTAL_MS - 300), 1.0))
        right = f"v{self.version}   {int(prog * 100):3d}%"
        p.setPen(_c(DIM, 0.9))
        p.drawText(QPointF(right_x - fm.horizontalAdvance(right), y_bar - 14), right)

        # 進みの線
        bar = QRectF(left, y_bar, right_x - left, 2)
        p.fillRect(bar, _c(GUN, 0.7))
        p.fillRect(QRectF(bar.left(), bar.top(), bar.width() * prog, bar.height()), _c(SIG))
        if prog < 1:
            hx = bar.left() + bar.width() * prog
            p.fillRect(QRectF(hx - 1, y_bar - 3, 2, 8), _c(SIG))
