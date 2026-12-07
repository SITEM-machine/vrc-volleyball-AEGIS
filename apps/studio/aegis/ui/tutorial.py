"""チュートリアル画面。ページ送りで使い方を紹介する（中身は aegis/tutorial.py）。

各ページでは、実際の画面の絵を動画のように順に流し、押す場所を枠と矢印で示す。
チュートリアルの中には別の画面へ移るボタンを置かない（移ると戻ってきにくいため）。
終えると（スキップしても）ホームへ戻り、「チュートリアル」ボタンを吹き出しで指して、もう一度見る場所を知らせる。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import settings
from .. import tutorial as content
from . import theme
from .components import Card, button, label


def _ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class ShotPlayer(QWidget):
    """1 ページ分の場面（Shot）を順に流す。押す場所は周りを暗くし、枠を脈打たせ、矢印を寄せて示す。

    場面ごとに上の帯が進み、帯を押すとその場面へ、絵を押すと一時停止・再開する。最後の場面のあとは最初へ戻る。
    """

    shotChanged = Signal(int)          # 今の場面の番号
    pausedChanged = Signal(bool)

    BAR_H = 4
    ZOOM_AT, ZOOM_MS = 0.35, 0.9       # 秒: 場面の始まりから寄り始めるまで・寄るのにかける時間
    MIN_VIEW = 0.7                     # 寄っても、絵の幅のこの割合までは見せる（周りの様子も分かるように）

    def __init__(self):
        super().__init__()
        self.shots: list[content.Shot] = []
        self.index = 0
        self.paused = False
        self._elapsed = 0.0            # 今の場面で流れた秒（止めているあいだは進まない）
        self._last = time.monotonic()
        self._cache: dict[str, QPixmap] = {}
        self.setMinimumHeight(360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ 操作
    def set_shots(self, shots) -> None:
        self.shots = list(shots)
        self.set_paused(False)
        self.go(0)

    def go(self, i: int) -> None:
        if not self.shots:
            return
        self.index = i % len(self.shots)
        self._elapsed = 0.0
        self._last = time.monotonic()
        self.shotChanged.emit(self.index)
        self.update()

    def set_paused(self, on: bool) -> None:
        self.paused = on
        self._last = time.monotonic()
        self.pausedChanged.emit(on)
        self.update()

    def showEvent(self, e):
        self._last = time.monotonic()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def duration(self, shot: content.Shot) -> float:
        """場面を見せる秒。説明を読み切れる長さにし、動画は少なくとも 1 周流す。"""
        read = max(4.5, 1.6 + len(shot.caption) * 0.085)
        if shot.clip:
            n = len(content.frames(shot))
            return max(read, n / content.CLIP_FPS)
        return read

    def _tick(self) -> None:
        now = time.monotonic()
        if not self.paused and self.shots:
            self._elapsed += now - self._last
            if self._elapsed >= self.duration(self.shots[self.index]):
                self.go(self.index + 1)
        self._last = now
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.shots:
            return
        if e.position().y() <= self.BAR_H + 14:  # 上の帯: その場面へ
            seg = self.width() / len(self.shots)
            self.go(int(e.position().x() // seg))
        else:
            self.set_paused(not self.paused)

    # ------------------------------------------------------------------ 描く
    def _pixmap(self, path) -> QPixmap:
        key = str(path)
        pm = self._cache.get(key)
        if pm is None:
            pm = QPixmap(key)
            self._cache[key] = pm
        return pm

    def _current_pixmap(self) -> QPixmap | None:
        shot = self.shots[self.index]
        files = content.frames(shot)
        if not files:
            return None
        if shot.clip:
            return self._pixmap(files[int(self._elapsed * content.CLIP_FPS) % len(files)])
        return self._pixmap(files[0])

    def _view(self, target, w: float, h: float) -> QRectF:
        """絵のどこを見せるか（絵の座標）。押す場所があれば、そこへゆっくり寄る。"""
        full = QRectF(0, 0, w, h)
        if target is None:
            return full
        tx, ty, tw, th = target[0] * w, target[1] * h, target[2] * w, target[3] * h
        need = tw * 1.15
        if th < h * 0.6:  # 背の高い場所（画面の半分など）は、上下が少し切れても寄る
            need = max(need, th * 1.6 * w / h)
        vw = min(w, max(w * self.MIN_VIEW, need))
        vh = vw * h / w
        cx = min(max(tx + tw / 2, vw / 2), w - vw / 2)
        cy = min(max(ty + th / 2, vh / 2), h - vh / 2)
        k = _ease((self._elapsed - self.ZOOM_AT) / self.ZOOM_MS)
        return QRectF(
            full.x() + (cx - vw / 2 - full.x()) * k, full.y() + (cy - vh / 2 - full.y()) * k,
            w + (vw - w) * k, h + (vh - h) * k,
        )

    def paintEvent(self, _e):
        pa = QPainter(self)
        pa.setRenderHint(QPainter.RenderHint.Antialiasing)
        pa.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        area = QRectF(0, self.BAR_H + 10, self.width(), self.height() - self.BAR_H - 10)
        if not self.shots:
            return
        shot = self.shots[self.index]
        pm = self._current_pixmap()

        # 場面ごとの進み具合の帯
        n = len(self.shots)
        gap = 6.0
        seg = (self.width() - gap * (n - 1)) / n
        dur = self.duration(shot)
        for i in range(n):
            r = QRectF(i * (seg + gap), 0, seg, self.BAR_H)
            pa.fillRect(r, QColor(theme.LINE))
            fill = 1.0 if i < self.index else (min(1.0, self._elapsed / dur) if i == self.index else 0.0)
            if fill > 0:
                pa.fillRect(QRectF(r.x(), r.y(), r.width() * fill, r.height()), QColor(theme.ACCENT))

        if pm is None or pm.isNull():
            pa.setPen(QColor(theme.SUB))
            pa.drawText(area, Qt.AlignmentFlag.AlignCenter, "（画像がありません）")
            return
        dpr = pm.devicePixelRatio()
        iw, ih = pm.width() / dpr, pm.height() / dpr
        target = content.target_rect(shot)
        view = self._view(target, iw, ih)
        s = min(area.width() / view.width(), area.height() / view.height())
        dw, dh = view.width() * s, view.height() * s
        dest = QRectF(area.x() + (area.width() - dw) / 2, area.y() + (area.height() - dh) / 2, dw, dh)

        clip = QPainterPath()
        clip.addRoundedRect(dest, 12, 12)
        pa.save()
        pa.setClipPath(clip)
        pa.drawPixmap(dest, pm, QRectF(view.x() * dpr, view.y() * dpr, view.width() * dpr, view.height() * dpr))

        if target is not None:
            # 絵の座標 → 画面の座標
            def to_screen(x, y):
                return QPointF(dest.x() + (x - view.x()) * s, dest.y() + (y - view.y()) * s)
            tl = to_screen(target[0] * iw, target[1] * ih)
            br = to_screen((target[0] + target[2]) * iw, (target[1] + target[3]) * ih)
            box = QRectF(tl, br).adjusted(-6, -6, 6, 6)
            k = _ease((self._elapsed - self.ZOOM_AT) / self.ZOOM_MS)
            # 周りを暗くして、示す場所だけを明るく残す
            shade = QPainterPath()
            shade.addRect(dest)
            hole = QPainterPath()
            hole.addRoundedRect(box, 10, 10)
            pa.fillPath(shade.subtracted(hole), QColor(20, 24, 36, int(140 * k)))
            # 脈打つ枠
            pulse = 0.5 + 0.5 * math.sin(self._elapsed * 4.0)
            pen = QPen(QColor(theme.ACCENT), 3 + 2 * pulse)
            pa.setPen(pen)
            pa.setBrush(Qt.BrushStyle.NoBrush)
            if k > 0:
                pa.setOpacity(k)
                pa.drawRoundedRect(box.adjusted(-pulse * 4, -pulse * 4, pulse * 4, pulse * 4), 12, 12)
                pa.setOpacity(1.0)
            # 矢印のポインタを、画面の中ほどから示す場所へ寄せる
            m = _ease((self._elapsed - self.ZOOM_AT - 0.3) / 0.9)
            if m > 0:
                start = QPointF(dest.center().x(), dest.bottom() - 30)
                end = QPointF(box.center().x(), box.center().y())
                self._draw_pointer(pa, start + (end - start) * m, m)
        pa.restore()
        if self.paused:
            self._draw_paused(pa, dest)

    @staticmethod
    def _draw_pointer(pa: QPainter, p: QPointF, alpha: float) -> None:
        pts = [(0, 0), (0, 26), (7, 20), (12, 31), (17, 29), (12, 18), (21, 18)]
        poly = QPolygonF([QPointF(p.x() + x, p.y() + y) for x, y in pts])
        pa.setOpacity(alpha)
        pa.setPen(QPen(QColor("white"), 2.2))
        pa.setBrush(QColor(theme.TEXT))
        pa.drawPolygon(poly)
        pa.setOpacity(1.0)

    @staticmethod
    def _draw_paused(pa: QPainter, dest: QRectF) -> None:
        c = dest.center()
        pa.setPen(Qt.PenStyle.NoPen)
        pa.setBrush(QColor(20, 24, 36, 150))
        pa.drawEllipse(c, 36, 36)
        pa.setBrush(QColor("white"))
        pa.drawRect(QRectF(c.x() - 12, c.y() - 14, 8, 28))
        pa.drawRect(QRectF(c.x() + 4, c.y() - 14, 8, 28))


class TutorialPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.index = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 22, 36, 22)
        head = QHBoxLayout()
        head.addWidget(label("チュートリアル", "title"))
        head.addStretch()
        self.skip = button("スキップ", "ghost", self._finish, tip="ホームへ戻ります。チュートリアルはホームからいつでも見られます")
        head.addWidget(self.skip)
        root.addLayout(head)
        root.addSpacing(6)

        card = Card()
        card.setMaximumWidth(1180)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(36, 26, 36, 22)
        cl.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.icon = QLabel()
        self.icon.setStyleSheet("font-size: 30px;")
        top.addWidget(self.icon)
        self.title = label("", "h2")
        self.title.setStyleSheet("font-size: 22px;")
        top.addWidget(self.title, 1)
        self.step = label("", "sub")
        top.addWidget(self.step)
        cl.addLayout(top)
        self.body = label("", wrap=True)
        self.body.setTextFormat(Qt.TextFormat.RichText)
        self.body.setStyleSheet("font-size: 14px;")
        cl.addWidget(self.body)

        self.player = ShotPlayer()
        self.player.shotChanged.connect(self._shot_changed)
        self.player.pausedChanged.connect(self._paused_changed)
        cl.addWidget(self.player, 1)

        cap = QHBoxLayout()
        cap.setSpacing(8)
        self.prev_shot = button("‹", "ghost", lambda: self.player.go(self.player.index - 1), "前の場面")
        self.pause = button("⏸", "ghost", lambda: self.player.set_paused(not self.player.paused), "一時停止 / 再開（スペース）")
        self.next_shot = button("›", "ghost", lambda: self.player.go(self.player.index + 1), "次の場面")
        for b in (self.prev_shot, self.pause, self.next_shot):
            b.setStyleSheet("font-size: 18px; padding: 2px 10px;")
        self.caption = label("", wrap=True)
        self.caption.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {theme.TEXT};")
        self.caption.setMinimumHeight(48)
        cap.addWidget(self.prev_shot, 0, Qt.AlignmentFlag.AlignVCenter)
        cap.addWidget(self.pause, 0, Qt.AlignmentFlag.AlignVCenter)
        cap.addWidget(self.next_shot, 0, Qt.AlignmentFlag.AlignVCenter)
        cap.addSpacing(6)
        cap.addWidget(self.caption, 1)
        cl.addLayout(cap)

        nav = QHBoxLayout()
        self.back = button("← 戻る", None, lambda: self._go(self.index - 1))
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
        root.addLayout(row, 1)

    def start(self) -> None:
        self._go(0)

    def _go(self, i: int) -> None:
        pages = content.PAGES
        self.index = max(0, min(i, len(pages) - 1))
        p = pages[self.index]
        self.icon.setText(p.icon)
        self.title.setText(p.title)
        self.body.setText(p.body)
        self.step.setText(f"{self.index + 1} / {len(pages)}")
        self.player.set_shots(p.shots)
        many = len(p.shots) > 1
        for b in (self.prev_shot, self.next_shot):
            b.setVisible(many)
        self.back.setVisible(self.index > 0)
        self.dots.setText("  ".join(
            f'<span style="color:{theme.ACCENT if j == self.index else theme.LINE}; font-size:18px;">●</span>'
            for j in range(len(pages))))
        last = self.index == len(pages) - 1
        self.next.setText("ホームへ進む" if last else "次へ →")

    def _shot_changed(self, i: int) -> None:
        shots = self.player.shots
        if shots:
            n = f'<span style="color:{theme.SUB}; font-weight:400;">{i + 1}/{len(shots)}　</span>' if len(shots) > 1 else ""
            self.caption.setText(n + shots[i].caption)

    def _paused_changed(self, on: bool) -> None:
        self.pause.setText("▶" if on else "⏸")

    def _next(self) -> None:
        if self.index < len(content.PAGES) - 1:
            self._go(self.index + 1)
        else:
            self._finish()

    def _finish(self) -> None:
        """終える・スキップする。ホームへ戻り、もう一度見る場所（「チュートリアル」ボタン）を指して知らせる。"""
        settings.set_flag(content.SEEN_FLAG, True)
        self.player.set_paused(True)
        self.win.show_home()
        self.win.home.show_tutorial_hint()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Right:
            self._next()
        elif e.key() == Qt.Key.Key_Left:
            self._go(self.index - 1)
        elif e.key() == Qt.Key.Key_Space:
            self.player.set_paused(not self.player.paused)
        elif e.key() == Qt.Key.Key_Escape:
            self._finish()
        else:
            super().keyPressEvent(e)
