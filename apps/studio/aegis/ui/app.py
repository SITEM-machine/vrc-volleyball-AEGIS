"""AEGIS — VRC Volleyball の試合を記録・解析するデスクトップアプリ。"""
from __future__ import annotations

import logging
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QGraphicsDropShadowEffect, QGridLayout, QHBoxLayout, QInputDialog, QLineEdit, QMainWindow,
    QLabel, QMenu, QMessageBox, QProgressDialog, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import __version__
from .. import eta, obs, recording_check, reveal, settings, share, test_recordings, tutorial, update
from ..analyze import score_after
from ..applog import install_excepthook, setup_logging
from ..detect import probe
from ..messages import explain
from ..paths import migrate_legacy_home
from ..project import CopyCancelled, Match, VideoFile, list_matches
from . import icons, motion, sharing, theme
from .instance import acquire_app_mutex, release_app_mutex
from .components import (
    Callout, Card, PageHeader, RangeSlider, Thumbnailer, brand_mark, button, card_row, icon_label, label, match_thumbnail, page_root,
    set_icon, set_playing, step_title,
)
from .inquiry import InquiryPage
from .review import ReviewPage
from .capture import CapturePage
from .setup import SetupPage
from .status import Item, StatusStrip, SweepBar
from .tutorial import TutorialPage, needs_local_setup
from .video import VideoReader
from .widgets import VideoView, fmt_time


def _status_text(m: Match) -> str:
    """カードに出す、止まっている・失敗した試合の文。解析中の進み具合はカードの進み具合の欄に出す（ADR 0239）。"""
    a = m.analysis
    if a.status == "stopped":
        return "解析を止めています（メニューから再開できます）"
    if a.status == "error":
        return "解析できませんでした: " + a.message
    return ""


def _result(m: Match) -> tuple[list[tuple[int, int]], int, int] | None:
    """解析が済んだ試合の (セットごとの最後のスコア, ラリーの数, 未確認の数)。まだなら None。"""
    data = m.load_rallies() if m.analysis.status == "done" else None
    if not data or not data["rallies"]:
        return None
    rallies = data["rallies"]
    scores = score_after(rallies)
    finals = {}
    for r, s in zip(rallies, scores):
        finals[r["set"]] = s
    todo = sum(1 for r in rallies if r.get("provisional"))
    return [s for _k, s in sorted(finals.items())], len(rallies), todo


def _status_chip(m: Match) -> tuple[str, str, str] | None:
    """サムネイルの左上に出す札 (文字, 文字の色, 地の色)。"""
    st = m.analysis.status
    if st in ("detecting", "analyzing"):  # 何 % かは札の下の進み具合の欄に出す（ADR 0239）
        return "解析中", "white", theme.SIGNAL
    if st == "pending":
        return "順番待ち", "white", "#8A90A0"
    if st == "stopped":
        return "停止中", "white", "#8A90A0"
    if st == "error":
        return "解析できませんでした", "white", theme.RED
    res = _result(m)
    if res is None:
        return None
    todo = res[2]
    if todo:
        return f"要確認 {todo}", "white", theme.ACCENT
    return "確認済み", "white", theme.GREEN


def _busy_chip(text: str, fg: str, bg: str) -> QFrame:
    """回る輪の付いた札（解析中）。"""
    f = QFrame()
    f.setObjectName("busyChip")
    f.setStyleSheet(f"QFrame#busyChip {{ background: {bg}; border-radius: 10px; }}"
                    f"QFrame#busyChip QLabel {{ color: {fg}; background: transparent; font-size: 12px; font-weight: 700; }}")
    lay = QHBoxLayout(f)
    lay.setContentsMargins(7, 3, 10, 3)
    lay.setSpacing(5)
    lay.addWidget(motion.Spinner(11, fg, theme.qcolor(fg, 80).name(QColor.NameFormat.HexArgb)))
    lay.addWidget(QLabel(text))
    return f


# ====================================================================== ホーム

STAGE_TEXT = {"detecting": "選手とボールを読んでいます", "analyzing": "ラリーをまとめています"}
STAGE_OF = {eta.DETECT: "detecting", eta.FINISH: "analyzing"}


@dataclass(frozen=True)
class AnalysisView:
    """解析中の試合の、画面に出す進み具合（カードと下端の帯で同じものを出す）。"""
    stage: str  # detecting | analyzing
    fraction: float  # 解析全体の進み 0〜1
    remaining: str  # 「残り 約 8 分」など


def analysis_view(status: str, progress: float, est: eta.Estimate | None) -> AnalysisView:
    """見積もり（無ければ試合に書いた読み取りの割合）から、画面に出す進み具合を作る。"""
    if est is None:  # 見積もりがまだ無い（解析が始まる直前など）。読み取りの割合を全体の割合に直して出す
        w = 1.0 / (1.0 + eta.DEFAULT_FINISH_RATIO)
        frac = w * progress if status == "detecting" else w
        return AnalysisView(status, frac, eta.remaining_text(None))
    return AnalysisView(STAGE_OF[est.stage], est.fraction, eta.remaining_text(est.remaining))


class AnalysisProgress(QWidget):
    """解析中の試合カードの進み具合の欄。全体の % と残り時間、光の筋が流れるバー、いま何をしているか。"""

    def __init__(self):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(5)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.pct = QLabel()
        self.pct.setStyleSheet(f"color: {theme.SIGNAL}; font-family: '{theme.NUM_FONT}'; font-size: 20px; font-weight: 700;")
        top.addWidget(self.pct, 0, Qt.AlignmentFlag.AlignBaseline)
        self.left = QLabel()
        self.left.setStyleSheet(f"color: {theme.TEXT}; font-size: 13px; font-weight: 700;")
        top.addWidget(self.left, 0, Qt.AlignmentFlag.AlignBaseline)
        top.addStretch()
        lay.addLayout(top)
        self.bar = SweepBar(8)
        lay.addWidget(self.bar)
        self.stage = QLabel()
        self.stage.setStyleSheet(f"color: {theme.SUB}; font-size: 12px;")
        lay.addWidget(self.stage)
        self.view: AnalysisView | None = None

    def show_view(self, v: AnalysisView) -> None:
        if v == self.view:
            return
        self.view = v
        f = max(0.0, min(1.0, v.fraction))
        self.pct.setText(f"{f * 100:.0f}%")
        self.left.setText(v.remaining)
        self.bar.setValue(int(f * 1000))
        self.stage.setText(STAGE_TEXT.get(v.stage, ""))

VIDEO_LABEL = {"copy": "AEGIS に取り込んだ動画", "source": "取り込む前の元の録画"}


