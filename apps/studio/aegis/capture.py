"""撮影をアプリから一括で操作する（ADR 0206）。

- prepare(): OBS を AEGIS の設定で開き（WebSocket を有効にして）、VRChat のカメラを
  ストリームにして Spout を ON、カメラドリーに同梱のパスを読み込んで再生する。
  最後に数秒のテスト録画を撮って、映りを録画チェック（recording_check）で診断し、テストの録画は消す
  （消すのは OBS がテスト撮影で返したファイルだけ。消せなかったら後で消し直す。test_recordings、ADR 0225）。
- start(): VRChat のドリーを再生してから、OBS の録画を始める（ドリーが動く前のコマを撮らない）。
- stop(): OBS の録画を止める。start() と何度でも繰り返せる。
- finish(): 録画を止め、ドリーとカメラを閉じ、OBS を終える。

VRChat の中でアプリからできないこと（カメラを最初に開く、OSC を有効にする、ストリーミングを
「複数」にする）は人が行う。VRChat の OSC にその操作が無いため。

画面（Qt）には依存しない。どれも時間がかかるので、画面からは別のスレッドで呼ぶ。
"""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import obs, obs_ws, osc, recording_check, test_recordings, vrchat

log = logging.getLogger(__name__)

OK, WARN, NG = "ok", "warn", "ng"
OBS_START_TIMEOUT = 45.0
# 初めて WebSocket を開いた OBS には、Windows が「ネットワークへのアクセスを許可しますか」と聞くことがある。
# 人が答えるまでつながらないことがあるので、そのときは長めに待つ
OBS_FIRST_START_TIMEOUT = 120.0
OBS_RECONNECT_TIMEOUT = 20.0
# ドリーを再生してから、Spout の映像が OBS に届くまで少し待ってから録画を始める
DOLLY_SETTLE = 1.0
OBS_EXIT_TIMEOUT = 20.0
# 準備の最後のテスト撮影。ドリーを再生してから Spout の映像が OBS に届くまで待ち、数秒だけ撮る
TEST_SPOUT_WAIT = 2.0
TEST_SECONDS = 4.0
# 止めたあと、OBS がファイルを書き終えるまで待つ
TEST_FILE_TIMEOUT = 10.0
# 診断のあと、テストの録画を消し直す回数と間隔（OBS がしばらくファイルを掴んでいることがある）
TEST_REMOVE_TRIES = 20
TEST_REMOVE_WAIT = 0.5
# VRChat はモードを変えた直後の指示を落とすことがあるので、少し待ってから次を送る
MODE_SETTLE = 0.6
STEP_GAP = 0.3
# カメラを閉じる指示。値の形を変えて順に送り、閉じた返事（/usercamera/Mode 0）を待つ
CLOSE_ARGS = ((True,), (1,), ())
CLOSE_WAIT = 1.0


class CaptureError(Exception):
    """先へ進めない。文面はそのまま人に見せる。"""


class ObsNeedsRestart(CaptureError):
    """OBS は開いているが WebSocket が使えない。閉じて開き直せば使えるようになる。"""


class ObsNotReady(CaptureError):
    """OBS は開いたが、待ってもつながらない。Windows の許可の確認が出ていることが多い。もう一度押せば続きから進む。"""


FIREWALL_HINT = ("Windows の「ネットワークへのアクセスを許可しますか」（Windows セキュリティの警告）が出ていたら、"
                 "「許可」を押してください。OBS の画面や、タスクバーの裏に隠れていることもあります。")


@dataclass
class Report:
    """一括操作の結果。lines は (OK/WARN/NG, 文) の並びで、そのまま画面に出す。"""
    lines: list[tuple[str, str]] = field(default_factory=list)
    # VRChat のカメラが動いたか。True: 返事があった / False: 返事が無い・VRChat が開いていない /
    # None: 確かめていない・確かめられない（返事を聞くポート 9001 を他のアプリが使っている）
    camera_ok: bool | None = None
    # 準備の最後のテスト撮影の結果。True: 正しく映った / False: 映りに問題・撮れなかった / None: 撮っていない
    test_ok: bool | None = None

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
    # tasklist は動いていないとき「情報: …」を Windows の文字コード（cp932）で返す。UTF-8 モードの Python
    # （test_launch や、Windows の「UTF-8 を使う」設定）だと読めずに stdout が None になり、状態を読めなくなる。
    # 見たいのは英字のプロセス名だけなので、読めない字は置き換えて読む（obs.is_running も同じ）
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq VRChat.exe", "/NH", "/FO", "CSV"],
        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    return "vrchat.exe" in out.lower()


