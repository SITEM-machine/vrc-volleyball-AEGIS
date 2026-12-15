"""録画係の設定画面（ADR 0242）。配布版の AEGIS-Recorder.exe を命令なしで開くと出る。

新しい PC を録画サーバーにするとき、上から順に済ませれば待機中になる:
  1. 中継の合言葉を貼る（運営者から受け取る）
  2. Google でサインインする（録画を置くドライブ。同梱の OAuth クライアントを使うので Google Cloud の手順は要らない）
  3. この PC の確認（VRChat のログイン・OBS の録画設定）
  4. ログイン時に自動で動かす（autostart。いまも動かす）
その下に録画係の様子（動いているか・記録の終わりの数行）と、録画係の更新を出す。

画面を閉じても録画係は止まらない（録画係は自動起動のタスクが裏で動かす）。
"""
from __future__ import annotations

import logging
import os
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QFileDialog, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit,
                               QScrollArea, QVBoxLayout, QWidget)

from .. import obs, update
from ..paths import app_home
from . import __version__, autostart, service, vrc_launch, vrc_log
from . import drive as gdrive

log = logging.getLogger(__name__)

# 録画係の配布場所の latest（release-recorder が、決まった名前のリリース recorder-latest に置き直す）。
# 利用者の AEGIS の latest.json（releases/latest）とは別。AEGIS_RECORDER_UPDATE_URL で差し替えられる（検証用）
MANIFEST_URL = ("https://github.com/SITEM-machine/vrc-volleyball-AEGIS/releases/download/"
                "recorder-latest/recorder-latest.json")
REFRESH_MS = 10_000  # 様子を見直す間隔
TOKEN_MIN = 16  # 合言葉の短さの下限（打ち間違い・貼り間違いを止める）
LOG_LINES = 8


# ------------------------------------------------------------------ 画面に依存しない部分（試験する）

def manifest_url() -> str:
    return os.environ.get("AEGIS_RECORDER_UPDATE_URL") or MANIFEST_URL


def token_saved(path: Path | None = None) -> bool:
    try:
        return bool(service.read_token(env={}, path=path))
    except service.ServiceError:
        return False


def save_token(text: str, path: Path | None = None) -> Path:
    """合言葉を保存する。前後の空白は外す。短すぎる・空白を含むものは断る（ValueError、文面は人に見せる）。"""
    token = text.strip()
    if len(token) < TOKEN_MIN or any(c.isspace() for c in token):
        raise ValueError(f"合言葉の形が違います（{TOKEN_MIN} 文字以上で、空白を含まないもの）。運営者から受け取ったものを、そのまま貼ってください。")
    path = path or service.token_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n", encoding="utf-8")
    return path


def vrchat_account(folder: Path | None = None) -> str | None:
    """VRChat のログに残る、この PC で最後にログインしたアカウントの表示名。"""
    try:
        folder = folder or vrc_log.log_dir()
        for path in sorted(folder.glob(vrc_log.LOG_GLOB), reverse=True):
            me = vrc_log.last_login(vrc_log.read_lines(path))
            if me is not None:
                return me.name
    except OSError:
        pass
    return None


def serve_running(lock: Path | None = None) -> bool:
    """この PC で録画係（serve）が動いているか。serve が持つ鍵を、一瞬だけ取れるかで確かめる。"""
    with autostart.single_instance(lock) as only:
        return not only


def autostart_on() -> bool:
    try:
        return autostart.query() is not None
    except autostart.AutostartError:  # Windows 以外（試験・開発）
        return False


def log_tail(path: Path | None = None, n: int = LOG_LINES) -> list[str]:
    path = path or app_home() / "logs" / "recorder.log"
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 16 * 1024))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return lines[-n:] if len(lines) > n else lines


@dataclass(frozen=True)
class Google:
    email: str
    used: int
    limit: int


def google_state() -> Google | None:
    """サインイン済みならアカウントと使っている量。まだなら None。届かないなどは DriveError。"""
    try:
        d = gdrive.Drive.load()
    except gdrive.DriveError:
        return None
    email, used, limit = d.whoami()
    return Google(email, used, limit)


def update_blocked() -> str:
    """いま更新してはいけない理由（空なら更新してよい）。録画係は仕事のあいだだけ VRChat を動かす。"""
    if vrc_launch.running():
        return "VRChat が動いています。撮影の途中かもしれないので、撮影が終わってから更新してください。"
    return ""