class MatchCard(Card):
    WIDTH = 340

    def __init__(self, win: "MainWindow", m: Match):
        super().__init__(clickable=True)
        self.win = win
        self.m = m
        self.setFixedWidth(self.WIDTH)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 14)
        lay.setSpacing(8)
        self.thumb = label()
        self.thumb.setFixedSize(316, 178)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setStyleSheet(f"background: {theme.LINE}; border-radius: 10px; color: {theme.SUB};")
        self.thumb.setPixmap(icons.pixmap("volleyball", theme.SUB, 44))
        lay.addWidget(self.thumb)
        # 解析中は、サムネイルを光の帯がなぞり、札の輪が回る（動いていることを見せる。ADR 0232）
        self.scan = motion.ScanOverlay(self.thumb) if m.analysis.status in ("detecting", "analyzing") else None
        chip = _status_chip(m)
        if chip:
            text, fg, bg = chip
            if self.scan is not None:
                self.chip = _busy_chip(text, fg, bg)
            else:
                self.chip = label(text, "chip")
                self.chip.setStyleSheet(f"color: {fg}; background: {bg};")
            self.chip.setParent(self.thumb)
            self.chip.adjustSize()
            self.chip.move(10, 10)
        row = QHBoxLayout()
        name = label(m.name, "h2")
        name.setWordWrap(True)
        name.setToolTip(m.name)
        row.addWidget(name, 1)
        more = button("", "ghost", self._menu, "その他の操作", icon="ellipsis")
        row.addWidget(more, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(row)
        lay.addWidget(label(f"{m.created[:10].replace('-', '/')} 取り込み　・　{fmt_time(m.frame_count, m.fps)[:5]}", "sub"))
        res = _result(m)
        if res:
            finals, n, todo = res
            sline = QHBoxLayout()
            sline.setSpacing(10)
            score = "<span style='color:#9DA2B0'>　/　</span>".join(
                f"<span style='color:{theme.BLUE}'>{b}</span><span style='color:#9DA2B0'> - </span>"
                f"<span style='color:{theme.RED}'>{r}</span>" for b, r in finals)
            sc = label(score)
            sc.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 22px; font-weight: 700;")
            sline.addWidget(sc)
            sline.addWidget(label(f"{n} ラリー", "sub"), 0, Qt.AlignmentFlag.AlignVCenter)
            sline.addStretch()
            lay.addLayout(sline)
        text = _status_text(m)
        if text:
            lay.addWidget(label(text, "sub", wrap=True))
        # 解析中は、全体の % ・残り時間・バーをカードの中に出す。このカードが画面に見えているあいだは、
        # 下端の帯には出さない（ADR 0239）
        self.progress: AnalysisProgress | None = None
        if self.scan is not None:
            self.progress = AnalysisProgress()
            self.progress.show_view(analysis_view(m.analysis.status, m.analysis.progress, None))
            lay.addWidget(self.progress)
        self.clicked.connect(lambda: win.open_match(self.m))

    def set_progress(self, v: AnalysisView) -> None:
        if self.progress is not None:
            self.progress.show_view(v)

    def set_thumb(self, path: str) -> None:
        pm = QPixmap(path).scaled(316, 178, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                  Qt.TransformationMode.SmoothTransformation)
        self.thumb.setPixmap(pm)
        self.thumb.setStyleSheet("border-radius: 10px;")

    def _menu(self):
        m = self.m
        menu = QMenu(self)
        menu.addAction("開く", lambda: self.win.open_match(m))
        menu.addAction("名前を変える", self._rename)
        self._add_reveal_actions(menu)
        act = menu.addAction("共有ファイルに書き出す…", self._export_share)
        why = share.can_export(m)
        if why:
            act.setEnabled(False)
            act.setToolTip(why)
        menu.setToolTipsVisible(True)
        menu.addSeparator()
        st = m.analysis.status
        if st in ("pending", "detecting", "analyzing"):
            menu.addAction("解析を止める", lambda: (self.win.queue.stop(m), self.win.home.refresh()))
        if st in ("stopped", "error"):
            menu.addAction("解析を再開する", lambda: self.win.queue.enqueue(m, front=True))
        if (m.work_dir / "detections.npz").exists():
            menu.addAction("ラリーと得点の判定だけやり直す", self._redo_proposal)
        menu.addAction("最初から解析し直す", self._redo_all)
        menu.addSeparator()
        menu.addAction("試合を削除", self._delete)
        menu.exec(self.cursor().pos())

    def _add_reveal_actions(self, menu: QMenu) -> None:
        """動画ファイルの場所をエクスプローラーで開く項目。動画が 2 つあれば小さなメニューにまとめる。"""
        files = self.m.video_files()
        if len(files) == 1:
            menu.addAction("動画の場所を開く", lambda f=files[0]: self._reveal(f))
            return
        sub = menu.addMenu("動画の場所を開く")
        for f in files:
            text = VIDEO_LABEL[f.kind] + ("（見つかりません）" if not f.exists else "")
            act = sub.addAction(text, lambda f=f: self._reveal(f))
            act.setToolTip(str(f.path))
        sub.setToolTipsVisible(True)

    def _reveal(self, f: VideoFile) -> None:
        if f.exists:
            reveal.reveal(f.path)
            return
        title = "動画の場所を開く"
        if f.kind == "source":
            text = ("元の録画が見つかりませんでした。\n移動したか、削除したのかもしれません。\n"
                    "（AEGIS に取り込んだ動画は残っているので、見直しはこれまでどおりできます）")
        else:
            text = ("この試合の動画が見つかりませんでした。\n移動したか、削除したのかもしれません。\n"
                    "見直すには、元の録画からもう一度取り込んでください。")
        text += f"\n\n記録している場所:\n{f.path}"
        folder = f.path.parent
        if not folder.is_dir():
            QMessageBox.warning(self, title, text)
            return
        box = QMessageBox(QMessageBox.Icon.Warning, title, text + "\n\nこのフォルダはあります。開きますか？", parent=self)
        open_btn = box.addButton("フォルダを開く", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is open_btn:
            reveal.reveal_folder(folder)

    def _rename(self):
        m = self.m
        name, ok = QInputDialog.getText(self, "名前を変える", "試合の名前", text=m.name)
        if ok and name.strip():
            if self.win.queue.current and self.win.queue.current.folder == m.folder:
                QMessageBox.information(self, "名前を変える", "解析中は名前を変えられません。終わってから変えてください。")
                return
            try:
                m.rename(name.strip())
            except OSError as e:
                QMessageBox.warning(self, "名前を変える", str(e))
            self.win.home.refresh()

    def _export_share(self):
        sharing.export_with_dialog(self, self.win, self.m)

    def _redo_proposal(self):
        m = self.m
        if QMessageBox.question(self, "ラリーと得点の判定だけやり直す", "ラリー・プレー・決まり手を作り直します。\n手で直した内容は消えます。よろしいですか？") != QMessageBox.StandardButton.Yes:
            return
        def prepare():
            if m.rallies_path.exists():
                m.rallies_path.unlink()

        self.win.queue.redo(m, prepare)

    def _redo_all(self):
        m = self.m
        if QMessageBox.question(self, "最初から解析し直す", "映像の読み取りからやり直します（時間がかかります）。\n手で直した内容も消えます。よろしいですか？") != QMessageBox.StandardButton.Yes:
            return
        def prepare():
            shutil.rmtree(m.work_dir, ignore_errors=True)
            for p in (m.tracks_path, m.rallies_path):
                if p.exists():
                    p.unlink()

        self.win.queue.redo(m, prepare)

    def _delete(self):
        m = self.m
        if self.win.queue.current and self.win.queue.current.folder == m.folder:
            QMessageBox.information(self, "削除", "解析中の試合は削除できません。先に解析を止めてください。")
            return
        if QMessageBox.question(self, "試合を削除", f"「{m.name}」を削除します。\n取り込み時にコピーした録画も消えます（元の録画ファイルは消えません）。") != QMessageBox.StandardButton.Yes:
            return
        self.win.queue.stop(m)
        try:
            m.delete()
        except OSError as e:
            QMessageBox.warning(self, "削除", f"消せませんでした。\n場所: {m.folder}\n{e}")
        self.win.home.refresh()


class HomePage(QWidget):
    # 試合の一覧の見えている範囲が変わった（スクロール・大きさ・並べ直し）。解析中のカードが見えているかを確かめ直す
    viewChanged = Signal()

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self._progress: tuple[str, AnalysisView] | None = None  # 解析中の試合のフォルダと、その進み具合
        self.thumbs = Thumbnailer()
        self.thumbs.ready.connect(self._thumb_ready)
        self.cards: dict[str, MatchCard] = {}
        self._order: list[MatchCard] = []
        self._thumbs_set: set[str] = set()  # サムネイルを貼り終えたカード
        root = page_root(self)
        # 使い方の紹介は専用の画面にまとめる（ADR 0199）。撮影の準備はホームに置かず、
        # 「試合を録画する」画面（準備がまだなら案内が出る）とチュートリアルのあとから入る（ADR 0207）
        self.tutorial_button = button("使い方", "ghost", win.show_tutorial, tip="録画から見直しまでの流れを、実際の画面で紹介します",
                                      icon="circle-question-mark")
        # OBS の録画と VRChat のカメラをまとめて操作する（ADR 0206）
        self.capture_button = button("試合を録画する", None, win.show_capture, tip="OBS の録画と VRChat のカメラをまとめて操作します",
                                     icon="video")
        self.import_button = button("録画を解析する", "primary", win.show_import, icon="plus")
        # ほかの人が解析・確認した試合を、その状態のまま受け取る（ADR 0249）。.aegis はホームへのドラッグでも読める
        self.open_share_button = button("共有ファイルを読み込む", "ghost", win.pick_share_file, icon="download",
                                        tip="ほかの人が書き出した試合（.aegis）を、解析と確認の状態ごと読み込みます")
        self.setAcceptDrops(True)
        root.addWidget(PageHeader("ホーム", "試合の録画を解析すると、ラリー・得点・選手の動きを自動でまとめます。",
                                  actions=[self.tutorial_button, self.open_share_button, self.capture_button,
                                           self.import_button],
                                  lead=brand_mark()))

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.inner = QWidget()
        self.grid = QGridLayout(self.inner)
        self.grid.setSpacing(theme.GAP + 4)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll.setWidget(self.inner)
        # 列の数はスクロール域の幅で決める。ページの resizeEvent の時点ではまだ古い幅なので、
        # 見えている幅が変わったときに並べ直す。
        self.scroll.viewport().installEventFilter(self)
        self.scroll.verticalScrollBar().valueChanged.connect(self.viewChanged)
        root.addWidget(self.scroll, 1)

        # 試合がまだ無いとき: 録画 → 解析 → 見直しの 3 手順を並べ、最初の一歩を押せるようにする
        self.empty = Card()
        el = QVBoxLayout(self.empty)
        el.setContentsMargins(40, 36, 40, 36)
        el.setSpacing(6)
        t = label("まだ試合がありません", "h2")
        t.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(t)
        s = label("VRC Volleyball の試合を、録画から見直しまで 3 つの手順で進めます。", "sub", wrap=True)
        s.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(s)
        steps = QHBoxLayout()
        steps.setSpacing(theme.GAP)
        steps.setContentsMargins(0, 18, 0, 0)
        for n, (ic, head, text, act) in enumerate((
                ("video", "試合を録画する", "OBS と VRChat のカメラを、AEGIS からまとめて動かします。",
                 button("試合を録画する", None, win.show_capture)),
                ("clapperboard", "録画を解析する", "録画を選ぶと、ラリー・得点・選手とボールの動きを読み取ります。",
                 button("録画を解析する", "primary", win.show_import)),
                ("clipboard-check", "見直す", "ラリーごとに映像と作戦ボードで確かめ、守備の採点を見ます。", None)), 1):
            box = QFrame()
            box.setObjectName("emptyStep")
            box.setStyleSheet(f"QFrame#emptyStep {{ background: {theme.BG}; border-radius: {theme.RADIUS_CTRL}px; }}")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(18, 16, 18, 16)
            bl.setSpacing(6)
            hr = QHBoxLayout()
            hr.setSpacing(8)
            hr.addWidget(icon_label(ic, theme.SIGNAL, 22))
            hr.addWidget(label(f"{n}. {head}", "field"))
            hr.addStretch()
            bl.addLayout(hr)
            bl.addWidget(label(text, "sub", wrap=True))
            bl.addStretch()
            if act is not None:
                bl.addWidget(act, 0, Qt.AlignmentFlag.AlignLeft)
            steps.addWidget(box, 1)
        el.addLayout(steps)
        self.empty.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        root.addWidget(self.empty)
        root.addStretch()

        # 右下: 更新の確認・版（ADR 0209）。版はいちばん右下に置き、更新の確認はその隣
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        foot.setSpacing(6)
        foot.addStretch()
        # 新しい版が見つかって「あとで」にしたときは、ここを「更新する」に変えて残す（閉じたら消える通知にしない）
        self.update_button = button("最新版にする", "ghost", win.on_update_button, icon="rotate-cw")
        foot.addWidget(self.update_button)
        self.version_label = label(f"v{__version__}", "sub")
        # お問い合わせに書けるよう、版は選んで写せるようにする
        self.version_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.version_label.setToolTip("今の版")
        foot.addWidget(self.version_label)
        # 文字が「v0.x.y に更新」に変わっても、版の位置が揺れないよう幅を取っておく
        self.update_button.setText("v00.00.00 に更新")
        self.update_button.setStyleSheet("font-weight: 700;")
        self.update_button.setMinimumWidth(self.update_button.sizeHint().width())
        self.set_update_state("idle")
        root.addLayout(foot)

        # お問い合わせ・ご提案（ADR 0204）は GitHub の Issue になる。試合の一覧の上に浮かせて、
        # 版の真上・右端そろえに固定する（一覧をスクロールしても動かない。ADR 0209）。
        # ほかのボタンと見分けやすいよう、アイコン付きの丸いボタンにして影を付ける
        self.inquiry_button = button("お問い合わせ・ご提案", "help", win.show_inquiry,
                                     tip="不具合の報告やご提案を送ります", icon="message-circle")
        self.inquiry_button.setParent(self)
        shadow = QGraphicsDropShadowEffect(self.inquiry_button)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 3)
        shadow.setColor(theme.qcolor(theme.TEXT, 60))
        self.inquiry_button.setGraphicsEffect(shadow)
        self.inquiry_button.adjustSize()
        # 一覧のいちばん下のカードがボタンに隠れたままにならないよう、下に余白を足してスクロールで出せるようにする
        self.grid.setContentsMargins(0, 0, 0, self.inquiry_button.sizeHint().height() + self.INQUIRY_GAP)
        self.version_label.installEventFilter(self)
        self._place_inquiry()

        # チュートリアルを終えたあと、もう一度見る場所を指して知らせる
        self.hint = Callout(self, tutorial.REOPEN_HINT)

    def set_update_state(self, state: str, version: str = "") -> None:
        """右下の更新ボタンの見た目。idle: 確かめる / checking: 確かめている / available: 新しい版がある。"""
        b = self.update_button
        if state == "available":
            b.setText(f"v{version} に更新")
            set_icon(b, "download", theme.ACCENT_DARK)
            b.setToolTip("新しい版があります。押すと更新します")
            b.setStyleSheet(f"color: {theme.ACCENT_DARK}; font-weight: 700; text-align: right;")
        elif state == "checking":  # 探していることは窓の下のステータスに出す（ボタンの文字は変えない）
            b.setText("最新版にする")
            set_icon(b, "rotate-cw")
            b.setToolTip("")
            b.setStyleSheet("text-align: right;")
        else:
            b.setText("最新版にする")
            set_icon(b, "rotate-cw")
            b.setToolTip("新しい版が出ていないか探し、あれば更新します")
            b.setStyleSheet("text-align: right;")  # 版のすぐ隣に寄せる
        b.setEnabled(state != "checking")

    INQUIRY_GAP = 12  # 浮かせたボタンと版のあいだ

    def _place_inquiry(self) -> None:
        """お問い合わせ・ご提案のボタンを、版の真上・右端そろえに置く。"""
        b, v = self.inquiry_button, self.version_label
        b.adjustSize()
        b.move(v.geometry().right() + 1 - b.width(), v.geometry().top() - self.INQUIRY_GAP - b.height())
        b.raise_()
        # 一覧の縦のスクロールバーがボタンの下に潜らないよう、ボタンと重なる分だけバーの下端を上げる
        under = max(2, self.scroll.geometry().bottom() - b.geometry().top() + 8)
        if under != getattr(self, "_bar_under", None):
            self._bar_under = under
            self.scroll.setStyleSheet(f"QScrollBar:vertical {{ margin: 2px 2px {under}px 2px; }}")

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_inquiry()

    def show_tutorial_hint(self) -> None:
        self.hint.point_at(self.tutorial_button)

    @staticmethod
    def _share_files(e) -> list[str]:
        md = e.mimeData()
        if not md.hasUrls():
            return []
        return [u.toLocalFile() for u in md.urls() if u.toLocalFile().lower().endswith(share.EXT)]

    def dragEnterEvent(self, e):
        if self._share_files(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = self._share_files(e)
        if files:
            self.win.import_share(files[0])

    def refresh(self) -> None:
        matches = sorted(list_matches(), key=lambda m: m.created, reverse=True)
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                # deleteLater はイベントループが回るまで消えず、それまで古いカードが新しいカードの下に
                # 描かれ続ける（撮影用のスクリプトのように exec() の前だと特に残る）。先に隠しておく
                w.hide()
                w.deleteLater()
        self.cards = {}
        self._order = []
        self._thumbs_set = set()
        for m in matches:
            c = MatchCard(self.win, m)
            self._order.append(c)
            key = str(m.folder)
            self.cards[key] = c
            self._apply_progress(key, c)
            thumb = m.folder / "thumb.jpg"
            if thumb.exists():
                c.set_thumb(str(thumb))
                self._thumbs_set.add(key)
            else:
                self.thumbs.request(key, lambda m=m, thumb=thumb: match_thumbnail(
                    m.video, m.start_frame + min(m.frame_count - 1, int(m.fps * 60)), thumb))
        self._cols = 0
        self._relayout()
        self.scroll.setVisible(bool(matches))
        self.empty.setVisible(not matches)
        QTimer.singleShot(0, self, self.viewChanged.emit)  # 並べ終えてから、解析中のカードが見えるかを確かめ直す

    def set_progress(self, folder: str | None, v: AnalysisView | None) -> None:
        """解析中の試合の進み具合を、その試合のカードに出す（作り直したカードにも出せるよう覚えておく）。"""
        self._progress = (folder, v) if folder is not None and v is not None else None
        if self._progress is not None:
            c = self.cards.get(folder)
            if c is not None:
                c.set_progress(v)

    def _apply_progress(self, folder: str, c: "MatchCard") -> None:
        if self._progress is not None and self._progress[0] == folder:
            c.set_progress(self._progress[1])

    def progress_visible(self, folder: str) -> bool:
        """その試合のカードの進み具合の欄が、一覧のスクロール域の中にまるごと見えているか。"""
        c = self.cards.get(folder)
        if c is None or c.progress is None or not self.isVisible() or not self.scroll.isVisible() or c.isHidden():
            return False
        vp = self.scroll.viewport()
        r = c.progress.rect().translated(c.progress.mapTo(vp, c.progress.rect().topLeft()))
        return vp.rect().contains(r)

    def update_match(self, folder: str) -> None:
        """解析の進み具合が変わった試合のカードだけ作り直す（一覧ぜんぶを読み直さない）。

        解析中は 0.7 秒ごとに呼ばれる。以前は毎回 refresh() で全試合の match.json・rallies.json を読み、
        サムネイルを縮め直していた（30 試合で 1 回約 180 ms）。
        """
        old = self.cards.get(folder)
        try:
            m = Match.load(Path(folder))
        except (OSError, ValueError):
            m = None
        if old is None or m is None:
            self.refresh()
            return
        if old.progress is not None and old.m.analysis.status == m.analysis.status:
            # 解析中で段も変わらないなら、作り直さず進み具合だけ出し直す（バーの位置が途切れないように）
            old.m = m
            self._apply_progress(folder, old)
            return
        c = MatchCard(self.win, m)
        self._apply_progress(folder, c)
        pm = old.thumb.pixmap()
        if folder in self._thumbs_set:
            c.thumb.setPixmap(pm)
            c.thumb.setStyleSheet(old.thumb.styleSheet())
        i = self._order.index(old)
        self._order[i] = c
        self.cards[folder] = c
        self.grid.replaceWidget(old, c)
        old.hide()
        old.deleteLater()
        QTimer.singleShot(0, self, self.viewChanged.emit)  # 高さが変わると見えているかも変わる

    def _relayout(self) -> None:
        mg = self.grid.contentsMargins()
        sp = self.grid.spacing()
        cols = max(1, (self.scroll.viewport().width() - mg.left() - mg.right() + sp) // (MatchCard.WIDTH + sp))
        if cols == getattr(self, "_cols", 0):
            return
        self._cols = cols
        for c in getattr(self, "_order", []):
            self.grid.removeWidget(c)
        for i, c in enumerate(getattr(self, "_order", [])):
            self.grid.addWidget(c, i // cols, i % cols)

    def eventFilter(self, obj, e):
        if obj is getattr(self, "version_label", None) and e.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._place_inquiry()
        if obj is self.scroll.viewport() and e.type() == QEvent.Type.Resize:
            self._relayout()
            self.viewChanged.emit()
        return super().eventFilter(obj, e)

    def _thumb_ready(self, key: str, path: str):
        c = self.cards.get(key)
        if c:
            c.set_thumb(path)
            self._thumbs_set.add(key)


# ====================================================================== 取り込み

class DropZone(Card):
    def __init__(self, on_file):
        super().__init__(clickable=True)
        self.on_file = on_file
        self.start_dir = ""
        self.setAcceptDrops(True)
        self.setMinimumHeight(260)
        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        lay.addStretch()
        lay.addWidget(icon_label("clapperboard", theme.SUB, 56))
        for text, role, style in [
            ("録画ファイル（mp4）をここにドラッグ", "h2", ""),
            ("またはクリックして録画を選ぶ", "sub", ""),
            ("左に見下ろし・右に横の 2 画面が並んだ録画（3840×1080 など）", "sub", ""),
        ]:
            lb = label(text, role)
            if style:
                lb.setStyleSheet(style)
            lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lay.addWidget(lb)
        lay.addStretch()
        self.clicked.connect(self._pick)

    def _pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "録画を選ぶ", self.start_dir, "MP4 (*.mp4)")
        if path:
            self.on_file(path)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls() and e.mimeData().urls()[0].toLocalFile().lower().endswith(".mp4"):
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.on_file(e.mimeData().urls()[0].toLocalFile())


class _CopyThread(QThread):
    """取り込み: 録画を試合フォルダへコピーして試合を作る（数 GB あるので画面を止めない）。"""

    progressed = Signal(int)
    failed = Signal(str)

    def __init__(self, args: dict):
        super().__init__()
        self.args = args
        self.cancelled = False
        self.match: Match | None = None

    def run(self):
        def progress(x: float):
            self.progressed.emit(int(x * 1000))
            return not self.cancelled
        try:
            a = self.args
            # どのカメラ配置で撮った録画かを見分けて試合に書く（古い配置の録画も正しく解析できるように）
            lay = recording_check.layout_of(a["video"], a["start"], a["end"], a["fps"])
            self.match = Match.create(**a, progress=progress, camera_layout=lay.id)
        except CopyCancelled:
            pass
        except Exception as e:  # noqa: BLE001
            logging.getLogger(__name__).exception("録画のコピーに失敗: %s", self.args.get("video"))
            self.failed.emit(explain(e))


class ImportPage(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        self.reader: VideoReader | None = None
        self.info = None
        self.path: str | None = None
        self.cur = 0
        self.start = 0
        self.end = 0

        root = page_root(self)
        self.header = PageHeader("録画を解析する", " ", back=("ホームへ", self._back))
        self.steps = self.header.sub  # 「① 録画を選ぶ › ② はじまりと終わり › ③ 名前を付けて解析」
        root.addWidget(self.header)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        # ① 選ぶ。録画の保存先に最新の録画があれば、探さずにそのまま選べる（ADR 0201）
        pick = QWidget()
        pkl = QVBoxLayout(pick)
        pkl.setContentsMargins(0, 0, 0, 0)
        pkl.setSpacing(theme.GAP)
        self.latest_card = Card()
        lc = card_row(self.latest_card)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addWidget(label("最新の録画", "h2"))
        self.latest_label = label("", "sub", wrap=True)
        col.addWidget(self.latest_label)
        lc.addLayout(col, 1)
        lc.addWidget(button("この録画を選ぶ", "primary", lambda: self.latest and self._load(str(self.latest))))
        pkl.addWidget(self.latest_card)
        self.latest: Path | None = None
        self.drop = DropZone(self._load)
        pkl.addWidget(self.drop)
        pkl.addStretch()
        self.stack.addWidget(pick)

        # ② 区間 ③ 名前
        page = QWidget()
        pl = QVBoxLayout(page)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.setSpacing(theme.GAP)
        self.file_label = label("", "sub")
        pl.addWidget(self.file_label)
        self.view = VideoView()
        self.view.show_overlay = False
        self.view.clicked.connect(self._toggle)
        pl.addWidget(self.view, 1)
        self.slider = RangeSlider()
        self.slider.valueChanged.connect(self._slide)
        pl.addWidget(self.slider)

        ctl = QHBoxLayout()
        ctl.addWidget(button("−10秒", None, lambda: self._step(-300)))
        ctl.addWidget(button("−1秒", None, lambda: self._step(-30)))
        self.play_btn = button("", "round", self._toggle, "再生 / 停止（スペース）", icon="play")
        ctl.addWidget(self.play_btn)
        ctl.addWidget(button("+1秒", None, lambda: self._step(30)))
        ctl.addWidget(button("+10秒", None, lambda: self._step(300)))
        self.time_label = label("", "sub")
        self.time_label.setStyleSheet(f"font-family: '{theme.NUM_FONT}'; font-size: 16px;")
        ctl.addWidget(self.time_label)
        ctl.addStretch()
        pl.addLayout(ctl)

        bounds = Card()
        bl = card_row(bounds)
        col = QVBoxLayout()
        col.setSpacing(2)
        col.addLayout(step_title(2, "試合のはじまりと終わり")[0])
        col.addWidget(label("その場面まで動かして、ボタンを押します。", "sub"))
        bl.addLayout(col, 1)
        self.start_btn = button("ここをはじまりに", None, self._set_start)
        self.end_btn = button("ここを終わりに", None, self._set_end)
        bl.addWidget(self.start_btn)
        bl.addWidget(self.end_btn)
        pl.addWidget(bounds)

        name_card = Card()
        nl = card_row(name_card)
        nl.addLayout(step_title(3, "名前", stretch=False)[0])
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("試合の名前")
        nl.addWidget(self.name_edit, 1)
        self.commit_btn = button("解析をはじめる", "primary", self._commit)
        nl.addWidget(self.commit_btn)
        self._copy_thread: "_CopyThread | None" = None
        pl.addWidget(name_card)
        pl.addStretch()  # 映像は縦横比までしか伸びないので、余った高さは下にまとめる
        self.stack.addWidget(page)
        self._set_step(1)

    def _set_step(self, n: int) -> None:
        names = ["① 録画を選ぶ", "② はじまりと終わり", "③ 名前を付けて解析"]
        self.steps.setText(f"　{icons.img_tag('chevron-right', theme.SUB, 14)}　".join(f"<b>{s}</b>" if i + 1 == n or (n == 2 and i == 2) else s for i, s in enumerate(names)))
        self.stack.setCurrentIndex(0 if n == 1 else 1)

    def _set_committing(self, busy: bool) -> None:
        """「解析をはじめる」を押したら、取り込みが終わるまで押せなくする（二重に押して同じ試合が 2 つできないように）。"""
        self.commit_btn.setEnabled(not busy)
        self.commit_btn.setText("解析を準備しています…" if busy else "解析をはじめる")

    def reset(self):
        self._close_reader()
        if self._copy_thread is None:
            self._set_committing(False)
        self.info = None
        self.path = None
        self.latest = obs.latest_recording(obs.record_dir())
        if self.latest is not None:
            import datetime
            st = self.latest.stat()
            when = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%m/%d %H:%M")
            self.latest_label.setText(f"{self.latest.name}　・　{when} に録画　・　{st.st_size / 1e9:.1f} GB　（{self.latest.parent}）")
        self.latest_card.setVisible(self.latest is not None)
        self.drop.start_dir = str(obs.record_dir() or "")
        self._set_step(1)

    def _close_reader(self):
        if self.reader:
            self.reader.close()
            self.reader = None

    def _back(self):
        self._close_reader()
        self.win.show_home()

    def _load(self, path: str):
        try:
            info = probe(path)
        except Exception:  # noqa: BLE001
            logging.getLogger(__name__).exception("録画を読めません: %s", path)
            QMessageBox.warning(
                self, "録画",
                "この録画は読めませんでした。\n録画が終わる前のファイル（OBS で録画停止を押していない）か、壊れている可能性があります。")
            return
        bad = [f for f in recording_check.check_format(info.width, info.height, info.fps)
               if f.level == recording_check.NG]
        if bad:
            text = "\n\n".join(f"・{f.title}\n　→ {f.fix}" for f in bad)
            r = QMessageBox.question(
                self, "録画",
                f"この録画は AEGIS の形と違うため、うまく解析できません。\n\n{text}\n\nそれでも続けますか？",
            )
            if r != QMessageBox.StandardButton.Yes:
                return
        self._close_reader()
        self.path, self.info = path, info
        self.start, self.end, self.cur = 0, info.frames - 1, 0
        self.slider.blockSignals(True)
        self.slider.setRange(0, info.frames - 1)
        self.slider.setValue(0)
        self.slider.blockSignals(False)
        self.file_label.setText(f"{Path(path).name}　・　{fmt_time(info.frames, info.fps)[:5]}")
        self.name_edit.setText(Path(path).stem)
        self.reader = VideoReader(path, info.fps)
        self.reader.frameReady.connect(self._on_frame)
        self.reader.playbackStopped.connect(lambda _f: set_playing(self.play_btn, False))
        self.reader.seek(0)
        self._update_bounds()
        self._set_step(2)

    def _on_frame(self, f, img):
        self.cur = f
        self.view.set_image(img)
        self.slider.blockSignals(True)
        self.slider.setValue(f)
        self.slider.blockSignals(False)
        if self.info:
            self.time_label.setText(f"{fmt_time(f, self.info.fps)[:8]} / {fmt_time(self.info.frames, self.info.fps)[:5]}")

    def _slide(self, v):
        if self.reader:
            self.reader.seek(v)
            set_playing(self.play_btn, False)

    def _step(self, d):
        if self.reader and self.info:
            self.reader.seek(min(max(0, self.cur + d), self.info.frames - 1))
            set_playing(self.play_btn, False)

    def _toggle(self):
        if not self.reader:
            return
        if self.reader.playing:
            self.reader.pause()
            set_playing(self.play_btn, False)
        else:
            until = self.end if self.cur < self.end else self.info.frames - 1
            self.reader.play(self.cur + 1, until)
            set_playing(self.play_btn, True)

    def _set_start(self):
        if self.info and self.cur < self.end:
            self.start = self.cur
            self._update_bounds()

    def _set_end(self):
        if self.info and self.cur > self.start:
            self.end = self.cur
            self._update_bounds()

    def _update_bounds(self):
        if self.info:
            fps = self.info.fps
            self.start_btn.setText(f"ここをはじまりに（{fmt_time(self.start, fps)[:5]}）")
            self.end_btn.setText(f"ここを終わりに（{fmt_time(self.end, fps)[:5]}）")
            self.slider.set_range_marks(self.start, self.end)  # 選んだ範囲を上のバーに色で示す

    def _commit(self):
        if not self.info or not self.path or self._copy_thread is not None:
            return
        self._set_committing(True)
        name = self.name_edit.text().strip() or Path(self.path).stem
        if self.reader and self.reader.playing:
            self.reader.pause()
            set_playing(self.play_btn, False)
        th = _CopyThread(dict(name=name, video=self.path, start=self.start, end=self.end,
                              fps=self.info.fps, width=self.info.width, height=self.info.height))
        dlg = QProgressDialog("録画をアプリのフォルダへコピーしています…", "取りやめる", 0, 1000, self)
        dlg.setWindowTitle("取り込み")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setBar(SweepBar(8))  # AEGIS の色で、光の筋が流れるバー（動いていることを見せる）
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(lambda: setattr(th, "cancelled", True))
        th.progressed.connect(dlg.setValue)
        th.failed.connect(lambda msg: QMessageBox.warning(self, "取り込み", f"録画をコピーできませんでした。\n{msg}"))
        th.finished.connect(lambda: self._copied(th, dlg))
        self._copy_thread = th  # 終わるまで参照を持つ
        th.start()

    def _copied(self, th: "_CopyThread", dlg: QProgressDialog):
        dlg.close()
        self._copy_thread = None
        self._set_committing(False)
        if th.match is None:  # 取りやめ・失敗: 区間と名前はそのまま、やり直せる
            return
        self._close_reader()
        self.win.queue.enqueue(th.match)
        self.win.show_home()
        motion.toast(self.win, f"「{th.match.name}」の解析を始めました。終わったらお知らせします", icon="radio-tower")


# ====================================================================== 更新

class _UpdateCheckThread(QThread):
    found = Signal(object)  # update.Release
    latest = Signal()
    failed = Signal(str)

    def run(self):
        try:
            r = update.check()
        except update.UpdateError as e:
            self.failed.emit(str(e))
            return
        if r is None:
            self.latest.emit()
        else:
            self.found.emit(r)


class _UpdateDownloadThread(QThread):
    progressed = Signal(int)
    failed = Signal(str)
    noted = Signal(str)  # 回線が止まってつなぎ直している、など

    def __init__(self, release):
        super().__init__()
        self.release = release
        self.cancelled = False
        self.path: Path | None = None

    def run(self):
        def progress(x: float):
            self.progressed.emit(int(x * 1000))
            return not self.cancelled
        try:
            self.path = update.download(self.release, progress, status=self.noted.emit)
        except InterruptedError:
            pass
        except update.UpdateError as e:
            self.failed.emit(str(e))
        except Exception as e:  # noqa: BLE001 思わぬ失敗でも、進み具合の窓を出したまま止めない
            logging.getLogger(__name__).exception("更新の受け取りで思わぬ失敗")
            self.failed.emit(f"更新を落とせませんでした（{e}）")


# ====================================================================== 本体

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        from .worker import AnalysisQueue

        self.setWindowTitle("AEGIS")
        self.resize(1500, 960)
        self.queue = AnalysisQueue()
        self._tutorial_hint_pending = False
        self.stack = QStackedWidget()
        # 進行中の作業のステータスは、どの画面でも見える窓の下端に 1 か所だけ出す（ADR 0230）
        self.status = StatusStrip()
        central = QWidget()
        cl = QVBoxLayout(central)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.stack, 1)
        cl.addWidget(self.status)
        self.setCentralWidget(central)
        self.toast_bottom = self.status.height() + 14  # 知らせはステータスの帯の上に出す
        self.home = HomePage(self)
        self.import_page = ImportPage(self)
        self.review_page = ReviewPage(self)
        self.setup_page = SetupPage(self)
        self.capture_page = CapturePage(self)
        self.tutorial_page = TutorialPage(self)
        self.inquiry_page = InquiryPage(self)
        for p in (self.home, self.import_page, self.review_page, self.setup_page, self.capture_page,
                  self.tutorial_page, self.inquiry_page):
            self.stack.addWidget(p)
        self.queue.changed.connect(self._on_queue_changed)
        # 解析中のカードがホームに見えているときだけ、帯から解析の進み具合を外す（ADR 0239）
        self.home.viewChanged.connect(self._show_analysis_status)
        self.stack.currentChanged.connect(lambda _i: self._show_analysis_status())
        self._pending: set[str] = set()
        self._seen_status: dict[str, str] = {}  # 試合フォルダ → 最後に見た解析の状態（終わったことを知らせるため）
        # 解析の進み具合は 0.7 秒ごとにまとめて画面へ出す。知らせが来たときだけ時計を動かす（待機中は起こさない）
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(700)
        self._timer.timeout.connect(self._flush)
        self._update_thread: QThread | None = None
        self._pending_update = None  # 見つけたが「あとで」にした新しい版
        self._update_manual = False  # 今の確認は人がボタンで始めた（結果を必ず知らせる）
        self._ask_update_on_home = False  # 起動時にほかの画面で見つけた版を、ホームに戻ったとき尋ねる
        # 初回起動ではチュートリアルから始める（前の版から試合を持っている人は初回ではない）
        if not settings.flag(tutorial.SEEN_FLAG) and not list_matches():
            self.show_tutorial()
        else:
            self.show_home()
        if update.auto_check_enabled():  # 起動を止めないよう、画面が出てから裏で確かめる（ADR 0045）
            QTimer.singleShot(4500, lambda: self.check_update(manual=False))  # 起動の演出（約 3.3 秒）が終わってから
        # 前回終了時に走っていた・待っていた解析は自動で続ける（人が止めたものは除く）
        for m in sorted(list_matches(), key=lambda m: m.created):
            if m.analysis.status in ("pending", "detecting", "analyzing"):
                self._seen_status[str(m.folder)] = m.analysis.status
                self.queue.enqueue(m)
        self._show_analysis_status()

    def _on_queue_changed(self, folder: str):
        self._pending.add(folder)
        if not self._timer.isActive():
            self._timer.start()

    def _flush(self):
        if not self._pending:
            return
        folders, self._pending = self._pending, set()
        cur = self.stack.currentWidget()
        if cur is self.home:
            for f in folders:
                self.home.update_match(f)
        elif cur is self.review_page:
            for f in folders:
                self.review_page.on_analysis_changed(f)
        for f in folders:
            self._notify_finished(f)
        self._show_analysis_status()

    def _show_analysis_status(self) -> None:
        """解析の進み具合を出す。解析中の試合のカードがホームに見えていればカードの中に、
        見えていない（ほかの画面にいる・一覧の外にスクロールした）ときは窓の下の帯に出す（ADR 0239）。"""
        q = self.queue
        cur, waiting = q.current, q.waiting
        if cur is not None and cur.analysis.status in ("detecting", "analyzing") and not q.paused:
            folder = str(getattr(cur, "folder", ""))
            v = analysis_view(cur.analysis.status, cur.analysis.progress, q.estimate())
            self.home.set_progress(folder, v)
            on_card = self.stack.currentWidget() is self.home and self.home.progress_visible(folder)
        else:
            self.home.set_progress(None, None)
            v, on_card = None, False
        if q.paused and (cur is not None or waiting):
            n = waiting + (cur is not None)
            self.status.set("analysis", Item(f"録画中は解析を休んでいます（{n} 試合。録画を止めると続きから進みます）",
                                             icon="pause", tone="warn"))
        elif v is not None and not on_card:
            more = f"　ほかに {waiting} 試合が順番待ち" if waiting else ""
            self.status.set("analysis", Item(f"「{cur.name}」を解析中　{STAGE_TEXT[v.stage]}　{v.fraction * 100:.0f}%　"
                                             f"{v.remaining}{more}", v.fraction, spin=True))
        elif waiting:
            self.status.set("analysis", Item(f"{waiting} 試合が解析の順番待ち", icon="pause"))
        else:
            self.status.clear("analysis")

    _RUNNING = ("pending", "detecting", "analyzing")

    def _notify_finished(self, folder: str) -> None:
        """解析が終わった試合を、どの画面にいても小さな知らせで伝える。ホームではそのカードも光らせる。"""
        try:
            m = Match.load(Path(folder))
        except (OSError, ValueError):
            return
        before = self._seen_status.get(folder)
        self._seen_status[folder] = m.analysis.status
        if before not in self._RUNNING or m.analysis.status != "done":
            return
        motion.toast(self, f"「{m.name}」の解析が終わりました")
        card = self.home.cards.get(folder) if self.stack.currentWidget() is self.home else None
        if card is not None:
            QTimer.singleShot(0, card, lambda: motion.flash(card, theme.SIGNAL))

    def show_home(self):
        self.home.refresh()
        motion.switch(self.stack, self.home)
        if self._tutorial_hint_pending:  # チュートリアルを終えてから初めてホームに来たとき
            self._tutorial_hint_pending = False
            self.home.show_tutorial_hint()
        elif self._ask_update_on_home and self._pending_update is not None:
            # 画面が切り替わってから尋ねる（ホームが描かれる前に小窓が出ないように）
            QTimer.singleShot(300, lambda: self._ask_update_on_home and self._can_ask_update()
                              and self._offer_update(self._pending_update))

    def show_setup(self, back: str = "home"):
        """撮影の準備を開く。back は「戻る」の行き先（"home" か、「試合を録画する」から来たときの "capture"）。"""
        self.setup_page.set_back(back)
        self.setup_page.refresh()
        motion.switch(self.stack, self.setup_page)

    def show_capture(self):
        motion.switch(self.stack, self.capture_page)

    def finish_tutorial(self):
        """チュートリアルを終えたあと。この PC で録画する人で撮影の準備が済んでいなければその画面へ、
        それ以外はホームへ（録画サーバーに頼むなら、この PC の撮影の準備は要らない。ADR 0233）。
        「使い方」をもう一度見る場所の案内は、ホームに来たときに出す。"""
        self._tutorial_hint_pending = True
        if needs_local_setup():
            self.show_setup("home")
        else:
            self.show_home()

    def show_tutorial(self):
        self.home.hint.dismiss()
        self.tutorial_page.start()
        motion.switch(self.stack, self.tutorial_page)
        self.tutorial_page.setFocus()

    def show_inquiry(self):
        motion.switch(self.stack, self.inquiry_page)
        self.inquiry_page.start()

    def show_import(self):
        self.import_page.reset()
        motion.switch(self.stack, self.import_page)

    def pick_share_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "共有ファイルを読み込む", sharing.start_dir(),
                                              f"AEGIS の共有ファイル (*{share.EXT})")
        if path:
            self.import_share(path)

    def import_share(self, path: str) -> None:
        """ほかの人が書き出した試合を、解析と確認の状態ごと読み込む（ADR 0249）。"""
        def done(m: Match):
            self.show_home()
            self.home.refresh()
            motion.toast(self, f"「{m.name}」を読み込みました。解析と確認はそのまま、すぐに見直せます", icon="download")

        sharing.import_with_dialog(self, path, done)

    def open_match(self, m: Match):
        m = Match.load(m.folder)
        m.mark_opened()
        if not Path(m.video).exists():
            QMessageBox.warning(self, "試合", f"録画が見つかりません。試合フォルダの中身を消していないか確かめてください。\n{m.video}")
            return
        self.review_page.load(m)
        motion.switch(self.stack, self.review_page)

    # ------------------------------------------------------------------ 更新
    def on_update_button(self) -> None:
        if self._pending_update is not None:  # 見つけた版を「あとで」にしていた
            self._offer_update(self._pending_update)
        else:
            self.check_update(manual=True)

    def check_update(self, manual: bool) -> None:
        """新しい版を探す。manual は人がボタンを押したとき（結果を必ず知らせる）。

        起動時の確認がまだ答えを待っているあいだに押されたときは、その確認を手動に切り替えて結果を知らせる
        （押しても何も起きないように見えないようにする）。
        """
        if manual:
            self._update_manual = True
            self.home.set_update_state("checking")
            self.status.set("update", Item("新しい版を探しています…", icon="rotate-cw", spin=True))
        if self._update_thread is not None:
            return
        th = _UpdateCheckThread()
        th.found.connect(self._on_update_found)
        th.latest.connect(self._on_update_latest)
        th.failed.connect(self._on_update_failed)
        th.finished.connect(self._on_update_checked)
        self._update_thread = th
        th.start()

    def _on_update_found(self, r) -> None:
        if self._update_manual or self._can_ask_update():
            self._offer_update(r)
        else:  # 起動時に見つけたが、ホーム以外の画面で作業中。ボタンに残し、ホームに戻ったときに一度だけ尋ねる
            self._pending_update = r
            self._ask_update_on_home = True
            self.home.set_update_state("available", r.version)

    def _on_update_latest(self) -> None:
        if self._update_manual:
            QMessageBox.information(self, "最新版にする", f"いまの版（{__version__}）が最新です。更新はありません。")

    def _on_update_failed(self, msg: str) -> None:
        if self._update_manual:
            QMessageBox.warning(self, "最新版にする",
                                "新しい版があるか確かめられませんでした。インターネットにつながっているか確かめて、"
                                "もう一度押してください。更新しなくても、今の版はそのまま使えます。"
                                f"\n\n詳しく: {msg}")
        else:  # 起動時の確認で失敗しても知らせない（オフラインでもそのまま使える）
            logging.getLogger(__name__).info("起動時の更新確認: %s", msg)

    def _on_update_checked(self) -> None:
        self._update_thread = None
        self._update_manual = False
        self.status.clear("update")
        if self._pending_update is None:
            self.home.set_update_state("idle")

    def _can_ask_update(self) -> bool:
        """更新の小窓を出してよいか。ホームを見ていて、録画していないときだけ（撮影や見直しの邪魔をしない）。"""
        return self.stack.currentWidget() is self.home and not self.capture_page.recording

    def _offer_update(self, r) -> None:
        self._pending_update = r
        self._ask_update_on_home = False
        self.home.set_update_state("available", r.version)
        if self.capture_page.recording:  # 念のため。録画中に AEGIS を閉じると、録画の保存と取り込みの流れが切れる
            QMessageBox.information(self, "最新版にする", "録画中は更新できません。録画を止めてから、もう一度押してください。")
            return
        notes = f"\n\n{r.notes}" if r.notes else ""
        busy = "\n解析中の試合は、次に起動したとき続きから進みます。" if self.queue.current else ""
        size = f"（約 {r.size / 1e6:.0f} MB）" if r.size >= 1e6 else ""
        box = QMessageBox(QMessageBox.Icon.Question, "最新版にする",
                          f"新しい版 {r.version} があります（今は {__version__}）。{notes}\n\n"
                          f"今すぐ更新しますか？{size}\n更新のあいだ AEGIS は閉じ、終わると開き直します。"
                          f"試合や録画はそのまま残ります。{busy}", parent=self)
        yes = box.addButton("今すぐ更新", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("あとで", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(yes)
        box.exec()
        if box.clickedButton() is not yes:
            return
        th = _UpdateDownloadThread(r)
        dlg = QProgressDialog(f"版 {r.version} を落としています…", "取りやめる", 0, 1000, self)
        dlg.setWindowTitle("最新版にする")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setBar(SweepBar(8))  # AEGIS の色で、光の筋が流れるバー（動いていることを見せる）
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(lambda: setattr(th, "cancelled", True))

        def progressed(v: int) -> None:
            dlg.setValue(v)
            if r.size:
                dlg.setLabelText(f"版 {r.version} を落としています…　{r.size * v / 1000 / 1e6:.0f} / {r.size / 1e6:.0f} MB")
        th.progressed.connect(progressed)
        th.noted.connect(dlg.setLabelText)
        th.failed.connect(lambda msg: QMessageBox.warning(
            self, "最新版にする", f"{msg}\n\n右下の「v{r.version} に更新」から、もう一度やり直せます。"))
        th.finished.connect(lambda: self._install_update(th, dlg))
        self._download_thread = th  # 終わるまで参照を持つ
        th.start()

    def _install_update(self, th: "_UpdateDownloadThread", dlg: QProgressDialog) -> None:
        self._download_thread = None
        if th.path is None:
            dlg.close()
            return
        dlg.setLabelText("解析を区切っています…")
        dlg.setCancelButton(None)
        QApplication.processEvents()
        if not self.queue.shutdown():
            logging.getLogger(__name__).warning("解析の終わりを待ちきれないまま更新に進みます")
        try:
            update.launch_installer(th.path)
        except OSError as e:
            dlg.close()
            QMessageBox.warning(self, "最新版にする", f"インストーラーを起動できませんでした。\n{e}\n\n場所: {th.path}")
            return
        dlg.close()
        self.close()
        QApplication.quit()

    def changeEvent(self, e):
        # OBS やプラグインを入れて戻ってきたときに、済んだ手順へ ✓ を付け直す
        if e.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            if self.stack.currentWidget() is self.capture_page:
                self.capture_page.refresh_setup()
            elif self.stack.currentWidget() is self.setup_page:
                self.setup_page.refresh()
        super().changeEvent(e)

    def closeEvent(self, e):
        self.review_page.close_reader()
        self.import_page._close_reader()
        self.capture_page.shutdown()
        super().closeEvent(e)


class _CrashNotifier(QObject):
    """どのスレッドで起きた例外も、画面のスレッドでダイアログに出す。"""

    message = Signal(str)

    def __init__(self):
        super().__init__()
        self.message.connect(lambda text: QMessageBox.critical(None, "AEGIS", text))


def _app_icon() -> QIcon:
    """ウィンドウとタスクバーのアイコン。サイズごとに描き分けた PNG を束ねる（docs/logo/build_logo.py）。"""
    icon = QIcon()
    for p in sorted((Path(__file__).resolve().parent.parent / "assets").glob("icon_*.png")):
        icon.addFile(str(p))
    return icon


def main() -> None:
    # 二重起動を止める判定は、データの移行やログより前に置く（2 つ目のプロセスに何も触らせない）。
    mutex, already_running = acquire_app_mutex()  # noqa: F841 閉じるまで参照を持つ
    if already_running:  # 先に開いている AEGIS には何もせず、黙って終わる
        release_app_mutex(mutex)
        sys.exit(0)
    migrated = migrate_legacy_home()  # 旧名 VB Studio のデータを引き継ぐ（ログを開く前に移す）
    setup_logging()
    if migrated is not None:
        logging.getLogger(__name__).info("旧名 VB Studio のデータを %s に移しました", migrated)
    test_recordings.sweep()  # 前回消せなかったテスト撮影の録画を消す（「最新の録画」に出さない）
    app = QApplication(sys.argv)
    app.setApplicationName("AEGIS")
    app.setApplicationVersion(__version__)
    app.setWindowIcon(_app_icon())
    notifier = _CrashNotifier()
    install_excepthook(notifier.message.emit)
    theme.apply(app)
    w = MainWindow()
    # 起動の演出は本体の上に重ねて流し、最後にマークの中心から開いて試合一覧を見せる。
    # 画面に出してから時計を動かすので、最初の描画の重さで演出が途中で止まらない。
    from .splash import BootOverlay

    boot = BootOverlay(w, __version__)
    boot.set_match_count(len(list_matches()))
    w.show()
    app.processEvents()
    boot.start()
    sys.exit(app.exec())
