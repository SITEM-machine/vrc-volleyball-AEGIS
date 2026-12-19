"""見直し画面: 映像・作戦ボード・ラリーのカード一覧・かんたんな直し。"""
from __future__ import annotations

import math
import threading
import uuid
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QProgressBar, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from .. import ball_height, block, camera_layout, court, dig, grade, initial, out_of_reach, repeats, settings, spike_height, under_net
from ..analyze import ball_path, play_segment, score_after
from ..project import (OUTCOME_LABEL, PLAY_KINDS, PLAY_LABEL, PLAYER_IDS, Match, move_play, outcome_from_plays,
                       outcome_to_plays)
from . import icons, motion, theme
from .components import (
    Card, Choice, DragChip, GapCard, HelpMark, Thumbnailer, Timeline, bgr_to_pixmap, button, gap_tone, icon_label, label,
    ReorderBox, player_crops, restyle, set_icon, set_playing,
)
from .grade import GradeDialog
from .video import VideoReader
from .widgets import TacticsBoard, VideoView, fmt_time, nan_to_none

TRAIL_SEC = 0.5
PATH_FLAG = "review_ball_path"  # プレーごとのボール軌道を出すか（設定に残す）
BLOCK_FLAG = "review_ideal_block"  # スパイクの理想ブロック位置を出すか（設定に残す。初期は出す）
DIG_FLAG = "review_ideal_dig"  # スパイクの理想ディグ位置を出すか（設定に残す。初期は出す）
OVERLAY_FLAG = "review_overlay"  # 映像に選手とボールの印を重ねるか（設定に残す。初期は出す）
INITIAL_FLAG = "review_ideal_initial"  # トスの前の理想初期位置を出すか（設定に残す。初期は出す）
SPEEDS = [1.0, 0.5, 0.25]


@dataclass(frozen=True)
class ViewToggle:
    """見直し画面の「ガイド表示」プルダウンの 1 項目（ON/OFF を設定に残す）。"""
    key: str
    label: str  # 単独で読んで分かる名前（ツールチップやキー操作の説明にもそのまま出す）
    flag: str
    default: bool
    shortcut: str = ""
    tip: str = ""
    group: str = ""  # プルダウンの中の見出し（どこに・何が出るか）
    when: str = ""  # いつ出るか（項目名の後ろに小さく添える）


VIEW_MENU_TITLE = "ガイド表示"
VIEW_MENU_TIP = "映像と作戦ボードに重ねて出すもの（ガイドや検出マーカー）を選ぶ"

# 理想位置の 3 つの枠の見出しの右に出す、判定のしくみの要点（ヘルプの印を押すと出る）。1 行ずつ短く
HELP_BLOCK = [
    ("いつ", "スパイクの瞬間"),
    ("どこ", "サイドラインから内側 1〜3.5 マスのネット際（クロスブロック）\nトスの終点がアンテナ手前なら、その分内側へ"),
    ("位置どおり", "範囲から 0.5 マス以内"),
]
HELP_DIG = [
    ("いつ", "スパイクの瞬間"),
    ("どこ", "逆サイド前衛：中央・ネットから 3 マス\n対角後衛：中央・7 マス\nストレート：サイド際・5.5 マス"),
    ("位置どおり", "1.5 マス以内（後ろは「下がりすぎ」）"),
]
HELP_INITIAL = [
    ("いつ", "トスの 0.2 秒前（打つサイドはまだ未定）"),
    ("どこ", "横：セッターとサイドラインの中間\n縦：ネットから前衛 2.5・後衛 7.5 マス"),
    ("位置どおり", "1.5 マス以内（後ろは「下がりすぎ」）"),
]

# 表示の ON/OFF。新しい重ね表示（ガイド）はここに 1 行足して、_render で self.shown[key] を見る
VIEW_TOGGLES = [
    ViewToggle("block", "理想のブロック位置", BLOCK_FLAG, True, "B",
               "スパイクの前後、作戦ボードと映像にクロスブロックの理想の位置（ストレートを 1 マス空けた横 2.5 マス）を出す",
               "理想位置のガイド（作戦ボードと映像）", "スパイク時"),
    ViewToggle("dig", "理想のディグ位置", DIG_FLAG, True, "D",
               "スパイクの前後、作戦ボードと映像に、ディグ担当（逆サイド前衛・対角後衛・ストレート）それぞれの理想位置を出す",
               "理想位置のガイド（作戦ボードと映像）", "スパイク時"),
    ViewToggle("initial", "理想の初期位置", INITIAL_FLAG, True, "S",
               "トスの前、作戦ボードと映像に、守る側 4 人がトスの直前に立っているべき位置（セット位置に合わせて寄せた理想初期位置）を出す",
               "理想位置のガイド（作戦ボードと映像）", "トスの前"),
    ViewToggle("path", "ボールの軌道", PATH_FLAG, False, "T",
               "作戦ボードに、いまのプレーから次のプレー（最後は得点）までのボールの通り道を出す",
               "作戦ボード"),
    ViewToggle("overlay", "選手とボールの検出マーカー", OVERLAY_FLAG, True, "",
               "映像の上に、アプリが見分けた選手（足元の円）とボールの印を重ねる",
               "映像"),
]


def layers_icon(color: str = theme.TEXT, size: int = 18):
    """「ガイド表示」ボタンの絵: 重なった 2 枚の板（地図アプリや画像編集アプリのレイヤーの絵と同じ形）。"""
    from PySide6.QtCore import QPointF
    from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPolygonF

    pm = QPixmap(size * 2, size * 2)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    pen = QPen(QColor(color), 2.6)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    w = size * 2
    cx = w / 2

    def plate(top: float):
        return QPolygonF([QPointF(cx, top), QPointF(w - 4, top + w * 0.2), QPointF(cx, top + w * 0.4),
                          QPointF(4, top + w * 0.2)])

    p.setBrush(QColor(theme.CARD))
    p.drawPolygon(plate(w * 0.36))
    p.drawPolygon(plate(w * 0.14))
    p.end()
    return QIcon(pm)


class StayOpenMenu(QMenu):
    """押しても閉じないメニュー（ON/OFF をまとめて切り替えられるように）。"""

    def mouseReleaseEvent(self, e):
        a = self.activeAction()
        if a is not None and a.isEnabled() and a.isCheckable():
            a.trigger()
            return
        super().mouseReleaseEvent(e)
OUTCOME_CHOICES = [("スパイク", "attack"), ("ブロック", "block"), ("サーブ", "serve"), ("レシーブ", "receive"), ("ミス", "miss"), ("わからない", "unknown")]


def team_of(pid: str | None) -> str | None:
    return pid.split("-")[0] if pid else None


# ====================================================================== 選手