# ------------------------------------------------------------------ 画面

class _Bridge(QObject):
    done = Signal(object, object, object)  # (後で呼ぶもの, 結果, 例外)


def _run(bridge: _Bridge, work: Callable[[], object], then: Callable[[object, BaseException | None], None]) -> None:
    """work を別のスレッドで動かし、終わったら then(結果, 例外) を画面のスレッドで呼ぶ。"""
    def body():
        try:
            bridge.done.emit(then, work(), None)
        except BaseException as e:  # noqa: BLE001 文面を画面に出す
            log.exception("録画係の設定画面: 裏の作業に失敗しました")
            bridge.done.emit(then, None, e)

    threading.Thread(target=body, daemon=True).start()


class RecorderWindow(QWidget):
    def __init__(self):
        super().__init__()
        from ..ui import theme
        from ..ui.components import PageHeader, button, label, page_root
        from ..ui.setup import _Step

        self.setWindowTitle(f"AEGIS 録画係 {__version__}")
        self.resize(760, 860)
        self._bridge = _Bridge()
        self._bridge.done.connect(lambda then, result, error: then(result, error))
        self._google: Google | None = None
        self._google_error = ""
        self._busy = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        root = page_root(body)
        root.addWidget(PageHeader(
            "AEGIS 録画係", "この PC を録画サーバーにします。上から順に済ませると、頼まれた試合を人の手なしで録画します。"))

        # 1. 合言葉
        self.s_token = _Step(1, "中継の合言葉")
        self.e_token = QLineEdit()
        self.e_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.e_token.setPlaceholderText("運営者から受け取った合言葉を貼る")
        self.e_token.setMinimumWidth(240)
        self.s_token.add_action(self.e_token)
        self.s_token.add_action(button("保存する", "primary", self._save_token))
        root.addWidget(self.s_token)

        # 2. Google
        self.s_google = _Step(2, "Google ドライブ")
        self.b_google = self.s_google.add_action(button("Google でサインイン", "primary", self._google_login))
        self.b_google_json = self.s_google.add_action(
            button("JSON を選ぶ…", "ghost", self._google_login_json, tip="同梱の設定が無い版で、OAuth クライアントの JSON を使う"))
        root.addWidget(self.s_google)

        # 3. この PC
        self.s_pc = _Step(3, "この PC の確認")
        self.b_obs_get = self.s_pc.add_action(button("OBS を入手する", "ghost", lambda: QDesktopServices.openUrl(QUrl(obs.DOWNLOAD_URL))))
        self.b_spout_get = self.s_pc.add_action(button("Spout2 を入手する", "ghost", lambda: QDesktopServices.openUrl(QUrl(obs.SPOUT_PLUGIN_URL))))
        self.b_obs = self.s_pc.add_action(button("OBS の録画設定を入れる", "primary", self._install_obs))
        root.addWidget(self.s_pc)

        # 4. 自動起動
        self.s_auto = _Step(4, "ログイン時に自動で動かす")
        self.b_auto = self.s_auto.add_action(button("オンにする", "primary", self._toggle_autostart))
        root.addWidget(self.s_auto)

        # 様子
        root.addWidget(label("録画係の様子", "h2"))
        self.state = label("", wrap=True)
        root.addWidget(self.state)
        self.tail = QPlainTextEdit()
        self.tail.setReadOnly(True)
        self.tail.setMaximumHeight(170)
        self.tail.setStyleSheet(f"font-family: Consolas, monospace; font-size: 12px; color: {theme.SUB};")
        root.addWidget(self.tail)
        row = QHBoxLayout()
        row.addWidget(button("記録のフォルダを開く", "ghost", self._open_logs))
        row.addStretch(1)
        self.update_note = label("", "sub")
        row.addWidget(self.update_note)
        self.b_update = button("最新版を確かめる", "ghost", self._check_update)
        row.addWidget(self.b_update)
        root.addLayout(row)
        root.addStretch(1)

        self._timer = QTimer(self)
        self._timer.timeout.connect(self.refresh_status)
        self._timer.start(REFRESH_MS)
        self.refresh()
        self._refresh_google()

    # ---- 状態を見直す

    def refresh(self) -> None:
        self._refresh_token()
        self._show_google()
        self._refresh_pc()
        self._refresh_autostart()
        self.refresh_status()

    def _refresh_token(self) -> None:
        if token_saved():
            self.s_token.set_state(True, "保存してあります", "変えるときは、新しい合言葉を貼って「保存する」を押します。")
        else:
            self.s_token.set_state(False, "まだです", "運営者から受け取った合言葉を貼って「保存する」を押してください。")

    def _refresh_google(self) -> None:
        def then(result, error):
            self._google = result
            self._google_error = str(error) if error else ""
            self._show_google()

        _run(self._bridge, google_state, then)

    def _show_google(self) -> None:
        has_client = gdrive.bundled_client() is not None
        self.b_google.setEnabled(has_client and not self._busy)
        self.b_google_json.setVisible(not has_client)
        g = self._google
        if g is not None:
            gb = 1024 ** 3
            self.s_google.set_state(True, "サインインしています",
                                    f"{g.email}（{g.used / gb:.1f} GB / {g.limit / gb:.0f} GB 使用中）。録画は「{gdrive.FOLDER_NAME}」"
                                    "フォルダに入り、3 日で消えます。ほかのファイルには触れません。")
            self.b_google.setText("別のアカウントにする")
        elif self._google_error:
            self.s_google.set_state(False, "確かめられません", self._google_error)
        else:
            self.s_google.set_state(False, "まだです", "録画を置く Google アカウントでサインインして、許可してください。"
                                    "ブラウザはこの PC で開きます（ほかの PC やスマホで許可しても届きません）。")
            self.b_google.setText("Google でサインイン")

    def _refresh_pc(self) -> None:
        r = obs.readiness()
        who = vrchat_account()
        launcher = vrc_launch.find_launcher()
        problems = []
        lines = []
        if launcher is None:
            problems.append("VRChat が見つかりません")
        lines.append(f"VRChat: 最後にログインしたアカウントは <b>{who}</b>。録画用のアカウントのままにしてください。" if who
                     else "VRChat: まだログインの記録がありません。録画用のアカウントで一度 VRChat にログインしてください。")
        if who is None:
            problems.append("VRChat にログインしていません")
        if r.exe is None:
            problems.append("OBS が入っていません")
        elif not r.spout:
            problems.append("Spout2 のプラグインが入っていません")
        elif not r.installed:
            problems.append("OBS の録画設定がまだです")
        lines.append("OBS: " + ("入っています・録画設定も済んでいます" if r.exe and r.spout and r.installed else "まだ済んでいません"))
        lines.append("VRChat の窓は 1280×720・日本語表示・メインの画面で使います。PC はスリープしない設定にしてください。")
        self.b_obs_get.setVisible(r.exe is None)
        self.b_spout_get.setVisible(r.exe is not None and not r.spout)
        self.b_obs.setVisible(r.exe is not None and r.spout and not r.installed)
        self.s_pc.set_state(not problems, "済んでいます" if not problems else "、".join(problems), "<br>".join(lines))

    def _refresh_autostart(self) -> None:
        on = autostart_on()
        self.b_auto.setText("オフにする" if on else "オンにする")
        self.b_auto.setProperty("kind", "ghost" if on else "primary")
        self.b_auto.style().unpolish(self.b_auto)
        self.b_auto.style().polish(self.b_auto)
        if on:
            self.s_auto.set_state(True, "オンです", "PC をつけてログインすると、30 秒後に録画係が裏で動き出します。"
                                  "止まっても自動で動かし直します。Windows へのログインは自動ではないので、再起動したら誰かがログインしてください。")
        else:
            self.s_auto.set_state(False, "オフです", "オンにすると、いまも録画係を動かします。")

    def refresh_status(self) -> None:
        running = serve_running()
        self.state.setText("<b>動いています</b>（中継に聞きに行き、頼まれるのを待っています）。この画面を閉じても止まりません。"
                           if running else "<b>止まっています</b>。上の手順を済ませて、自動で動かすをオンにしてください。")
        lines = log_tail()
        self.tail.setPlainText("\n".join(lines) if lines else "（まだ記録がありません）")
        self.tail.verticalScrollBar().setValue(self.tail.verticalScrollBar().maximum())

    # ---- 操作

    def _save_token(self) -> None:
        try:
            save_token(self.e_token.text())
        except (ValueError, OSError) as e:
            QMessageBox.warning(self, "合言葉", str(e))
            return
        self.e_token.clear()
        self._refresh_token()
        if serve_running():
            QMessageBox.information(self, "合言葉", "保存しました。動いている録画係は、次に動かし直したときから新しい合言葉を使います。")

    def _set_busy(self, on: bool) -> None:
        self._busy = on
        self._show_google()
        self.b_auto.setEnabled(not on)
        self.b_obs.setEnabled(not on)
        self.b_update.setEnabled(not on)

    def _google_login(self, client: Path | None = None) -> None:
        self._set_busy(True)
        self.s_google.set_state(False, "ブラウザで許可を待っています",
                                "開いたブラウザで、録画を置く Google アカウントにサインインして許可してください（15 分以内）。")

        def then(result, error):
            self._set_busy(False)
            if error is not None:
                QMessageBox.warning(self, "Google", f"サインインできませんでした。\n{error}")
            self._refresh_google()

        _run(self._bridge, lambda: gdrive.login(client, say=log.info), then)

    def _google_login_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "OAuth クライアントの JSON", "", "JSON (*.json)")
        if path:
            self._google_login(Path(path))

    def _install_obs(self) -> None:
        if obs.is_running():
            QMessageBox.information(self, "OBS", "OBS を閉じてから、もう一度押してください。")
            return
        try:
            encoder, _ = obs.encoder_for(obs.gpu_vendor(obs.gpu_names()))
            obs.install(encoder=encoder)
        except obs.ObsError as e:
            QMessageBox.warning(self, "OBS", str(e))
        self._refresh_pc()

    def _toggle_autostart(self) -> None:
        on = autostart_on()
        if not on and not (token_saved() and self._google is not None):
            QMessageBox.information(self, "自動で動かす", "先に 1（合言葉）と 2（Google のサインイン）を済ませてください。")
            return
        self._set_busy(True)

        def work():
            if on:
                autostart.remove()
            else:
                autostart.install()
                autostart.start_now()

        def then(result, error):
            self._set_busy(False)
            if error is not None:
                QMessageBox.warning(self, "自動で動かす", str(error))
            elif on and serve_running():
                QMessageBox.information(self, "自動で動かす", "オフにしました。いま動いている録画係は、PC を再起動するか、"
                                        "タスク マネージャーで「AEGIS-Recorder」を止めると止まります。")
            self._refresh_autostart()
            QTimer.singleShot(3000, self.refresh_status)

        _run(self._bridge, work, then)

    def _open_logs(self) -> None:
        d = app_home() / "logs"
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _check_update(self) -> None:
        self._set_busy(True)
        self.update_note.setText("確かめています…")

        def then(result, error):
            self._set_busy(False)
            if error is not None:
                self.update_note.setText(str(error))
                return
            if result is None:
                self.update_note.setText(f"最新版です（{__version__}）")
                return
            self.update_note.setText(f"新しい版 {result.version} があります")
            why = update_blocked()
            if why:
                QMessageBox.information(self, "録画係の更新", why)
                return
            if QMessageBox.question(self, "録画係の更新", f"{result.version} にします。{result.notes}\n\n録画係はいったん止まり、"
                                    "入れ終わると自動で動き直します。") == QMessageBox.StandardButton.Yes:
                self._install_update(result)

        _run(self._bridge, lambda: update.check(manifest_url(), current=__version__), then)

    def _install_update(self, r: update.Release) -> None:
        self._set_busy(True)
        self.update_note.setText("落としています…")

        def then(result, error):
            if error is not None:
                self._set_busy(False)
                self.update_note.setText(str(error))
                return
            update.launch_installer(result)
            QApplication.quit()

        _run(self._bridge, lambda: update.download(r, prefix="AEGIS-Recorder-Setup-"), then)


def setup_logging() -> Path:
    d = app_home() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "recorder-app.log"
    from logging.handlers import RotatingFileHandler

    handler = RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return path


def main() -> int:
    setup_logging()
    log.info("AEGIS 録画係 %s の設定画面を開きます (frozen=%s)", __version__, getattr(sys, "frozen", False))
    from ..ui import theme

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("AEGIS 録画係")
    app.setApplicationVersion(__version__)
    theme.apply(app)
    w = RecorderWindow()
    w.show()
    return app.exec()
