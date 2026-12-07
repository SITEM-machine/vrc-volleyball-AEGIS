"""チュートリアル画面。ページ送りで使い方を紹介する（中身は aegis/tutorial.py）。

各ページでは、実際の画面の絵を、アプリのウィンドウのままの見え方で 1 場面ずつゆっくり見せ、
押す場所はそっと枠で囲んで示す（拡大や切り抜きはしない。説明の動画ではなく、案内に見えるように）。
場面はゆっくり自動で進み、ページの最後の場面で止まる（繰り返さない）。急かさないため。
チュートリアルの中には別の画面へ移るボタンを置かない（移ると戻ってきにくいため）。
終えると（スキップしても）ホームへ戻り、「チュートリアル」ボタンを吹き出しで指して、もう一度見る場所を知らせる。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import settings
from .. import tutorial as content
from . import theme
from .components import Card, button, label


def _ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class ShotPlayer(QWidget):
    """1 ページ分の場面（Shot）を順に見せる。

    絵はアプリのウィンドウの枠に入れて、縮めるだけで拡大も切り抜きもしない。押す場所は、場面が落ち着いてから
    周りを少しだけ暗くして枠で囲み、ポインタをゆっくり寄せる。場面の切り替えはふわっと重ねる。
    最後の場面まで進んだら止まる。下の帯を押すとその場面へ、絵を押すと止める・続ける。
    """

    shotChanged = Signal(int)          # 今の場面の番号
    stateChanged = Signal()            # 止めた・続けた・最後まで進んだ

    BAR_H = 4
    TITLE_H = 30                       # ウィンドウの枠の上の帯
    FADE = 0.6                         # 秒: 場面の切り替えで重ねる長さ
    MARK_AT, MARK_LEN = 1.2, 1.2       # 秒: 場面の始まりから、押す場所を示し始めるまで・示し終えるまで

    def __init__(self):
        super().__init__()
        self.shots: list[content.Shot] = []
        self.index = 0
        self.paused = False
        self.ended = False             # 最後の場面を見せ終えた（もう自動では進まない）
        self._elapsed = 0.0            # 今の場面で流れた秒（止めているあいだは進まない）
        self._clock = 0.0              # 止めていても進む時計（動画のコマ送りと、枠のゆるい明滅に使う）
        self._prev: QPixmap | None = None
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
        self._prev = None
        self.paused = False
        self.go(0, fade=False)

    def go(self, i: int, fade: bool = True) -> None:
        if not self.shots:
            return
        self._prev = self._current_pixmap() if fade and self.shots and self._elapsed > 0 else None
        self.index = max(0, min(i, len(self.shots) - 1))
        self.ended = False
        self._elapsed = 0.0
        self._last = time.monotonic()
        self.shotChanged.emit(self.index)
        self.stateChanged.emit()
        self.update()

    def replay(self) -> None:
        self.paused = False
        self.go(0)

    def set_paused(self, on: bool) -> None:
        self.paused = on
        self._last = time.monotonic()
        self.stateChanged.emit()
        self.update()

    def toggle(self) -> None:
        if self.ended:
            self.replay()
        else:
            self.set_paused(not self.paused)

    def showEvent(self, e):
        self._last = time.monotonic()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def duration(self, shot: content.Shot) -> float:
        """場面を見せる秒。ゆっくり読み切れる長さにし、動画は少なくとも 1 周流す。"""
        read = max(7.0, 3.5 + len(shot.caption) * 0.12)
        if shot.clip:
            return max(read, len(content.frames(shot)) / content.CLIP_FPS)
        return read

    def _tick(self) -> None:
        now = time.monotonic()
        dt = now - self._last
        self._last = now
        self._clock += dt
        if not self.paused and not self.ended and self.shots:
            self._elapsed += dt
            if self._elapsed >= self.duration(self.shots[self.index]):
                if self.index + 1 < len(self.shots):
                    self.go(self.index + 1)
                else:  # 最後の場面で止まる
                    self._elapsed = self.duration(self.shots[self.index])
                    self.ended = True
                    self.stateChanged.emit()
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.shots:
            return
        if e.position().y() >= self.height() - self.BAR_H - 14:  # 下の帯: その場面へ
            seg = self.width() / len(self.shots)
            self.go(int(e.position().x() // seg))
        else:
            self.toggle()

    # ------------------------------------------------------------------ 描く
    def _pixmap(self, path) -> QPixmap:
        key = str(path)
        pm = self._cache.get(key)
        if pm is None:
            pm = QPixmap(key)
            self._cache[key] = pm
        return pm

    def _current_pixmap(self) -> QPixmap | None:
        if not self.shots:
            return None
        shot = self.shots[self.index]
        files = content.frames(shot)
        if not files:
            return None
        if shot.clip:
            return self._pixmap(files[int(self._clock * content.CLIP_FPS) % len(files)])
        return self._pixmap(files[0])

    def paintEvent(self, _e):
        pa = QPainter(self)
        pa.setRenderHint(QPainter.RenderHint.Antialiasing)
        pa.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if not self.shots:
            return
        shot = self.shots[self.index]
        pm = self._current_pixmap()
        area = QRectF(0, 0, self.width(), self.height() - self.BAR_H - 12)

        # 場面ごとの進み具合（下の細い帯）
        n = len(self.shots)
        if n > 1:
            gap = 6.0
            seg = (self.width() - gap * (n - 1)) / n
            dur = self.duration(shot)
            for i in range(n):
                r = QRectF(i * (seg + gap), self.height() - self.BAR_H, seg, self.BAR_H)
                pa.fillRect(r, QColor(theme.LINE))
                fill = 1.0 if i < self.index else (min(1.0, self._elapsed / dur) if i == self.index else 0.0)
                if fill > 0:
                    pa.fillRect(QRectF(r.x(), r.y(), r.width() * fill, r.height()), QColor(theme.ACCENT))

        if pm is None or pm.isNull():
            pa.setPen(QColor(theme.SUB))
            pa.drawText(area, Qt.AlignmentFlag.AlignCenter, "（画像がありません）")
            return
        iw, ih = pm.width(), pm.height()
        # ウィンドウの枠（上の帯 + 絵）が収まる大きさ
        s = min(area.width() / iw, (area.height() - self.TITLE_H) / ih)
        dw, dh = iw * s, ih * s
        win = QRectF(area.x() + (area.width() - dw) / 2, area.y() + (area.height() - dh - self.TITLE_H) / 2,
                     dw, dh + self.TITLE_H)
        dest = QRectF(win.x(), win.y() + self.TITLE_H, dw, dh)
        self._draw_window(pa, win)

        clip = QPainterPath()
        clip.addRoundedRect(dest.adjusted(0, -1, 0, 0), 8, 8)
        pa.save()
        pa.setClipPath(clip)
        pa.setClipRect(dest, Qt.ClipOperation.IntersectClip)
        fade = _ease(self._elapsed / self.FADE) if self._prev is not None else 1.0
        if fade < 1.0 and self._prev is not None and not self._prev.isNull():
            pa.drawPixmap(dest, self._prev, QRectF(0, 0, self._prev.width(), self._prev.height()))
            pa.setOpacity(fade)
        pa.drawPixmap(dest, pm, QRectF(0, 0, iw, ih))
        pa.setOpacity(1.0)

        target = content.target_rect(shot)
        if target is not None:
            box = QRectF(dest.x() + target[0] * dw, dest.y() + target[1] * dh,
                         target[2] * dw, target[3] * dh).adjusted(-5, -5, 5, 5)
            k = _ease((self._elapsed - self.MARK_AT) / self.MARK_LEN)
            if k > 0:
                # 周りを少しだけ暗くして、示す場所を残す
                shade = QPainterPath()
                shade.addRect(dest)
                hole = QPainterPath()
                hole.addRoundedRect(box, 10, 10)
                pa.fillPath(shade.subtracted(hole), QColor(20, 24, 36, int(70 * k)))
                # ゆるく明滅する枠
                glow = 0.75 + 0.25 * math.sin(self._clock * 2.0)
                pa.setOpacity(k * glow)
                pa.setPen(QPen(QColor(theme.ACCENT), 3))
                pa.setBrush(Qt.BrushStyle.NoBrush)
                pa.drawRoundedRect(box, 10, 10)
                pa.setOpacity(1.0)
                # ポインタは、示す場所の右下からそっと寄せる
                m = _ease((self._elapsed - self.MARK_AT - 0.4) / 1.4)
                if m > 0:
                    end = QPointF(box.center().x(), box.center().y())
                    start = end + QPointF(70, 50)
                    self._draw_pointer(pa, start + (end - start) * m, m)
        pa.restore()
        if self.paused:
            self._draw_paused(pa, dest)

    def _draw_window(self, pa: QPainter, win: QRectF) -> None:
        """アプリのウィンドウの見え方（影・上の帯・タイトル・右上のボタン）。"""
        for i, a in ((10, 10), (6, 14), (3, 18)):
            pa.setPen(Qt.PenStyle.NoPen)
            pa.setBrush(QColor(20, 24, 36, a))
            pa.drawRoundedRect(win.adjusted(-i, -i + 4, i, i + 4), 10 + i, 10 + i)
        pa.setBrush(QColor("white"))
        pa.setPen(QPen(QColor(theme.LINE), 1))
        pa.drawRoundedRect(win, 8, 8)
        bar = QRectF(win.x(), win.y(), win.width(), self.TITLE_H)
        f = QFont(self.font())
        f.setPixelSize(12)
        pa.setFont(f)
        pa.setPen(QColor(theme.TEXT))
        pa.drawText(bar.adjusted(14, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "AEGIS")
        # 右上の — □ ×（Windows のウィンドウの見え方）
        pa.setPen(QPen(QColor(theme.SUB), 1.2))
        cy = bar.center().y()
        x = bar.right() - 22
        pa.drawLine(QPointF(x - 5, cy - 5), QPointF(x + 5, cy + 5))
        pa.drawLine(QPointF(x - 5, cy + 5), QPointF(x + 5, cy - 5))
        x -= 44
        pa.drawRect(QRectF(x - 5, cy - 5, 10, 10))
        x -= 44
        pa.drawLine(QPointF(x - 5, cy), QPointF(x + 5, cy))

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
        pa.setBrush(QColor(20, 24, 36, 120))
        pa.drawEllipse(c, 32, 32)
        pa.setBrush(QColor("white"))
        pa.drawRect(QRectF(c.x() - 11, c.y() - 12, 7, 24))
        pa.drawRect(QRectF(c.x() + 4, c.y() - 12, 7, 24))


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
        self.player.stateChanged.connect(self._state_changed)
        cl.addWidget(self.player, 1)

        cap = QHBoxLayout()
        cap.setSpacing(8)
        self.prev_shot = button("‹", "ghost", lambda: self.player.go(self.player.index - 1), "前の場面")
        self.pause = button("⏸", "ghost", self.player.toggle, "一時停止 / 再開（スペース）")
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

    def _state_changed(self) -> None:
        p = self.player
        self.pause.setText("↺" if p.ended else ("▶" if p.paused else "⏸"))
        self.pause.setToolTip("はじめからもう一度" if p.ended else "一時停止 / 再開（スペース）")
        self.prev_shot.setEnabled(p.index > 0)
        self.next_shot.setEnabled(p.index < len(p.shots) - 1)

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
            self.player.toggle()
        elif e.key() == Qt.Key.Key_Escape:
            self._finish()
        else:
            super().keyPressEvent(e)