# ドリーは最後のキーフレームまで再生すると止まり、止まると Spout の映像（VRCSender1・2）も OBS に届かなくなる。
# 同梱のパスは止まった 2 点（各 2 秒）で約 7 秒で終わるので、試合の長さより十分長く再生し続けるよう、
# 読み込ませるときに各点の長さを延ばす（位置は動かない点なので、長くしても映り方は変わらない）
DOLLY_HOLD_S = 4 * 3600.0


def dolly_json(src: Path | None = None) -> str:
    """/dolly/Import に渡す、同梱のパスの中身（空白を詰めた json）。試合のあいだ止まらない長さにする。"""
    points = vrchat.load_paths((src or vrchat.source_dir()) / vrchat.PATH_FILE)
    for p in points:
        p["Duration"] = DOLLY_HOLD_S
    return json.dumps(points, ensure_ascii=False, separators=(",", ":"))


class Session:
    """OBS と VRChat への操作をまとめる。どのメソッドも同時には 1 つだけ走る。"""

    def __init__(self, client: osc.Client | None = None, sleep=time.sleep, check=None):
        self.osc = client or osc.Client()
        self.sleep = sleep
        self.check = check or recording_check.check  # テスト録画の診断（テストでは差し替える）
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

    def _wait_obs(self, timeout: float) -> bool:
        """WebSocket につながるまで待つ。つながれば True。"""
        end = time.monotonic() + timeout
        while True:
            try:
                self._connect(timeout=2.0)
                return True
            except obs_ws.WsError as e:
                self._drop()
                if "パスワード" in str(e):
                    raise CaptureError(str(e)) from e
                if time.monotonic() >= end:
                    return False
                self.sleep(1.0)

    def _open_obs(self, report: Report, restart: bool) -> None:
        exe = obs.find_obs()
        if exe is None:
            raise CaptureError("OBS Studio が入っていません。「撮影の準備」から入れてください。")
        if not obs.is_installed():
            raise CaptureError("AEGIS の録画設定が OBS に入っていません。「撮影の準備」から入れてください。")

        if obs.is_running():
            # 前に開いた OBS が Windows の許可待ちのこともあるので、設定が有効ならしばらく待つ
            wait = OBS_RECONNECT_TIMEOUT if obs.websocket().enabled else 0.0
            if not self._wait_obs(wait):
                if not restart:
                    raise ObsNeedsRestart(
                        "OBS が開いていますが、アプリから操作できません。\n"
                        "・OBS が、アプリから操作できる設定（WebSocket）になる前に開かれていた\n"
                        f"・{FIREWALL_HINT}\n\n"
                        "許可の確認が出ていたら「許可」を押してから、「いいえ」を選んでもう一度押してください。"
                        "確認が出ていなければ、OBS を閉じて開き直すと使えるようになります。")
                self._quit_obs()
        if not obs.is_running():
            # 前の版で入れた録画設定（「基本」モード）は、VR の映像送りと圧縮装置を取り合うので軽い設定に入れ直す（ADR 0227）
            try:
                if obs.upgrade():
                    report.add(OK, "OBS の録画設定を、VR に負担の少ない形に更新しました")
            except obs.ObsError as e:
                log.warning("OBS の録画設定を更新できませんでした: %s", e)
            first = obs.enable_websocket()
            obs.launch(exe)
            if not self._wait_obs(OBS_FIRST_START_TIMEOUT if first else OBS_START_TIMEOUT):
                raise ObsNotReady(
                    "OBS は開きましたが、アプリからつながりませんでした。\n\n"
                    f"{FIREWALL_HINT}\n\n"
                    "許可したら、もう一度「録画できる状態にする」を押してください（OBS は開いたままで大丈夫です）。")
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
        while obs.is_running():
            if time.monotonic() >= end:
                return False
            self.sleep(0.5)
        return True

    # -------------------------------------------------------------- VRChat
    def _start_camera(self, report: Report) -> None:
        if not vrchat_running():
            report.camera_ok = False
            report.add(WARN, "VRChat が開いていないので、カメラは動かしていません。"
                             "VRChat でカメラを開いてから、もう一度押してください")
            return
        try:
            path = dolly_json()
        except vrchat.VrchatError as e:
            report.camera_ok = False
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
                report.camera_ok = True
                report.add(OK, "VRChat のカメラをストリームにし、Spout を ON にして、2 視点のパスで再生しました")
            elif heard.available:
                report.camera_ok = False
                report.add(WARN, "VRChat から返事がありませんでした。VRChat で OSC が有効か、"
                                 "カメラを開いているかを確かめて、もう一度押してください")
            else:
                report.add(WARN, "VRChat のカメラに指示を送りました（返事を聞くポート 9001 を他のアプリが使っているため、"
                                 "動いたかは確かめられません）。VRChat の画面で確かめてください")

    def _stop_camera(self, report: Report) -> None:
        """ドリーを止め、Spout を切り、カメラを閉じる。閉じたかは 9001 に返る /usercamera/Mode 0 で確かめる。

        VRChat は /usercamera/Close の値の形を公開していないので、届かなかったときは形を変えて送り直し、
        それでも閉じなければ /usercamera/Mode 0（オフ）も送る。閉じられなかったときは「閉じました」と言わず、
        人に VRChat で閉じてもらう。
        """
        send = self.osc.send
        with osc.Listener() as heard:
            send("/dolly/Play", False)
            self.sleep(STEP_GAP)
            send("/usercamera/Streaming", False)
            self.sleep(STEP_GAP)
            closed = False
            for args in CLOSE_ARGS:
                send("/usercamera/Close", *args)
                if heard.wait_for("/usercamera/Mode", osc.MODE_OFF, timeout=CLOSE_WAIT) is not None:
                    closed = True
                    break
            if not closed:
                send("/usercamera/Mode", osc.MODE_OFF)
                closed = heard.wait_for("/usercamera/Mode", osc.MODE_OFF, timeout=CLOSE_WAIT) is not None
        if closed:
            report.add(OK, "VRChat のドリーを止め、カメラを閉じました")
        elif heard.available:
            report.add(WARN, "VRChat のカメラが閉じたか確かめられませんでした。VRChat でカメラが残っていたら、"
                             "手で閉じてください（カメラのメニューを閉じていると、アプリから閉じられません）")
        else:
            report.add(WARN, "VRChat のドリーとカメラに閉じる指示を送りました（返事を聞くポート 9001 を他のアプリが"
                             "使っているため、閉じたかは確かめられません）。VRChat の画面で確かめてください")

    # -------------------------------------------------------------- 外から呼ぶ
    def prepare(self, restart_obs: bool = False) -> Report:
        """撮影の準備を一括で行う。あとは start() を呼べば録画が始まる。"""
        with self._lock:
            report = Report()
            self._open_obs(report, restart_obs)
            self._start_camera(report)
            self._test_recording(report)
            return report

    def _test_recording(self, report: Report) -> None:
        """数秒のテスト録画を撮り、映りを診断して report に足す。テストの録画は消す。

        VRChat のカメラが動いていないとき（返事が無い・開いていない）は、黒い録画を診断しても
        直し方が重なるだけなので撮らない。録画中（OBS 側で録画を始めていた）も撮らない。
        """
        if report.camera_ok is False:
            report.add(WARN, "VRChat のカメラが動いていないので、テスト撮影はしていません")
            return
        try:
            if self._call("GetRecordStatus").get("outputActive"):
                return
            self.sleep(TEST_SPOUT_WAIT)
            self._call("StartRecord")
            self.sleep(TEST_SECONDS)
            out = self._call("StopRecord").get("outputPath")
        except obs_ws.WsError as e:
            report.test_ok = False
            report.add(NG, f"テスト撮影ができませんでした（{e}）。OBS の画面を確かめて、もう一度押してください")
            return
        path = Path(out) if out else None
        if path is not None:
            test_recordings.remember(path)  # 書き終える前に覚える（このあと何があっても、後で消せるように）
        if path is None or not self._wait_file(path):
            if path is not None:
                self._remove_tests()
            report.test_ok = False
            report.add(NG, "テスト撮影のファイルが見つかりませんでした。OBS の録画の保存先を確かめてください")
            return
        test_recordings.fingerprint(path)
        try:
            findings = self.check(path)
        finally:
            self._remove_tests()  # 「最新の録画」に出ないよう、テストの録画は残さない
        report.test_ok = recording_check.passed(findings)
        bad = [f for f in findings if f.level != recording_check.OK]
        if not bad:
            report.add(OK, "テスト撮影: 見下ろし・横とも正しく映っています")
        for f in bad:
            report.add(NG if f.level == recording_check.NG else WARN, f"テスト撮影: {f.title}。{f.fix}")

    def _wait_file(self, path: Path) -> bool:
        """OBS が録画を書き終える（大きさが変わらなくなる）まで待つ。"""
        end, last = time.monotonic() + TEST_FILE_TIMEOUT, -1
        while time.monotonic() < end:
            size = path.stat().st_size if path.is_file() else -1
            if size > 0 and size == last:
                return True
            last = size
            self.sleep(0.5)
        return path.is_file()

    def _remove_tests(self, tries: int | None = None) -> None:
        """覚えているテスト録画を消す。消せなかったものは覚えたままにして、次の機会に消し直す。"""
        test_recordings.sweep(TEST_REMOVE_TRIES if tries is None else tries, TEST_REMOVE_WAIT, self.sleep)

    def status(self) -> Status:
        """OBS の状態。画面が開いているあいだ数秒ごとに呼ぶので、軽くする。

        つながっていれば WebSocket で聞くだけにする（録画中はこれだけで、tasklist を起動しない）。
        つながっていないときは、先に OBS が開いているかをプロセスの一覧で確かめる。Windows では閉じた
        ポートへの接続が断られるまで約 2 秒かかるので、OBS が閉じているときは接続を試さない。
        """
        with self._lock:
            if self._ws is not None:
                try:
                    r = self._call("GetRecordStatus")
                    return Status(True, True, bool(r.get("outputActive")), int(r.get("outputDuration") or 0))
                except obs_ws.WsError:
                    pass
            if not obs.is_running():
                self._drop()
                return Status(False, False, False)
            try:
                r = self._call("GetRecordStatus")
            except obs_ws.WsError:
                return Status(True, False, False)
            return Status(True, True, bool(r.get("outputActive")), int(r.get("outputDuration") or 0))

    def _play_dolly(self, report: Report) -> None:
        """ドリーを頭から再生する。録画の前に呼ぶ。"""
        if not vrchat_running():
            report.camera_ok = False
            report.add(WARN, "VRChat が開いていないので、ドリーは再生していません")
            return
        with osc.Listener() as heard:
            self.osc.send("/dolly/Play", False)  # 再生中・止まった後のどちらでも、頭から再生し直す
            self.sleep(STEP_GAP)
            self.osc.send("/dolly/Play", True)
            playing = heard.wait_for("/dolly/Play", True, timeout=3.0)
        if playing is not None:
            report.camera_ok = True
            report.add(OK, "VRChat のドリーを再生しました")
        elif heard.available:
            report.camera_ok = False
            report.add(WARN, "VRChat のドリーから返事がありませんでした。VRChat でカメラが開いているか確かめてください")
        else:
            report.add(WARN, "VRChat のドリーに再生を送りました（動いたかは確かめられません）")
        self.sleep(DOLLY_SETTLE)

    def start(self) -> Report:
        """VRChat のドリーを再生してから、OBS の録画を始める。"""
        with self._lock:
            report = Report()
            try:
                if self._call("GetRecordStatus").get("outputActive"):
                    report.add(OK, "もう録画しています")
                    return report
            except obs_ws.WsError as e:
                raise CaptureError(f"録画を始められませんでした。\n{e}") from e
            self._remove_tests(1)  # 前に消せなかったテスト録画があれば、ここで消し直す
            self._play_dolly(report)
            try:
                self._call("StartRecord")
            except obs_ws.WsError as e:
                raise CaptureError(f"録画を始められませんでした。\n{e}") from e
            report.add(OK, "OBS の録画を始めました")
            return report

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
                self._stop_camera(report)
            if obs.is_running():
                if self._quit_obs():
                    report.add(OK, "OBS を終了しました")
                else:
                    report.add(WARN, "OBS が終わりませんでした。OBS の画面に確認が出ていないか見てください")
            self._drop()
            self._remove_tests(1)  # OBS を閉じればファイルを放すので、消せなかったテスト録画もここで消える
            return report, saved
