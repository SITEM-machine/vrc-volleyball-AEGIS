"""撮影の準備（初回セットアップの案内）。

OBS や Spout を知らない人でも、上から順に押していけば撮影できる状態になるよう、
手順ごとに「済んだか」をアプリが確かめて ✓ を付け、足りないものはその場で案内する。
チュートリアルを見終えたとき（準備が済んでいなければ）に開き、「試合を録画する」画面の案内と右上の「撮影の準備」からも開ける。
ホームには入口を置かない（録画しようとしたときに入るのが自然なため、ADR 0207）。
"""
from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget

from .. import obs, recording_check, vrchat
from . import icons, theme
from .components import Card, button, label

log = logging.getLogger(__name__)

GREEN = "#1FA971"
# カメラドリーは VRChat+ の機能（ADR 0202）
VRC_PLUS_NOTE = "<p style='margin-top:6px;'><b>※ カメラドリーを使うには VRChat+ への加入が必要です。</b></p>"


class _Step(Card):
    """手順 1 つ分の行。左に番号か ✓、真ん中に説明、右に操作。"""

    def __init__(self, number: int, title: str):
        super().__init__()
        self.number = number
        row = QHBoxLayout(self)
        row.setContentsMargins(22, 18, 22, 18)
        row.setSpacing(18)
        self.badge = QLabel()
        self.badge.setFixedSize(38, 38)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(4)
        self.title = label(title, "h2")
        self.state = label("", wrap=True)
        self.detail = label("", "sub", wrap=True)
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setOpenExternalLinks(True)
        col.addWidget(self.title)
        col.addWidget(self.state)
        col.addWidget(self.detail)
        col.addStretch()
        row.addLayout(col, 1)
        self.actions = QHBoxLayout()
        self.actions.setSpacing(8)
        row.addLayout(self.actions)

    def add_action(self, b: QPushButton) -> QPushButton:
        self.actions.addWidget(b, 0, Qt.AlignmentFlag.AlignVCenter)
        return b

    def set_state(self, done: bool, state: str, detail: str = "", blocked: bool = False) -> None:
        if done:
            self.badge.setPixmap(icons.pixmap("check", "white", 22))
            self.badge.setStyleSheet(f"background: {GREEN}; border-radius: 19px;")
            self.state.setStyleSheet(f"color: {GREEN}; font-weight: 700;")
        else:
            bg = "#C3C7D1" if blocked else theme.ACCENT
            self.badge.setText(str(self.number))
            self.badge.setStyleSheet(
                f"background: {bg}; color: white; border-radius: 19px; font-size: 16px; font-weight: 800;")
            self.state.setStyleSheet(f"color: {theme.SUB if blocked else theme.TEXT}; font-weight: 700;")
        self.state.setText(state)
        self.detail.setText(detail)
        self.detail.setVisible(bool(detail))


class _CheckThread(QThread):
    done = Signal(list)

    def __init__(self, path: Path):
        super().__init__()
        self.path = path

    def run(self):
        self.done.emit(recording_check.check(self.path))


# 結果の印。文字の ✓ ✗ はフォントで形が変わるので、アイコンの画像にする
_MARK = {recording_check.OK: ("check", GREEN), recording_check.WARN: ("circle-alert", "#D99A00"), recording_check.NG: ("x", theme.RED)}


def findings_html(findings: list) -> str:
    rows = []
    for f in findings:
        name, color = _MARK[f.level]
        fix = f'<br><span style="color:{theme.SUB};">→ {f.fix}</span>' if f.fix else ""
        rows.append(f'<p style="margin:4px 0;">{icons.img_tag(name, color)}　{f.title}{fix}</p>')
    return "".join(rows)


class SetupPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 36, 20)
        head = QHBoxLayout()
        col = QVBoxLayout()
        col.addWidget(label("撮影の準備", "title"))
        col.addWidget(label("上から順に進めると、AEGIS に取り込める形で試合を録画できるようになります。"
                            "済んだ手順には ✓ が付きます。", "sub", wrap=True))
        head.addLayout(col, 1)
        head.addWidget(button("再チェック", "ghost", self.refresh, icon="rotate-cw",
                              tip="OBS や Spout2 を入れ終えたら押してください。手順の状態を調べ直し、済んだ手順に ✓ を付けます"))
        self.b_back = button("ホームへ", "ghost", self._go_back, icon="arrow-left")
        head.addWidget(self.b_back)
        self._back = "home"
        root.addLayout(head)
        root.addSpacing(16)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        steps = QVBoxLayout(inner)
        steps.setSpacing(14)
        steps.setContentsMargins(0, 0, 0, 0)

        self.s_obs = _Step(1, "OBS Studio を入れる")
        self.b_obs = self.s_obs.add_action(button("OBS Studio を入手する", "primary", self._open_obs_download, tip="入手ページをブラウザで開きます"))
        self.s_spout = _Step(2, "Spout2 プラグインを入れる")
        self.b_spout = self.s_spout.add_action(button("Spout2 を入手する", "primary", self._open_spout_download, tip="入手ページをブラウザで開きます"))
        self.s_profile = _Step(3, "AEGIS の録画設定を OBS に入れる")
        self.b_profile = self.s_profile.add_action(button("OBS を AEGIS 用に設定する", "primary", self._install))
        self.s_vrc = _Step(4, "VRChat のカメラを用意する")
        self.b_vrc = self.s_vrc.add_action(button("2 視点のカメラ位置を用意する", "primary", self._install_camera))
        self.b_vrc_copy = self.s_vrc.add_action(button("VRChat に貼る場所をコピー", None, self._copy_camera_path))
        self.s_folder = _Step(5, "録画の保存先を決める")
        self.b_folder_open = self.s_folder.add_action(button("録画のフォルダを開く", None, self._open_folder))
        self.b_folder = self.s_folder.add_action(button("保存先を変える…", None, self._choose_folder))
        self.s_check = _Step(6, "テスト録画で確かめる")
        self.b_check_latest = self.s_check.add_action(button("最新の録画が使えるか確かめる", "primary", self._check_latest))
        self.b_check_pick = self.s_check.add_action(button("ほかの録画で確かめる…", None, self._check_pick))
        self._check_thread: _CheckThread | None = None
        self._check_result: tuple[Path, list] | None = None
        for s in (self.s_obs, self.s_spout, self.s_profile, self.s_vrc, self.s_folder, self.s_check):
            steps.addWidget(s)

        self.done = Card()
        dl = QHBoxLayout(self.done)
        dl.setContentsMargins(22, 18, 22, 18)
        self.done_text = label("", wrap=True)
        dl.addWidget(self.done_text, 1)
        self.b_launch = button("OBS を開く", "primary", self._launch)
        dl.addWidget(self.b_launch)
        steps.addWidget(self.done)
        steps.addStretch()
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

    # ------------------------------------------------------------------ 表示
    def refresh(self) -> None:
        r = obs.readiness()
        self.r = r

        if r.exe:
            self.s_obs.set_state(True, "入っています")
        else:
            self.s_obs.set_state(
                False, "まだ入っていません",
                "VRChat の画面を録画する無料のソフトです。入手ページで「Windows」を選んで落とし、"
                "インストーラーを実行してください。入れ終わったらこの画面に戻ると、自動で ✓ が付きます。")
        self.b_obs.setVisible(r.exe is None)

        if r.spout:
            self.s_spout.set_state(True, "入っています")
        elif r.exe is None:
            self.s_spout.set_state(False, "先に OBS Studio を入れてください", blocked=True)
        else:
            self.s_spout.set_state(
                False, "まだ入っていません",
                "VRChat から送られる 2 つの映像（見下ろしと横）を OBS で受け取るための追加機能です。"
                "入手ページの一番上の版から <b>…Installer.exe</b> を落とし、OBS を閉じてから実行してください。")
        self.b_spout.setVisible(r.exe is not None and not r.spout)

        if r.installed:
            self.s_profile.set_state(
                True, "入っています",
                f"録画方式: {obs.encoder_label(r.encoder)}。解像度 3840×1080・60fps、左に見下ろし・右に横の並びで録画します。")
            self.b_profile.setText("設定をやり直す")
            self.b_profile.setProperty("kind", "ghost")
        elif r.exe is None:
            self.s_profile.set_state(False, "先に OBS Studio を入れてください", blocked=True)
        else:
            self.s_profile.set_state(
                False, "まだ入っていません",
                "解像度・fps・画面の並びを AEGIS に合わせた設定を OBS に入れます。"
                "この PC のグラフィックスに合う録画方式も自動で選びます。OBS は閉じておいてください。")
            self.b_profile.setText("OBS を AEGIS 用に設定する")
            self.b_profile.setProperty("kind", "primary")
        self.b_profile.style().unpolish(self.b_profile)
        self.b_profile.style().polish(self.b_profile)
        self.b_profile.setVisible(r.exe is not None)

        if r.camera_path:
            self.s_vrc.set_state(
                True, "用意できています。あとは VRChat の中で読み込みます",
                "<ol style='margin:4px 0 0 -20px;'>"
                "<li>VRChat の設定で <b>OSC</b> を有効にする（最初の 1 回だけ）</li>"
                "<li>カメラドリーのメニューで <b>ストリーミング</b> を <b>複数</b>、カメラの <b>アンカー</b> を <b>ワールド</b> にする（最初の 1 回だけ）</li>"
                "<li>VRC Volleyball のワールドに入ってカメラを開き、ホームの <b>試合を録画する</b> で「録画できる状態にする」を押す。"
                "ストリームと Spout の ON、パスの読み込みと再生はアプリが行います</li>"
                "<li>手で読み込むときは、カメラドリーの <b>Advanced</b> → <b>インポート</b> に、右の「VRChat に貼る場所をコピー」で写した場所を貼り付けます</li>"
                "<li>ドリーを動かすと、見下ろしが VRCSender1、横が VRCSender2 として OBS に届きます</li>"
                "</ol>" + VRC_PLUS_NOTE)
        else:
            self.s_vrc.set_state(
                False, "まだ用意していません",
                "見下ろしと横の 2 つのカメラ位置を決めたファイル（カメラドリーのパス）を、"
                "VRChat のカメラ用フォルダ（ドキュメント\\VRChat\\CameraPaths）に入れます。"
                + VRC_PLUS_NOTE)
        self.b_vrc.setVisible(not r.camera_path)
        self.b_vrc_copy.setVisible(r.camera_path)

        if r.installed and r.record_dir:
            self.s_folder.set_state(True, str(r.record_dir), "OBS で録画したファイルはここに入ります。AEGIS もここから最新の録画を探します。")
        else:
            self.s_folder.set_state(False, "録画設定を入れると決められます", blocked=True)
        self.b_folder.setVisible(r.installed)
        self.b_folder_open.setVisible(r.installed and r.record_dir is not None and r.record_dir.is_dir())

        self._refresh_check()

        if r.remaining == 0 and self._back == "capture":
            self.done_text.setText("<b>準備ができました。</b> 右上の「試合を録画するへ戻る」から、録画を始められます。")
        elif r.remaining == 0:
            self.done_text.setText("<b>準備ができました。</b> ホームの「試合を録画する」から、OBS と VRChat のカメラをまとめて動かして録画できます。")
        else:
            self.done_text.setText(f"あと {r.remaining} つで準備ができます。")
        self.b_launch.setEnabled(r.exe is not None)

    def set_back(self, back: str) -> None:
        """「戻る」の行き先を決める。「試合を録画する」から来たときだけそこへ戻し、
        ホームやチュートリアルから来たときはホームへ戻す（いきなり録画の画面に出ても迷うため）。"""
        self._back = "capture" if back == "capture" else "home"
        self.b_back.setText("試合を録画するへ戻る" if self._back == "capture" else "ホームへ")

    def _go_back(self) -> None:
        if self._back == "capture":
            self.win.show_capture()
        else:
            self.win.show_home()

    def _refresh_check(self) -> None:
        r = self.r
        busy = self._check_thread is not None
        latest = obs.latest_recording(r.record_dir) if r.installed else None
        self.b_check_latest.setVisible(latest is not None)
        self.b_check_latest.setEnabled(not busy)
        self.b_check_pick.setEnabled(not busy)
        if busy:
            self.s_check.set_state(False, f"確かめています…（{self._check_thread.path.name}）", blocked=True)
        elif self._check_result:
            path, findings = self._check_result
            ok = recording_check.passed(findings)
            self.s_check.set_state(
                ok, f"{path.name}: " + ("この形で撮れば解析できます" if ok else "直すところがあります"),
                findings_html(findings))
        else:
            self.s_check.set_state(
                False, "まだ確かめていません",
                "OBS で VRChat の映像を受け取った状態で、10 秒ほど録画して止めてください。"
                "その録画を読んで、解像度・fps・左右の並び・コートの位置・スコア表示が正しく撮れているかを判定します。",
                blocked=not r.installed)

    def _check_latest(self) -> None:
        latest = obs.latest_recording(self.r.record_dir)
        if latest:
            self._run_check(latest)

    def _check_pick(self) -> None:
        start = str(self.r.record_dir or obs.default_record_dir())
        f, _ = QFileDialog.getOpenFileName(self, "ほかの録画で確かめる", start, "録画 (*.mp4);;すべて (*.*)")
        if f:
            self._run_check(Path(f))

    def _run_check(self, path: Path) -> None:
        th = _CheckThread(path)
        th.done.connect(lambda findings: self._checked(path, findings))
        self._check_thread = th
        th.start()
        self._refresh_check()

    def _checked(self, path: Path, findings: list) -> None:
        self._check_thread = None
        self._check_result = (path, findings)
        log.info("テスト録画の確認 %s: %s", path, [(f.level, f.title) for f in findings])
        self._refresh_check()

    def showEvent(self, e):
        self.refresh()
        super().showEvent(e)

    # ------------------------------------------------------------------ 操作
    def _open_obs_download(self) -> None:
        QDesktopServices.openUrl(QUrl(obs.DOWNLOAD_URL))

    def _open_spout_download(self) -> None:
        QDesktopServices.openUrl(QUrl(obs.SPOUT_PLUGIN_URL))

    def _obs_closed(self, doing: str) -> bool:
        if obs.is_running():
            QMessageBox.information(self, "撮影の準備", f"OBS が開いています。\nOBS を閉じてから、もう一度「{doing}」を押してください。")
            return False
        return True

    def _install(self) -> None:
        if not self._obs_closed(self.b_profile.text()):
            return
        if obs.existing() and QMessageBox.question(
            self, "撮影の準備",
            "AEGIS の録画設定はもう OBS に入っています。入れ直しますか？\n"
            "今の設定は名前に日時を付けて残し、録画の保存先は引き継ぎます。",
        ) != QMessageBox.StandardButton.Yes:
            return
        QGuiApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            names = obs.gpu_names()
            encoder, encoder_name = obs.encoder_for(obs.gpu_vendor(names))
            obs.install(encoder=encoder)
        except obs.ObsError as e:
            QGuiApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "撮影の準備", str(e))
            return
        QGuiApplication.restoreOverrideCursor()
        log.info("OBS に AEGIS の設定を入れました（GPU: %s → %s）", names, encoder)
        self.refresh()

    def _install_camera(self) -> None:
        try:
            dest = vrchat.install()
        except vrchat.VrchatError as e:
            QMessageBox.warning(self, "撮影の準備", str(e))
            return
        log.info("VRChat のカメラパスを置きました: %s", dest)
        self.refresh()
        self._copy_camera_path()

    def _copy_camera_path(self) -> None:
        QGuiApplication.clipboard().setText(str(vrchat.installed_path()))
        QMessageBox.information(
            self, "撮影の準備",
            f"カメラのパスの場所をコピーしました。\n{vrchat.installed_path()}\n\n"
            "VRChat のカメラドリーで「Advanced」→「インポート」を開き、貼り付けてください。")

    def _choose_folder(self) -> None:
        if not self._obs_closed("保存先を変える…"):
            return
        start = str(self.r.record_dir or obs.default_record_dir())
        d = QFileDialog.getExistingDirectory(self, "保存先を変える", start)
        if not d:
            return
        try:
            obs.set_record_dir(Path(d))
        except obs.ObsError as e:
            QMessageBox.warning(self, "撮影の準備", str(e))
            return
        self.refresh()

    def _open_folder(self) -> None:
        if self.r.record_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.r.record_dir)))

    def _launch(self) -> None:
        exe = obs.find_obs()
        if exe is None:
            self.refresh()
            return
        if obs.is_running():
            QMessageBox.information(self, "撮影の準備", "OBS はもう開いています。")
            return
        try:
            obs.launch(exe)
        except obs.ObsError as e:
            QMessageBox.warning(self, "撮影の準備", str(e))
