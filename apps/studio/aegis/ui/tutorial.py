"""チュートリアル画面。ページ送りで使い方を紹介する（中身は aegis/tutorial.py）。

各ページでは、実際の画面の絵を、アプリのウィンドウのままの見え方で 1 場面ずつゆっくり見せ、
押す場所はそっと枠で囲んで示す（拡大や切り抜きはしない。説明の動画ではなく、案内に見えるように）。
場面は自動では進めず、「次へ」で 1 つずつ進む（その人のペースで読めるように。自動で進むスライドは
読み終える前に変わって慌てさせるため）。動画の場面だけは、その場で繰り返し流れる。
チュートリアルの中には別の画面へ移るボタンを置かない（移ると戻ってきにくいため）。
最後まで見終えると、撮影の準備が済んでいなければ「撮影の準備」へ、済んでいればホームへ進む。
とばしたときはボタンの名前どおりホームへ戻る。どちらも、ホームに来たときに「使い方」ボタンを吹き出しで指して、
もう一度見る場所を知らせる。
"""
from __future__ import annotations

import math
import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from .. import obs, settings
from .. import tutorial as content
from . import icons, theme
from .components import Card, button, label


def _ease(x: float) -> float:
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


class ShotPlayer(QWidget):
    """1 ページ分の場面（Shot）のうち、今の 1 つを見せる。進めるのは TutorialPage の「次へ」。

    絵はアプリのウィンドウの枠に入れて、縮めるだけで拡大も切り抜きもしない。押す場所は、場面が落ち着いてから
    周りを少しだけ暗くして枠で囲み、ポインタをそっと寄せる。場面の切り替えはふわっと重ねる。
    下の帯で、ページの中のどの場面かが分かる。帯を押すとその場面へ移る。
    """

    shotChanged = Signal(int)          # 今の場面の番号

    BAR_H = 4
    TITLE_H = 30                       # ウィンドウの枠の上の帯
    FADE = 0.45                        # 秒: 場面の切り替えで重ねる長さ
    MARK_AT, MARK_LEN = 0.6, 0.9       # 秒: 場面の始まりから、押す場所を示し始めるまで・示し終えるまで

    def __init__(self):
        super().__init__()
        self.shots: list[content.Shot] = []
        self.index = 0
        self._elapsed = 0.0            # 今の場面を出してからの秒（示し方の動きに使う）
        self._clock = 0.0              # 動画のコマ送りと、枠のゆるい明滅に使う時計
        self._prev: QPixmap | None = None
        self._last = time.monotonic()
        self._cache: dict[str, QPixmap] = {}
        self.setMinimumHeight(360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_shots(self, shots, index: int = 0) -> None:
        self.shots = list(shots)
        self._prev = None
        self._show(index, fade=False)

    def go(self, i: int) -> None:
        self._show(i, fade=True)

    def _show(self, i: int, fade: bool) -> None:
        if not self.shots:
            return
        self._prev = self._current_pixmap() if fade else None
        self.index = max(0, min(i, len(self.shots) - 1))
        self._elapsed = 0.0
        self._last = time.monotonic()
        self.shotChanged.emit(self.index)
        self.update()

    def showEvent(self, e):
        self._last = time.monotonic()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def _tick(self) -> None:
        now = time.monotonic()
        dt = now - self._last
        self._last = now
        self._clock += dt
        self._elapsed += dt
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or len(self.shots) < 2:
            return
        if e.position().y() >= self.height() - self.BAR_H - 14:  # 下の帯: その場面へ
            seg = self.width() / len(self.shots)
            self.go(int(e.position().x() // seg))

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
            for i in range(n):
                r = QRectF(i * (seg + gap), self.height() - self.BAR_H, seg, self.BAR_H)
                pa.fillRect(r, QColor(theme.ACCENT if i <= self.index else theme.LINE))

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


class TutorialPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.index = 0
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 22, 36, 22)
        head = QHBoxLayout()
        head.addWidget(label("使い方", "title"))
        head.addStretch()
        self.skip = button("とばしてホームへ", "ghost", self._skip, tip="使い方は、ホームの「使い方」からいつでも見られます")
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
        self.icon.setFixedSize(34, 34)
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
        cl.addWidget(self.player, 1)

        self.caption = label("", wrap=True)
        self.caption.setStyleSheet(f"font-size: 16px; font-weight: 700; color: {theme.TEXT};")
        self.caption.setMinimumHeight(48)
        cl.addWidget(self.caption)

        # 丸（いまのページ）は、左右のボタンの有無や長さに関係なく常にまん中に置く。
        # 1 ページ目で「戻る」を隠すと丸が左へずれて見えていたため、左右を同じ幅の列にし、隠しても場所は残す
        nav = QGridLayout()
        nav.setContentsMargins(0, 0, 0, 0)
        self.back = button("戻る", None, self._back, icon="arrow-left")
        keep = self.back.sizePolicy()
        keep.setRetainSizeWhenHidden(True)
        self.back.setSizePolicy(keep)
        nav.addWidget(self.back, 0, 0, Qt.AlignmentFlag.AlignLeft)
        self.dots = label("")
        nav.addWidget(self.dots, 0, 1, Qt.AlignmentFlag.AlignCenter)
        self.next = button("次へ", "primary", self._next, icon="arrow-right", icon_right=True)
        nav.addWidget(self.next, 0, 2, Qt.AlignmentFlag.AlignRight)
        nav.setColumnStretch(0, 1)
        nav.setColumnStretch(2, 1)
        cl.addLayout(nav)

        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(card, 1)
        row.addStretch()
        root.addLayout(row, 1)

    def start(self) -> None:
        self._go(0)

    def _go(self, i: int, shot: int = 0) -> None:
        pages = content.PAGES
        self.index = max(0, min(i, len(pages) - 1))
        p = pages[self.index]
        self.icon.setPixmap(icons.pixmap(p.icon, theme.ACCENT, 30))
        self.title.setText(p.title)
        self.body.setText(p.body)
        self.step.setText(f"{self.index + 1} / {len(pages)}")
        self.dots.setText("&nbsp;&nbsp;&nbsp;".join(
            icons.img_tag("circle", theme.ACCENT if j == self.index else theme.LINE, 10)
            for j in range(len(pages))))
        self.player.set_shots(p.shots, shot if shot >= 0 else len(p.shots) - 1)

    def _shot_changed(self, i: int) -> None:
        shots = self.player.shots
        if shots:
            n = f'<span style="color:{theme.SUB}; font-weight:400;">{i + 1}/{len(shots)}　</span>' if len(shots) > 1 else ""
            self.caption.setText(n + shots[i].caption)
        first = self.index == 0 and i == 0
        last = self.index == len(content.PAGES) - 1 and i >= len(shots) - 1
        self.back.setVisible(not first)
        self.next.setText(self._finish_text() if last else "次へ")

    def _next(self) -> None:
        """今のページに次の場面があればそこへ、無ければ次のページへ。最後まで来たら終える。"""
        if self.player.index < len(self.player.shots) - 1:
            self.player.go(self.player.index + 1)
        elif self.index < len(content.PAGES) - 1:
            self._go(self.index + 1)
        else:
            self._finish()

    def _back(self) -> None:
        if self.player.index > 0:
            self.player.go(self.player.index - 1)
        elif self.index > 0:
            self._go(self.index - 1, shot=-1)

    @staticmethod
    def _finish_text() -> str:
        return "撮影の準備へ進む" if obs.readiness().remaining else "ホームへ進む"

    def _finish(self) -> None:
        """最後まで見終えた。撮影の準備が済んでいなければその画面へ、済んでいればホームへ進む。"""
        settings.set_flag(content.SEEN_FLAG, True)
        self.win.finish_tutorial()

    def _skip(self) -> None:
        """とばす。ボタンの名前どおりホームへ戻り、もう一度見る場所（「使い方」ボタン）を指して知らせる。"""
        settings.set_flag(content.SEEN_FLAG, True)
        self.win.show_home()
        self.win.home.show_tutorial_hint()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Right, Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self._next()
        elif e.key() == Qt.Key.Key_Left:
            self._back()
        elif e.key() == Qt.Key.Key_Escape:
            self._skip()
        else:
            super().keyPressEvent(e)
