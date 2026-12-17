"""録画係（ADR 0228）。録画サーバーで動き続け、中継から指示を受けて撮影を進め、録画を上げる。

- 数秒おきに中継へ聞きに行く（poll）。これが「動いている」印にもなるので、撮影の操作（時間がかかる）は
  別のスレッドで順に進め、聞きに行くのを止めない。
- 撮影は同時に 1 件。指示は prepare / start / stop / finish。進み具合と状態は中継へ返す。
- 準備完了のまま 30 分録画が始まらないとき、利用者の AEGIS が見に来なくなったとき、中継の側で撮影が
  無くなっていたときは、自分で撮影終了まで進めて、次の人が使えるようにする。撮れた録画は消さずに上げる。
- 録画は Google Drive へ上げ、その場所を中継ごしに利用者へ渡す（relay_client.RecorderClient.upload、drive.py）。
- 録画サーバーに残る録画は 3 日で消す。消すのは録画係が撮ったと記録したファイルだけ。Drive の録画も 3 日で消す。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import json
import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from .. import capture
from ..paths import app_home
from ..remote import relay
from .relay_client import RecorderClient

log = logging.getLogger(__name__)

POLL_IDLE = 4.0  # 待機中に中継へ聞きに行く間隔（秒）。中継は 20 秒途絶えると「停止中」と答える
POLL_ACTIVE = 1.5
READY_IDLE_LIMIT = 30 * 60.0  # 準備完了のまま録画が始まらないとき、撮影を終えるまでの長さ
CLIENT_GONE_READY_MS = 15 * 60 * 1000  # 利用者の AEGIS が見に来なくなってから、撮影を終えるまで（録画していないとき）
CLIENT_GONE_RECORDING_MS = 3 * 60 * 60 * 1000  # 同（録画中）。試合の途中で止めないよう、とても長く待つ
RELAY_LOST_LIMIT = 10 * 60.0  # 中継に届かないまま、撮影を終えるまで（録画していないとき）
KEEP_SECONDS = 3 * 24 * 3600.0  # 録画サーバーに録画を残す長さ
SETTLE_STABLE = 2.0  # 録画のファイルの大きさが、これだけ変わらなければ「書き終えた」とみなす（秒）
SETTLE_LIMIT = 60.0
HOUSEKEEPING_EVERY = 30 * 60.0  # 空いているあいだに片付け（Drive の古い録画を消す など）を行う間隔

_ABANDON = "_abandon"


class RecorderLike(Protocol):
    """撮影を 1 件ぶん進めるもの（remote.recorder.Recorder）。"""

    def prepare(self, inviter: str, progress: Callable[[str, str], None], avatars: str = "show") -> capture.Report: ...
    def start(self) -> capture.Report: ...
    def stop(self) -> Path | None: ...
    def finish(self) -> tuple[capture.Report, Path | None]: ...
    def cancel(self) -> None: ...  # 準備の待ち（招待待ちなど）を止める。片付けはしない


def report_failed(report: capture.Report) -> bool:
    """準備・開始の結果が「先へ進めない」か。注意（WARN）だけなら進める。"""
    return report.camera_ok is False or report.test_ok is False or any(lv == capture.NG for lv, _ in report.lines)


class RecordingStore:
    """録画係が撮った録画の覚え書き。3 日過ぎたものを消すために、撮ったファイルだけを記録する。"""

    def __init__(self, path: Path | None = None, now: Callable[[], float] = time.time):
        self.path = path or app_home() / "recorder" / "recordings.json"
        self.now = now
        self._lock = threading.Lock()

    def _load(self) -> list[dict]:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            return [x for x in d if isinstance(x, dict) and "path" in x] if isinstance(d, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, path: Path) -> None:
        with self._lock:
            items = self._load()
            st = path.stat()
            items.append({"path": str(path), "size": st.st_size, "at": self.now()})
            self._save(items)

    def purge(self) -> int:
        """3 日過ぎた録画を消す。大きさが記録と違うファイル（別の録画に置き換わった等）は消さない。"""
        removed = 0
        with self._lock:
            items = self._load()
            keep = []
            for x in items:
                if self.now() - float(x.get("at", 0)) < KEEP_SECONDS:
                    keep.append(x)
                    continue
                p = Path(x["path"])
                try:
                    if p.is_file() and p.stat().st_size == x.get("size"):
                        p.unlink()
                        removed += 1
                except OSError:
                    keep.append(x)  # 掴まれていて消せない。次の機会に消し直す
            if len(keep) != len(items):
                self._save(keep)
        return removed


@dataclass
class _Job:
    command: str
    session_id: str
    args: dict


class Agent:
    def __init__(self, client: RecorderClient, recorder: RecorderLike, store: RecordingStore | None = None, *,
                 clock: Callable[[], float] = time.monotonic, inline: bool = False,
                 housekeeping: Callable[[], object] | None = None):
        self.client = client
        self.recorder = recorder
        self.store = store
        self.clock = clock
        self.inline = inline  # True: 操作と録画の送り出しを、その場で順に行う（テスト用）
        self.housekeeping = housekeeping  # 空いているあいだに、ときどき呼ぶ片付け
        self._kept_at: float | None = None
        self.session_id: str | None = None
        self.state: str | None = None  # relay.PREPARING / READY / RECORDING。撮影が無ければ None
        self._ready_since = 0.0
        self._relay_lost_since: float | None = None
        self._closing = False  # 自分で撮影を終えることにした（同じことを二度頼まない）
        self._cancelled = False  # 準備の途中で「撮影終了」が来たので、準備を止めた
        self._jobs: queue.Queue[_Job] = queue.Queue()
        self._uploads: queue.Queue[tuple[str, str, Path]] = queue.Queue()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    # -------------------------------------------------------------- 中継へ返す
    def _event(self, session_id: str, *, state: str | None = None, lines=(), error: str | None = None) -> None:
        try:
            self.client.event(session_id, state=state, lines=lines, error=error)
        except relay.RelayError as e:
            log.warning("中継へ進み具合を返せませんでした: %s", e)

    def _set(self, state: str | None) -> None:
        self.state = state
        if state == relay.READY:
            self._ready_since = self.clock()
        if state is None:
            self.session_id = None
            self._closing = False
            self._cancelled = False

    # -------------------------------------------------------------- 聞きに行く
    def step(self) -> float:
        """中継へ 1 度聞きに行き、指示を待ち行列へ入れる。次に聞きに行くまでの秒数を返す。"""
        try:
            poll = self.client.poll()
        except relay.RelayError as e:
            now = self.clock()
            if self._relay_lost_since is None:
                self._relay_lost_since = now
                log.warning("中継に届きません: %s", e)
            if (self.session_id and not self._closing and self.state != relay.RECORDING
                    and now - self._relay_lost_since > RELAY_LOST_LIMIT):
                self._close("中継に届かないまま時間が過ぎたので、撮影を終えました。")
            return POLL_IDLE
        if self._relay_lost_since is not None:
            log.info("中継に届くようになりました")
            self._relay_lost_since = None

        for c in poll.commands:
            if c.command == "prepare":
                if self.session_id is not None:
                    log.warning("撮影中に別の準備の指示が来たので、受けません: %s", c.session_id)
                    continue
                self.session_id = c.session_id
                self.state = relay.PREPARING
            elif c.session_id != self.session_id or c.command not in ("start", "stop", "finish"):
                continue
            if c.command == "finish":
                log.info("利用者から撮影終了の指示が来ました（状態: %s）", self.state)
                self._interrupt_prepare()
            self._submit(_Job(c.command, c.session_id, c.args))

        if self.session_id and not self._closing:
            if poll.session_id != self.session_id:
                # 中継の側で撮影が閉じられた（録画係が止まっているあいだに「撮影終了」された等）
                log.info("中継に撮影が無くなっていたので、片付けます")
                self._closing = True
                self._interrupt_prepare()
                self._submit(_Job(_ABANDON, self.session_id, {}))
            elif self.state == relay.READY and self.clock() - self._ready_since > READY_IDLE_LIMIT:
                self._close("準備ができてから 30 分録画が始まらなかったので、撮影を終えました。")
            elif poll.client_idle_ms > (CLIENT_GONE_RECORDING_MS if self.state == relay.RECORDING else CLIENT_GONE_READY_MS):
                self._close("AEGIS からの連絡が途絶えたので、撮影を終えました。録画は残してあります。")
        if self.session_id is None:
            if self.store is not None:
                self.store.purge()
            self._keep_house()
        return POLL_ACTIVE if self.session_id else POLL_IDLE

    def _interrupt_prepare(self) -> None:
        """準備の途中なら、招待待ちなどを止める。準備は「止めた」で終わり、そこで片付けまで済ませる。"""
        if self.state != relay.PREPARING or self._cancelled:
            return
        self._cancelled = True
        try:
            self.recorder.cancel()
        except Exception:  # noqa: BLE001
            log.exception("準備を止められませんでした")

    def _keep_house(self) -> None:
        if self.housekeeping is None or not self._uploads.empty():
            return
        now = self.clock()
        if self._kept_at is not None and now - self._kept_at < HOUSEKEEPING_EVERY:
            return
        self._kept_at = now
        try:
            self.housekeeping()
        except Exception as e:  # noqa: BLE001 片付けの失敗で録画係を止めない
            log.warning("片付けに失敗しました: %s", e)

    def _close(self, why: str) -> None:
        log.info("録画係の判断で撮影を終えます: %s", why)
        self._closing = True
        self._interrupt_prepare()
        self._submit(_Job("finish", self.session_id or "", {"why": why}))

    def _submit(self, job: _Job) -> None:
        if self.inline:
            self._do(job)
        else:
            self._jobs.put(job)

    # -------------------------------------------------------------- 撮影の操作（別スレッド）
    def _do(self, job: _Job) -> None:
        sid = job.session_id
        if sid != self.session_id:
            return  # 待っているあいだに撮影が終わった
        try:
            if job.command == "prepare":
                avatars = "hide" if job.args.get("avatars") == "hide" else "show"
                self._prepare(sid, str(job.args.get("inviter") or ""), avatars)
            elif job.command == "start":
                self._start(sid)
            elif job.command == "stop":
                self._stop_recording(sid)
            elif job.command == "finish":
                self._finish(sid, str(job.args.get("why") or ""))
            elif job.command == _ABANDON:
                self._finish(sid, "", tell=False)
        except Exception as e:  # noqa: BLE001 何が起きても録画係は動き続ける
            log.exception("撮影の操作に失敗しました: %s", job.command)
            self._event(sid, lines=[(capture.NG, f"録画サーバーの中で失敗しました（{e}）")])

    def _prepare(self, sid: str, inviter: str, avatars: str = "show") -> None:
        def progress(level: str, text: str) -> None:
            self._event(sid, lines=[(level, text)])

        try:
            report = self.recorder.prepare(inviter, progress, avatars=avatars)
            lines, failed, error = list(report.lines), report_failed(report), ""
        except Exception as e:  # noqa: BLE001 CaptureError など。文面はそのまま人に見せる
            log.warning("撮影の準備に失敗しました: %s", e)
            lines, failed, error = [(capture.NG, str(e))], True, str(e)
        if not failed:
            self._set(relay.READY)
            self._event(sid, state=relay.READY, lines=lines)
            return
        log.warning("撮影の準備が先へ進めない結果でした。片付けます: %s", [t for lv, t in lines if lv != capture.OK])
        if not error:
            error = next((t for lv, t in lines if lv == capture.NG), "") or next((t for lv, t in lines if lv == capture.WARN), "")
        # 準備できなかったら、開いたものを片付けて空きに戻す
        try:
            self.recorder.finish()
        except Exception:  # noqa: BLE001
            log.exception("準備に失敗したあとの片付けに失敗しました")
        cancelled = self._cancelled
        self._set(None)
        if cancelled:  # 利用者が準備の途中で「撮影終了」した。失敗ではなく、終了として返す
            self._event(sid, state=relay.FINISHED, lines=[(capture.OK, "撮影の準備を止めて、片付けました")])
            return
        self._event(sid, state=relay.FAILED, lines=lines, error=error or "撮影の準備ができませんでした。")

    def _start(self, sid: str) -> None:
        if self.state != relay.READY:
            self._event(sid, lines=[(capture.WARN, "いまは録画を始められません。")])
            return
        report = self.recorder.start()
        if report_failed(report):
            self._event(sid, lines=report.lines)
            return
        self._set(relay.RECORDING)
        self._event(sid, state=relay.RECORDING, lines=report.lines)

    def _stop_recording(self, sid: str) -> None:
        if self.state != relay.RECORDING:
            return
        path = self.recorder.stop()
        self._set(relay.READY)
        lines = [(capture.OK, "録画を止めました。動画を送り出しています")] if path else \
            [(capture.WARN, "録画を止めましたが、録画のファイルが見つかりませんでした")]
        self._send_out(sid, path)
        self._event(sid, state=relay.READY, lines=lines)

    def _finish(self, sid: str, why: str, tell: bool = True) -> None:
        try:
            report, path = self.recorder.finish()
            lines = list(report.lines)
        except Exception as e:  # noqa: BLE001
            log.exception("撮影の片付けに失敗しました")
            lines, path = [(capture.WARN, f"片付けの途中で失敗しました（{e}）")], None
        if why:
            lines.insert(0, (capture.WARN, why))
        self._send_out(sid, path)
        self._set(None)
        if tell:
            self._event(sid, state=relay.FINISHED, lines=lines)

    # -------------------------------------------------------------- 録画を上げる
    def _send_out(self, sid: str, path: Path | None) -> None:
        """録画を中継に登録して、送り出しの待ち行列へ入れる。登録は先に済ませ、利用者に「あと 1 本ある」と見せる。"""
        if path is None:
            return
        self._settle(path)
        try:
            if self.store is not None:
                self.store.add(path)
            rid = self.client.upload_start(sid, path)
        except (relay.RelayError, OSError) as e:
            log.warning("録画を中継に登録できませんでした（録画は残してあります: %s）: %s", path, e)
            self._event(sid, lines=[(capture.NG, f"録画を送り出せませんでした（{e}）。録画サーバーには残っています")])
            return
        if self.inline:
            self._upload(sid, rid, path)
        else:
            self._uploads.put((sid, rid, path))

    def _settle(self, path: Path) -> None:
        """録画のファイルを OBS が書き終えるまで待つ。止めた直後は、まだ大きさが増えていることがある。

        大きさが SETTLE_STABLE 秒のあいだ変わらなければ書き終えたとみなす。長くても SETTLE_LIMIT 秒で進む。
        """
        if self.inline:
            return
        end = self.clock() + SETTLE_LIMIT
        last, since = -1, self.clock()
        while self.clock() < end:
            try:
                size = path.stat().st_size
            except OSError:
                size = -1
            if size != last:
                last, since = size, self.clock()
            elif size > 0 and self.clock() - since >= SETTLE_STABLE:
                return
            time.sleep(0.25)
        log.warning("録画のファイルの大きさが落ち着きませんでした（そのまま進みます）: %s", path)

    def _upload(self, sid: str, rid: str, path: Path) -> None:
        try:
            self.client.upload(sid, rid, path)
            log.info("録画を上げました: %s", path.name)
        except (relay.RelayError, OSError) as e:
            log.warning("録画を上げられませんでした（録画は残してあります: %s）: %s", path, e)
            self._event(sid, lines=[(capture.NG, f"録画を送り出せませんでした（{e}）。録画サーバーには残っています")])

    # -------------------------------------------------------------- 動かし続ける
    def _job_loop(self) -> None:
        while not self._stop.is_set():
            try:
                job = self._jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            self._do(job)

    def _upload_loop(self) -> None:
        while not self._stop.is_set():
            try:
                sid, rid, path = self._uploads.get(timeout=0.5)
            except queue.Empty:
                continue
            self._upload(sid, rid, path)

    def run_forever(self, sleep: Callable[[float], None] = time.sleep) -> None:
        if not self.inline:
            for fn in (self._job_loop, self._upload_loop):
                t = threading.Thread(target=fn, name=f"recorder-{fn.__name__}", daemon=True)
                t.start()
                self._threads.append(t)
        log.info("録画係を始めました")
        while not self._stop.is_set():
            try:
                wait = self.step()
            except Exception:  # noqa: BLE001
                log.exception("中継とのやり取りで失敗しました")
                wait = POLL_IDLE
            sleep(wait)

    def shutdown(self) -> None:
        self._stop.set()