class PlayersDialog(QDialog):
    """8 人の選手カード（アバターの画像つき）で表示名を付ける。"""

    def __init__(self, m: Match, players: np.ndarray | None, rallies: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("選手に名前を付ける")
        self.setMinimumWidth(760)
        self.m = m
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(label("選手に名前を付ける", "title"))
        root.addWidget(label("画像のアバターに名前を付けると、ボードやラリーの一覧に出ます。空欄のままでもかまいません。", "sub", wrap=True))
        grid = QGridLayout()
        grid.setSpacing(12)
        self.edits: dict[str, QLineEdit] = {}
        self.pics: dict[int, object] = {}
        for i, pid in enumerate(PLAYER_IDS):
            team = team_of(pid)
            card = Card()
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 12)
            bar = QWidget()
            bar.setFixedHeight(4)
            bar.setStyleSheet(f"background: {theme.TEAM[team]}; border-radius: 2px;")
            cl.addWidget(bar)
            pic = label("…")
            pic.setFixedSize(128, 128)
            pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            pic.setStyleSheet(f"background: {theme.BG}; border-radius: 64px; color: {theme.SUB};")
            cl.addWidget(pic, 0, Qt.AlignmentFlag.AlignHCenter)
            self.pics[i] = pic
            tl = label(f"{theme.TEAM_NAME[team]} {pid.split('-')[1]}", "sub")
            tl.setStyleSheet(f"color: {theme.TEAM[team]}; font-weight: 700;")
            cl.addWidget(tl, 0, Qt.AlignmentFlag.AlignHCenter)
            e = QLineEdit(m.player_names.get(pid, ""))
            e.setPlaceholderText("名前")
            e.setMinimumWidth(140)
            self.edits[pid] = e
            cl.addWidget(e)
            grid.addWidget(card, i // 4, i % 4)
        root.addLayout(grid)
        row = QHBoxLayout()
        self.players, self.rallies = players, rallies
        row.addWidget(button("ワールドの記録から入れる", None, self._from_world,
                             tip="ワールドで写した試合の記録（JSON）の並びから、名前を入れます"))
        row.addStretch()
        row.addWidget(button("キャンセル", None, self.reject))
        row.addWidget(button("保存", "primary", self._ok))
        root.addLayout(row)
        if players is not None:
            frames = []
            for r in rallies:
                if r.get("start") is not None:
                    frames.append((r["start"] + r["end"]) // 2)
            self._thumbs = Thumbnailer()
            self._thumbs.ready.connect(lambda *_: None)
            import threading

            def run():
                crops = player_crops(m.video, players, m.start_frame, frames[:20], m.width / 2 / 1920)
                self._crops = crops
            self._crops = None
            t = threading.Thread(target=run, daemon=True)
            t.start()
            from PySide6.QtCore import QTimer

            def poll():
                if self._crops is None:
                    QTimer.singleShot(200, poll)
                    return
                for slot, img in self._crops.items():
                    pm = bgr_to_pixmap(img)
                    self.pics[slot].setPixmap(pm)
                    self.pics[slot].setStyleSheet("border-radius: 64px;")
            QTimer.singleShot(200, poll)

    def _ok(self):
        names = [e.text().strip() for e in self.edits.values() if e.text().strip()]
        if len(names) != len(set(names)):
            QMessageBox.warning(self, "選手に名前を付ける", "同じ名前を 2 人には付けられません。")
            return
        self.accept()

    def values(self) -> dict[str, str]:
        return {pid: e.text().strip() for pid, e in self.edits.items()}

    def _from_world(self) -> None:
        from .world_record import WorldRecordDialog

        d = WorldRecordDialog(self.m, self.players, self.rallies, self)
        if d.exec():
            self.fill(d.names)

    def fill(self, names: dict[str, str]) -> None:
        """記録から決めた名前を入れる。同じ名前がほかの人に付いていたら、そちらは空ける（保存はまだ）。"""
        for pid, name in names.items():
            for other, e in self.edits.items():
                if other not in names and e.text().strip() == name:
                    e.setText("")
            self.edits[pid].setText(name)


class SwapDialog(QDialog):
    def __init__(self, m: Match, parent=None):
        super().__init__(parent)
        self.setWindowTitle("選手を入れ替える")
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        root.addWidget(label("選手を入れ替える", "h2"))
        root.addWidget(label("このラリーの中だけ、2 人の選手の位置とプレーを入れ替えます。\n（自動の見分けが取り違えたときに使います）", "sub", wrap=True))
        opts = [(m.player_label(p), p) for p in PLAYER_IDS]
        self.a = Choice(opts, team_of)
        self.b = Choice(opts, team_of)
        root.addWidget(label("この選手と…", "sub"))
        root.addWidget(self.a)
        root.addWidget(label("この選手を入れ替える", "sub"))
        root.addWidget(self.b)
        self.va = self.vb = None
        self.a.changed.connect(lambda v: setattr(self, "va", v))
        self.b.changed.connect(lambda v: setattr(self, "vb", v))
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("キャンセル", None, self.reject))
        row.addWidget(button("入れ替える", "primary", self._ok))
        root.addLayout(row)

    def _ok(self):
        if not self.va or not self.vb or self.va == self.vb:
            QMessageBox.information(self, "選手を入れ替える", "違う 2 人を選んでください。")
            return
        if team_of(self.va) != team_of(self.vb):
            QMessageBox.information(self, "選手を入れ替える", "同じチームの 2 人を選んでください。")
            return
        self.accept()


# ====================================================================== ラリーのカード

class RallyCard(Card):
    picked = Signal(int)

    def __init__(self, idx: int, r: dict, score: tuple[int, int], m: Match):
        super().__init__(clickable=True)
        self.idx = idx
        scorer = r.get("scorer")
        color = theme.TEAM.get(scorer or "", theme.SUB)
        self.setStyleSheet(f"QFrame[role='card'] {{ border-left: 6px solid {color}; border-radius: {theme.RADIUS_CTRL}px; }}")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(10)
        num = label(str(idx + 1))
        num.setFixedWidth(26)
        num.setStyleSheet(f"color: {theme.SUB}; font-weight: 700;")
        lay.addWidget(num)
        col = QVBoxLayout()
        col.setSpacing(0)
        b, rr = score
        bw = "800" if scorer == "blue" else "500"
        rw = "800" if scorer == "red" else "500"
        sc = label(f"<span style='color:{theme.BLUE}; font-weight:{bw}'>{b}</span>"
                   f"<span style='color:{theme.SUB}'> - </span>"
                   f"<span style='color:{theme.RED}; font-weight:{rw}'>{rr}</span>")
        sc.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 20px;")
        col.addWidget(sc)
        if r.get("inferred") and r.get("start") is None:
            detail = "見落とした 1 点（映像の場面なし）"
        else:
            parts = [OUTCOME_LABEL.get(r.get("outcome") or "unknown", "")]
            if r.get("outcome_player"):
                parts.append(m.player_label(r["outcome_player"]))
            detail = "・".join(p for p in parts if p and p != "不明") or "決まり手はまだ"
        col.addWidget(label(detail, "sub"))
        lay.addLayout(col, 1)
        if r.get("provisional"):
            # 全部の行に並ぶので、塗った札にせず、小さな点と文字だけにする（目に付くのは選んだ行と、確認済みの ✓）
            badge = QWidget()
            bl = QHBoxLayout(badge)
            bl.setContentsMargins(0, 0, 0, 0)
            bl.setSpacing(5)
            bl.addWidget(icon_label("circle", theme.ACCENT, 8))
            t = label("未確認")
            t.setStyleSheet(f"color: {theme.ACCENT_DARK}; font-size: 12px;")
            bl.addWidget(t)
        else:
            badge = icon_label("check", "#2DAA6B", 20)
            badge.setToolTip("確認済み")
        lay.addWidget(badge)
        self.clicked.connect(lambda: self.picked.emit(self.idx))


# ====================================================================== 本体

class ReviewPage(QWidget):
    heightsReady = Signal(str, object)  # 試合フォルダ, フレーム → 打点の高さ（別スレッドで読んだ分）
    ballHeightsReady = Signal(str, object)  # 試合フォルダ, (開始, 終了, フレームごとのボールの高さ)

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.m: Match | None = None
        self.reader: VideoReader | None = None
        self.players: np.ndarray | None = None
        self.ball: np.ndarray | None = None
        self._block_cache: dict = {}  # ラリーの id → (プレーの中身, 理想ブロック位置)
        self._dig_cache: dict = {}  # ラリーの id → (プレーの中身, 理想ディグ位置)
        self.heights: dict[int, float | None] = {}  # スパイクのフレーム → 打点の高さ（マス。分からなければ None）
        self._height_job: threading.Thread | None = None
        self._height_stop = threading.Event()
        self.heightsReady.connect(self._on_heights)
        # ボールの高さ（マス、NaN = 分からない）と、読んだフレーム。作戦ボードには高さで真下へ直した位置を置く
        self.ball_h: np.ndarray | None = None
        self.ball_h_done: np.ndarray | None = None
        self.ball_board: np.ndarray | None = None
        self._ball_h_job: threading.Thread | None = None
        self._ball_h_stop = threading.Event()
        self.ballHeightsReady.connect(self._on_ball_heights)
        self._initial_cache: dict = {}  # ラリーの id → (プレーの中身, 理想初期位置)
        self.data: dict | None = None
        self.cur = 0
        self._seek_to: int | None = None  # 頼んだが映像がまだ届いていない再生位置
        self._flow: list[tuple[int, DragChip, QLabel | None]] = []
        self._flow_now: tuple[int, bool] | None = None
        self.sel: int | None = None
        self.speed_i = 0
        self.only_todo = False
        self._updating = False
        self.cards: list[RallyCard] = []

        root = QVBoxLayout(self)
        # 見直しは映像・ボード・一覧を広く取りたいので、ふちだけ他の画面より狭くする
        root.setContentsMargins(20, 14, 20, 16)
        root.setSpacing(theme.GAP)

        # ---- 上の帯
        top = QHBoxLayout()
        top.addWidget(button("ホームへ", "ghost", self._back, icon="arrow-left"))
        self.title = label("", "h2")
        self.title.setMinimumWidth(0)
        top.addWidget(self.title, 0)
        self.summary = label("", "sub")
        self.summary.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 16px;")
        top.addWidget(self.summary)
        top.addStretch()
        self.status = label("", "sub")
        top.addWidget(self.status)
        self.grade_btn = button("守備の採点", None, self._open_grade, "1 試合を通した、プレイヤーごとの守備の点数と総評",
                                icon="clipboard-check")
        top.addWidget(self.grade_btn)
        self.export_btn = button("動画に書き出す", None, self._open_export,
                                 "確認済みのラリーを、映像と作戦ボードを並べた 1 本の動画（mp4）にする", icon="clapperboard")
        top.addWidget(self.export_btn)
        top.addWidget(button("選手に名前を付ける", None, self._edit_names))
        more = button("", "ghost", self._page_menu, "その他の操作", icon="ellipsis")
        top.addWidget(more)
        root.addLayout(top)

        body = QHBoxLayout()
        body.setSpacing(theme.GAP + 4)
        root.addLayout(body, 1)

        # ---- 左: ラリー
        side = QVBoxLayout()
        side.setSpacing(8)
        sh = QHBoxLayout()
        sh.addWidget(label("ラリー", "h2"))
        sh.addStretch()
        self.filter = Choice([("すべて", False), ("未確認", True)], wrap=False)
        self.filter.set_value(False)
        self.filter.changed.connect(self._set_filter)
        sh.addWidget(self.filter)
        side.addLayout(sh)
        self.progress = label("", "sub")
        side.addWidget(self.progress)
        # 確認の進み具合（全部確認すると緑で埋まる）
        self.progress_bar = QProgressBar()
        self.progress_bar.setProperty("tone", "ok")
        self.progress_bar.setFixedHeight(6)
        side.addWidget(self.progress_bar)
        self.list_scroll = QScrollArea()
        self.list_scroll.setWidgetResizable(True)
        self.list_inner = QWidget()
        self.list_lay = QVBoxLayout(self.list_inner)
        self.list_lay.setContentsMargins(0, 0, 6, 0)
        self.list_lay.setSpacing(6)
        self.list_lay.addStretch()
        self.list_scroll.setWidget(self.list_inner)
        side.addWidget(self.list_scroll, 1)
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(300)
        body.addWidget(sw)

        # ---- 右: 映像・操作・ボード・詳細
        main = QVBoxLayout()
        main.setSpacing(10)
        self.view = VideoView()
        self.view.clicked.connect(self._toggle_play)
        main.addWidget(self.view, 5)

        # 再生位置の帯は、並んだ 2 画面の映像のすぐ下に横幅いっぱいで置く
        self.timeline = Timeline()
        self.timeline.seek.connect(self._seek)
        main.addWidget(self.timeline)

        ctl = QHBoxLayout()
        ctl.setSpacing(10)
        ctl.addWidget(button("前のラリー", None, self._prev_rally, "前のラリー（↑）", icon="chevron-left"))
        ctl.addWidget(button("前のプレー", None, lambda: self._jump_play(-1),
                             "前のプレーの場面へ（Ctrl+←）", icon="skip-back"))
        # 1 コマ送りは、押しっぱなしで続けて送れる（手でプレーを足すときの場面合わせ用）
        self.step_back_btn = button("1コマ", None, lambda: self._step(-1), "1 コマ戻す（←、Shift+← で 1 秒）",
                                    icon="chevron-left")
        self.step_fwd_btn = button("1コマ", None, lambda: self._step(1), "1 コマ進める（→、Shift+→ で 1 秒）",
                                   icon="chevron-right", icon_right=True)
        for b in (self.step_back_btn, self.step_fwd_btn):
            b.setAutoRepeat(True)
            b.setAutoRepeatDelay(400)
            b.setAutoRepeatInterval(60)
        ctl.addWidget(self.step_back_btn)
        self.play_btn = button("", "round", self._toggle_play, "再生 / 停止（スペース）", icon="play")
        ctl.addWidget(self.play_btn)
        ctl.addWidget(self.step_fwd_btn)
        ctl.addWidget(button("", "round", self._replay, "このラリーをはじめから再生（R）", icon="rotate-ccw"))
        ctl.addWidget(button("次のプレー", None, lambda: self._jump_play(1),
                             "次のプレーの場面へ（Ctrl+→）", icon="skip-forward", icon_right=True))
        ctl.addWidget(button("次のラリー", None, self._next_rally, "次のラリー（↓）", icon="chevron-right", icon_right=True))
        self.speed_btn = button("1×", None, self._cycle_speed, "再生の速さ")
        ctl.addWidget(self.speed_btn)
        # ON/OFF の表示はまとめて 1 つのプルダウンに入れる（項目は VIEW_TOGGLES に足すだけで増やせる）
        self.shown = {t.key: settings.flag(t.flag, t.default) for t in VIEW_TOGGLES}
        self.view.show_overlay = self.shown["overlay"]
        self.view_btn = button("", None, self._view_menu, VIEW_MENU_TIP)
        self.view_btn.setIcon(layers_icon())
        # 開く印（下向きの山形）は、文字の ▾ ではなくアイコン画像をボタンの右端に置く
        self.view_btn.setStyleSheet("QPushButton { padding-right: 40px; }")  # 子のアイコンには効かせない
        drop = QHBoxLayout(self.view_btn)
        drop.setContentsMargins(0, 0, 16, 0)
        chevron = icon_label("chevron-down", theme.SUB, 16)
        chevron.setFixedSize(16, 16)
        chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        # 伸び縮みの余白（addStretch）を入れるとボタン自体が横に広がるので、右寄せは配置の指定で行う
        drop.addWidget(chevron, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._style_view_btn()
        ctl.addWidget(self.view_btn)
        ctl.addStretch()
        self.time_label = label("", "sub")
        self.time_label.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 16px;")
        self.time_label.setMinimumWidth(110)
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        ctl.addWidget(self.time_label)
        main.addLayout(ctl)

        lower = QHBoxLayout()
        lower.setSpacing(theme.GAP)
        board_card = Card()
        bl = QVBoxLayout(board_card)
        bl.setContentsMargins(10, 10, 10, 10)
        self.board = TacticsBoard()
        bl.addWidget(self.board)
        lower.addWidget(board_card, 5)

        self.detail = Card()
        dl = QVBoxLayout(self.detail)
        dl.setContentsMargins(*theme.CARD_PAD)
        dl.setSpacing(8)
        dh = QHBoxLayout()
        self.d_title = label("ラリーを選んでください", "h2")
        dh.addWidget(self.d_title)
        self.d_score = label("")
        self.d_score.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 24px;")
        dh.addWidget(self.d_score)
        dh.addStretch()
        self.d_more = button("", "ghost", self._rally_menu, "このラリーのその他の操作", icon="ellipsis")
        dh.addWidget(self.d_more)
        dl.addLayout(dh)

        # 選択肢が増えて入りきらないときはこの部分だけスクロールし、「確認OK」は常に下に見せる
        fields = QWidget()
        fl = QVBoxLayout(fields)
        fl.setContentsMargins(0, 0, 8, 0)
        fl.setSpacing(8)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.detail_scroll.setWidget(fields)
        self.detail_scroll.setMinimumHeight(60)
        dl.addWidget(self.detail_scroll, 1)
        dl = fl

        dl.addWidget(label("点を取ったのは", "sub"))
        self.c_scorer = Choice([("青チーム", "blue"), ("赤チーム", "red")], lambda v: v, wrap=False)
        self.c_scorer.changed.connect(lambda v: self._set_field("scorer", v))
        dl.addWidget(self.c_scorer)
        dl.addWidget(label("決まり手", "sub"))
        self.c_outcome = Choice(OUTCOME_CHOICES)
        self.c_outcome.changed.connect(lambda v: self._set_field("outcome", v))
        dl.addWidget(self.c_outcome)
        self.who_label = label("だれが", "sub")
        dl.addWidget(self.who_label)
        self.c_who = Choice([], team_of)
        self.c_who.changed.connect(lambda v: self._set_field("outcome_player", v))
        dl.addWidget(self.c_who)
        dl.addWidget(label("プレーの流れ（押すとその場面へ・ドラッグで並べ替え・右クリックで直す）", "sub", wrap=True))
        self.plays_box = ReorderBox(spacing=6)
        self.plays_box.moved.connect(self._move_play)
        self.plays_flow = self.plays_box.flow
        dl.addWidget(self.plays_box)
        # 理想位置の 3 つ。スパイク（トス）ごとに 1 枠で、左に攻撃側、右に理想位置とのギャップ。押すとその場面へ
        self.block_title, self.blocks_list = self._gap_section(
            dl, "理想ブロック位置", "クロスブロックを基準に、スパイクごとに 1 枠。押すとスパイクの場面へ", HELP_BLOCK)
        self.dig_title, self.digs_list = self._gap_section(
            dl, "理想ディグ位置", "スパイクの瞬間の位置で、スパイクごとに 1 枠。押すとスパイクの場面へ", HELP_DIG)
        self.initial_title, self.initials_list = self._gap_section(
            dl, "理想初期位置", "トスの 0.2 秒前の位置で、トスごとに 1 枠。押すとその場面へ", HELP_INITIAL)
        dl.addStretch()
        self.done_btn = button("確認OK、次のラリーへ", "primary", self._toggle_done, icon="check")
        self.detail.layout().addWidget(self.done_btn)
        lower.addWidget(self.detail, 6)
        main.addLayout(lower, 4)
        body.addLayout(main, 1)

        QShortcut(QKeySequence(Qt.Key.Key_Space), self, self._toggle_play)
        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._step(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._step(1))
        QShortcut(QKeySequence("Shift+Left"), self, lambda: self._step(-30))
        QShortcut(QKeySequence("Shift+Right"), self, lambda: self._step(30))
        QShortcut(QKeySequence("Ctrl+Left"), self, lambda: self._jump_play(-1))
        QShortcut(QKeySequence("Ctrl+Right"), self, lambda: self._jump_play(1))
        QShortcut(QKeySequence(Qt.Key.Key_Up), self, self._prev_rally)
        QShortcut(QKeySequence(Qt.Key.Key_Down), self, self._next_rally)
        QShortcut(QKeySequence(Qt.Key.Key_Return), self, self._toggle_done)
        QShortcut(QKeySequence(Qt.Key.Key_R), self, self._replay)
        for t in VIEW_TOGGLES:
            if t.shortcut:
                QShortcut(QKeySequence(t.shortcut), self, lambda k=t.key: self._set_view(k, not self.shown[k]))

    @staticmethod
    def _gap_section(dl, title: str, tip: str, help_rows: list[tuple[str, str]]) -> tuple:
        """見出し（右にヘルプの印）と、枠を並べる箱。見出しの行ごと出し入れできるよう、行の QWidget を返す。"""
        head = QWidget()
        row = QHBoxLayout(head)
        row.setContentsMargins(0, 6, 0, 0)
        row.setSpacing(4)
        text = label(title, "sub")
        text.setObjectName("gapTitle")
        text.setStyleSheet(f"color: {theme.TEXT}; font-size: 14px; font-weight: 700;")
        text.setToolTip(tip)
        row.addWidget(text)
        mark = HelpMark(title, help_rows)
        mark.setObjectName("gapHelp")
        row.addWidget(mark)
        row.addStretch()
        dl.addWidget(head)
        box = QWidget()
        lay = QVBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        dl.addWidget(box)
        return head, lay

    @staticmethod
    def _clear(lay) -> None:
        while lay.count():
            w = lay.takeAt(0).widget()
            if w is not None:
                w.deleteLater()

    # ================================================================ 読み込み
    def load(self, m: Match) -> None:
        self.close_reader()
        self.m = m
        camera_layout.set_thread(m.camera_layout)  # 画面のスレッドでは、開いた試合の配置で位置を読む
        fm = self.title.fontMetrics()
        self.title.setText(fm.elidedText(m.name, Qt.TextElideMode.ElideRight, 420))
        self.title.setToolTip(m.name)
        self.timeline.total = m.frame_count
        self.reader = VideoReader(m.video, m.fps)
        self.reader.frameReady.connect(self._on_frame)
        self.reader.playbackStopped.connect(lambda _f: set_playing(self.play_btn, False))
        self.sel = None
        self._load_results()
        self.cur = 0
        self._seek_to = None
        if self.data and self.data["rallies"]:
            first = next((i for i, r in enumerate(self.data["rallies"]) if r.get("provisional")), 0)
            self._select(first)
        else:
            self._seek(0)

    def _load_results(self) -> None:
        m = self.m
        tr = m.load_tracks()
        self.players = tr["players"] if tr else None
        self.ball = tr["ball"] if tr else None
        self._block_cache = {}
        self._dig_cache = {}
        self._initial_cache = {}
        self.data = m.load_rallies()
        self.heights = spike_height.load(m.folder)
        self._measure_heights()
        if self.ball is not None:
            self.ball_h, self.ball_h_done = ball_height.load(m.folder, len(self.ball))
            self.ball_board = ball_height.board_track(self.ball, self.ball_h)
            self._relabel_under_net()  # 前の版で解析した試合も、読めている高さでネット下の返球を直す
        else:
            self.ball_h = self.ball_h_done = self.ball_board = None
        self._measure_ball_heights()
        a = m.analysis
        # 解析の進み具合（何 %）は窓の下のステータスにだけ出す（ADR 0230）。ここはラリーが無い理由だけ
        self.status.setText({
            "detecting": "解析が終わるとラリーが出ます",
            "analyzing": "解析が終わるとラリーが出ます",
            "pending": "解析が終わるとラリーが出ます",
            "stopped": "解析を止めています",
            "error": "解析できませんでした",
        }.get(a.status, ""))
        self._refresh_all()

    def on_analysis_changed(self, folder: str) -> None:
        if self.m and folder == str(self.m.folder):
            self.m = Match.load(self.m.folder)
            had = self.data is not None
            self._load_results()
            if not had and self.data:
                self._render()

    # ================================================================ 打点の高さ
    def _measure_heights(self) -> None:
        """まだ打点の高さを読んでいないスパイクを、別スレッドで横カメラから読む（読み終えたら描き直す）。"""
        m = self.m
        if m is None or self.ball is None or (self._height_job is not None and self._height_job.is_alive()):
            return
        todo = [f for f in spike_height.attack_frames(self.data) if f not in self.heights]
        if not todo:
            return
        self._height_stop = threading.Event()
        stop, ball, folder = self._height_stop, self.ball.copy(), str(m.folder)

        def run():
            try:
                with camera_layout.use(m.camera_layout):
                    got = spike_height.measure(m.video, m.start_frame, todo, ball, m.fps, should_stop=stop.is_set)
            except Exception:  # noqa: BLE001  読めなくても見直しは続けられる
                got = {f: None for f in todo}
            if not stop.is_set():
                self.heightsReady.emit(folder, got)

        self._height_job = threading.Thread(target=run, daemon=True)
        self._height_job.start()

    def _on_heights(self, folder: str, got: dict) -> None:
        if not self.m or folder != str(self.m.folder):
            return
        self.heights.update(got)
        try:
            spike_height.save(self.m.folder, self.heights)
        except OSError:
            pass
        self._height_job = None
        self._fill_detail()
        self._render()
        self._measure_heights()  # 読んでいるあいだに足されたスパイク

    # ================================================================ ボールの高さ（作戦ボードの位置）
    def _ball_h_todo(self, done: np.ndarray | None) -> list[tuple[int, int]]:
        """高さをまだ読んでいないラリーの区間。選んでいるラリーを先にする。"""
        if done is None:
            return []
        spans = [(a, b) for a, b in ball_height.rally_spans(self.data) if not done[a:b + 1].all()]
        r = self._rally()
        if r is not None and r.get("start") is not None:
            key = (int(r["start"]), int(r["end"]))
            spans.sort(key=lambda sp: sp != key)
        return spans

    def _measure_ball_heights(self) -> None:
        """まだ高さを読んでいないラリーのボールの高さを、別スレッドで横カメラから読む（ラリーごとに描き直す）。

        1 ラリーずつ読み、読み終えるたびに次に読むラリーを選び直すので、開いたラリーが先に読まれる。
        """
        m = self.m
        if m is None or self.ball is None or (self._ball_h_job is not None and self._ball_h_job.is_alive()):
            return
        if m.analysis.status in ("pending", "detecting", "analyzing"):
            return  # 解析が終わるときに、解析の側でまとめて読む（終わったら読み込み直す）
        done = self.ball_h_done
        if not self._ball_h_todo(done):
            return
        self._ball_h_stop = threading.Event()
        stop, ball, folder = self._ball_h_stop, self.ball.copy(), str(m.folder)

        def run():
            while not stop.is_set():
                todo = self._ball_h_todo(done)
                if not todo:
                    return
                span = todo[0]
                try:
                    with camera_layout.use(m.camera_layout):
                        got = ball_height.measure(m.video, m.start_frame, [span], ball, m.fps, should_stop=stop.is_set)
                except Exception:  # noqa: BLE001  読めなくても見直しは続けられる（高さが分からないまま見せる）
                    got = {span: np.full(span[1] - span[0] + 1, np.nan)}
                if stop.is_set() or span not in got:
                    return
                # 画面のスレッドで受け取るまで同じ区間を選び直さないよう、ここで読んだ印を付ける
                done[span[0]:span[1] + 1] = True
                self.ballHeightsReady.emit(folder, (span[0], span[1], got[span]))

        self._ball_h_job = threading.Thread(target=run, daemon=True)
        self._ball_h_job.start()

    def _on_ball_heights(self, folder: str, got) -> None:
        if not self.m or folder != str(self.m.folder) or self.ball_h is None:
            return
        f0, f1, h = got
        self.ball_h[f0:f1 + 1] = h[: f1 - f0 + 1]
        self.ball_h_done[f0:f1 + 1] = True
        self.ball_board[f0:f1 + 1] = ball_height.board_track(self.ball[f0:f1 + 1], self.ball_h[f0:f1 + 1])
        try:
            ball_height.save(self.m.folder, self.ball_h, self.ball_h_done)
        except OSError:
            pass
        if self._relabel_under_net():
            self._refresh_all()
        elif f0 <= self.cur <= f1 or self._rally_at(self.cur) is None:
            self._render()

    def _relabel_under_net(self) -> bool:
        """高さが読めたプレーのうち、手の届かない高さでの接触を外し、ネットより下で触って上へ返したスパイクを
        レシーブに直して残す。直したら True。"""
        if self.m is None or not self.data or self.ball_h is None:
            return False
        rallies = self.data.get("rallies", [])
        # 手の届かない高さでの接触（高いボールの頂点など）を外してから、ネット下の返球を直す
        dropped = out_of_reach.drop(rallies, self.ball_h, self.ball_h_done, self.m.fps, self.players, self.ball)
        # 同じ人は続けて触れない（ブロックのあとを除く）。続いたら、触っていないほうを外すか付け替える
        dropped = repeats.resolve(rallies, self.ball_h, self.ball_h_done, self.m.fps, self.players, self.ball) or dropped
        if not under_net.relabel(rallies, self.ball_h, self.ball_h_done, self.m.fps) and not dropped:
            return False
        try:
            self.m.save_rallies(self.data)
        except OSError:
            pass
        return True

    def _board_xy(self, f: int, x: float, y: float) -> tuple[float, float]:
        """見下ろしで (x, y) に見えたフレーム f のボールを、作戦ボードに置く位置（高さで真下へ直す）。"""
        if self.ball_h is None or not (0 <= f < len(self.ball_h)) or np.isnan(self.ball_h[f]):
            return x, y
        return ball_height.to_board(x, y, float(self.ball_h[f]))

    def _height_known(self, f: int) -> bool:
        return int(f) in self.heights

    def _height_label(self, f: int) -> str:
        if not self._height_known(f):
            return "打点の高さを調べています…"
        return spike_height.label(self.heights[int(f)])

    def _is_high(self, f: int) -> bool:
        return bool(spike_height.is_high(self.heights.get(int(f))))

    def _play_name(self, p: dict) -> str:
        """プレーの名前。アンテナより上で打ったスパイクは「スパイク（高打点）」。"""
        name = PLAY_LABEL[p["kind"]]
        if p.get("kind") == "attack" and self._is_high(p["frame"]):
            name += "（高打点）"
        return name

    def close_reader(self) -> None:
        self._height_stop.set()
        self._ball_h_stop.set()
        if self.reader:
            self.reader.close()
            self.reader = None

    def _back(self):
        self.close_reader()
        self.win.show_home()

    # ================================================================ 再生
    def _seek(self, f: int) -> None:
        if not self.m or not self.reader:
            return
        f = min(max(0, f), self.m.frame_count - 1)
        self._seek_to = f
        self.reader.seek(self.m.start_frame + f)
        set_playing(self.play_btn, False)

    def _here(self) -> int:
        """いまの再生位置。動かす先を頼んだがまだ映像が届いていなければ、その頼んだ先。

        1 コマ送りを押しっぱなしにしたときなど、映像が届く前に次を押しても 1 コマずつ確実に進むように。"""
        return self._seek_to if self._seek_to is not None else self.cur

    def _step(self, d):
        self._seek(self._here() + d)

    def _play_frames(self) -> list[int]:
        """映像の場面があるラリーの、すべてのプレーの場面（フレーム）を時刻順に。"""
        if self.data is None:
            return []
        return sorted(p["frame"] for r in self.data["rallies"] if r.get("start") is not None
                      for p in r.get("plays", []) if p.get("frame") is not None)

    def _jump_play(self, d: int) -> None:
        """前（d=-1）・次（d=1）のプレーの場面へ動く。ラリーの端を越えると、となりのラリーのプレーへ。

        プレーの場面の前後 3 コマはその場面とみなす（プレーの流れの印と同じ）。前へは、プレーとプレーの
        あいだにいるならいま見ているプレーの頭へ、プレーのその場面にいるならひとつ前のプレーへ戻る。
        再生中なら、動いた先からそのまま再生を続ける。"""
        if not self.m or not self.reader:
            return
        frames, here = self._play_frames(), self._here()
        if d > 0:
            target = next((f for f in frames if f > here + 3), None)
        else:
            target = next((f for f in reversed(frames) if f < here - 3), None)
        if target is None:
            return
        playing = self.reader.playing
        if self.sel is not None and (r := self._rally()) is not None and not (
                r.get("start") is not None and r["start"] <= target <= r["end"]):
            i = self._rally_at(target)
            if i is not None:
                self._select(i, seek=False)
        self._seek(target)
        if playing:
            self.cur, self._seek_to = target, None
            self._toggle_play()

    def _rally(self) -> dict | None:
        if self.data is None or self.sel is None or self.sel >= len(self.data["rallies"]):
            return None
        return self.data["rallies"][self.sel]

    def _toggle_play(self):
        if not self.reader or not self.m:
            return
        if self.reader.playing:
            self.reader.pause()
            set_playing(self.play_btn, False)
            return
        r = self._rally()
        here, self._seek_to = self._here(), None
        until = self.m.frame_count - 1
        start = here + 1
        if r and r.get("start") is not None:
            if here >= r["end"]:
                start = r["start"]  # 終わりまで見たら、もう一度はじめから
            if r["start"] <= start <= r["end"]:
                until = r["end"]  # ラリーの終わりで止まる
        self.reader.play(self.m.start_frame + start, self.m.start_frame + until, SPEEDS[self.speed_i])
        set_playing(self.play_btn, True)

    def _replay(self):
        """開いているラリーを開始フレームから終了フレームまで再生し直す。"""
        if not self.reader or not self.m:
            return
        r = self._rally()
        if not r or r.get("start") is None:
            return
        self._seek_to = None
        self.reader.play(self.m.start_frame + r["start"], self.m.start_frame + r["end"], SPEEDS[self.speed_i])
        set_playing(self.play_btn, True)

    def _cycle_speed(self):
        self.speed_i = (self.speed_i + 1) % len(SPEEDS)
        s = SPEEDS[self.speed_i]
        self.speed_btn.setText(f"{s:g}×")
        if self.reader and self.reader.playing:
            self.reader.pause()
            self._toggle_play()

    def _set_view(self, key: str, on: bool) -> None:
        t = next(t for t in VIEW_TOGGLES if t.key == key)
        self.shown[key] = bool(on)
        settings.set_flag(t.flag, self.shown[key])
        self.view.show_overlay = self.shown["overlay"]
        self._style_view_btn()
        if self.m:
            self._render()
        else:
            self.view.update()

    def _style_view_btn(self):
        self.view_btn.setText(VIEW_MENU_TITLE)
        on = [t.label for t in VIEW_TOGGLES if self.shown[t.key]]
        self.view_btn.setToolTip(VIEW_MENU_TIP + "\nいま出しているもの: " + ("、".join(on) if on else "なし"))

    def _view_menu(self):
        menu = self._build_view_menu()
        menu.exec(self.view_btn.mapToGlobal(self.view_btn.rect().bottomLeft()))

    def _build_view_menu(self) -> QMenu:
        """出る場所ごとの見出しの下に、ON/OFF の項目を並べる。"""
        menu = StayOpenMenu(self)
        group = None
        for t in VIEW_TOGGLES:
            if t.group != group:
                if group is not None:
                    menu.addSeparator()
                head = menu.addAction(t.group)  # 見出し（押せない）
                head.setEnabled(False)
                group = t.group
            text = t.label + (f"（{t.when}）" if t.when else "")
            a = menu.addAction(text + (f"\t{t.shortcut}" if t.shortcut else ""))
            a.setCheckable(True)
            a.setChecked(self.shown[t.key])
            a.setToolTip(t.tip)
            a.toggled.connect(lambda on, k=t.key: self._set_view(k, on))
        menu.setToolTipsVisible(True)
        return menu

    def _initials(self, r: dict) -> list[dict]:
        """そのラリーのトスごとの理想初期位置。プレーが変わるまで覚えておく。"""
        key = self._ideal_key(r)
        hit = self._initial_cache.get(r.get("id"))
        if hit is not None and hit[0] == key:
            return hit[1]
        items = initial.ideal_initials(r, self.players, PLAYER_IDS, self.m.fps if self.m else 30.0, self.ball_board, self.ball_h)
        self._initial_cache[r.get("id")] = (key, items)
        return items

    def _initial_lines(self, it: dict) -> list[str]:
        out = []
        rows = [(sp["name"], court.mas_label(*sp["ideal"]), sp.get("who"), dig.advice(sp)) for sp in it["spots"]]
        for name, where, who, adv in rows:
            if who is None:
                out.append(f"{name}　{where}")
            else:
                out.append(f"{name}　{where}　｜　{self.m.player_label(who)}：{adv}")
        return out

    def _ideal_key(self, r: dict) -> tuple:
        """理想位置の覚えた結果を使い回してよいか。プレーと、ラリーの中で高さが読めたコマの数が同じなら使い回す
        （高さは別スレッドで読み足されるので、トスの終点の予測が変わる）。"""
        known = 0
        if self.ball_h is not None and r.get("start") is not None and r.get("end") is not None:
            known = int(np.count_nonzero(~np.isnan(self.ball_h[int(r["start"]):int(r["end"]) + 1])))
        return self._plays_key(r), known

    @staticmethod
    def _plays_key(r: dict) -> tuple:
        return (r.get("start"), r.get("end"),
                tuple((p["frame"], p["kind"], p.get("player"), p.get("team"), p.get("x"), p.get("y"))
                      for p in r.get("plays", [])))

    def _digs(self, r: dict) -> list[dict]:
        """そのラリーのスパイクごとの理想ディグ位置。プレーが変わるまで覚えておく。"""
        key = self._ideal_key(r)
        hit = self._dig_cache.get(r.get("id"))
        if hit is not None and hit[0] == key:
            return hit[1]
        items = dig.ideal_digs(r, self.players, PLAYER_IDS, self.m.fps if self.m else 30.0, self.ball_board, self.ball_h)
        self._dig_cache[r.get("id")] = (key, items)
        return items

    def _dig_lines(self, it: dict) -> list[str]:
        out = []
        for sp in it["spots"]:
            where = court.mas_label(*sp["ideal"])
            if sp.get("who") is None:
                out.append(f"{sp['name']}　{where}")
            else:
                out.append(f"{sp['name']}　{where}　｜　{self.m.player_label(sp['who'])}：{dig.advice(sp)}")
        return out

    def _blocks(self, r: dict) -> list[dict]:
        """そのラリーのスパイクごとの理想ブロック位置。プレーが変わるまで覚えておく。"""
        key = self._ideal_key(r)
        hit = self._block_cache.get(r.get("id"))
        if hit is not None and hit[0] == key:
            return hit[1]
        items = block.ideal_blocks(r, self.players, self.ball_board, PLAYER_IDS, self.m.fps if self.m else 30.0, self.ball_h)
        self._block_cache[r.get("id")] = (key, items)
        return items

    @staticmethod
    def _block_where(it: dict) -> str:
        """「右 ネット際 横2〜4」。守る側の半面と、ブロック範囲の横のマス番号。"""
        half = "左" if it["side"] > 0 else "右"
        (_x0, y0), (_x1, y1) = it["zone"]
        v0, v1 = sorted((court.to_court(0, y0)[1], court.to_court(0, y1)[1]))
        return f"{half} ネット際 横{int(v0 + 1e-6) + 1}〜{int(math.ceil(v1 - 1e-6))}"

    def _block_text(self, it: dict) -> str:
        text = f"理想ブロック（クロス）　{self._block_where(it)}"
        if it.get("shift"):
            text += f"　トスの終点に合わせ内側へ {max(1, block._round(it['shift']))} マス"
        if it.get("nearest") is not None:
            text += f"\n{self.m.player_label(it['nearest'])}：{block.advice(it)}"
        if it.get("net_in") is not None:
            text += ("　｜　" if it.get("nearest") is not None else "\n") + "スパイクは範囲の" + ("中" if it["net_in"] else "外")
        text += "\n" + self._height_text(it)
        return text

    def _height_text(self, it: dict) -> str:
        """理想ブロック位置に添える、打点の高さの判定と一言。"""
        f = it["frame"]
        text = self._height_label(f)
        if self._height_known(f):
            note = spike_height.block_note(self.heights[int(f)], it.get("reached") if it.get("dist") is not None else None)
            if note:
                text += "：" + note
        return text

    def _segment(self, r: dict, f: int) -> dict | None:
        """いまのフレームが入っている、プレーから次のプレー（または得点）までの軌道。"""
        if self.ball is None:
            return None
        seg = play_segment(r, f)
        if seg is None:
            return None
        f0, f1, a, b = seg
        m = self.m
        return {
            "paths": ball_path(self.ball_board, f0, f1),
            "team": a.get("team") or team_of(a.get("player")),
            "from": f"{PLAY_LABEL.get(a['kind'], '')} {m.player_label(a.get('player'))}".strip(),
            "to": f"{PLAY_LABEL.get(b['kind'], '')} {m.player_label(b.get('player'))}".strip() if b else "得点",
        }

    def _on_frame(self, src_frame: int, img):
        if not self.m:
            return
        self.cur = src_frame - self.m.start_frame
        if self.reader is None or self.reader.playing or self.cur == self._seek_to:
            self._seek_to = None
        self._follow(self.cur)
        self.view.set_image(img)
        self._render()

    def _rally_at(self, f: int) -> int | None:
        """フレーム f を含むラリーの番号。ラリーの外（合間）なら None。"""
        if not self.data:
            return None
        for i, r in enumerate(self.data["rallies"]):
            if r.get("start") is not None and r["start"] <= f <= r["end"]:
                return i
        return None

    def _follow(self, f: int) -> None:
        """再生位置が別のラリーに入ったら、左の一覧でそのラリーを選び直す（映像は動かさない）。

        ラリーの合間では選択をそのまま残す。映像の場面がないラリー（見落とした 1 点）を
        選んでいるときは、はじまり・終わりを探して動かしている最中なので選択を変えない。"""
        cur = self._rally()
        if cur is not None and cur.get("start") is None:
            return
        i = self._rally_at(f)
        if i is not None and i != self.sel:
            self._select(i, seek=False)

    def _page_menu(self):
        menu = QMenu(self)
        if self.m is not None:
            # 解析と確認の状態ごと、ほかの人の AEGIS で開けるファイルにする（ADR 0249）
            menu.addAction("共有ファイルに書き出す…", self._export_share)
            menu.addSeparator()
        menu.addAction("キー操作: スペース=再生、R=ラリーをはじめから、"
                       + "、".join(f"{t.shortcut}={t.label}の表示" for t in VIEW_TOGGLES if t.shortcut)
                       + "、←→=1コマ、Shift+←→=1秒、Ctrl+←→=前後のプレー、↑↓=前後のラリー、Enter=確認OK").setEnabled(False)
        menu.exec(self.cursor().pos())

    def scene(self, f: int, shown: dict[str, bool], rally: int | None = None) -> dict:
        """フレーム f で映像と作戦ボードに重ねるもの。見直しの画面と動画の書き出しで同じものを使う。

        rally を渡すと、f がそのラリーの外（書き出しで前後に足した余裕のコマ）でも、そのラリーとして描く。

        {"overlay": 映像の重ね描き, "board": 作戦ボードの属性, "rally": ラリーの番号 or None}"""
        m = self.m
        players, ball, trail = {}, None, []
        if self.players is not None and f < len(self.players):
            for i, pid in enumerate(PLAYER_IDS):
                xy = nan_to_none(self.players[f, i])
                if xy:
                    players[pid] = xy
        board_ball = None
        if self.ball is not None and f < len(self.ball):
            ball = nan_to_none(self.ball[f])  # 映像の上には、見下ろしで見えたままの位置
            board_ball = nan_to_none(self.ball_board[f])  # 作戦ボードには、高さで真下へ直した位置
            n = int(round(TRAIL_SEC * m.fps))
            for g in range(max(0, f - n), f + 1):
                xy = nan_to_none(self.ball_board[g])
                if xy:
                    trail.append(xy)
        labels = {pid: m.player_label(pid) for pid in PLAYER_IDS}
        overlay = {"players": players, "ball": ball, "labels": labels}
        board = {
            "players": players, "labels": {pid: labels[pid] for pid in players}, "ball": board_ball, "trail": trail,
            "play_mark": None, "segment": None, "block": None, "digs": None, "initial": None, "caption": "",
        }
        at = None
        if self.data:
            rallies = self.data["rallies"]
            scores = score_after(rallies)
            for i, r in enumerate(rallies):
                if (i == rally) if rally is not None else (r.get("start") is not None and r["start"] <= f <= r["end"]):
                    at = i
                    prev = scores[i - 1] if i > 0 and rallies[i - 1]["set"] == r["set"] else (0, 0)
                    board["caption"] = f"ラリー {i + 1}　　青 {prev[0]} - {prev[1]} 赤"
                    for p in r.get("plays", []):
                        if abs(p["frame"] - f) <= 3 and p.get("x") is not None:
                            board["play_mark"] = (*self._board_xy(p["frame"], p["x"], p["y"]),
                                                  f"{self._play_name(p)}  {m.player_label(p['player'])}")
                    if shown.get("path"):
                        board["segment"] = self._segment(r, f)
                    if shown.get("block"):
                        it = block.current(self._blocks(r), f)
                        if it is not None:
                            board["block"] = {
                                "zone": it["zone"], "ideal": it["ideal"], "net": it["net"], "net_in": it["net_in"],
                                "actual": it["actual"], "team": it["defend"], "reached": it["reached"],
                                "text": self._block_text(it),
                            }
                            overlay["block"] = {"zone": it["zone"], "team": it["defend"]}
                    if shown.get("dig"):
                        it = dig.current(self._digs(r), f)
                        if it is not None:
                            board["digs"] = {
                                "team": it["defend"], "side": it["side"], "area": it["area"], "spiker": it["spiker"],
                                "spots": it["spots"], "lines": self._dig_lines(it),
                            }
                            overlay["digs"] = {"team": it["defend"], "spots": it["spots"]}
                    if shown.get("initial"):
                        it = initial.current(self._initials(r), f)
                        if it is not None:
                            board["initial"] = {
                                "team": it["defend"], "spots": it["spots"],
                                "toss": (it["toss"]["x"], it["toss"]["y"]), "lines": self._initial_lines(it),
                            }
                            overlay["initial"] = {"team": it["defend"], "spots": it["spots"]}
                    break
        return {"overlay": overlay, "board": board, "rally": at}

    @staticmethod
    def apply_scene(sc: dict, view: VideoView, board: TacticsBoard) -> None:
        view.overlay = sc["overlay"]
        for k, v in sc["board"].items():
            setattr(board, k, v)

    def _render(self) -> None:
        f = self.cur
        m = self.m
        self.apply_scene(self.scene(f, self.shown), self.view, self.board)
        self._mark_now()
        self.board.update()
        self.view.update()
        self.timeline.pos = f
        self.timeline.update()
        self.time_label.setText(f"{fmt_time(f, m.fps)[:5]} / {fmt_time(m.frame_count, m.fps)[:5]}")

    # ================================================================ 一覧
    def _set_filter(self, v):
        self.only_todo = bool(v)
        self._fill_list()

    def _refresh_all(self):
        self._fill_list()
        self._fill_detail()
        self._fill_timeline()
        self._fill_summary()

    def _fill_summary(self):
        if not self.data or not self.data["rallies"]:
            self.summary.setText("")
            self.progress.setText("")
            self.progress_bar.setVisible(False)
            return
        rallies = self.data["rallies"]
        scores = score_after(rallies)
        finals = {}
        for r, s in zip(rallies, scores):
            finals[r["set"]] = s
        self.summary.setText("　" + "　/　".join(f"{b} - {r}" for _k, (b, r) in sorted(finals.items())))
        done = sum(1 for r in rallies if not r.get("provisional"))
        self.progress.setText(f"確認済み {done} / {len(rallies)}")
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, len(rallies))
        self.progress_bar.setValue(done)

    def _fill_timeline(self):
        segs = []
        if self.data:
            for i, r in enumerate(self.data["rallies"]):
                if r.get("start") is not None:
                    segs.append((r["start"], r["end"], r.get("scorer"), bool(r.get("provisional")), i + 1))
        self.timeline.segments = segs
        self.timeline.selected = (self.sel + 1) if self.sel is not None else None
        self.timeline.update()

    def _fill_list(self):
        self.cards = []
        while self.list_lay.count() > 1:
            it = self.list_lay.takeAt(0)
            w = it.widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        if not self.data:
            msg = label("解析が終わるとここにラリーが並びます。", "sub", wrap=True)
            self.list_lay.insertWidget(0, msg)
            return
        rallies = self.data["rallies"]
        scores = score_after(rallies)
        pos = 0
        cur_set = None
        for i, (r, s) in enumerate(zip(rallies, scores)):
            if r["set"] != cur_set:
                cur_set = r["set"]
                h = label(f"セット {cur_set + 1}", "sub")
                h.setStyleSheet("font-weight: 700; padding-top: 6px;")
                self.list_lay.insertWidget(pos, h)
                pos += 1
            if self.only_todo and not r.get("provisional") and i != self.sel:
                continue
            c = RallyCard(i, r, s, self.m)
            c.picked.connect(self._select)
            c.set_selected(i == self.sel)
            self.list_lay.insertWidget(pos, c)
            pos += 1
            self.cards.append(c)

    def _select(self, i: int, seek: bool = True):
        if not self.data or not (0 <= i < len(self.data["rallies"])):
            return
        self.sel = i
        if self.only_todo and not any(c.idx == i for c in self.cards):
            self._fill_list()  # 「未確認だけ」で隠れていた確認済みのラリーも、選んでいる間は出す
        for c in self.cards:
            c.set_selected(c.idx == i)
        # 並べ直したばかりの一覧はまだ高さが決まっていないので、配置が済んでからスクロールする
        QTimer.singleShot(0, self._scroll_to_selected)
        self._fill_detail()
        self._fill_timeline()
        r = self._rally()
        if seek and r and r.get("start") is not None:
            self._seek(r["start"])

    def _scroll_to_selected(self) -> None:
        for c in self.cards:
            if c.idx == self.sel:
                self.list_scroll.ensureWidgetVisible(c, 0, 60)

    def _prev_rally(self):
        if self.data:
            self._select(max(0, (self.sel if self.sel is not None else 1) - 1))

    def _next_rally(self):
        if self.data:
            self._select(min(len(self.data["rallies"]) - 1, (self.sel if self.sel is not None else -1) + 1))

    # ================================================================ 詳細
    def _fill_detail(self):
        r = self._rally()
        for w in (self.c_scorer, self.c_outcome, self.c_who, self.done_btn, self.d_more):
            w.setEnabled(r is not None)
        self.plays_flow.clear()
        self._flow: list[tuple[int, DragChip, QLabel | None]] = []  # プレーの流れの (場面, 枠, 後ろの矢印)
        self._flow_now: tuple[int, bool] | None = None
        for lay, head in ((self.blocks_list, self.block_title), (self.digs_list, self.dig_title),
                          (self.initials_list, self.initial_title)):
            self._clear(lay)
            head.setVisible(False)
        if r is None:
            self.d_title.setText("ラリーを選んでください")
            self.d_score.setText("")
            return
        m = self.m
        scores = score_after(self.data["rallies"])
        b, rr = scores[self.sel]
        self.d_title.setText(f"ラリー {self.sel + 1}")
        self.d_score.setText(f"<span style='color:{theme.BLUE}; font-weight:700'>{b}</span>"
                             f"<span style='color:{theme.SUB}'> - </span>"
                             f"<span style='color:{theme.RED}; font-weight:700'>{rr}</span>")
        self.c_scorer.set_value(r.get("scorer"))
        self.c_outcome.set_value(r.get("outcome") or "unknown")
        # だれが: ミスなら点を取られた側、それ以外は点を取った側
        scorer = r.get("scorer") or "blue"
        who_team = scorer if (r.get("outcome") or "unknown") != "miss" else ("red" if scorer == "blue" else "blue")
        self.who_label.setText("だれがミスした？" if r.get("outcome") == "miss" else "だれが決めた？")
        opts = [(m.player_label(p), p) for p in PLAYER_IDS if team_of(p) == who_team]
        cur = r.get("outcome_player")
        if cur and team_of(cur) != who_team:
            opts.append((m.player_label(cur), cur))
        self.c_who.set_options(opts)
        self.c_who.set_value(cur)

        for k, p in enumerate(r.get("plays", [])):
            team = p.get("team") or team_of(p.get("player"))
            chip = DragChip(f"{self._play_name(p)}\n{m.player_label(p.get('player'))}", k)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.setStyleSheet(
                f"QPushButton {{ background: {theme.TEAM_SOFT.get(team, theme.BG)}; color: {theme.TEXT};"
                f" border: 1px solid {theme.TEAM.get(team, theme.LINE)}; border-radius: {theme.RADIUS_CTRL}px; padding: 6px 12px; min-height: 0; font-size: 13px; }}"
                f"QPushButton:hover {{ border-width: 2px; }}"
                f"QPushButton[now=\"true\"] {{ border: 2px solid {theme.SIGNAL}; padding: 5px 11px; }}"
                f"QPushButton[dragging=\"true\"] {{ background: {theme.BG}; color: {theme.SUB}; border-style: dashed; }}"
            )
            tip = f"{fmt_time(p['frame'], m.fps)}　{court.mas_label(p.get('x'), p.get('y'))}"
            if p.get("kind") == "attack":
                tip += f"　{self._height_label(p['frame'])}"
            chip.setToolTip(tip + "\nドラッグで並べ替え（場面はそのままで、種類とだれがが入れ替わる）")
            chip.clicked.connect(lambda _=False, f=p["frame"]: self._seek(f))
            chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            chip.customContextMenuRequested.connect(lambda _pt, k=k: self._play_menu(k))
            self.plays_flow.addWidget(chip)
            arrow = None
            if k < len(r["plays"]) - 1:
                arrow = icon_label("chevron-right", theme.SUB, 16)
                self.plays_flow.addWidget(arrow)
            self._flow.append((p["frame"], chip, arrow))
        if not r.get("inferred") or r.get("start") is not None:
            add = button("この場面にプレーを足す", "ghost", self._add_play, "いま映っている場面にプレーを足す", icon="plus")
            self.plays_flow.addWidget(add)
        self.plays_box.updateGeometry()
        self._mark_now()
        self._fill_gaps(r)
        if r.get("provisional"):
            self.done_btn.setText("確認OK、次のラリーへ（Enter）")
            self.done_btn.setProperty("kind", "primary")
            set_icon(self.done_btn, "check")
        else:
            self.done_btn.setText("確認済み — 未確認に戻す")
            self.done_btn.setProperty("kind", None)
            self.done_btn.setIcon(QIcon())
        self.done_btn.style().unpolish(self.done_btn)
        self.done_btn.style().polish(self.done_btn)

    def _flow_position(self, f: int) -> tuple[int, bool] | None:
        """再生位置 f が、選んでいるラリーのプレーの流れのどこか。

        (いちばん最近のプレーの番号, 次のプレーへ向かう途中か) を返す。プレーのちょうどその場面
        （前後 3 コマ）なら途中ではない。ラリーの外・最初のプレーより前・映像の場面がないラリーは None。"""
        r = self._rally()
        if r is None or r.get("start") is None or not (r["start"] <= f <= r["end"]) or not self._flow:
            return None
        k = None
        for i, (frame, _chip, _arrow) in enumerate(self._flow):
            if frame <= f + 3 and (k is None or frame >= self._flow[k][0]):
                k = i
        if k is None:
            return None
        between = f > self._flow[k][0] + 3 and self._flow[k][2] is not None
        return k, between

    def _mark_now(self) -> None:
        """プレーの流れに、いまの再生位置を AEGIS シアンで出す。

        いちばん最近のプレーの枠を縁取り、次のプレーへ向かう途中なら、あいだの矢印をシアンの再生の印にする。
        再生中は毎コマ呼ばれるので、位置が変わったときだけ描き直す。"""
        now = self._flow_position(self.cur)
        if now == self._flow_now:
            return
        old, self._flow_now = self._flow_now, now
        for state, on in ((old, False), (now, True)):
            if state is None:
                continue
            k, between = state
            _frame, chip, arrow = self._flow[k]
            chip.setProperty("now", "true" if on else "false")
            restyle(chip)
            if arrow is not None:
                # 途中なら、矢印を再生の印（▶）に替えて「いまここ」を示す
                arrow.setPixmap(icons.pixmap("play", theme.SIGNAL, 16) if on and between
                                else icons.pixmap("chevron-right", theme.SUB, 16))

    def _fill_gaps(self, r: dict) -> None:
        """理想ブロック・理想ディグ・理想初期位置の枠。左に攻撃側、右に理想位置とのギャップ（事実の言い方）。"""
        m = self.m
        items = self._blocks(r)
        self.block_title.setVisible(bool(items))
        for it in items:
            gap = block.gap(it)
            card = GapCard(
                team_of(it["attack"].get("player")) or it["attack"].get("team"), it["defend"],
                [(PLAY_LABEL["attack"], m.player_label(it["attack"].get("player")) or "—"),
                 ("打点", *self._height_short(it["frame"]))],
                [("ブロック", m.player_label(it.get("nearest")) or "—"),
                 ("ポジション適正", gap, gap_tone(gap))])
            tip = [fmt_time(it["frame"], m.fps), f"理想ブロック（クロス）：{self._block_where(it)}",
                   self._height_text(it)]
            if it.get("net_in") is not None:
                tip.append("スパイクはブロック範囲の" + ("中を通った" if it["net_in"] else "外を通った")
                           + ("" if it["seen"] else "（ネットの手前で見えなくなったので向きから推定）"))
            tip.append("サイドラインから内側 1〜3.5 マス、ネット際（張り付き〜1 マス離れ）がクロスブロックの位置です。"
                       "トスがアンテナまで届かないときは、トスの軌道と速さから予測した終点に合わせて内側へずらします")
            card.setToolTip("\n".join(tip))
            card.clicked.connect(lambda f=it["frame"]: self._seek(f))
            self.blocks_list.addWidget(card)
        items = self._digs(r)
        self.dig_title.setVisible(bool(items))
        for it in items:
            a = it["attack"]
            card = GapCard(
                team_of(a.get("player")) or a.get("team"), it["defend"],
                [(PLAY_LABEL["attack"], f"{m.player_label(a.get('player')) or '—'}（{dig.lane(it['side'], it['sideline'])}）"),
                 (("トス終点", dig.inside_label(it["end_v"], it["sideline"])) if it["from_toss"]
                  else ("位置", dig.inside_label(it["hit_v"], it["sideline"]))),
                 ("打点", *self._height_short(it["frame"]))],
                self._spot_rows(it["spots"]))
            blocker = m.player_label(it["blocker"]) if it.get("blocker") else "—"
            card.setToolTip("\n".join([
                f"{fmt_time(it['frame'], m.fps)}　スパイクの瞬間の位置で比べています",
                self._roles_text(it["spots"]) + f"　ブロック：{blocker}",
                "ギャップは、理想位置から見ていまどちらへ何マスずれていたかです（上下左右は作戦ボードの向き）"]))
            card.clicked.connect(lambda f=it["frame"]: self._seek(f))
            self.digs_list.addWidget(card)
        items = self._initials(r)
        self.initial_title.setVisible(bool(items))
        for it in items:
            t = it["toss"]
            card = GapCard(
                team_of(t.get("player")) or t.get("team"), it["defend"],
                [(PLAY_LABEL["toss"], m.player_label(t.get("player")) or "—"),
                 ("位置", initial.toss_lean(it["toss_v"]))],
                self._spot_rows(it["spots"]))
            card.setToolTip("\n".join([
                f"{fmt_time(it['judge'], m.fps)}　トスの 0.2 秒前の位置で比べています（セット位置 {court.mas_label(t['x'], t['y'])}）",
                self._roles_text(it["spots"]),
                "トスの前は打つサイドがまだ決まっていないので、前衛 2 人・後衛 2 人で見ています",
                "ギャップは、理想位置から見ていまどちらへ何マスずれていたかです（上下左右は作戦ボードの向き）"]))
            card.clicked.connect(lambda f=it["judge"]: self._seek(f))
            self.initials_list.addWidget(card)

    def _spot_rows(self, spots: list[dict]) -> list[tuple]:
        """担当ごとのギャップを、人の番号順に 1 行ずつ。担当の人がいなければ担当の名前で出す。"""
        order = {p: k for k, p in enumerate(PLAYER_IDS)}
        rows = []
        for sp in sorted(spots, key=lambda sp: order.get(sp.get("who"), len(order))):
            gap = dig.gap(sp)
            rows.append((self.m.player_label(sp.get("who")) or sp["name"], gap, gap_tone(gap)))
        return rows

    def _roles_text(self, spots: list[dict]) -> str:
        """「担当　青1＝逆サイド前衛・青2＝対角後衛」。"""
        return "担当　" + "・".join(f"{self.m.player_label(sp['who'])}＝{sp['name']}" for sp in spots if sp.get("who"))

    def _height_short(self, f: int) -> tuple[str, str | None]:
        """枠に出す、打点の高さの一言と色分け。"""
        if not self._height_known(f):
            return "調べています…", "muted"
        high = spike_height.is_high(self.heights[int(f)])
        if high is None:
            return "不明", "muted"
        return ("高打点", "off") if high else ("低打点", None)

    def _save(self, relist: bool = True):
        if self.m and self.data is not None:
            self.m.save_rallies(self.data)
            self._measure_heights()  # スパイクを足したり、場面を直したりしたとき
            self._measure_ball_heights()  # ラリーの場面を広げたとき
        if relist:
            self._refresh_all()

    def _set_field(self, key: str, value):
        r = self._rally()
        if r is None:
            return
        if key in ("outcome", "outcome_player"):
            # 決まり手を直したら、流れの該当するプレー（点を取った側の最後・ミスなら失点側の最後）も同じに直す
            outcome_to_plays(r, key, value)
        else:
            r[key] = value
            if key == "scorer":
                outcome_from_plays(r)  # 点を取った側が変われば、決まり手が指すプレーも変わる
        self._save()

    def _play_menu(self, k: int):
        r = self._rally()
        if r is None or k >= len(r["plays"]):
            return
        p = r["plays"][k]
        menu = QMenu(self)
        km = menu.addMenu("プレーの種類")
        for kind in PLAY_KINDS:
            a = km.addAction(PLAY_LABEL[kind])
            a.setCheckable(True)
            a.setChecked(kind == p["kind"])
            a.triggered.connect(lambda _=False, kind=kind: self._edit_play(k, "kind", kind))
        pm = menu.addMenu("だれのプレー")
        for pid in PLAYER_IDS:
            a = pm.addAction(self.m.player_label(pid))
            a.setCheckable(True)
            a.setChecked(pid == p.get("player"))
            a.triggered.connect(lambda _=False, pid=pid: self._edit_play(k, "player", pid))
        menu.addSeparator()
        if p["frame"] != self.cur:
            menu.addAction(f"いまの場面（{fmt_time(self.cur, self.m.fps)}）に合わせる", lambda: self._retime_play(k))
        menu.addAction("このプレーを消す", lambda: self._delete_play(k))
        menu.exec(self.cursor().pos())

    def _edit_play(self, k: int, key: str, value):
        r = self._rally()
        r["plays"][k][key] = value
        if key == "kind":
            r["plays"][k]["by_hand"] = True  # 人が決めた種類は、ネット下の返球の判定でも変えない
            r["plays"][k].pop("under_net", None)
        if key == "player":
            r["plays"][k]["team"] = team_of(value)
        outcome_from_plays(r)  # 決まり手は流れに合わせる
        self._save()

    def _move_play(self, src: int, dst: int):
        """プレーの流れをドラッグで並べ替えた。場面（時刻と位置）は時刻の順のまま、種類とだれがを動かす。"""
        r = self._rally()
        if r is None or not r.get("plays"):
            return
        r["plays"] = move_play(r["plays"], src, dst)
        outcome_from_plays(r)
        self._save()

    def _retime_play(self, k: int):
        """プレーの時刻を、いまの場面に合わせる。種類とだれがはそのまま。触った位置はいまのボールの位置に直す
        （ボールが見えていなければ元の位置のまま）。時刻が前後のプレーを越えたら、流れも時刻の順に並べ直す。"""
        r = self._rally()
        if r is None or k >= len(r["plays"]):
            return
        p = r["plays"][k]
        p["frame"] = f = self.cur
        if self.ball is not None:
            xy = nan_to_none(self.ball[f])
            if xy:
                p["x"], p["y"] = xy
        r["plays"].sort(key=lambda q: q["frame"])
        outcome_from_plays(r)  # 並びが変われば、決まり手が指すプレーも変わる
        self._save()

    def _delete_play(self, k: int):
        r = self._rally()
        del r["plays"][k]
        outcome_from_plays(r)
        self._save()

    def _add_play(self):
        r = self._rally()
        if r is None:
            return
        f = self.cur
        pid, x, y = PLAYER_IDS[0], None, None
        if self.ball is not None:
            xy = nan_to_none(self.ball[f])
            if xy:
                x, y = xy
        if self.players is not None and x is not None:
            d = np.hypot(self.players[f, :, 0] - x, self.players[f, :, 1] - y)
            if not np.all(np.isnan(d)):
                pid = PLAYER_IDS[int(np.nanargmin(d))]
        r["plays"].append({"frame": f, "kind": "touch", "player": pid, "team": team_of(pid), "x": x, "y": y,
                           "by_hand": True})
        r["plays"].sort(key=lambda p: p["frame"])
        outcome_from_plays(r)
        self._save()

    def _toggle_done(self):
        r = self._rally()
        if r is None:
            return
        r["provisional"] = not r.get("provisional", True)
        done_i = self.sel
        self._save()
        if not r["provisional"]:
            # 確認した行を緑に光らせてから次へ（押した手応え）。全部済んだら知らせる
            card = next((c for c in self.cards if c.idx == done_i), None)
            if card is not None:
                motion.flash(card, theme.GREEN, theme.RADIUS_CTRL)
            nxt = next((i for i in range(self.sel + 1, len(self.data["rallies"])) if self.data["rallies"][i].get("provisional")), None)
            if nxt is not None:
                self._select(nxt)
            elif not any(x.get("provisional") for x in self.data["rallies"]):
                motion.toast(self.window(), "すべてのラリーを確認しました")

    def _rally_menu(self):
        r = self._rally()
        if r is None:
            return
        menu = QMenu(self)
        menu.addAction(f"いまの場面（{fmt_time(self.cur, self.m.fps)[:5]}）をラリーのはじまりにする", lambda: self._set_bound("start"))
        menu.addAction(f"いまの場面（{fmt_time(self.cur, self.m.fps)[:5]}）をラリーの終わりにする", lambda: self._set_bound("end"))
        menu.addSeparator()
        menu.addAction("選手を入れ替える…", self._swap_players)
        menu.addSeparator()
        menu.addAction("この前にラリーを足す", self._insert_rally)
        menu.addAction("このラリーを消す", self._delete_rally)
        menu.exec(self.cursor().pos())

    def _set_bound(self, key: str):
        r = self._rally()
        f = self.cur
        other = r.get("end" if key == "start" else "start")
        if other is not None and ((key == "start" and f >= other) or (key == "end" and f <= other)):
            QMessageBox.information(self, "ラリー", "終わりは、はじまりより後にしてください。")
            return
        r[key] = f
        if r.get("start") is not None and r.get("end") is None:
            r["end"] = min(self.m.frame_count - 1, f + int(self.m.fps * 5))
        if r.get("end") is not None and r.get("start") is None:
            r["start"] = max(0, f - int(self.m.fps * 5))
        self._save()

    def _insert_rally(self):
        i = self.sel if self.sel is not None else len(self.data["rallies"])
        ref = self.data["rallies"][i] if i < len(self.data["rallies"]) else None
        self.data["rallies"].insert(i, {
            "id": uuid.uuid4().hex[:10], "set": ref["set"] if ref else 0, "start": None, "end": None,
            "scorer": "blue", "outcome": "unknown", "outcome_player": None, "plays": [],
            "provisional": True, "inferred": True,
        })
        self.sel = i
        self._save()

    def _delete_rally(self):
        if QMessageBox.question(self, "このラリーを消す", f"ラリー {self.sel + 1} を消します。後ろのスコアは自動で付け直します。") != QMessageBox.StandardButton.Yes:
            return
        del self.data["rallies"][self.sel]
        self.sel = min(self.sel, len(self.data["rallies"]) - 1) if self.data["rallies"] else None
        self._save()

    def _swap_players(self):
        r = self._rally()
        if r.get("start") is None or self.players is None:
            QMessageBox.information(self, "選手を入れ替える", "映像の場面がないラリーでは入れ替えられません。")
            return
        d = SwapDialog(self.m, self)
        if not d.exec():
            return
        a, b = d.va, d.vb
        ia, ib = PLAYER_IDS.index(a), PLAYER_IDS.index(b)
        s, e = r["start"], r["end"] + 1
        tmp = self.players[s:e, ia].copy()
        self.players[s:e, ia] = self.players[s:e, ib]
        self.players[s:e, ib] = tmp
        np.savez_compressed(self.m.tracks_path, players=self.players, ball=self.ball)
        self._block_cache.clear()  # 一番近かった人が変わる
        self._dig_cache.clear()
        self._initial_cache.clear()
        swap = {a: b, b: a}
        for p in r["plays"]:
            if p.get("player") in swap:
                p["player"] = swap[p["player"]]
        if r.get("outcome_player") in swap:
            r["outcome_player"] = swap[r["outcome_player"]]
        self._save()
        self._render()

    def grades(self, only: set[int] | None = None) -> dict:
        """1 試合を通した、プレイヤーごとの守備の採点（grade.PlayerGrade）。理想位置はラリーごとに覚えた結果を使う。

        only を渡すと、その番号のラリーだけで数える（動画に書き出したラリーだけの採点）。"""
        per_rally = []
        for i, r in enumerate((self.data or {}).get("rallies", [])):
            if r.get("start") is None or r.get("end") is None or (only is not None and i not in only):
                per_rally.append(([], [], []))
                continue
            per_rally.append((self._initials(r), self._blocks(r), self._digs(r)))
        return grade.collect(per_rally, PLAYER_IDS)

    def _open_grade(self):
        if not self.m:
            return
        d = GradeDialog(self.m, self.grades(), self)
        d.jump.connect(self._jump_to)
        d.exec()

    def _export_share(self):
        from . import sharing

        if self.reader:
            self.reader.pause()
            set_playing(self.play_btn, False)
        sharing.export_with_dialog(self, self.win, self.m)

    def _open_export(self):
        if not self.m or not self.data:
            return
        from .export import ExportDialog

        if self.reader:
            self.reader.pause()
            set_playing(self.play_btn, False)
        ExportDialog(self, self).exec()

    def _jump_to(self, f: int) -> None:
        """採点の場面へ。そのフレームを含むラリーを選んでからシークする。"""
        i = self._rally_at(f)
        if i is not None and i != self.sel:
            self._select(i, seek=False)
        self._seek(f)

    def _edit_names(self):
        if not self.m:
            return
        d = PlayersDialog(self.m, self.players, self.data["rallies"] if self.data else [], self)
        if d.exec():
            m = Match.load(self.m.folder)
            m.player_names = d.values()
            m.save()
            self.m = m
            self._refresh_all()
            self._render()


__all__ = ["ReviewPage", "QPixmap"]
