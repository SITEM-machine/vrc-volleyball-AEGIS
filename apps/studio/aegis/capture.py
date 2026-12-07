"""撮影をアプリから一括で操作する（ADR 0206）。

- prepare(): OBS を AEGIS の設定で開き（WebSocket を有効にして）、VRChat のカメラを
  ストリームにして Spout を ON、カメラドリーに同梱のパスを読み込んで再生する。
- start() / stop(): OBS の録画を始める・止める。何度でも繰り返せる。
- finish(): 録画を止め、ドリーとカメラを閉じ、OBS を終える。

VRChat の中でアプリからできないこと（カメラを最初に開く、OSC を有効にする、ストリーミングを
「複数」にする）は人が行う。VRChat の OSC にその操作が無いため。

画面（Qt）には依存しない。どれも時間がかかるので、画面からは別のスレッドで呼ぶ。
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import obs, obs_ws, osc, vrchat

OK, WARN, NG = "ok", "warn", "ng"
OBS_START_TIMEOUT = 45.0
OBS_EXIT_TIMEOUT = 20.0
# VRChat はモードを変えた直後の指示を落とすことがあるので、少し待ってから次を送る
MODE_SETTLE = 0.6
STEP_GAP = 0.3


class CaptureError(Exception):
    """先へ進めない。文面はそのまま人に見せる。"""


class ObsNeedsRestart(CaptureError):
    """OBS は開いているが WebSocket が使えない。閉じて開き直せば使えるようになる。"""


@dataclass
class Report:
    """一括操作の結果。lines は (OK/WARN/NG, 文) の並びで、そのまま画面に出す。"""
    lines: list[tuple[str, str]] = field(default_factory=list)

    def add(self, level: str, text: str) -> None:
        self.lines.append((level, text))

    @property
    def ok(self) -> bool:
        return all(level == OK for level, _ in self.lines)


@dataclass(frozen=True)
class Status:
    obs_running: bool
    connected: bool
    recording: bool
    duration_ms: int = 0


def vrchat_running() -> bool:
    if sys.platform != "win32":
        return False
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq VRChat.exe", "/NH", "/FO", "CSV"],
        capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    return "vrchat.exe" in out.lower()


def dolly_json(src: Path | None = None) -> str:
    """/dolly/Import に渡す、同梱のパスの中身（空白を詰めた json）。"""
    points = vrchat.load_paths((src or vrchat.source_dir()) / vrchat.PATH_FILE)
    return json.dumps(points, ensure_ascii=False, separators=(",", ":"))


class Session:
    """OBS と VRChat への操作をまとめる。どのメソッドも同時には 1 つだけ走る。"""

    def __init__(self, client: osc.Client | None = None, sleep=time.sleep):
        self.osc = client or osc.Client()
        self.sleep = sleep
        self._lock = threading.Lock()
        self._ws: obs_ws.Obs | None = None

    # -------------------------------------------------------------- OBS
    def _connect(self, timeout: float = 3.0) -> obs_ws.Obs:
        if self._ws is None:
            s = obs.websocket()
            self._ws = obs_ws.Obs(s.port, s.password, timeout=timeout)
        return self._ws

    def _drop(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except OSError:
                pass
            self._ws = None

    def _call(self, kind: str, data: dict | None = None) -> dict:
        try:
            return self._connect().request(kind, data)
        except obs_ws.WsError:
            self._drop()
            raise

    def _wait_obs(self, timeout: float) -> None:
        end = time.monotonic() + timeout
        last: Exception | None = None
        while time.monotonic() < end:
            try:
                self._connect(timeout=2.0)
                return
            except obs_ws.WsError as e:
                last = e
                self._drop()
                self.sleep(1.0)
        raise CaptureError(f"OBS は開きましたが、操作できる状態になりませんでした。\n{last}")

    def _open_obs(self, report: Report, restart: bool) -> None:
        exe = obs.find_obs()
        if exe is None:
            raise CaptureError("OBS Studio が入っていません。「撮影の準備」から入れてください。")
        if not obs.is_installed():
            raise CaptureError("AEGIS の録画設定が OBS に入っていません。「撮影の準備」から入れてください。")

        if obs.is_running():
            try:
                self._connect()
            except obs_ws.WsError as e:
                self._drop()
                if not restart:
                    raise ObsNeedsRestart(
                        "OBS が開いていますが、アプリから操作できる設定（WebSocket）になっていません。\n"
                        "OBS を閉じて開き直すと使えるようになります。") from e
                self._quit_obs()
        if not obs.is_running():
            obs.enable_websocket()
            obs.launch(exe)
            self._wait_obs(OBS_START_TIMEOUT)
            report.add(OK, "OBS を AEGIS の設定で開きました")
        else:
            report.add(OK, "開いている OBS につなぎました")

        # 別のプロファイルで開いていたら、AEGIS のものに切り替える（録画中は切り替えない）
        if not self._call("GetRecordStatus").get("outputActive"):
            if self._call("GetProfileList").get("currentProfileName") != obs.PROFILE:
                self._call("SetCurrentProfile", {"profileName": obs.PROFILE})
                report.add(OK, "OBS のプロファイルを AEGIS 用に切り替えました")
            if self._call("GetSceneCollectionList").get("currentSceneCollectionName") != obs.COLLECTION:
                self._call("SetCurrentSceneCollection", {"sceneCollectionName": obs.COLLECTION})
                report.add(OK, "OBS のシーンコレクションを AEGIS に切り替えました")

    def _quit_obs(self) -> bool:
        self._drop()
        if not obs.close():
            return not obs.is_running()
        end = time.monotonic() + OBS_EXIT_TIMEOUT
        while time.monotonic() < end:
            if not obs.is_running():
                return True
            self.sleep(0.5)
        return False

    # -------------------------------------------------------------- VRChat
    def _start_camera(self, report: Report) -> None:
        if not vrchat_running():
            report.add(WARN, "VRChat が開いていないので、カメラは動かしていません。"
                             "VRChat でカメラを開いてから、もう一度押してください")
            return
        try:
            path = dolly_json()
        except vrchat.VrchatError as e:
            report.add(NG, str(e))
            return
        send = self.osc.send
        with osc.Listener() as heard:
            send("/dolly/Play", False)  # 再生中はパスを読み込めない
            self.sleep(STEP_GAP)
            send("/usercamera/Mode", osc.MODE_STREAM)
            self.sleep(MODE_SETTLE)
            send("/usercamera/Streaming", True)
            self.sleep(STEP_GAP)
            send("/dolly/Import", path)
            self.sleep(MODE_SETTLE)
            send("/dolly/Play", True)
            playing = heard.wait_for("/dolly/Play", True, timeout=3.0)
            if playing is not None:
                report.add(OK, "VRChat のカメラをストリームにし、Spout を ON にして、2 視点のパスで再生しました")
            elif heard.available:
                report.add(WARN, "VRChat から返事がありませんでした。VRChat で OSC が有効か、"
                                 "カメラを開いているかを確かめて、もう一度押してください")
            else:
                report.add(WARN, "VRChat のカメラに指示を送りました（返事を聞くポート 9001 を他のアプリが使っているため、"
                                 "動いたかは確かめられません）。VRChat の画面で確かめてください")

    def _stop_camera(self) -> None:
        if not vrchat_running():
            return
        send = self.osc.send
        send("/dolly/Play", False)
        self.sleep(STEP_GAP)
        send("/usercamera/Streaming", False)
        self.sleep(STEP_GAP)
        send("/usercamera/Mode", osc.MODE_OFF)
        self.sleep(STEP_GAP)
        send("/usercamera/Close", True)

    # -------------------------------------------------------------- 外から呼ぶ
    def prepare(self, restart_obs: bool = False) -> Report:
        """撮影の準備を一括で行う。あとは start() を呼べば録画が始まる。"""
        with self._lock:
            report = Report()
            self._open_obs(report, restart_obs)
            self._start_camera(report)
            return report

    def status(self) -> Status:
        with self._lock:
            if not obs.is_running():
                self._drop()
                return Status(False, False, False)
            try:
                r = self._call("GetRecordStatus")
            except obs_ws.WsError:
                return Status(True, False, False)
            return Status(True, True, bool(r.get("outputActive")), int(r.get("outputDuration") or 0))

    def start(self) -> None:
        with self._lock:
            try:
                if not self._call("GetRecordStatus").get("outputActive"):
                    self._call("StartRecord")
            except obs_ws.WsError as e:
                raise CaptureError(f"録画を始められませんでした。\n{e}") from e

    def stop(self) -> Path | None:
        """録画を止め、保存されたファイルを返す（OBS が教えてくれなければ None）。"""
        with self._lock:
            try:
                if not self._call("GetRecordStatus").get("outputActive"):
                    return None
                out = self._call("StopRecord").get("outputPath")
            except obs_ws.WsError as e:
                raise CaptureError(f"録画を止められませんでした。\n{e}") from e
            return Path(out) if out else None

    def finish(self) -> tuple[Report, Path | None]:
        """録画を止め、VRChat のドリーとカメラを閉じ、OBS を終える。"""
        with self._lock:
            report, saved = Report(), None
            if obs.is_running():
                try:
                    if self._call("GetRecordStatus").get("outputActive"):
                        out = self._call("StopRecord").get("outputPath")
                        saved = Path(out) if out else None
                        report.add(OK, "録画を止めました")
                except obs_ws.WsError:
                    pass
            if vrchat_running():
                self._stop_camera()
                report.add(OK, "VRChat のドリーを止め、カメラを閉じました")
            if obs.is_running():
                if self._quit_obs():
                    report.add(OK, "OBS を終了しました")
                else:
                    report.add(WARN, "OBS が終わりませんでした。OBS の画面に確認が出ていないか見てください")
            self._drop()
            return report, saved
