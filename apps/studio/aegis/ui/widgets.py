"""映像表示（検出の重ね描き付き）と作戦ボード。"""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from .. import court
from ..project import PLAYER_IDS

TEAM_COLOR = {"blue": QColor(80, 120, 255), "red": QColor(240, 70, 70)}
BALL_COLOR = QColor(255, 230, 40)


def team_of(pid: str) -> str:
    return pid.split("-")[0]


class VideoView(QWidget):
    """2 画面並列の元映像（左=見下ろし・右=横）。見下ろし側に検出を重ねる。"""

    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._img: QImage | None = None
        self.overlay: dict | None = None  # {"players": {pid: (x,y)}, "ball": (x,y)|None, "labels": {pid: str}}
        self.show_overlay = True
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumHeight(200)

    def set_image(self, img: QImage) -> None:
        self._img = img
        self._fit_height()
        self.update()

    def _fit_height(self) -> None:
        # 映像より縦に広げても上下が黒い帯になるだけなので、高さは映像の縦横比までにして
        # 余った縦の場所を下の部品に回す
        iw, ih = (self._img.width(), self._img.height()) if self._img is not None else (3840, 1080)
        h = max(self.minimumHeight(), int(self.width() * ih / iw) + 1)
        if self.maximumHeight() != h:
            self.setMaximumHeight(h)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_height()

    def _target(self) -> QRectF:
        if self._img is None:
            return QRectF(0, 0, self.width(), self.height())
        iw, ih = self._img.width(), self._img.height()
        s = min(self.width() / iw, self.height() / ih)
        w, h = iw * s, ih * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def mousePressEvent(self, e):
        self.clicked.emit()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(20, 20, 24))
        if self._img is None:
            p.setPen(QColor(160, 160, 160))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "映像を読み込み中…")
            return
        t = self._target()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawImage(t, self._img)
        if not (self.show_overlay and self.overlay):
            return
        # 見下ろし（左半分）の FHD 座標 → 表示座標
        sx = (t.width() / 2) / 1920.0
        sy = t.height() / 1080.0
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        f = QFont(self.font())
        f.setPointSizeF(max(7.0, 9.0 * t.width() / 1600))
        f.setBold(True)
        p.setFont(f)
        for pid, (x, y) in self.overlay.get("players", {}).items():
            c = TEAM_COLOR[team_of(pid)]
            cx, cy = t.left() + x * sx, t.top() + y * sy
            p.setPen(QPen(c, 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy), 34 * sx, 34 * sy)
            label = self.overlay.get("labels", {}).get(pid, pid)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QPointF(cx + 30 * sx, cy - 30 * sy), label)
        blk = self.overlay.get("block")
        if blk is not None:
            # 理想ブロック位置（クロスブロックの範囲）。守るチームの色の点線の枠
            c = TEAM_COLOR.get(blk.get("team") or "", QColor(255, 255, 255))
            (x0, y0), (x1, y1) = blk["zone"]
            rect = QRectF(QPointF(t.left() + min(x0, x1) * sx, t.top() + min(y0, y1) * sy),
                          QPointF(t.left() + max(x0, x1) * sx, t.top() + max(y0, y1) * sy))
            p.setBrush(Qt.BrushStyle.NoBrush)
            for pen in (QPen(QColor(255, 255, 255), 4), QPen(c, 2.5, Qt.PenStyle.DashLine)):
                p.setPen(pen)
                p.drawRect(rect)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QPointF(rect.right() + 4, rect.bottom()), "理想ブロック")
        digs = self.overlay.get("digs")
        if digs is not None:
            # 理想レシーブ位置（担当ごとに 1.5 マスの輪）
            c = TEAM_COLOR.get(digs.get("team") or "", QColor(255, 255, 255))
            rx, ry = 1.5 * court.MAS_X * sx, 1.5 * court.MAS_Y * sy
            for spot in digs["spots"]:
                x, y = spot["ideal"]
                pt = QPointF(t.left() + x * sx, t.top() + y * sy)
                for pen in (QPen(QColor(255, 255, 255), 3), QPen(c, 2, Qt.PenStyle.DashLine)):
                    p.setPen(pen)
                    p.drawEllipse(pt, rx, ry)
                name = spot.get("short", spot["name"])
                p.setPen(QColor(255, 255, 255))
                p.drawText(QPointF(pt.x() - p.fontMetrics().horizontalAdvance(name) / 2, pt.y() - ry - 3), name)
        ini = self.overlay.get("initial")
        if ini is not None:
            # 理想初期位置（トスの前）。細い実線の輪と枠に「初期」を添える
            c = TEAM_COLOR.get(ini.get("team") or "", QColor(255, 255, 255))
            rx, ry = 1.5 * court.MAS_X * sx, 1.5 * court.MAS_Y * sy
            p.setBrush(Qt.BrushStyle.NoBrush)
            (x0, y0), (x1, y1) = ini["zone"]
            rect = QRectF(QPointF(t.left() + min(x0, x1) * sx, t.top() + min(y0, y1) * sy),
                          QPointF(t.left() + max(x0, x1) * sx, t.top() + max(y0, y1) * sy))
            for pen in (QPen(QColor(255, 255, 255), 3), QPen(c, 1.5)):
                p.setPen(pen)
                p.drawRect(rect)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QPointF(rect.right() + 4, rect.bottom()), "初期 ブロック")
            for spot in ini["spots"]:
                x, y = spot["ideal"]
                pt = QPointF(t.left() + x * sx, t.top() + y * sy)
                for pen in (QPen(QColor(255, 255, 255), 3), QPen(c, 1.5)):
                    p.setPen(pen)
                    p.drawEllipse(pt, rx, ry)
                name = f"初期 {spot.get('short', spot['name'])}"
                p.setPen(QColor(255, 255, 255))
                p.drawText(QPointF(pt.x() - p.fontMetrics().horizontalAdvance(name) / 2, pt.y() - ry - 3), name)
        ball = self.overlay.get("ball")
        if ball is not None:
            p.setPen(QPen(BALL_COLOR, 2))
            p.drawEllipse(QPointF(t.left() + ball[0] * sx, t.top() + ball[1] * sy), 16 * sx, 16 * sy)


