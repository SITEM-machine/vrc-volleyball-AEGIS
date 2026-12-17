"""録画サーバーで録画係を動かし続ける入口（ADR 0228）。`python -m aegis.recorder serve`（配布版は `AEGIS-Recorder.exe serve`）。

中継に聞きに行く役（agent.Agent）と、この PC で VRChat・OBS を動かす役（recorder.Recorder）をつなぐ。
- 中継の合言葉（RECORDER_TOKEN）は、環境変数 AEGIS_RECORDER_TOKEN か、%LOCALAPPDATA%/AEGIS/recorder/token.txt から読む。
  リポジトリにも記録（ログ）にも書かない。
- 録画を上げる先は Google Drive（drive.py）。最初に 1 度、設定画面（app.py）か `google-login` でサインインしておく。
- 30 分の時間切れは agent が数える（利用者へ理由を返せるため）。Recorder の見張りは止めておく。
- 記録は %LOCALAPPDATA%/AEGIS/logs/recorder.log。
"""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from .. import capture
from ..paths import app_home
from ..remote import relay
from . import agent
from . import drive as gdrive
from .relay_client import RecorderClient

log = logging.getLogger(__name__)

TOKEN_ENV = "AEGIS_RECORDER_TOKEN"


class ServiceError(Exception):
    """録画係を始められない。文面はそのまま人に見せる。"""


def token_path() -> Path:
    return app_home() / "recorder" / "token.txt"


def read_token(env=None, path: Path | None = None) -> str:
    env = os.environ if env is None else env
    token = (env.get(TOKEN_ENV) or "").strip()
    if token:
        return token
    path = path or token_path()
    try:
        token = path.read_text(encoding="utf-8-sig").strip()
    except OSError:
        token = ""
    if not token:
        raise ServiceError(f"中継の合言葉がありません。録画係の設定画面で入れてください（{path} に 1 行で書くか、環境変数 {TOKEN_ENV} でもよい）。")
    return token


class RecorderForAgent:
    """recorder.Recorder を agent.RecorderLike の形に合わせる。"""

    def __init__(self, rec):
        self.rec = rec

    def prepare(self, inviter: str, progress: Callable[[str, str], None], avatars: str = "show") -> capture.Report:
        return self.rec.prepare(inviter, progress=lambda text: progress(capture.OK, text), avatars=avatars)

    def start(self) -> capture.Report:
        return self.rec.start()

    def stop(self) -> Path | None:
        return self.rec.stop()

    def finish(self) -> tuple[capture.Report, Path | None]:
        """片付ける。録画中だったときに止めて保存された録画だけを返す（stop で返した録画は二度返さない）。"""
        self.rec.last_saved = None
        report = self.rec.finish()
        return report, self.rec.last_saved

    def cancel(self) -> None:
        self.rec.cancel()


def setup_logging(verbose: bool = False) -> Path:
    d = app_home() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "recorder.log"
    handler = RotatingFileHandler(path, maxBytes=2 * 1024 * 1024, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if verbose and sys.stderr is not None:
        root.addHandler(logging.StreamHandler())
    return path


def build(token: str, config=None, rec=None, drive=None) -> agent.Agent:
    from ..remote import firebase
    config = config or firebase.Config.load()
    if not config.ready:
        raise ServiceError("中継（Firebase）の設定がまだありません。この版の録画係は使えません。")
    if drive is None:
        try:
            drive = gdrive.Drive.load()
            drive.purge()  # サインインが生きているかの確かめを兼ねる
        except gdrive.DriveError as e:
            raise ServiceError(str(e)) from e
    if rec is None:
        from . import recorder  # VRChat・OBS を触る部品は、動かすときに読み込む
        recorder.ensure_ffmpeg()
        rec = recorder.Recorder(watchdog=False)
    try:
        client = RecorderClient(token, config, drive=drive)
    except relay.RelayError as e:
        raise ServiceError(str(e)) from e

    def housekeeping() -> None:
        try:
            client.purge()  # 3 日より前の撮影の記録を中継から消す
        except relay.RelayError as e:
            logging.getLogger(__name__).warning("中継の古い撮影を消せませんでした: %s", e)
        drive.purge()
    return agent.Agent(client, RecorderForAgent(rec), agent.RecordingStore(), housekeeping=housekeeping)


def google_login(client_json: str | None = None) -> int:
    """録画用の Google アカウントに、ブラウザでサインインしてもらう（最初に 1 度）。JSON が無ければ同梱のクライアントを使う。"""
    try:
        path = gdrive.login(Path(client_json) if client_json else None)
        email, usage, limit = gdrive.Drive.load(path).whoami()
    except gdrive.DriveError as e:
        print(f"サインインできませんでした: {e}")
        return 1
    gb = 1024 ** 3
    print(f"サインインできました（{email}、{usage / gb:.1f} GB / {limit / gb:.0f} GB 使用中）。保存先: {path}")
    return 0


def serve(verbose: bool = False, tries: int = 3, sleep=None) -> int:
    import time

    from .autostart import ALREADY_RUNNING, single_instance
    sleep = sleep or time.sleep
    for i in range(tries):
        # 設定画面が「動いているか」を確かめるとき、鍵を一瞬だけ取る。そこに重なっても始められるよう、少し待って取り直す
        with single_instance() as only:
            if only:
                return _serve(verbose)
        if i + 1 < tries:
            sleep(1.0)
    print("録画係はこの PC でもう動いています（自動起動か、別の窓）。2 つ目は始めません。")
    return ALREADY_RUNNING


def _serve(verbose: bool) -> int:
    path = setup_logging(verbose)
    try:
        a = build(read_token())
    except ServiceError as e:
        log.error("録画係を始められません: %s", e)
        print(f"録画係を始められません: {e}")
        return 1
    print(f"録画係を始めました（記録: {path}）。止めるときは Ctrl+C。")
    try:
        a.run_forever()
    except KeyboardInterrupt:
        a.shutdown()
        if a.session_id is not None:
            print("撮影の途中だったので、片付けています…")
            sid = a.session_id
            try:
                report, saved = a.recorder.finish()
                lines = [(capture.WARN, "録画サーバーを止めたので、撮影を終えました。")] + list(report.lines)
                if saved is not None:
                    lines.append((capture.WARN, f"止めたときの録画は録画サーバーに残っています（{saved.name}）"))
                a.client.event(sid, state=relay.FINISHED, lines=lines)
            except Exception as e:  # noqa: BLE001
                log.exception("止めるときの片付けに失敗しました")
                print(f"片付けの途中で失敗しました: {e}")
        print("録画係を止めました。")
    return 0
