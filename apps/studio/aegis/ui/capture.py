"""撮影（OBS の録画と VRChat のカメラをアプリから一括で操作する、ADR 0206）。

① 撮影の準備をまとめて行う → ② 録画開始・録画停止を何度でも → ③ 撮影を終える。
OBS・VRChat への操作は時間がかかるので、1 本の裏のスレッドで順に走らせる。

中継が決まっていれば、録画を録画サーバーに頼むこともできる（ADR 0228）。手順は同じで、操作の相手が
この PC の OBS・VRChat（capture.Session）から録画サーバー（remote.session.RemoteSession）に替わる。
中継が決まっていれば、録画サーバーに頼むのが初めの選択（ADR 0233）。「この PC で録画する」を選んだ人だけ、
次からもこの PC で録画する。利用コードがまだなら、① を押したときに入れてもらう。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QScrollArea, QVBoxLayout, QWidget

from .. import capture, obs, settings
from ..remote import relay
from ..remote import session as remote_session
from . import icons, motion, theme
from .syslog import CHECK, DONE, FAILED, READY, SystemLog
from .components import Card, Choice, PageHeader, button, card_row, label, page_root, restyle, set_loading, step_title
from .setup import VRC_PLUS_NOTE
from .status import Item

log = logging.getLogger(__name__)

# 状態を OBS に聞く間隔（秒）。録画中の経過時間は手元の時計で 1 秒ごとに進め、OBS には時々だけ聞いて合わせる
POLL_RECORDING_S = 5
POLL_IDLE_S = 3
# 録画を始めた・止めた直後の OBS は、まだ前の状態（止まっている・録画中）を返すことがある。
# この秒数のあいだは、操作の結果と食い違う返事を受け取らない（解析を休む・続けるが行ったり来たりしないように）
SETTLE_S = 8
# 録画サーバーの録画を止めてから、中継に新しい録画が載るまで「受け取り中」と見せて待つ長さの上限（秒）
AWAIT_NEW_S = 30

LOCAL, REMOTE = "local", "remote"
# 録画サーバーをいま呼べるか: (色, 見出し, 説明)
_SERVER_STATE = {
    relay.IDLE: (theme.GREEN, "空いています", "いま頼めます"),
    relay.BUSY: (theme.WARN, "使用中です", "ほかの撮影が終わるまで頼めません"),
    relay.OFFLINE: (theme.RED, "止まっています", "録画サーバーの電源が入っていないか、動いていません"),
}


def server_html(color: str, head: str, note: str) -> str:
    return f'<span style="color:{color};">●</span>&nbsp;<b>録画サーバー: {head}</b>　{note}'


def fmt_size(n: int) -> str:
    return f"{n / 1024 ** 3:.1f} GB" if n >= 1024 ** 3 else f"{n / 1024 ** 2:.0f} MB"


class AccountDialog(QDialog):
    """録画サーバーを使うための、利用コードと VRChat の表示名。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("録画サーバーの設定")
        self.setMinimumWidth(460)
        lay = QVBoxLayout(self)
        lay.setSpacing(theme.GAP)
        lay.addWidget(label("録画サーバーを使うには、運営者から受け取った利用コードが要ります。", "sub", wrap=True))
        grid = QGridLayout()
        grid.setVerticalSpacing(4)
        grid.addWidget(label("利用コード", "field"), 0, 0)
        self.code = QLineEdit(remote_session.saved_code())
        self.code.setEchoMode(QLineEdit.EchoMode.PasswordEchoOnEdit)
        grid.addWidget(self.code, 1, 0)
        grid.addWidget(label("VRChat の表示名", "field"), 2, 0)
        self.name = QLineEdit(remote_session.saved_name())
        self.name.setPlaceholderText("VRChat で表示されている名前をそのまま")
        grid.addWidget(self.name, 3, 0)
        lay.addLayout(grid)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        box.button(QDialogButtonBox.StandardButton.Cancel).setText("やめる")
        box.accepted.connect(self._save)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _save(self) -> None:
        code, name = self.code.text().strip(), self.name.text().strip()
        if len(code) < 8 or not name:
            QMessageBox.warning(self, self.windowTitle(), "利用コード（8 文字以上）と、VRChat の表示名を入れてください。")
            return
        remote_session.save_account(code, name)
        self.accept()


def prep_outcome(report: capture.Report) -> tuple[str, str]:
    """準備の結果から、ログの終わりの状態と一文。"""
    if report.test_ok is False or any(level == capture.NG for level, _ in report.lines):
        return FAILED, "準備に問題があります。FAIL の行を直して、もう一度押してください"
    if report.camera_ok is False or not report.ok:
        return CHECK, "準備は済みました。WARN の行を確かめてから録画してください"
    return READY, "準備完了。② で録画を始められます"


def finish_outcome(report: capture.Report) -> tuple[str, str]:
    """撮影を終えた結果から、ログの終わりの状態と一文。"""
    if any(level == capture.NG for level, _ in report.lines):
        return FAILED, "終えられないものがありました。FAIL の行を確かめてください"
    if not report.ok:
        return CHECK, "撮影を終えました。WARN の行を確かめてください"
    return DONE, "撮影を終えました。お疲れさまでした"


