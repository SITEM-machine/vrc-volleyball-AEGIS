"""守備の採点と総評の画面（見直し画面から開くダイアログ）。

左にプレイヤー 8 人の点数（チームごと）、右に選んだ人の内訳と総評。大きくずれた場面を押すと、
ダイアログを閉じてその場面へ飛ぶ。採点のしくみは aegis/grade.py。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog, QGridLayout, QHBoxLayout, QProgressBar, QScrollArea, QVBoxLayout, QWidget

from .. import grade
from ..project import PLAYER_IDS, Match
from . import icons, motion, theme
from .components import Card, HelpMark, button, icon_label, label

HELP_GRADE = [
    ("場面", "トス前・ブロック・ディグ（守る側のとき）"),
    ("点数", "場面ごとに 100 点満点で採点した平均（0〜100 点）\n位置どおりなら 100 点、外れたら縦と横のずれ 1 マス（0.5 単位）ごとに −20 点"),
    ("数えない", "足元円が写っていない場面"),
]


def num_text(v: float) -> str:
    """「87.5」「100」「−12」。小数は 1 桁まで。マイナスは全角の長い線。"""
    s = f"{abs(v):.1f}".rstrip("0").rstrip(".")
    return f"−{s}" if v < 0 else s


def score_text(v: float) -> str:
    """点数（場面ごとの点の平均）。「87.5 点」。"""
    return f"{num_text(v)} 点"


def minus_text(v: float) -> str:
    """減点（マス）。0 は「0」、ほかは「−12.5」。"""
    return num_text(-v) if v else "0"


def score_color(g: grade.PlayerGrade) -> str:
    return theme.TEXT if g.minus == 0 else theme.ACCENT_DARK


def team_of(pid: str) -> str:
    return pid.split("-")[0]


class PlayerRow(Card):
    """左の一覧の 1 人。名前・点数・位置どおりの回数。"""
    picked = Signal(str)

    def __init__(self, pid: str, name: str, g: grade.PlayerGrade):
        super().__init__(clickable=True)
        self.pid = pid
        self.setObjectName("gradeRow")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 8, 12, 8)
        lay.setSpacing(8)
        lay.addWidget(icon_label("circle", theme.TEAM[team_of(pid)], 10))
        col = QVBoxLayout()
        col.setSpacing(0)
        nm = label(name)
        nm.setStyleSheet("font-weight: 700;")
        col.addWidget(nm)
        sub = label(f"位置どおり {g.reached} / {g.count}" if g.count else "場面なし", "sub")
        sub.setStyleSheet("font-size: 12px;")
        col.addWidget(sub)
        lay.addLayout(col, 1)
        sc = label(score_text(g.total) if g.count else "—")
        sc.setObjectName("gradeScore")
        sc.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 22px; font-weight: 700; color: {score_color(g)};")
        lay.addWidget(sc)
        self.clicked.connect(lambda: self.picked.emit(self.pid))


class GradeDialog(QDialog):
    """1 試合を通した、プレイヤーごとの守備の点数と総評。jump(フレーム) でその場面へ。"""
    jump = Signal(int)

    def __init__(self, m: Match, grades: dict[str, grade.PlayerGrade], parent=None, first: str | None = None,
                 still: bool = False):
        """still: 動画の書き出し用の 1 枚（閉じるボタンを出さず、場面へ飛ぶ案内も書かない）。"""
        super().__init__(parent)
        self.still = still
        self.setWindowTitle("守備の採点")
        self.setMinimumSize(900, 600)
        self.m = m
        self.grades = grades
        self.rows: dict[str, PlayerRow] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(label("守備の採点", "title"))
        mark = HelpMark("守備の採点", HELP_GRADE)
        mark.setObjectName("gradeHelp")
        head.addWidget(mark)
        head.addStretch()
        root.addLayout(head)
        root.addWidget(label("1 試合を通して、場面ごとの点（位置どおりなら 100 点、ずれ 1 マスごとに −20 点）を平均しています。", "sub", wrap=True))

        body = QHBoxLayout()
        body.setSpacing(theme.GAP + 4)
        root.addLayout(body, 1)

        side = QVBoxLayout()
        side.setSpacing(6)
        for team in ("blue", "red"):
            h = label(theme.TEAM_NAME[team], "sub")
            h.setStyleSheet(f"color: {theme.TEAM[team]}; font-weight: 700; padding-top: 4px;")
            side.addWidget(h)
            pids = [p for p in PLAYER_IDS if team_of(p) == team]
            for pid in pids:
                row = PlayerRow(pid, m.player_label(pid), grades[pid])
                row.picked.connect(self.show_player)
                side.addWidget(row)
                self.rows[pid] = row
        side.addStretch()
        sw = QWidget()
        sw.setLayout(side)
        sw.setFixedWidth(260)
        body.addWidget(sw)

        self.detail = QWidget()
        self.detail_lay = QVBoxLayout(self.detail)
        self.detail_lay.setContentsMargins(0, 0, 8, 0)
        self.detail_lay.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self.detail)
        body.addWidget(scroll, 1)

        if not still:
            row = QHBoxLayout()
            row.addStretch()
            row.addWidget(button("閉じる", None, self.accept))
            root.addLayout(row)

        if first is None:
            scored = [p for p in PLAYER_IDS if grades[p].count]
            first = scored[0] if scored else PLAYER_IDS[0]
        self.show_player(first)

    def _clear(self) -> None:
        while self.detail_lay.count():
            it = self.detail_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
            elif it.layout() is not None:
                self._clear_layout(it.layout())

    def _clear_layout(self, lay) -> None:
        while lay.count():
            it = lay.takeAt(0)
            if it.widget() is not None:
                it.widget().deleteLater()
            elif it.layout() is not None:
                self._clear_layout(it.layout())

    def show_player(self, pid: str) -> None:
        self.current = pid
        for p, r in self.rows.items():
            r.set_selected(p == pid)
        self._clear()
        g = self.grades[pid]
        team = team_of(pid)
        lay = self.detail_lay

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(icon_label("circle", theme.TEAM[team], 14))
        top.addWidget(label(self.m.player_label(pid), "h2"))
        top.addStretch()
        if g.count:
            sc = label(score_text(g.total))
            sc.setObjectName("detailScore")
            sc.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 34px; font-weight: 700; color: {score_color(g)};")
            top.addWidget(sc)
            if not self.still:
                # 100 点から下がっていく様子を見せる（出たあとで動かすので、作った直後の値は最後の点数）
                QTimer.singleShot(0, sc, lambda sc=sc, v=g.total: motion.count_up(sc, v, score_text, start=100.0))
        lay.addLayout(top)
        if not g.count:
            lay.addWidget(label("守る側で写っている場面がありません。", "sub", wrap=True))
            lay.addStretch()
            return
        lay.addWidget(label(f"{g.count} 場面の平均　位置どおり {g.reached} 回、1 回あたり {grade._fmt(g.average)} マスのずれ", "sub", wrap=True))

        # 場面ごとの内訳
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        for i, sc_key in enumerate(grade.SCENES):
            evs = g.scene(sc_key)
            tile = Card()
            tile.setObjectName(f"sceneTile_{sc_key}")
            tl = QVBoxLayout(tile)
            tl.setContentsMargins(14, 10, 14, 10)
            tl.setSpacing(2)
            tl.addWidget(label(grade.SCENE_LABEL[sc_key], "sub"))
            minus = sum(e.minus for e in evs)
            pts = grade.mean_score(evs) if evs else None
            v = label(score_text(pts) if evs else "—")
            v.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 22px; font-weight: 700;"
                            f" color: {theme.TEXT if minus == 0 else theme.ACCENT_DARK};")
            tl.addWidget(v)
            k = sum(1 for e in evs if e.reached)
            s = label(f"位置どおり {k} / {len(evs)}" if evs else "場面なし", "sub")
            s.setStyleSheet("font-size: 12px;")
            tl.addWidget(s)
            if evs:  # 位置どおりの割合を短い棒で
                bar = QProgressBar()
                bar.setProperty("tone", "ok")
                bar.setRange(0, len(evs))
                bar.setValue(k)
                bar.setFixedHeight(5)
                tl.addWidget(bar)
            grid.addWidget(tile, 0, i)
        lay.addLayout(grid)

        rv = grade.review(g, lambda e: f"ラリー {e.rally + 1}", getattr(self.m, "name", ""))
        lay.addWidget(self._section("thumbs-up", theme.GREEN, "良かった点",
                                    rv["good"], "goodList"))
        lay.addWidget(self._section("target", theme.ACCENT_DARK, "改善点",
                                    rv["improve"], "improveList"))
        if rv["worst"]:
            head = QHBoxLayout()
            head.setSpacing(6)
            head.addWidget(icon_label("triangle-alert", theme.SUB, 16))
            t = label("大きくずれた場面" if self.still else "大きくずれた場面（押すとその場面へ）")
            t.setStyleSheet("font-weight: 700;")
            head.addWidget(t)
            head.addStretch()
            lay.addLayout(head)
            for e in rv["worst"]:
                b = button(f"ラリー {e.rally + 1}　{grade.worst_text(e)}", None, lambda _=False, f=e.frame: self._go(f),
                           icon="chevron-right", icon_right=True)
                b.setObjectName("worstButton")
                b.setStyleSheet("text-align: left;")
                lay.addWidget(b)
        lay.addStretch()

    @staticmethod
    def _section(icon: str, color: str, title: str, lines: list[str], name: str) -> Card:
        card = Card()
        card.setObjectName(name)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(*theme.CARD_PAD)
        cl.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(6)
        head.addWidget(icon_label(icon, color, 16))
        t = label(title)
        t.setStyleSheet(f"font-weight: 700; color: {color};")
        head.addWidget(t)
        head.addStretch()
        cl.addLayout(head)
        for line in lines:
            lb = label(f"{icons.img_tag('circle', theme.SUB, 6)}&nbsp;&nbsp;{line}", wrap=True)
            lb.setTextFormat(Qt.TextFormat.RichText)
            cl.addWidget(lb)
        return card

    def _go(self, f: int) -> None:
        self.jump.emit(int(f))
        self.accept()
