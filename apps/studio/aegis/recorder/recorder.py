"""録画係の仕事を 1 件ぶん進める。

    rec = Recorder()
    rec.prepare("はっきん", progress=print)   # 招待を待つ → 入室 → カメラ → 撮影の準備
    rec.start()                               # 録画を始める
    path = rec.stop()                          # 録画を止め、保存したファイルを返す（start と何度でも繰り返せる）
    rec.finish()                               # OBS とカメラを片付け、VRChat を終了する

prepare の中身:
1. 頼んだ人（inviter、VRChat の表示名）からの招待を待つ。ほかの人の招待・古い招待（VRChat を起動し直すと
   もう一度ログに出る）は受けない。VRChat が動いていなければ、招待を受けるために先に起動する
2. VRChat を終了し、招待の行き先を指定して起動し直す（動いている VRChat に行き先のリンクを渡すと
   2 つ目の VRChat が立ち上がり、OSC が使えなくなるため）
3. ログで入室を待つ → camera_open でカメラを開く → capture.Session.prepare（OBS・Spout・ドリー・テスト撮影）

状態は 待機 → 準備中 → 準備完了 ⇄ 録画中 → （finish で）待機。準備完了のまま READY_LIMIT（30 分）
録画が始まらなければ、頼んだ人がいなくなったとみなして自分で finish する。
prepare の途中で finish（または cancel）を呼ぶと、待っているところで止めてから片付ける。

画面（Qt）には依存しない。どれも時間がかかるので、上位からは別のスレッドで呼ぶ。
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import capture
from ..capture import OK, WARN, Report
from ..paths import bundle_dir
from ..remote import relay
from . import camera_open, vrc_avatars, vrc_launch, vrc_log, vrc_status

log = logging.getLogger(__name__)

IDLE, PREPARING, READY, RECORDING = "待機", "準備中", "準備完了", "録画中"

INVITE_TIMEOUT = 600.0
# 準備を頼まれる少し前に送られた招待も受ける（頼む操作と招待の順は前後しうる）
INVITE_GRACE = 120.0
READY_LIMIT = 30 * 60.0
JOIN_SETTLE = 3.0      # 入室の直後はメニューの読み込みが続くので、少し待ってからカメラを開く
WATCH_INTERVAL = 10.0
POLL = 1.0
LOGIN_WAIT = 90.0     # VRChat を起動してからログインを見るまで、長くてもここまで待って招待の案内を出す


class RecorderError(Exception):
    """先へ進めない。文面はそのまま人に見せる。"""


class Cancelled(RecorderError):
    """prepare の途中で止められた。"""


# ------------------------------------------------------------------ 純粋な処理

def same_name(a: str, b: str) -> bool:
    """VRChat の表示名が同じか。全角・半角と大文字・小文字、前後の空白の違いは同じとみなす。"""
    def norm(s: str) -> str:
        return unicodedata.normalize("NFKC", s).strip().casefold()
    return bool(a.strip()) and norm(a) == norm(b)


def is_invite_from(e: vrc_log.Event, inviter: str, since: datetime) -> bool:
    """e が、inviter から since 以降に送られた、行き先付きの招待か。"""
    return (isinstance(e, vrc_log.Notification) and e.kind == "invite" and e.location is not None
            and same_name(e.sender_name, inviter)
            and e.created_at is not None and e.created_at >= since)


def ensure_ffmpeg(env=None, which=shutil.which, installs: list[Path] | None = None) -> None:
    """撮影の準備（テスト撮影の診断）が使う ffmpeg / ffprobe を、リポジトリから動かすときにも見つかるようにする。

    探し方は detect._tool と同じ（環境変数 → 配布版の同梱物 → PATH）。配布版ならそのまま見つかる。
    リポジトリから動かしていて、環境変数にも PATH にも無ければ、この PC に入っている配布版 AEGIS の
    同梱物を AEGIS_FFMPEG / AEGIS_FFPROBE に入れる。
    """
    env = os.environ if env is None else env
    if bundle_dir() is not None:
        return
    if installs is None:
        installs = [Path(env.get("LOCALAPPDATA", "")) / "Programs" / "AEGIS",
                    Path(env.get("ProgramFiles", r"C:\Program Files")) / "AEGIS"]
    for var, name in (("AEGIS_FFMPEG", "ffmpeg"), ("AEGIS_FFPROBE", "ffprobe")):
        if env.get(var) or which(name):
            continue
        for root in installs:
            exe = root / "_internal" / "ffmpeg" / f"{name}.exe"
            if exe.is_file():
                env[var] = str(exe)
                break


# ------------------------------------------------------------------ 録画係

class Recorder:
    """録画係の 1 件の仕事。どの操作も同時には 1 つだけ走る（finish と cancel は prepare の途中でも呼べる）。

    session（capture.Session）、game（VRChat の起動・終了。既定は vrc_launch）、camera（カメラを開く関数）、
    status（VRChat のステータスの色を変える関数）、tail（vrc_log.Tail を作る関数）、時計（clock は経過時間、now は UTC の今）はテストで差し替える。
    """

    def __init__(self, session: capture.Session | None = None, game=vrc_launch, camera=camera_open.open_camera,
                 tail=vrc_log.Tail, clock=time.monotonic, now=None, sleep=time.sleep,
                 ready_limit: float = READY_LIMIT, invite_timeout: float = INVITE_TIMEOUT, watchdog: bool = True,
                 world: str = vrc_launch.VOLLEYBALL_WORLD, status=vrc_status.set_status, avatars=vrc_avatars.apply):
        self.session = session or capture.Session()
        self.game = game
        self.camera = camera
        self.tail = tail
        self.clock = clock
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.sleep = sleep
        self.ready_limit = ready_limit
        self.invite_timeout = invite_timeout
        self.world = world  # 撮れるワールド。ほかのワールドからの招待は、コートが無く撮れないので受けない
        self.status = status
        self.avatars = avatars  # ほかの人のアバターを表示するか（vrc_avatars.apply）。起動の直前に切り替える
        self.last_saved: Path | None = None
        self._busy_shown = False  # ステータスをオレンジにしたまま（撮影を終えるときに緑へ戻す）
        self._state = IDLE
        self._ready_since = 0.0
        self._progress = lambda _text: None
        self._lock = threading.Lock()     # 状態を読み書きする短いあいだ
        self._work = threading.Lock()     # prepare / start / stop / finish の全体
        self._cancel = threading.Event()
        self._closed = threading.Event()
        if watchdog:
            threading.Thread(target=self._watch, name="recorder-watchdog", daemon=True).start()

    # -------------------------------------------------------------- 状態
    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    def _set(self, state: str) -> None:
        with self._lock:
            self._state = state
            if state == READY:
                self._ready_since = self.clock()
        log.info("録画係: %s", state)

    def _say(self, text: str) -> None:
        log.info("録画係: %s", text)
        try:
            self._progress(text)
        except Exception:  # noqa: BLE001  知らせる先の不具合で仕事を止めない
            log.exception("進み具合を知らせられませんでした")

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Cancelled("準備を止めました。")

    # -------------------------------------------------------------- 準備
    def prepare(self, inviter: str | None, progress=None, location: str | None = None,
                avatars: str = vrc_avatars.SHOW) -> Report:
        """招待を待って入室し、録画できる状態にする。location を渡すと招待を待たずにそこへ入る（試験用）。

        avatars が vrc_avatars.HIDE なら、ほかの人のアバターを非表示（ロボットの見た目）にして入る。

        結果の Report に NG が含まれていても状態は「準備完了」になる（撮るかどうかは上位が決める）。
        途中で先へ進めなければ RecorderError（など文面をそのまま見せられる例外）で、状態は「待機」に戻る。
        """
        if location is None and not (inviter or "").strip():
            raise RecorderError("招待を送ってくれる人の VRChat の表示名がありません。")
        if not self._work.acquire(blocking=False):
            raise RecorderError(f"いまは準備を始められません（{self.state}）。")
        try:
            with self._lock:
                if self._state != IDLE:
                    raise RecorderError(f"いまは準備を始められません（{self._state}）。")
                self._state = PREPARING
            self._progress = progress or (lambda _text: None)
            try:
                report = self._prepare(inviter, location, avatars)
            except BaseException:
                self._set(IDLE)
                raise
        finally:
            self._cancel.clear()  # 止められていたら、ここで次の仕事のために戻す
            self._work.release()
        self._set(READY)
        self._say("録画の準備ができました")
        return report

    def _prepare(self, inviter: str | None, location: str | None, avatars: str = vrc_avatars.SHOW) -> Report:
        report = Report()
        ensure_ffmpeg()
        if location is None:
            invite = self._wait_invite(inviter or "")
            location = invite.location
            report.add(OK, f"{invite.sender_name} さんの招待を受けました（{invite.world_name or '行き先'}）")
        assert location is not None
        if self.game.running():
            self._show_busy(report)  # 移る前に。色はアカウントに残るので、起動し直しても変わらない
            self._check_cancel()
            self._say("VRChat を終了しています（行き先を指定して起動し直すため）")
            if not self.game.quit():
                raise RecorderError("VRChat が終了しませんでした。VRChat の画面に確認が出ていないか見てください。")
        self._check_cancel()
        self._apply_avatars(avatars, report)  # VRChat が止まっているあいだに（起動時に読まれる）
        tail = self.tail()  # 起動の前に、いまのログの終わりから読み始める
        self._say("VRChat を起動して、招待されたインスタンスへ入っています")
        self.game.launch(location)
        try:
            joined = self.game.wait_joined(tail, location, cancel=self._cancel)
        except vrc_launch.LaunchError as e:
            self._check_cancel()
            raise RecorderError(str(e)) from e
        others = [p.name for p in joined.players if not (joined.me and p.user_id == joined.me.user_id)]
        report.add(OK, f"{joined.world_name or 'インスタンス'} に入りました"
                       + (f"（ほかに {len(others)} 人）" if others else ""))
        self.sleep(JOIN_SETTLE)
        self._check_cancel()
        cam = self.camera(progress=self._say)
        report.lines += cam.lines
        self._check_cancel()
        self._say("OBS を開いて、カメラの Spout とドリーを動かし、テスト撮影をしています")
        prep = self.session.prepare()
        report.lines += prep.lines
        report.camera_ok, report.test_ok = prep.camera_ok, prep.test_ok
        return report

    def _apply_avatars(self, mode: str, report: Report) -> None:
        """ほかの人のアバターを表示するかを切り替える。できなくても撮影は続ける（アバターが見えたまま撮れる）。"""
        res = self.avatars(mode)
        if res.text:
            report.add(OK if res.ok else WARN, res.text)

    def _show_busy(self, report: Report) -> None:
        """撮影に入るしるしに、ステータスをオレンジ（きいてみてね）にする。できなくても撮影は続ける。"""
        self._say("VRChat のステータスをオレンジ（きいてみてね）にしています")
        self._busy_shown = True  # 途中で失敗しても変わっているかもしれないので、終えるときに緑を確かめる
        if self.status(vrc_status.ASK):
            report.add(OK, "VRChat のステータスをオレンジ（きいてみてね）にしました")
        else:
            report.add(WARN, "VRChat のステータスをオレンジにできませんでした（撮影は続けます）")

    def _show_free(self, report: Report) -> None:
        """オレンジにしていたら、VRChat を閉じる前に緑（オンライン）へ戻す。"""
        if not self._busy_shown:
            return
        if self.status(vrc_status.ACTIVE):
            self._busy_shown = False
            report.add(OK, "VRChat のステータスを緑（オンライン）に戻しました")
        else:  # 次の撮影を終えるときにもう一度戻す
            report.add(WARN, "VRChat のステータスを緑に戻せませんでした。録画アカウントの色を確かめてください")

    def _wait_invite(self, inviter: str) -> vrc_log.Notification:
        since = self.now() - timedelta(seconds=INVITE_GRACE)
        waiting_login = not self.game.running()
        if waiting_login:
            # ログインが済むまでは招待が届かないので、「招待して」と言うのはログインを見てからにする
            tail = self.tail()  # 起動の前に、いまのログの終わりから読み始める
            self._say("録画アカウントの VRChat を起動しています（ログインが済むまで、招待は少し待ってください）")
            self.game.launch(None)
            login_by = self.clock() + LOGIN_WAIT
        else:
            tail = self.tail(from_end=False)  # 少し前に届いた招待も拾う（古いものは時刻で外す）
            self._say(f"{inviter} さんからの{relay.INVITE_WAITING}")
        end = self.clock() + self.invite_timeout
        ignored: set[str] = set()
        while True:
            for e in tail.read_events():
                if waiting_login and isinstance(e, vrc_log.Login):
                    waiting_login = False
                    self._say(f"録画アカウントがログインしました。{inviter} さんからの{relay.INVITE_WAITING}")
                if is_invite_from(e, inviter, since):
                    if vrc_log.split_location(e.location or "")[0] == self.world:
                        return e
                    if e.id not in ignored:
                        ignored.add(e.id)
                        self._say(f"{e.sender_name} さんからの招待が来ましたが、行き先が VRC Volleyball ではないので"
                                  f"受けません（{e.world_name or '別のワールド'}）。VRC Volleyball のインスタンスから、"
                                  "もう一度招待してください")
                    continue
                if (isinstance(e, vrc_log.Notification) and e.kind == "invite" and e.id not in ignored
                        and e.created_at is not None and e.created_at >= since):
                    ignored.add(e.id)
                    self._say(f"{e.sender_name} さんからの招待が来ましたが、{inviter} さんではないので受けません")
            if waiting_login and self.clock() >= login_by:  # ログインの行を見逃しても、案内は出す
                waiting_login = False
                self._say(f"{inviter} さんからの{relay.INVITE_WAITING}")
            self._check_cancel()
            if self.clock() >= end:
                raise RecorderError(f"{int(self.invite_timeout // 60)} 分待っても、{inviter} さんからの招待が"
                                    "来ませんでした。VRChat の表示名と、録画係がフレンドになっているかを確かめてください。")
            self.sleep(POLL)

    # -------------------------------------------------------------- 録画
    def start(self) -> Report:
        with self._work:
            if self.state != READY:
                raise RecorderError(f"いまは録画を始められません（{self.state}）。")
            report = self.session.start()
            self._set(RECORDING)
            return report

    def stop(self) -> Path | None:
        """録画を止め、保存したファイルを返す（OBS が教えてくれなければ None）。状態は準備完了に戻る。"""
        with self._work:
            if self.state != RECORDING:
                raise RecorderError(f"録画していません（{self.state}）。")
            path = self.session.stop()
            self.last_saved = path
            self._set(READY)
            return path

    def cancel(self) -> None:
        """prepare の待ちを止める（片付けはしない）。準備中でなければ何もしない。"""
        if self.state == PREPARING:
            self._cancel.set()

    def finish(self) -> Report:
        """録画を止め、OBS とカメラを片付け、VRChat を終了する。どの状態からでも呼べる。"""
        self._cancel.set()  # prepare の途中なら、待っているところで止めてもらう
        with self._work:
            return self._finish()

    def _finish(self) -> Report:
        report, saved = self.session.finish()
        if saved is not None:
            self.last_saved = saved
        if self.game.running():
            self._show_free(report)
            if self.game.quit():
                report.add(OK, "VRChat を終了しました")
            else:
                report.add(WARN, "VRChat が終了しませんでした。VRChat の画面に確認が出ていないか見てください")
        if not self.game.running():  # 非表示にしていたら元に戻す（動いているあいだに書くと、終了時に上書きされる）
            res = self.avatars(vrc_avatars.SHOW)
            if res.text:
                report.add(OK if res.ok else WARN, res.text)
        self._set(IDLE)
        self._cancel.clear()
        return report

    # -------------------------------------------------------------- 時間切れ
    def poll(self) -> bool:
        """準備完了のまま ready_limit を過ぎていたら finish する。した時は True。"""
        if not self._ready_expired():
            return False
        with self._work:
            if not self._ready_expired():  # 待つあいだに録画が始まっていたら何もしない
                return False
            self._say(f"{int(self.ready_limit // 60)} 分たっても録画が始まらなかったので、片付けます")
            self._finish()
            return True

    def _ready_expired(self) -> bool:
        with self._lock:
            return self._state == READY and self.clock() - self._ready_since >= self.ready_limit

    def _watch(self) -> None:
        while not self._closed.wait(WATCH_INTERVAL):
            try:
                self.poll()
            except Exception:  # noqa: BLE001  見張りは止めない
                log.exception("録画係の片付けに失敗しました")

    def close(self) -> None:
        """見張りを止める（片付けはしない）。"""
        self._closed.set()