def fmt_duration(ms: int) -> str:
    s = ms // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


class _Bridge(QObject):
    """裏のスレッドの結果を画面のスレッドへ渡す。"""
    done = Signal(object, object, object)  # (名前, 結果, 例外)
    progress = Signal(object)  # 録画サーバーの準備の途中の行
    server = Signal(object, object)  # 録画サーバーの空き具合（ServerStatus, 例外）


class CapturePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.local = capture.Session()
        self.remote: remote_session.RemoteSession | None = None
        self.session = self.local  # いま操作する相手。録画サーバーに頼むときは self.remote
        self.mode = LOCAL
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
        self._bridge = _Bridge()
        self._bridge.done.connect(self._finished)
        self._bridge.progress.connect(self._remote_progress)
        self._bridge.server.connect(self._server_status)
        self._busy: str | None = None
        self._status = capture.Status(False, False, False)
        self._status_at = time.monotonic()  # _status を受け取った時刻（録画の経過時間を手元で進める基準）
        self._expect: tuple[bool, float] | None = None  # 録画を始めた・止めた直後の (録画中か, 待つ期限)
        self._saved: list[Path] = []
        # 録画サーバーの録画を止めた直後の (止めた時点で受け取り済みの本数, 待つ期限)。中継に新しい録画が
        # 載るまでの数秒も「受け取り中」と見せ、前の録画を「この録画」として解析させない
        self._awaiting: tuple[int, float] | None = None
        self._camera_ok: bool | None = None  # 最後に確かめた VRChat のカメラの返事（capture.Report.camera_ok）
        self._ticks = 0
        self._shown: dict[str, object] = {}  # 画面に出した値（変わったときだけ描き直す）

        root = page_root(self)
        # 録画のあいだはほかの画面へ移れないようにする（ほかの画面の処理を走らせず、VRChat と OBS を軽く保つ）
        self.b_setup_head = button("撮影の準備", "ghost", lambda: win.show_setup("capture"))
        header = PageHeader("試合を録画する", "OBS の録画と VRChat のカメラを、ここからまとめて操作します。",
                            back=("ホームへ", win.show_home), actions=[self.b_setup_head])
        self.b_home = header.back
        root.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(theme.GAP)
        lay.setContentsMargins(0, 0, 0, 0)

        # どこで録画するか（中継が決まっているときだけ出す）
        self.where = Card()
        wl = card_row(self.where)
        wc = QVBoxLayout()
        wc.setSpacing(4)
        wc.addWidget(label("どこで録画するか", "h2"))
        self.where_choice = Choice([("この PC で録画する", LOCAL), ("録画サーバーに頼む", REMOTE)], wrap=False)
        self.where_choice.set_value(LOCAL)
        self.where_choice.changed.connect(self._choose_mode)
        wc.addWidget(self.where_choice)
        self.where_text = label("", "sub", wrap=True)  # 録画サーバーをいま呼べるか
        self.where_text.setTextFormat(Qt.TextFormat.RichText)
        wc.addWidget(self.where_text)
        # 録画サーバーのときだけ: 録画アカウントから見たほかの人のアバターを非表示にして撮る（ADR 0250）
        self.hide_avatars = QCheckBox("選手のアバターを非表示にして撮る（全員ロボットの見た目になり、ボールの見間違いが減ります）")
        self.hide_avatars.setChecked(remote_session.hide_avatars())
        self.hide_avatars.toggled.connect(lambda on: settings.set_flag(remote_session.KEY_HIDE_AVATARS, on))
        wc.addWidget(self.hide_avatars)
        wl.addLayout(wc, 1)
        self.b_account = button("録画サーバーの設定", None, self._edit_account)
        wl.addWidget(self.b_account, 0, Qt.AlignmentFlag.AlignVCenter)
        self.where.setVisible(relay.relay_enabled())
        lay.addWidget(self.where)

        # 撮影の準備がまだのとき（初めての人）は、まずそちらへ案内する
        self.need_setup = Card()
        nl = card_row(self.need_setup)
        nc = QVBoxLayout()
        nc.setSpacing(2)
        nc.addWidget(label("先に、撮影の準備が要ります（最初の 1 回だけ）", "h2"))
        self.need_setup_text = label("", "sub", wrap=True)
        nc.addWidget(self.need_setup_text)
        nl.addLayout(nc, 1)
        self.b_setup = button("撮影の準備をする", "primary", lambda: win.show_setup("capture"))
        nl.addWidget(self.b_setup, 0, Qt.AlignmentFlag.AlignVCenter)
        self.need_setup.set_selected(True)  # オレンジの枠で目立たせる
        lay.addWidget(self.need_setup)

        # 撮影のたびに VRChat の中で確かめること（OSC には無い操作）。ふだんドリーを使う人は設定を
        # 変えていることがあるので、最初の 1 回だけにせず毎回の確かめとして並べる
        before = self.before = Card()
        bl = card_row(before, vertical=True)
        bl.setSpacing(4)
        bl.addWidget(label("撮影のたびに VRChat で確かめること", "h2"))
        dot = icons.img_tag("circle-check-big", theme.SUB, 14)
        note = label(
            "&nbsp;&nbsp;&nbsp;&nbsp;".join(f"{dot}&nbsp;{t}" for t in (
                "VRC Volleyball のワールドで<b>カメラを開く</b>", "設定で <b>OSC</b> が有効",
                "ドリーの<b>ストリーミング</b>が<b>複数</b>", "カメラの<b>アンカー</b>が<b>ワールド</b>"))
            + "<br>カメラを開く操作と上の設定はアプリからできないため、VRChat の中で行います。" + VRC_PLUS_NOTE,
            "sub", wrap=True)
        note.setTextFormat(Qt.TextFormat.RichText)
        bl.addWidget(note)
        lay.addWidget(before)

        # 録画サーバーに頼むときに、VRChat で行うこと
        self.invite = Card()
        il = card_row(self.invite, vertical=True)
        il.setSpacing(4)
        il.addWidget(label("録画サーバーに頼むときに行うこと", "h2"))
        self.invite_text = label("", "sub", wrap=True)
        self.invite_text.setTextFormat(Qt.TextFormat.RichText)
        il.addWidget(self.invite_text)
        fr = QHBoxLayout()
        self.b_friend = button("録画アカウントのプロフィールを開く（フレンド申請）", None, self._open_recorder_profile)
        self.b_friend.setToolTip(relay.RECORDER_PROFILE_URL)
        fr.addWidget(self.b_friend)
        fr.addStretch(1)
        il.addLayout(fr)
        self.invite.setVisible(False)
        lay.addWidget(self.invite)

        # ① 準備
        self.prep = Card()
        pl = card_row(self.prep)
        pc = QVBoxLayout()
        pc.setSpacing(4)
        prow, self.prep_badge, _t = step_title(1, "準備")
        pc.addLayout(prow)
        self.prep_text = label("OBS を AEGIS の設定で開き、VRChat のカメラを Spout で流して、2 視点のパスを再生します。",
                               "sub", wrap=True)
        self.prep_text.setTextFormat(Qt.TextFormat.RichText)
        pc.addWidget(self.prep_text)
        # 押したあとは説明の代わりに、準備の進み具合をログのように流す
        self.prep_log = SystemLog()
        self.prep_log.setVisible(False)
        pc.addWidget(self.prep_log)
        pl.addLayout(pc, 1)
        self.b_prep = button("録画できる状態にする", "primary", lambda: self._prepare(False))
        pl.addWidget(self.b_prep, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.prep)

        # ② 録画
        self.rec = Card()
        rl = card_row(self.rec)
        rc = QVBoxLayout()
        rc.setSpacing(4)
        rrow, self.rec_badge, _t = step_title(2, "録画")
        rc.addLayout(rrow)
        self.rec_state = label("", wrap=True)
        self.rec_saved = label("", "sub", wrap=True)
        rc.addWidget(self.rec_state)
        rc.addWidget(self.rec_saved)
        self.rec_lock = label("録画のあいだは AEGIS を軽くするため、解析を休み、ほかの画面へは移れません。",
                              "sub", wrap=True)
        self.rec_lock.setVisible(False)
        rc.addWidget(self.rec_lock)
        # VRChat のカメラから返事が無いとき（開いていないなど）。録画を始める前に確認も出す
        self.rec_cam = label(f"{icons.img_tag('circle-alert', theme.WARN)}&nbsp;VRChat のカメラから返事がありません。"
                             "カメラを開いてから ① をもう一度押してください", wrap=True)
        self.rec_cam.setTextFormat(Qt.TextFormat.RichText)
        self.rec_cam.setStyleSheet(f"color: {theme.WARN}; font-weight: 700;")
        self.rec_cam.setVisible(False)
        rc.addWidget(self.rec_cam)
        self.rec_note = label("", wrap=True)
        self.rec_note.setStyleSheet(f"color: {theme.WARN};")
        self.rec_note.setVisible(False)
        rc.addWidget(self.rec_note)
        rl.addLayout(rc, 1)
        self.b_import = button("この録画を解析する", None, self._import_last)
        self.b_rec = button("録画をはじめる", "primary", self._toggle_record)
        self.b_rec.setMinimumWidth(150)
        rl.addWidget(self.b_import, 0, Qt.AlignmentFlag.AlignVCenter)
        rl.addWidget(self.b_rec, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.rec)

        # ③ 終える
        self.end = Card()
        el = card_row(self.end)
        ec = QVBoxLayout()
        ec.setSpacing(4)
        erow, self.end_badge, _t = step_title(3, "撮影を終える")
        ec.addLayout(erow)
        self.end_text = label("録画を止め、VRChat のドリーとカメラを閉じ、OBS を終了します。", "sub", wrap=True)
        self.end_text.setTextFormat(Qt.TextFormat.RichText)
        ec.addWidget(self.end_text)
        # 押したあとは ① と同じく、説明の代わりに終わりの進み具合をログの板で出す
        self.end_log = SystemLog("SHUTDOWN SEQUENCE")
        self.end_log.setVisible(False)
        ec.addWidget(self.end_log)
        el.addLayout(ec, 1)
        self.b_end = button("OBS とカメラを閉じる", None, self._finish)
        el.addWidget(self.b_end, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.end)

        lay.addStretch()
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        self._remote_lines: list[tuple[str, str]] = []  # 録画サーバーから届いた、準備の進み具合
        self._cancelling = False  # 「準備をやめる」を押して、返事を待っている
        self._hidden = False  # 画面が隠れている（撮影が続くあいだは、隠れても中継に聞き続ける）
        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        # 録画は録画サーバーに頼むのがふつう。「この PC で録画する」を選んだ人だけ、次からもこの PC で録画する
        if remote_session.use_server():
            self._set_mode(REMOTE)
        self._render()

    # ------------------------------------------------------------------ 録画する場所
    def _choose_mode(self, mode: str) -> None:
        self._set_mode(mode)
        settings.set_flag(remote_session.KEY_USE, mode == REMOTE)
        self._render()

    def _set_mode(self, mode: str) -> None:
        """操作する相手を切り替える。撮影の途中では切り替えない（_render で選択を止めている）。"""
        self.mode = mode
        self.remote = None
        if mode == REMOTE and remote_session.configured():  # 利用コードがまだなら、① を押したときに聞く
            try:
                client = relay.UserClient(remote_session.saved_code())
            except relay.RelayError as e:
                QMessageBox.warning(self, "試合を録画する", str(e))
                self.mode = mode = LOCAL
            else:
                self.remote = remote_session.RemoteSession(client, remote_session.saved_name(),
                                                           on_progress=self._bridge.progress.emit)
        self.session = self.remote if mode == REMOTE and self.remote is not None else self.local
        self.where_choice.set_value(mode)
        self._status = capture.Status(False, False, False)
        self._camera_ok = None
        remote = mode == REMOTE
        self.before.setVisible(not remote)
        self.hide_avatars.setVisible(remote)
        self.invite.setVisible(remote)
        self.b_setup_head.setVisible(not remote)
        self.invite_text.setText(
            f"<b>初めてのとき</b>　録画アカウント <b>{relay.RECORDER_ACCOUNT}</b> に<b>フレンド申請</b>を送り、承認されるのを"
            "待ってください（下のボタンでプロフィールを開けます。VRChat の中で名前を検索しても送れます）。"
            "招待はフレンドからしか送れません。<br>"
            f"<b>撮影のたびに</b>　「録画サーバーに頼む」を押し、<b>録画アカウントがログインしたと出てから</b>、"
            f"<b>{remote_session.saved_name() or 'あなた'}</b> さんから録画アカウント "
            f"<b>{relay.RECORDER_ACCOUNT}</b> を、試合のインスタンスへ<b>招待</b>してください。"
            "招待が届くと、録画アカウントが入ってきてカメラを準備します。この PC では VRChat のカメラも OBS も動かしません。")
        self.prep_text.setText("録画サーバーに撮影の準備を頼みます。招待を受けて入室し、カメラと OBS を準備して、テスト撮影で映りを確かめます。"
                               if remote else
                               "OBS を AEGIS の設定で開き、VRChat のカメラを Spout で流して、2 視点のパスを再生します。")
        self.b_prep.setText("録画サーバーに頼む" if remote else "録画できる状態にする")
        self._show_log(False)
        self._show_end_log(False)
        self.end_text.setText("録画を止め、録画アカウントを退出させて、録画サーバーを空けます。" if remote else
                              "録画を止め、VRChat のドリーとカメラを閉じ、OBS を終了します。")
        self.b_end.setText("録画サーバーの撮影を終える" if remote else "OBS とカメラを閉じる")
        self.refresh_setup()
        self._ask_server()

    def _open_recorder_profile(self) -> None:
        QDesktopServices.openUrl(QUrl(relay.RECORDER_PROFILE_URL))

    def _edit_account(self) -> None:
        if AccountDialog(self).exec() == QDialog.DialogCode.Accepted and self.mode == REMOTE and not self._status.obs_running:
            self._set_mode(REMOTE)
            self._render()
        elif not remote_session.configured():
            self._ask_server()

    def _ask_server(self) -> None:
        """録画サーバーが空いているかを聞く（撮影を始める前の表示用）。"""
        if self._status.obs_running or self._busy or not relay.relay_enabled():
            return
        if not remote_session.configured():
            self.where_text.setText(server_html(theme.WARN, "利用コードがまだ入っていません",
                                                "右の「録画サーバーの設定」で、運営者から受け取った利用コードを入れると頼めます"))
            return
        try:  # この PC で録画する人にも、録画サーバーが空いているかは見せる
            client = self.remote.client if self.remote is not None else relay.UserClient(remote_session.saved_code())
        except relay.RelayError:
            return

        def job():
            try:
                self._bridge.server.emit(client.status(), None)
            except Exception as e:  # noqa: BLE001
                self._bridge.server.emit(None, e)
        self._pool.submit(job)

    def _server_status(self, st, err) -> None:
        if self._status.obs_running or self._busy:
            return  # 聞いているあいだに撮影が始まった
        if err is not None:
            self.where_text.setText(server_html(theme.SUB, "様子が分かりません", str(err)))
            return
        text = server_html(*_SERVER_STATE.get(st.recorder, _SERVER_STATE[relay.OFFLINE]))
        if self.mode == REMOTE and st.recorder != relay.IDLE and st.session is None:
            text += "。待てないときは「この PC で録画する」を選べます"
        if st.session is not None and (self.remote is None or self.remote.session_id is None):
            text = server_html(theme.WARN, "前に頼んだ撮影が続いています", "「録画サーバーに頼む」を押すと、続きに戻れます")
        self.where_text.setText(f"{text}　<span style='color:{theme.SUB};'>（{time.strftime('%H:%M')} 時点）</span>")

    def _prepare_note(self) -> str:
        """録画サーバーの準備のあいだ、ステータスに出す一文。招待を促すのは、録画アカウントがログインしてから。"""
        said = [t for _lv, t in self._remote_lines]
        if not any(relay.INVITE_WAITING in t for t in said):
            return "録画サーバーが録画アカウントを起動しています…　招待はログインが済んでから（まもなく案内します）"
        if relay.INVITE_WAITING in said[-1]:
            return (f"録画アカウントがログインしました。いま {relay.RECORDER_ACCOUNT} を招待してください"
                    "（招待が届いてから準備完了まで 1〜2 分）")
        return "録画サーバーが準備を進めています…（準備完了まで 1〜2 分）"

    def _remote_progress(self, lines) -> None:
        if self._busy == "prepare" and self.mode == REMOTE:
            self._remote_lines = list(lines)
            self._render()
            self.prep_log.set_lines(lines)

    def _saved_now(self) -> list[Path]:
        return self.remote.saved if self.mode == REMOTE and self.remote is not None else self._saved

    # ------------------------------------------------------------------ 裏で走らせる
    def _run(self, name: str, fn, *args) -> None:
        if self._busy:
            return
        self._busy = name
        self._render()

        def job():
            try:
                result, err = fn(*args), None
            except Exception as e:  # noqa: BLE001  画面に出してから続ける
                result, err = None, e
            self._bridge.done.emit(name, result, err)

        self._pool.submit(job)

    def _finished(self, name: str, result, err) -> None:
        if name != "poll":
            self._busy = None
        if isinstance(err, capture.ObsNeedsRestart) and name == "prepare":
            self.prep_log.end(CHECK, str(err))
            if QMessageBox.question(self, "試合を録画する", f"{err}\n\nOBS を閉じて開き直しますか？") == QMessageBox.StandardButton.Yes:
                self._prepare(True)
            self._render()
            return
        if isinstance(err, capture.ObsNotReady) and name == "prepare":
            # 初回は Windows の許可の確認でつながらないことがある。許可してもらってから続きを行う
            log.warning("OBS につながりません（許可待ちの可能性）: %s", err)
            self.prep_log.end(CHECK, "OBS につながりませんでした", [(capture.WARN, capture.FIREWALL_HINT)])
            if QMessageBox.question(self, "試合を録画する", f"{err}\n\n今すぐもう一度つなぎますか？") == QMessageBox.StandardButton.Yes:
                self._prepare(False)
            self._render()
            return
        if isinstance(err, remote_session.PrepareCancelled) and name == "prepare":
            log.info("撮影の準備をやめた: %s", err)
            self.prep_log.end(CHECK, str(err))
            self._set_status(capture.Status(False, False, False))
        elif err is not None:
            if name == "poll":
                log.warning("撮影の状態を読めません: %s", err)
            else:
                log.warning("撮影の操作（%s）に失敗: %s", name, err)
                if name == "prepare":
                    self.prep_log.end(FAILED, f"準備できませんでした（{err}）")
                elif name == "finish":
                    self.end_log.end(FAILED, f"終えられませんでした（{err}）")
                QMessageBox.warning(self, "試合を録画する", str(err) if isinstance(err, capture.CaptureError) else
                                    f"うまくいきませんでした。\n{err}")
        elif name == "poll":
            if not self._settling(result):
                self._set_status(result)
        elif name == "prepare":
            log.info("撮影の準備: %s", result.lines)
            self._camera_ok = result.camera_ok
            self.prep_log.end(*prep_outcome(result), result.lines)
            self._poll()
        elif name in ("start", "stop"):
            if name == "start":
                log.info("録画をはじめる: %s", result.lines)
                if result.camera_ok is not None:
                    self._camera_ok = result.camera_ok
                warns = [t for level, t in result.lines if level != capture.OK]
                self.rec_note.setText("　".join(f"! {t}" for t in warns))
                self.rec_note.setVisible(bool(warns))
            if name == "stop" and result is not None:
                self._saved.append(result)
                log.info("録画を保存: %s", result)
            if name == "stop" and self.mode == REMOTE:
                self._awaiting = (len(self._saved_now()), time.monotonic() + AWAIT_NEW_S)
            self._set_status(capture.Status(True, True, name == "start"))
            self._expect = (name == "start", time.monotonic() + SETTLE_S)
            self._poll()
        elif name == "finish":
            report, saved = result
            if saved is not None:
                self._saved.append(saved)
            log.info("撮影を終える: %s", report.lines)
            self.end_log.end(*finish_outcome(report), report.lines)
            self._set_status(capture.Status(False, False, False))
            self._ask_server()  # 空いたことをすぐ出す
        self._render()

    # ------------------------------------------------------------------ 操作
    def _prepare(self, restart: bool) -> None:
        if self._busy:
            return
        if self.mode == REMOTE and self.remote is None:  # 利用コードがまだ。入れてもらってから頼む
            if AccountDialog(self).exec() != QDialog.DialogCode.Accepted:
                return
            self._set_mode(REMOTE)
            if self.remote is None:
                return
        self._cancelling = False
        self._remote_lines = []
        self._show_end_log(False)  # 前の撮影の終わりのログは、新しい撮影を始めたら片づける
        self.prep_log.begin("録画サーバーに撮影の準備を頼みます" if self.mode == REMOTE else
                            "OBS と VRChat のカメラの準備を始めます")
        self._show_log(True)
        self._run("prepare", self.session.prepare, restart)

    def _show_log(self, on: bool) -> None:
        if not on:
            self.prep_log.clear()
        self.prep_log.setVisible(on)
        self.prep_text.setVisible(not on)

    def _show_end_log(self, on: bool) -> None:
        if not on:
            self.end_log.clear()
        self.end_log.setVisible(on)
        self.end_text.setVisible(not on)

    def _toggle_record(self) -> None:
        if self._status.recording:
            self._run("stop", self.session.stop)
        else:
            if self._camera_ok is False and QMessageBox.question(
                    self, "試合を録画する",
                    "VRChat のカメラから返事がありません（カメラが開いていない、OSC が無効など）。\n"
                    "このまま録画すると、カメラの映像が入らないことがあります。\n\nこのまま録画しますか？",
            ) != QMessageBox.StandardButton.Yes:
                return
            self._run("start", self.session.start)

    def _finish(self) -> None:
        if self._busy == "prepare" and self.mode == REMOTE and self.remote is not None:
            self._cancel_prepare()
            return
        if self._status.recording and QMessageBox.question(
                self, "試合を録画する", "録画中です。録画を止めてから終えますか？") != QMessageBox.StandardButton.Yes:
            return
        if self._busy:
            return
        self.end_log.begin("録画サーバーに撮影を終えるよう頼みます" if self.mode == REMOTE else
                           "録画を止め、カメラと OBS を閉じます")
        self._show_end_log(True)
        self._run("finish", self.session.finish)

    def _cancel_prepare(self) -> None:
        """録画サーバーの準備を途中でやめる。準備を待つスレッドとは別に指示を送る。"""
        remote = self.remote

        def job():
            try:
                remote.cancel_prepare()
            except Exception as e:  # noqa: BLE001
                log.warning("準備をやめる指示を送れませんでした: %s", e)

        self._cancelling = True
        threading.Thread(target=job, daemon=True).start()
        self._render()

    def _import_last(self) -> None:
        saved = self._saved_now()
        if self.b_import.isEnabled() and saved and saved[-1].is_file():
            self.win.show_import()
            self.win.import_page._load(str(saved[-1]))

    def _settling(self, st: capture.Status) -> bool:
        """録画を始めた・止めた直後で、OBS の返事がまだ追いついていないなら True（その返事は使わない）。"""
        if self._expect is None:
            return False
        recording, until = self._expect
        if st.recording == recording or not st.connected or time.monotonic() >= until:
            self._expect = None
            return False
        return True

    @property
    def recording(self) -> bool:
        """OBS で録画しているところか（最後に聞いた状態）。更新で AEGIS を閉じてよいかの判断に使う。"""
        return self._status.recording

    def _set_status(self, st: capture.Status) -> None:
        self._status = st
        self._status_at = time.monotonic()

    def _tick(self) -> None:
        """1 秒ごと。録画中は経過時間だけ手元で進め、OBS には数秒に 1 回だけ聞く。"""
        self._ticks += 1
        if self._hidden and not self._must_keep_asking():
            self._timer.stop()  # 隠れたまま撮影が終わった
            return
        every = POLL_RECORDING_S if self._status.recording else POLL_IDLE_S
        if self._ticks % every == 0:
            self._poll()
            if self._ticks % 15 == 0:
                self._ask_server()
        elif self._status.recording:
            self._render()

    def _poll(self) -> None:
        if self.mode == REMOTE and self.remote is None:
            return  # 利用コードがまだ。この PC の OBS の状態を録画サーバーのものとして出さない
        if self._busy is None:
            # 状態の読み取りは操作と同じスレッドに積む（同時に OBS へ話しかけない）
            self._pool.submit(lambda: self._bridge.done.emit("poll", *self._safe_status()))

    def _safe_status(self):
        try:
            return self.session.status(), None
        except Exception as e:  # noqa: BLE001
            return None, e

    # ------------------------------------------------------------------ 表示
    def _set(self, key: str, value, apply) -> None:
        """前に出した値と違うときだけ画面へ出す（毎秒の描き直しやスタイルの当て直しを避ける）。"""
        if self._shown.get(key, ...) != value:
            self._shown[key] = value
            apply(value)

    def _render(self) -> None:
        st, busy = self._status, self._busy
        remote = self.mode == REMOTE
        saved = self._saved_now()
        # 撮影の途中（OBS が開いている・録画サーバーに頼んでいる）は、録画する場所を切り替えない
        self._set("where", busy is None and not st.obs_running, self.where_choice.setEnabled)
        self._set("account", busy is None and not st.obs_running, self.b_account.setEnabled)
        self._set("hide_avatars", busy is None and not st.obs_running, self.hide_avatars.setEnabled)
        if remote and (st.obs_running or busy):
            self.where_text.setText(server_html(theme.WARN, "この撮影で使っています", "撮影を終えると空きます"))
        # 録画のあいだ（始める・止めるの途中も）は、解析を休み、ほかの画面へ移れないようにする
        locked = st.recording or busy in ("start", "stop")
        motion.suspend(locked)  # 録画のあいだは画面の演出も止める（VRChat と OBS に力を回す）
        queue = getattr(self.win, "queue", None)
        if queue is not None:
            if locked:
                queue.pause()
            else:
                queue.resume()
        tip = "録画中はほかの画面へ移れません（AEGIS を軽くして、VRChat と OBS に力を回すため）。録画を止めると移れます"
        for b in (self.b_home, self.b_setup_head, self.b_setup):
            self._set(f"lock{id(b)}", locked, lambda v, b=b: (b.setEnabled(not v), b.setToolTip(tip if v else "")))
        self._set("lock_note", locked, self.rec_lock.setVisible)
        self._set("cam_note", self._camera_ok is False and not st.recording, self.rec_cam.setVisible)
        # いま進めている操作は、録画の枠ではなく窓の下のステータスに出す（ADR 0230）
        doing_remote = {"prepare": self._prepare_note(),
                        "start": "録画サーバーで録画を始めています…", "stop": "録画サーバーの録画を止めています…",
                        "finish": "録画サーバーの撮影を終えています…"}
        doing = doing_remote if remote else {
            "prepare": "準備しています…　初めてのときは、Windows の「ネットワークへのアクセスを許可」が出たら「許可」を"
                       "押してください（最後に数秒のテスト撮影で映りを確かめます）",
            "start": "VRChat のドリーを再生してから、録画を始めています…",
            "stop": "録画を止めています…", "finish": "撮影を終えています…"}
        self._show_status("capture", Item(doing[busy], icon="video", spin=True) if busy in doing else None)
        self._set("prep", busy is None and not st.recording and not (remote and st.connected), self.b_prep.setEnabled)
        cancellable = remote and busy == "prepare" and not self._cancelling  # 招待を待つあいだなど、準備の途中でやめられる
        self._set("end", cancellable or (busy is None and (st.obs_running or (bool(saved) and not remote))),
                  self.b_end.setEnabled)
        self._set("end_label", "準備をやめる" if cancellable else
                  "録画サーバーの撮影を終える" if remote else "OBS とカメラを閉じる", self.b_end.setText)
        self._set("rec", busy is None and st.connected, self.b_rec.setEnabled)
        self._set("rec_text", "録画を止めて保存" if st.recording else "録画をはじめる", self.b_rec.setText)

        def kind(v):
            self.b_rec.setProperty("kind", v)
            self.b_rec.style().unpolish(self.b_rec)
            self.b_rec.style().polish(self.b_rec)
        self._set("rec_kind", "danger" if st.recording else "primary", kind)
        if busy == "prepare":
            text, style = "準備が済むと録画できます", f"color: {theme.SUB}; font-weight: 700;"
        elif st.recording:
            ms = st.duration_ms + int((time.monotonic() - self._status_at) * 1000)
            text = f"{icons.img_tag('circle', theme.RED, 14)}&nbsp;録画中　{fmt_duration(ms)}"
            style = f"color: {theme.RED}; font-weight: 700; font-size: 20px; font-family: '{theme.NUM_FONT}', '{theme.FONT_JA}';"
        elif st.connected:
            text = "止まっています（何度でも撮り直せます）"
            style = f"color: {theme.TEXT}; font-weight: 700;"
        elif remote:
            text, style = "録画サーバーにまだ頼んでいません。① で頼みます", f"color: {theme.SUB}; font-weight: 700;"
        elif st.obs_running:
            text, style = "OBS につながっていません。① を押してください", f"color: {theme.SUB}; font-weight: 700;"
        else:
            text, style = "OBS が開いていません。① で開きます", f"color: {theme.SUB}; font-weight: 700;"
        # いまやる手順のカードを目立たせ、済んだ手順には ✓、まだ押せない手順は灰色の番号にする
        if not st.connected:
            stage = "prep"
        elif st.recording or busy in ("start", "stop"):
            stage = "live"
        else:
            stage = "rec"
        self._set("stage", stage, self._show_stage)
        self._set("state_text", text, self.rec_state.setText)
        self._set("state_style", style, self.rec_state.setStyleSheet)
        saved_text = ""
        if saved:
            names = "、".join(p.name for p in saved[-3:])
            saved_text = f"この撮影で {len(saved)} 本保存しました（最新: {names}）"
        self._show_status("receive", self._receive_item() if remote else None)
        self._set("saved", saved_text.strip(), self.rec_saved.setText)
        self._set("saved_vis", bool(saved_text), self.rec_saved.setVisible)
        receiving = self._import_receiving() if remote else None
        self._set("import_vis", (bool(saved) or receiving is not None) and not st.recording and busy is None,
                  self.b_import.setVisible)
        self._set("import_loading", receiving, lambda v: set_loading(self.b_import, v))

    def _import_receiving(self) -> str | None:
        """録画サーバーの録画をまだ受け取り終えていなければ、「この録画を解析する」の上に出す文。"""
        if self.remote is None:
            return None
        rv = self.remote.receiving()
        if self._awaiting is not None:
            count, until = self._awaiting
            if len(self.remote.saved) > count or (time.monotonic() >= until and not rv.pending):
                self._awaiting = None
        if not rv.pending and self._awaiting is None:
            return None
        if rv.name and rv.size:
            return f"この録画を受け取り中…　{int(rv.have * 100 / rv.size)}%"
        return "この録画を受け取り中…"

    def _receive_item(self) -> Item | None:
        """録画サーバーから録画を受け取っている様子。録画の操作とは別なので、窓の下のステータスに出す。"""
        if self.remote is None:
            return None
        rv = self.remote.receiving()
        if rv.name:
            return Item(f"録画を受け取っています　{fmt_size(rv.have)} / {fmt_size(rv.size)}",
                        rv.have / rv.size if rv.size else None, icon="download", spin=True)
        if rv.failed:
            return Item(f"録画を受け取れませんでした。自動でやり直します（{rv.failed}）", icon="download", tone="warn")
        if rv.pending:
            return Item(f"録画サーバーが録画を送り出しています（あと {rv.pending} 本。届いたら自動で受け取ります）",
                        icon="download")
        return None

    def _show_status(self, key: str, item: Item | None) -> None:
        strip = getattr(self.win, "status", None)
        if strip is not None:
            strip.set(key, item)

    def _show_stage(self, stage: str) -> None:
        self.prep_badge.set_state("todo" if stage == "prep" else "done")
        self.rec_badge.set_state({"prep": "blocked", "live": "live"}.get(stage, "todo"))
        self.end_badge.set_state("blocked" if stage == "prep" and not self._saved_now() else "todo")
        for card, on in ((self.prep, stage == "prep"), (self.rec, stage == "rec")):
            card.set_selected(on)
        self.rec.setProperty("live", "true" if stage == "live" else "false")
        restyle(self.rec)

    def refresh_setup(self) -> None:
        """撮影の準備が済んでいなければ、いちばん上にその案内を出す。"""
        if self._status.recording:  # 録画できているなら準備は済んでいる。VRChat から戻るたびに調べ直さない
            return
        if self.mode == REMOTE:  # 録画サーバーに頼むときは、この PC に OBS は要らない
            self.need_setup.setVisible(False)
            return
        left = obs.readiness().remaining
        self.need_setup_text.setText(
            f"OBS Studio と AEGIS 用の設定が要ります（あと {left} 手順）。")
        self.need_setup.setVisible(left > 0)

    def showEvent(self, e):
        self._hidden = False
        self.refresh_setup()
        self._poll()
        self._ask_server()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._hidden = True
        if not self._must_keep_asking():
            self._timer.stop()
        super().hideEvent(e)

    def _must_keep_asking(self) -> bool:
        """画面が隠れても中継に聞き続けるべきか。

        録画サーバーは、利用者の AEGIS が見に来なくなると撮影を自分で終える。別の画面へ移ったり
        窓を最小化したりしただけで試合の途中の録画が切れないよう、撮影が続くあいだと、録画を
        受け取り終えるまでは聞き続ける。
        """
        if self.mode != REMOTE or self.remote is None:
            return False
        return bool(self._busy) or self._status.obs_running or self.remote.receiving().pending > 0

    def shutdown(self) -> None:
        self._timer.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)