class TacticsBoard(QWidget):
    """コートを真上から見た作戦ボード。マス目・選手・ボールと 0.5 秒の軌跡。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.players: dict[str, tuple[float, float]] = {}
        self.labels: dict[str, str] = {}
        self.ball: tuple[float, float] | None = None
        self.trail: list[tuple[float, float]] = []
        self.play_mark: tuple[float, float, str] | None = None
        # プレーから次のプレー（または得点）までのボール軌道。
        # {"paths": [[(x, y), ...], ...], "team": "blue"|"red"|None, "from": str, "to": str}
        self.segment: dict | None = None
        # スパイクの理想ブロック位置（クロスブロックの範囲）。{"zone": ((x, y), (x, y)), "ideal": (x, y),
        #   "net": (x, y)|None, "net_in": bool|None, "actual": (x, y)|None, "team": 守るチーム, "reached": bool, "text": str}
        self.block: dict | None = None
        # スパイクの理想レシーブ位置（ディグ担当ごと）。{"team": 守るチーム, "side": 攻める側 -1/+1,
        #   "area": ((x, y), (x, y)), "spiker": (x, y), "lines": [str],
        #   "spots": [{"name", "ideal": (x, y), "actual": (x, y)|None, "reached", "lateral"}]}
        self.digs: dict | None = None
        # トスの前の理想初期位置。{"team": 守るチーム, "toss": (x, y), "lines": [str],
        #   "spots": dig.spot の形のリスト, "block": {"zone", "ideal", "actual", "reached", ...}}
        self.initial: dict | None = None
        self._block_label_h = 0.0
        self._digs_label_h = 0.0
        self.caption = ""
        self.setMinimumSize(320, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def heightForWidth(self, w: int) -> int:
        return int(w * 0.55)

    def _geom(self):
        # 表示範囲: u -24..24, v -3..21（マス）。コートの外にいる選手の名前も入るよう横に余裕を持たせる
        u0, u1, v0, v1 = -24.0, 24.0, -3.0, 21.0
        s = min(self.width() / (u1 - u0), self.height() / (v1 - v0))
        ox = (self.width() - (u1 - u0) * s) / 2 - u0 * s
        oy = (self.height() - (v1 - v0) * s) / 2 - v0 * s
        return s, ox, oy

    def _pt(self, px: float, py: float) -> QPointF:
        s, ox, oy = self._geom()
        u, v = court.to_court(px, py)
        return QPointF(ox + u * s, oy + v * s)

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(64, 190, 200))
        s, ox, oy = self._geom()
        court_rect = QRectF(ox - 18 * s, oy, 36 * s, 18 * s)
        p.fillRect(court_rect, QColor(230, 150, 60))
        # マス目
        p.setPen(QPen(QColor(200, 120, 40), 1))
        for i in range(-17, 18):
            x = ox + i * s
            p.drawLine(QPointF(x, oy), QPointF(x, oy + 18 * s))
        for j in range(1, 18):
            y = oy + j * s
            p.drawLine(QPointF(ox - 18 * s, y), QPointF(ox + 18 * s, y))
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.drawRect(court_rect)
        p.setPen(QPen(QColor(255, 255, 255), 3))
        p.drawLine(QPointF(ox, oy - 1.5 * s), QPointF(ox, oy + 19.5 * s))
        dash = QPen(QColor(255, 255, 255), 1.5, Qt.PenStyle.DashLine)
        p.setPen(dash)
        for u in (-6, 6):
            p.drawLine(QPointF(ox + u * s, oy - 1.5 * s), QPointF(ox + u * s, oy + 19.5 * s))

        if self.segment is not None:
            self._paint_segment(p, s)

        if self.digs is not None:
            self._paint_digs(p, s)

        if self.initial is not None:
            self._paint_initial(p, s)

        if self.block is not None:
            self._paint_block(p, s)

        # ボール軌跡
        if len(self.trail) >= 2:
            for i in range(1, len(self.trail)):
                a = int(60 + 195 * i / len(self.trail))
                p.setPen(QPen(QColor(255, 230, 40, a), max(1.5, s * 0.25)))
                p.drawLine(self._pt(*self.trail[i - 1]), self._pt(*self.trail[i]))

        f = QFont(self.font())
        f.setPointSizeF(max(7.0, s * 0.55))
        f.setBold(True)
        p.setFont(f)
        r = max(4.0, s * 0.55)
        for pid, (x, y) in self.players.items():
            c = TEAM_COLOR[team_of(pid)]
            pt = self._pt(x, y)
            p.setPen(QPen(QColor(255, 255, 255), 1.5))
            p.setBrush(QBrush(c))
            p.drawEllipse(pt, r, r)
            label = self.labels.get(pid, "")
            if label:
                p.setPen(QColor(20, 20, 20))
                p.drawText(QPointF(pt.x() + r + 2, pt.y() - r), label)

        if self.play_mark is not None:
            x, y, text = self.play_mark
            pt = self._pt(x, y)
            p.setPen(QPen(QColor(255, 255, 255), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pt, r * 2.2, r * 2.2)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QPointF(pt.x() - r * 2, pt.y() + r * 4.2), text)

        if self.ball is not None:
            p.setPen(QPen(QColor(60, 60, 60), 1))
            p.setBrush(QBrush(BALL_COLOR))
            p.drawEllipse(self._pt(*self.ball), r * 0.7, r * 0.7)

        if self.segment is not None:
            self._paint_segment_label(p)
        if self.block is not None:
            self._paint_block_label(p)
        self._digs_label_h = 0.0
        if self.digs is not None:
            self._paint_digs_label(p)
        if self.initial is not None:
            self._paint_initial_label(p)

        if self.caption:
            cf = QFont(self.font())
            cf.setPointSizeF(12)
            cf.setBold(True)
            p.setFont(cf)
            p.setPen(QColor(20, 40, 50))
            p.drawText(QRectF(12, 8, self.width() - 24, 28), Qt.AlignmentFlag.AlignLeft, self.caption)

    def _paint_segment(self, p: QPainter, s: float) -> None:
        """プレーから次のプレーまでのボールの通り道。白で縁取り、触ったチームの色で引く。"""
        seg = self.segment
        paths = [[self._pt(x, y) for x, y in path] for path in seg["paths"] if path]
        if not paths:
            return
        color = TEAM_COLOR.get(seg.get("team") or "", BALL_COLOR)
        w = max(2.5, s * 0.35)
        for pen in (QPen(QColor(255, 255, 255, 230), w + 3), QPen(color, w)):
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for pts in paths:
                p.drawPolyline(pts)
        # 見えなかったあいだは点線でつなぐ
        gap = QPen(color, max(1.5, w * 0.5), Qt.PenStyle.DotLine)
        p.setPen(gap)
        for a, b in zip(paths, paths[1:]):
            p.drawLine(a[-1], b[0])
        # 始まり（触った位置）は輪、終わりは矢印
        start, end = paths[0][0], paths[-1][-1]
        p.setPen(QPen(QColor(255, 255, 255), 2))
        p.setBrush(QBrush(color))
        p.drawEllipse(start, w * 1.3, w * 1.3)
        tail = next((q for q in reversed([q for pts in paths for q in pts]) if math.hypot(q.x() - end.x(), q.y() - end.y()) > w * 2), None)
        if tail is not None:
            ang = math.atan2(end.y() - tail.y(), end.x() - tail.x())
            L = w * 3.2
            head = [end] + [QPointF(end.x() - L * math.cos(ang + d), end.y() - L * math.sin(ang + d)) for d in (0.45, -0.45)]
            p.setPen(QPen(QColor(255, 255, 255), 1.5))
            p.setBrush(QBrush(color))
            p.drawPolygon(head)

    def _paint_segment_label(self, p: QPainter) -> None:
        seg = self.segment
        text = f"ボール軌道　{seg.get('from', '')}  →  {seg.get('to', '')}"
        f = QFont(self.font())
        f.setPointSizeF(10.5)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text) + 20
        rect = QRectF(self.width() - tw - 10, 8, tw, fm.height() + 8)
        color = TEAM_COLOR.get(seg.get("team") or "", QColor(60, 60, 60))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(color)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_block(self, p: QPainter, s: float) -> None:
        """理想ブロック位置: クロスブロックの範囲を守るチームの色の点線の枠で。
        ボールがネットを通った点に ×、ブロック担当の人から範囲の真ん中へ点線を引く。"""
        b = self.block
        color = TEAM_COLOR.get(b.get("team") or "", QColor(60, 60, 60))
        ideal = self._pt(*b["ideal"])
        if b.get("actual") is not None and not b.get("reached"):
            a = self._pt(*b["actual"])
            pen = QPen(color, max(1.5, s * 0.2), Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.drawLine(a, ideal)
        a0, a1 = self._pt(*b["zone"][0]), self._pt(*b["zone"][1])
        rect = QRectF(QPointF(min(a0.x(), a1.x()), min(a0.y(), a1.y())),
                      QPointF(max(a0.x(), a1.x()), max(a0.y(), a1.y())))
        fill = QColor(color)
        fill.setAlpha(70)
        p.setBrush(QBrush(fill))
        for pen in (QPen(QColor(255, 255, 255), max(3.0, s * 0.35)),
                    QPen(color, max(2.0, s * 0.22), Qt.PenStyle.DashLine)):
            p.setPen(pen)
            p.drawRect(rect)
            p.setBrush(Qt.BrushStyle.NoBrush)
        if b.get("net") is not None:
            # ボールがネットを通った点（×）。範囲の中なら白、外ならチームの色
            net = self._pt(*b["net"])
            d = max(3.0, s * 0.45)
            for pen in (QPen(QColor(40, 40, 40), max(3.0, s * 0.4)),
                        QPen(QColor(255, 255, 255) if b.get("net_in") else QColor(255, 230, 40), max(2.0, s * 0.25))):
                p.setPen(pen)
                p.drawLine(QPointF(net.x() - d, net.y() - d), QPointF(net.x() + d, net.y() + d))
                p.drawLine(QPointF(net.x() - d, net.y() + d), QPointF(net.x() + d, net.y() - d))

    def _paint_block_label(self, p: QPainter) -> None:
        b = self.block
        text = b.get("text", "")
        if not text:
            return
        f = QFont(self.font())
        f.setPointSizeF(10.5)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        # 1 行に入りきらなければ行ごとに分けて積む。それでも入らない行は末尾を省く
        room = max(40, self.width() - 40)
        lines = [text.replace("\n", "　")] if fm.horizontalAdvance(text.replace("\n", "　")) <= room else text.split("\n")
        lines = [fm.elidedText(t, Qt.TextElideMode.ElideRight, room) for t in lines]
        lh = fm.height() + 2
        tw = max(fm.horizontalAdvance(t) for t in lines) + 20
        h = lh * len(lines) + 8
        rect = QRectF(self.width() - tw - 10, self.height() - h - 10, tw, h)
        self._block_label_h = rect.height()
        color = TEAM_COLOR.get(b.get("team") or "", QColor(60, 60, 60))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(color)
        for i, t in enumerate(lines):
            p.drawText(QRectF(rect.left() + 10, rect.top() + 4 + i * lh, tw - 20, lh), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t)

    def _paint_digs(self, p: QPainter, s: float) -> None:
        """理想レシーブ位置: 守る範囲（1/4）を薄く塗り、担当ごとに点線の輪・壁・動ける向きの矢印を出す。"""
        d = self.digs
        color = TEAM_COLOR.get(d.get("team") or "", QColor(60, 60, 60))
        a, b = self._pt(*d["area"][0]), self._pt(*d["area"][1])
        rect = QRectF(a, b).normalized()
        fill = QColor(255, 240, 120, 60)
        p.setPen(QPen(QColor(255, 250, 200, 200), max(1.0, s * 0.12), Qt.PenStyle.DashLine))
        p.setBrush(QBrush(fill))
        p.drawRect(rect)
        f = QFont(self.font())
        f.setPointSizeF(max(6.5, s * 0.45))
        f.setBold(True)
        p.setFont(f)
        r = max(6.0, s * 1.5)
        back = -float(d.get("side", 1))  # 守る側で、ネットから離れる向き（画面の左右）
        sp = self._pt(*d["spiker"]) if d.get("spiker") else None
        for spot in d["spots"]:
            c = self._pt(*spot["ideal"])
            if spot.get("actual") is not None and not spot.get("reached"):
                p.setPen(QPen(color, max(1.5, s * 0.18), Qt.PenStyle.DashLine))
                p.drawLine(self._pt(*spot["actual"]), c)
            soft = QColor(color)
            soft.setAlpha(45)
            p.setBrush(QBrush(soft))
            for pen in (QPen(QColor(255, 255, 255), max(2.5, s * 0.28)),
                        QPen(color, max(1.5, s * 0.18), Qt.PenStyle.DashLine)):
                p.setPen(pen)
                p.drawEllipse(c, r, r)
                p.setBrush(Qt.BrushStyle.NoBrush)
            # 動ける向き（横と後ろ。前へは動かない）
            dirs = [(back, 0.0)] + ([(0.0, 1.0), (0.0, -1.0)] if spot.get("lateral") else [])
            L = s * 2.4
            for dx, dy in dirs:
                end = QPointF(c.x() + dx * L, c.y() + dy * L)
                self._arrow(p, c, end, color, max(1.5, s * 0.16))
            # 壁: スパイカーから見て横向きの短い板
            if sp is not None:
                vx, vy = c.x() - sp.x(), c.y() - sp.y()
                n = math.hypot(vx, vy)
                if n > 1e-6:
                    hx, hy = -vy / n * s * 0.9, vx / n * s * 0.9
                    for pen in (QPen(QColor(255, 255, 255), max(4.0, s * 0.42)),
                                QPen(color.lighter(130), max(2.5, s * 0.28))):
                        pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                        p.setPen(pen)
                        p.drawLine(QPointF(c.x() - hx, c.y() - hy), QPointF(c.x() + hx, c.y() + hy))
            name = spot.get("short", spot["name"])
            p.setPen(QColor(20, 20, 20))
            p.drawText(QPointF(c.x() - p.fontMetrics().horizontalAdvance(name) / 2, c.y() - r - 3), name)

    def _arrow(self, p: QPainter, a: QPointF, b: QPointF, color: QColor, w: float) -> None:
        p.setPen(QPen(color, w))
        p.drawLine(a, b)
        ang = math.atan2(b.y() - a.y(), b.x() - a.x())
        L = w * 3.5
        head = [b] + [QPointF(b.x() - L * math.cos(ang + t), b.y() - L * math.sin(ang + t)) for t in (0.5, -0.5)]
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(color))
        p.drawPolygon(head)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_digs_label(self, p: QPainter) -> None:
        """左下に、担当ごとの「逆サイド前衛　右 1-6　｜　あかね：下へ 2 マス」を並べる。"""
        lines = [t for t in self.digs.get("lines", []) if t]
        if not lines:
            return
        f = QFont(self.font())
        f.setPointSizeF(10.0)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        lh = fm.height() + 2
        tw = max(fm.horizontalAdvance(t) for t in lines) + 20
        h = lh * len(lines) + 8
        bottom = self.height() - 10
        if self.block is not None and self.block.get("text"):
            bottom -= self._block_label_h + 6  # 理想ブロックの札の上に積む
        rect = QRectF(10, bottom - h, tw, h)
        self._digs_label_h = (self.height() - 10) - rect.top()
        color = TEAM_COLOR.get(self.digs.get("team") or "", QColor(60, 60, 60))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(color)
        for i, t in enumerate(lines):
            p.drawText(QRectF(rect.left() + 10, rect.top() + 4 + i * lh, tw - 20, lh),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t)


    def _paint_initial(self, p: QPainter, s: float) -> None:
        """理想初期位置: ブロックの範囲を細い実線の枠、ディグ担当ごとに細い実線の輪で出し、輪に「初期」と添える
        （ブロックの枠は狭く名前が輪の名前と重なるので、左下の一覧に任せる）。
        理想レシーブ位置（点線）と見分けられるよう、線はすべて実線。トスの接触点に小さな印を付ける。"""
        d = self.initial
        color = TEAM_COLOR.get(d.get("team") or "", QColor(60, 60, 60))
        f = QFont(self.font())
        f.setPointSizeF(max(6.5, s * 0.45))
        f.setBold(True)
        p.setFont(f)
        thin = max(1.2, s * 0.12)
        b = d.get("block")
        if b is not None:
            ideal = self._pt(*b["ideal"])
            if b.get("actual") is not None and not b.get("reached"):
                p.setPen(QPen(color, thin, Qt.PenStyle.DashLine))
                p.drawLine(self._pt(*b["actual"]), ideal)
            a0, a1 = self._pt(*b["zone"][0]), self._pt(*b["zone"][1])
            rect = QRectF(a0, a1).normalized()
            soft = QColor(color)
            soft.setAlpha(40)
            p.setBrush(QBrush(soft))
            for pen in (QPen(QColor(255, 255, 255), thin + 2), QPen(color, thin)):
                p.setPen(pen)
                p.drawRect(rect)
                p.setBrush(Qt.BrushStyle.NoBrush)
        r = max(6.0, s * 1.5)
        for spot in d["spots"]:
            c = self._pt(*spot["ideal"])
            if spot.get("actual") is not None and not spot.get("reached"):
                p.setPen(QPen(color, thin, Qt.PenStyle.DashLine))
                p.drawLine(self._pt(*spot["actual"]), c)
            soft = QColor(color)
            soft.setAlpha(35)
            p.setBrush(QBrush(soft))
            for pen in (QPen(QColor(255, 255, 255), thin + 2), QPen(color, thin)):
                p.setPen(pen)
                p.drawEllipse(c, r, r)
                p.setBrush(Qt.BrushStyle.NoBrush)
            name = f"初期 {spot.get('short', spot['name'])}"
            p.setPen(QColor(20, 20, 20))
            p.drawText(QPointF(c.x() - p.fontMetrics().horizontalAdvance(name) / 2, c.y() - r - 3), name)
        if d.get("toss") is not None:
            # トスの接触点（セット位置）。白い菱形
            c = self._pt(*d["toss"])
            k = max(3.0, s * 0.5)
            p.setPen(QPen(QColor(40, 40, 40), 1.2))
            p.setBrush(QBrush(QColor(255, 255, 255)))
            p.drawPolygon([QPointF(c.x(), c.y() - k), QPointF(c.x() + k, c.y()),
                           QPointF(c.x(), c.y() + k), QPointF(c.x() - k, c.y())])
            p.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_initial_label(self, p: QPainter) -> None:
        """左下に、担当ごとの「初期 ストレート　右 6-5　｜　あかね：2 マス下がりすぎ」を並べる。"""
        lines = [t for t in self.initial.get("lines", []) if t]
        if not lines:
            return
        f = QFont(self.font())
        f.setPointSizeF(10.0)
        f.setBold(True)
        p.setFont(f)
        fm = p.fontMetrics()
        lh = fm.height() + 2
        tw = max(fm.horizontalAdvance(t) for t in lines) + 20
        h = lh * len(lines) + 8
        bottom = self.height() - 10 - (self._digs_label_h + 6 if self._digs_label_h else 0.0)
        rect = QRectF(10, bottom - h, tw, h)
        color = TEAM_COLOR.get(self.initial.get("team") or "", QColor(60, 60, 60))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 255, 255, 225)))
        p.drawRoundedRect(rect, 8, 8)
        p.setPen(color)
        for i, t in enumerate(lines):
            p.drawText(QRectF(rect.left() + 10, rect.top() + 4 + i * lh, tw - 20, lh),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t)


def nan_to_none(a: np.ndarray) -> tuple[float, float] | None:
    if a is None or np.isnan(a).any():
        return None
    return float(a[0]), float(a[1])


def fmt_time(frame: int, fps: float) -> str:
    sec = frame / fps
    m = int(sec // 60)
    return f"{m:02d}:{sec - m * 60:05.2f}"


__all__ = ["VideoView", "TacticsBoard", "TEAM_COLOR", "team_of", "nan_to_none", "fmt_time", "PLAYER_IDS", "math"]
