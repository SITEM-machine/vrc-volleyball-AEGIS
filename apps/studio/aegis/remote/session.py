"""録画サーバーに頼む撮影（ADR 0228）。利用者の AEGIS の側。

capture.Session（この PC で撮る）と同じ形（prepare / start / stop / finish / status）にしてあり、
撮影の画面はどちらでも同じ手順で動く。違いは、操作が中継ごしに録画サーバーへ届くことと、
録画が後から届くこと。録画は裏で受け取り、受け取れたものが saved に増えていく。

画面（Qt）には依存しない。どれも時間がかかるので、画面からは別のスレッドで呼ぶ。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .. import capture, obs, settings
from . import relay

log = logging.getLogger(__name__)

POLL = 1.5  # 進み具合を見に行く間隔（秒）
PREPARE_TIMEOUT = 12 * 60.0  # 招待を待つ時間を含む
START_TIMEOUT = 60.0
STOP_TIMEOUT = 60.0
FINISH_TIMEOUT = 120.0
MISS_LIMIT = 10  # 中継に続けて届かなくても、ここまでは待って聞き直す（約 30 秒）
BUSY_RETRIES = 3  # 混雑で断られた指示を送り直す回数

# 設定（settings.json）の鍵
KEY_CODE = "recorder_code"
KEY_NAME = "recorder_vrchat_name"
KEY_USE = "recorder_use"
KEY_HIDE_AVATARS = "recorder_hide_avatars"


def saved_code() -> str:
    return str(settings.load().get(KEY_CODE) or "").strip()


def saved_name() -> str:
    return str(settings.load().get(KEY_NAME) or "").strip()


def save_account(code: str, name: str) -> None:
    d = settings.load()
    d[KEY_CODE], d[KEY_NAME] = code.strip(), name.strip()
    settings.save(d)


def hide_avatars() -> bool:
    """録画サーバーに、ほかの人のアバターを非表示（ロボットの見た目）にして撮ってもらうか。既定は表示（ADR 0249）。"""
    return settings.flag(KEY_HIDE_AVATARS, False)


def configured() -> bool:
    return bool(saved_code() and saved_name())


def use_server() -> bool:
    """録画を録画サーバーに頼むか。一度も選んでいなければ頼む（ADR 0233）。中継が無ければ頼めない。"""
    return relay.relay_enabled() and settings.flag(KEY_USE, True)


@dataclass(frozen=True)
class Receiving:
    """受け取りの今。録画サーバーが上げている途中のものも数える。"""
    pending: int  # まだ受け取れていない本数
    name: str = ""  # いま受け取っている録画
    have: int = 0
    size: int = 0
    failed: str = ""  # 受け取れなかったときの文


def _report(lines, **kw) -> capture.Report:
    known = (capture.OK, capture.WARN, capture.NG)
    return capture.Report(lines=[(lv if lv in known else capture.OK, t) for lv, t in lines], **kw)


class PrepareCancelled(capture.CaptureError):
    """利用者が準備の途中でやめた（失敗ではない）。"""


def _passing(e: relay.RelayError) -> bool:
    """少し待てば直る見込みの失敗か（届かなかった・混雑・中継の側の不調）。"""
    return e.status in (0, 429) or e.status >= 500


class RemoteSession:
    def __init__(self, client: relay.UserClient, vrchat_name: str, dest_dir: Path | None = None, *,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 on_progress: Callable[[list[tuple[str, str]]], None] | None = None, background: bool = True):
        self.client = client
        self.vrchat_name = vrchat_name
        self.dest_dir = dest_dir
        self.sleep = sleep
        self.clock = clock
        self.on_progress = on_progress  # 準備の途中の行を画面へ出す（裏のスレッドから呼ばれる）
        self.background = background  # False: 録画の受け取りをその場で行う（テスト用）
        self.session_id: str | None = None
        self.saved: list[Path] = []
        self._view: relay.SessionView | None = None
        self._lock = threading.Lock()
        self._recording_since: float | None = None
        self._got: set[str] = set()  # 受け取りを始めた録画
        self._done: set[str] = set()
        self._now: tuple[str, int, int] | None = None
        self._failed = ""
        self._dl_lock = threading.Lock()
        self._cancel = False  # 準備の途中で「やめる」が押された

    # -------------------------------------------------------------- 中継に聞く
    def _wait(self, until: Callable[[relay.SessionView], bool], timeout: float, what: str) -> relay.SessionView:
        end = self.clock() + timeout
        shown = 0
        misses = 0
        while True:
            try:
                v = self._view = self.client.session(self.session_id)
            except relay.RelayError as e:
                # 回線の一瞬の途切れや混雑では諦めない（録画サーバーの側は進んでいる）
                misses += 1
                if not _passing(e) or misses > MISS_LIMIT or self.clock() >= end:
                    raise capture.CaptureError(str(e)) from e
                self.sleep(POLL * 2)
                continue
            misses = 0
            if self.on_progress and len(v.lines) != shown:
                shown = len(v.lines)
                self.on_progress(list(v.lines))
            if until(v):
                return v
            if v.state == relay.FAILED:
                raise capture.CaptureError(v.error or f"{what}できませんでした。")
            if v.state == relay.FINISHED:  # 待っているあいだに撮影が終わった（準備をやめた等）
                raise PrepareCancelled("撮影の準備をやめました。" if self._cancel else "撮影は終わっています。")
            if not v.recorder_online and self.clock() >= end - timeout + 30:
                raise capture.CaptureError("録画サーバーと連絡が取れなくなりました。少し待ってから、もう一度試してください。")
            if self.clock() >= end:
                raise capture.CaptureError(f"録画サーバーから返事がないまま時間が過ぎました（{what}）。")
            self.sleep(POLL)

    def _relay(self, fn, *args):
        tries = 0
        while True:
            try:
                return fn(*args)
            except relay.RelayError as e:
                # 混雑で断られた（429）ときは中継に届いていないので、送り直してよい
                tries += 1
                if e.status != 429 or tries > BUSY_RETRIES:
                    raise capture.CaptureError(str(e)) from e
                self.sleep(POLL * 2)

    # -------------------------------------------------------------- 外から呼ぶ
    def prepare(self, restart_obs: bool = False) -> capture.Report:
        """録画サーバーに撮影準備を頼み、準備完了まで待つ。主催者が録画アカウントを招待するのを待つので、長くかかる。"""
        with self._lock:
            self._cancel = False
            if self.session_id is None or self._view is None or not self._view.active:
                try:
                    v = self.client.request_session(self.vrchat_name, hide_avatars=hide_avatars())
                except relay.RelayError as e:
                    mine = e.data.get("session_id")
                    if e.status != 409 or not mine:
                        raise capture.CaptureError(str(e)) from e
                    v = self._relay(self.client.session, mine)  # 前に頼んだ撮影が続いている。そこへ戻る
                self.session_id, self._view = v.id, v
                self._recording_since = None
                if self._cancel:  # 頼んでいる最中に「やめる」が押された
                    self._relay(self.client.command, self.session_id, "finish")
            try:
                v = self._wait(lambda s: s.state in (relay.READY, relay.RECORDING), PREPARE_TIMEOUT, "撮影の準備が")
            except relay.RelayError as e:
                raise capture.CaptureError(str(e)) from e
            if v.state == relay.RECORDING and self._recording_since is None:
                self._recording_since = self.clock()
            return _report(v.lines, camera_ok=True, test_ok=True)

    def cancel_prepare(self) -> None:
        """準備の途中でやめる。準備を待っている prepare() は PrepareCancelled で終わる。別のスレッドから呼ぶ。"""
        self._cancel = True
        sid = self.session_id
        if sid is not None:
            self._relay(self.client.command, sid, "finish")

    def start(self) -> capture.Report:
        with self._lock:
            self._need()
            n = len(self._view.lines) if self._view else 0
            self._relay(self.client.command, self.session_id, "start")
            v = self._relay(self._wait, lambda s: s.state == relay.RECORDING, START_TIMEOUT, "録画を開始")
            self._recording_since = self.clock()
            return _report(v.lines[n:] or [(capture.OK, "録画サーバーで録画を始めました")])

    def stop(self) -> Path | None:
        """録画を止める。録画は後から届くので、ここでは None を返す（届いたものは saved に入る）。"""
        with self._lock:
            self._need()
            self._relay(self.client.command, self.session_id, "stop")
            self._relay(self._wait, lambda s: s.state != relay.RECORDING, STOP_TIMEOUT, "録画を停止")
            self._recording_since = None
            self._receive()
            return None

    def finish(self) -> tuple[capture.Report, Path | None]:
        with self._lock:
            if self.session_id is None:
                return capture.Report(), None
            v = self._view
            n = len(v.lines) if v else 0
            if v is None or v.active:
                self._relay(self.client.command, self.session_id, "finish")
                v = self._relay(self._wait, lambda s: not s.active, FINISH_TIMEOUT, "撮影を終了")
            self._recording_since = None
            self._receive()
            return _report(v.lines[n:] or [(capture.OK, "録画サーバーの撮影を終えました")]), None

    def _need(self) -> None:
        if self.session_id is None:
            raise capture.CaptureError("先に、録画サーバーに撮影の準備を頼んでください。")

    def status(self) -> capture.Status:
        """撮影の今を capture.Status の形で返す。見に行くこと自体が「利用者が居る」印になる。"""
        with self._lock:
            if self.session_id is None:
                return capture.Status(False, False, False)
            try:
                v = self._view = self.client.session(self.session_id)
            except relay.RelayError as e:
                if e.status == 404:  # 3 日過ぎて消えた等
                    self.session_id = self._view = None
                    return capture.Status(False, False, False)
                raise
            self._receive()
            recording = v.state == relay.RECORDING
            if recording and self._recording_since is None:
                self._recording_since = self.clock()
            if not recording:
                self._recording_since = None
            ms = int((self.clock() - self._recording_since) * 1000) if recording else 0
            return capture.Status(v.active, v.state in (relay.READY, relay.RECORDING), recording, ms)

    # -------------------------------------------------------------- 録画を受け取る
    def receiving(self) -> Receiving:
        v = self._view
        recs = v.recordings if v else ()
        pending = sum(1 for r in recs if r.id not in self._done)
        now = self._now
        return Receiving(pending, *(now or ("", 0, 0)), failed=self._failed)

    def _dest(self, rec: relay.Recording) -> Path:
        folder = self.dest_dir or obs.record_dir() or obs.default_record_dir()
        p = folder / rec.name
        n = 1
        while p.exists():  # 同じ名前の録画がもうあれば、上書きせず番号を付ける
            n += 1
            p = folder / f"{Path(rec.name).stem} ({n}){Path(rec.name).suffix}"
        return p

    def _receive(self) -> None:
        """上げ終わった録画のうち、まだ受け取っていないものを受け取り始める。"""
        v = self._view
        if v is None:
            return
        todo = [r for r in v.recordings if r.ready and r.id not in self._got]
        if not todo:
            return
        for r in todo:
            self._got.add(r.id)
        sid = v.id
        if self.background:
            threading.Thread(target=self._download, args=(sid, todo), name="recorder-download", daemon=True).start()
        else:
            self._download(sid, todo)

    def _download(self, sid: str, recs: list[relay.Recording]) -> None:
        with self._dl_lock:  # 1 本ずつ順に
            for r in recs:
                try:
                    self._now = (r.name, 0, r.size)
                    dest = self._dest(r)
                    self.client.download(sid, r, dest, progress=lambda have, size, r=r: setattr(self, "_now", (r.name, have, size)))
                    self.saved.append(dest)
                    self._done.add(r.id)
                    self._failed = ""
                    log.info("録画を受け取りました: %s", dest)
                except (relay.RelayError, OSError) as e:
                    log.warning("録画を受け取れませんでした: %s", e)
                    self._failed = str(e)
                    self._got.discard(r.id)  # 次に見に行ったとき、もう一度受け取る
                finally:
                    self._now = None
