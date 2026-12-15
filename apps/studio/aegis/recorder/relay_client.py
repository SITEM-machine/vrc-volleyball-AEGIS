"""録画係から中継（Firebase の Realtime Database）へ（ADR 0228、0243）。台ごとの合言葉でサインインする。

- 指示（commands/<自分>）は、つなぎっぱなし（Server-Sent Events）で受け取る。数秒おきに聞きに行かないので、
  待機中の通信は「生きている印」（recorders/<自分>/seen、HEARTBEAT 秒おき）だけになる。
- Agent からは今までどおり poll() を数秒おきに呼ぶが、多くは手元の待ち行列を見るだけで、通信しない。

状態の名前・RelayError・撮影の形は aegis.remote.relay にあり、利用者の AEGIS と共有する。
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..remote import firebase, relay
from ..remote.relay import RelayError, _error
from . import drive as gdrive

log = logging.getLogger(__name__)

PROGRESS_EVERY = 5.0  # 録画を上げている量を中継に知らせる間隔（秒）
SESSION_CHECK_EVERY = 15.0  # 撮影中、撮影が中継に残っているか・利用者が見に来ているかを読む間隔（秒）
STREAM_RETRY = (2.0, 5.0, 15.0, 30.0)  # つなぎっぱなしが切れたとき、つなぎ直すまでの待ち
STREAM_LOST_LIMIT = 60.0  # つなぎっぱなしがこれだけ戻らなければ、中継に届かないとみなす（秒）


@dataclass(frozen=True)
class Command:
    seq: int
    session_id: str
    command: str
    args: dict


@dataclass(frozen=True)
class Poll:
    session_id: str | None  # 中継がいま、この録画係の撮影としているもの
    client_idle_ms: int
    commands: tuple[Command, ...] = ()


class RecorderClient:
    """録画係から中継へ。"""

    def __init__(self, token: str, config: firebase.Config | None = None, opener=None, drive=None, *,
                 clock: Callable[[], float] = time.time, monotonic: Callable[[], float] = time.monotonic,
                 stream: bool = True):
        config = config or firebase.Config.load()
        try:
            self.auth = firebase.Auth(config, token, opener, clock=clock)
            self.db = firebase.Db(config, self.auth, opener, clock=clock)
        except firebase.FirebaseError as e:
            raise _error(e) from e
        self.drive = drive  # gdrive.Drive。録画を上げる先
        self.monotonic = monotonic
        self.use_stream = stream  # False: 指示を poll() のたびに読む（試験用）
        self._commands: queue.Queue[tuple[str, dict]] = queue.Queue()
        self._seen_keys: set[str] = set()
        self._seq = 0
        self._line_ms, self._line_n = 0, 0
        self._started = False
        self._beat_at: float | None = None
        self._session: str | None = None  # 中継で、いまこの録画係が受けている撮影
        self._client_seen = 0
        self._checked_at: float | None = None
        self._stop = threading.Event()
        self._stream_thread: threading.Thread | None = None
        self._stream_ok_at = monotonic()
        self._stream_error = ""

    def _do(self, fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except firebase.FirebaseError as e:
            raise _error(e) from e

    @property
    def rid(self) -> str:
        if not self.auth.uid:
            self._do(self.auth.token)
        return self.auth.uid

    # -------------------------------------------------------------- 始める・止める
    def _start(self) -> None:
        """起きたときに 1 度。前に動いていたときの撮影と指示が残っていれば片付ける（この録画係はもう覚えていない）。"""
        rid = self.rid
        self._beat()
        left = self._do(self.db.get, f"recorders/{rid}/session")
        if isinstance(left, str) and left:
            log.info("前に受けていた撮影 %s が中継に残っていたので、閉じます", left)
            s = self._do(self.db.get, f"sessions/{left}")
            updates: dict = {f"recorders/{rid}/session": None}
            if isinstance(s, dict) and s.get("state") in relay.ACTIVE_STATES:
                ts = firebase.SERVER_TIME
                updates.update({
                    f"sessions/{left}/state": relay.FAILED, f"sessions/{left}/ended": ts, f"sessions/{left}/updated": ts,
                    f"sessions/{left}/error": "録画サーバーが起動し直したため、撮影を終えました。もう一度頼んでください。",
                    f"sessions/{left}/rev": firebase.increment(),
                })
            self._do(self.db.patch, "", updates, silent=True)
        self._do(self.db.delete, f"commands/{rid}")
        self._started = True
        if self.use_stream:
            self._stream_thread = threading.Thread(target=self._stream_loop, name="recorder-stream", daemon=True)
            self._stream_thread.start()

    def close(self) -> None:
        self._stop.set()

    def _beat(self) -> None:
        server_ms = self._do(self.db.put, f"recorders/{self.rid}/seen", firebase.SERVER_TIME)
        if isinstance(server_ms, (int, float)):
            self.db.learn_server_ms(int(server_ms))
        self._beat_at = self.monotonic()

    # -------------------------------------------------------------- 指示を受け取る
    def _take(self, path: str, data) -> None:
        """つなぎっぱなし（または読み直し）で届いた commands/<自分> の変化を、待ち行列へ入れる。"""
        if path in ("", "/"):
            items = data.items() if isinstance(data, dict) else ()
        else:
            items = [(path.strip("/").split("/")[0], data)]
        for key, cmd in items:
            if isinstance(cmd, dict) and key not in self._seen_keys:
                self._seen_keys.add(key)
                self._commands.put((key, cmd))

    def _stream_loop(self) -> None:
        tries = 0
        while not self._stop.is_set():
            try:
                for event, path, data in self.db.stream(f"commands/{self.rid}", stop=self._stop):
                    self._stream_ok_at = self.monotonic()
                    self._stream_error = ""
                    tries = 0
                    if event in ("put", "patch") and data is not None:
                        if event == "patch" and isinstance(data, dict):
                            for k, v in data.items():
                                self._take(f"{path.rstrip('/')}/{k}", v)
                        else:
                            self._take(path, data)
            except firebase.FirebaseError as e:
                self._stream_error = str(e)
                if e.status != 401:  # トークンが切れただけなら、すぐつなぎ直す
                    log.warning("指示の受け取りが切れました: %s", e)
                    self._stop.wait(STREAM_RETRY[min(tries, len(STREAM_RETRY) - 1)])
                    tries += 1
            except Exception as e:  # noqa: BLE001
                self._stream_error = str(e)
                log.exception("指示の受け取りで失敗しました")
                self._stop.wait(STREAM_RETRY[-1])

    def poll(self) -> Poll:
        if not self._started:
            self._start()
        if self.monotonic() - (self._beat_at or -1e9) >= relay.HEARTBEAT:
            self._beat()
        if not self.use_stream:
            self._take("/", self._do(self.db.get, f"commands/{self.rid}"))
        elif self._stream_error and self.monotonic() - self._stream_ok_at > STREAM_LOST_LIMIT:
            raise RelayError(f"中継から指示を受け取れません（{self._stream_error}）")
        cmds: list[Command] = []
        while True:
            try:
                key, c = self._commands.get_nowait()
            except queue.Empty:
                break
            try:
                self._do(self.db.delete, f"commands/{self.rid}/{key}")
            except RelayError as e:
                log.warning("受け取った指示を消せませんでした: %s", e)
            try:
                self._seq += 1
                cmds.append(Command(seq=self._seq, session_id=str(c["session_id"]), command=str(c["command"]),
                                    args=dict(c.get("args") or {})))
            except (KeyError, TypeError, ValueError):
                log.warning("読めない指示を捨てました: %r", c)
        for c in cmds:
            if c.command == "prepare" and self._session is None:
                self._session, self._client_seen, self._checked_at = c.session_id, self.db.now_ms(), self.monotonic()
        if self._session and self.monotonic() - (self._checked_at or -1e9) >= SESSION_CHECK_EVERY:
            self._check_session()
        idle = max(0, self.db.now_ms() - self._client_seen) if self._session else 0
        return Poll(session_id=self._session, client_idle_ms=idle, commands=tuple(cmds))

    def _check_session(self) -> None:
        """中継で撮影が閉じられていないか（録画係が止まっているあいだに利用者が終えた 等）と、利用者が見に来ているかを読む。"""
        self._checked_at = self.monotonic()
        claim = self._do(self.db.get, f"recorders/{self.rid}/session")
        if claim != self._session:
            self._session = None
            return
        seen = self._do(self.db.get, f"sessions/{claim}/client_seen")
        if isinstance(seen, (int, float)):
            self._client_seen = int(seen)

    # -------------------------------------------------------------- 返す
    def event(self, session_id: str, *, state: str | None = None, lines=(), error: str | None = None) -> None:
        ts = firebase.SERVER_TIME
        base = f"sessions/{session_id}"
        updates: dict = {f"{base}/updated": ts, f"{base}/rev": firebase.increment()}
        for lv, t in list(lines)[:20]:
            text = " ".join(str(t).split())[:300]
            if text:
                updates[f"{base}/lines/{self._line_key()}"] = {
                    "level": lv if lv in ("ok", "warn", "ng", "info") else "info", "text": text}
        if state is not None:
            if state not in relay.ACTIVE_STATES and state not in relay.ENDED_STATES:
                raise RelayError("状態の名前が違います")
            updates[f"{base}/state"] = state
            if state in relay.ENDED_STATES:
                updates[f"{base}/ended"] = ts
                if self._session == session_id:
                    updates[f"recorders/{self.rid}/session"] = None
        if error is not None:
            updates[f"{base}/error"] = str(error)[:500]
        self._do(self.db.patch, "", updates, silent=True)
        if state in relay.ENDED_STATES and self._session == session_id:
            self._session = None

    def _line_key(self) -> str:
        """進み具合の行の鍵。同じミリ秒に何行書いても、書いた順に並ぶ（行を書くのはこの録画係だけ）。"""
        ms = max(int(time.time() * 1000), self._line_ms)
        self._line_n = self._line_n + 1 if ms == self._line_ms else 0
        self._line_ms = ms
        return f"l{ms:013d}{self._line_n:06d}"

    def upload_start(self, session_id: str, path: Path) -> str:
        """これから上げる録画を中継に知らせる（利用者に「あと 1 本ある」と見せる）。"""
        rid = firebase.ordered_key("r")
        name = "".join("_" if ch in '\\/:*?"<>|' else ch for ch in path.name)[:120] or "recording.mp4"
        self._recording(session_id, rid, {"name": name, "size": path.stat().st_size, "uploaded": 0, "ready": False,
                                          "file_id": ""})
        return rid

    def _recording(self, session_id: str, rid: str, values: dict) -> None:
        base = f"sessions/{session_id}"
        updates = {f"{base}/recordings/{rid}/{k}": v for k, v in values.items()}
        updates.update({f"{base}/updated": firebase.SERVER_TIME, f"{base}/rev": firebase.increment()})
        self._do(self.db.patch, "", updates, silent=True)

    def upload(self, session_id: str, recording_id: str, path: Path, progress=None, clock=time.monotonic) -> str:
        """録画を Google Drive へ上げ、その場所を中継に知らせる。途中の量も、ときどき知らせる。"""
        if self.drive is None:
            raise RelayError("録画を上げる先（Google Drive）が決まっていません。")
        told = [clock()]

        def step(sent: int, total: int) -> None:
            if progress:
                progress(sent, total)
            if sent < total and clock() - told[0] >= PROGRESS_EVERY:
                told[0] = clock()
                try:
                    self._recording(session_id, recording_id, {"uploaded": sent})
                except RelayError as e:  # 途中の量が伝わらなくても、上げるのは続ける
                    log.warning("上げている量を中継に知らせられませんでした: %s", e)

        try:
            file_id = self.drive.upload(path, progress=step)
        except gdrive.DriveError as e:
            raise RelayError(str(e), status=e.status) from e
        self._recording(session_id, recording_id, {"file_id": file_id, "uploaded": path.stat().st_size, "ready": True})
        return file_id

    # -------------------------------------------------------------- 片付け
    def purge(self) -> int:
        """3 日より前に動きの止まった撮影の記録を消す（どの録画係のものでも）。消した件数を返す。"""
        cutoff = self.db.now_ms() - relay.KEEP_MS
        old = self._do(self.db.get, "sessions", orderBy="updated", endAt=cutoff) or {}
        removed = 0
        for sid in old if isinstance(old, dict) else ():
            try:
                self._do(self.db.delete, f"sessions/{sid}")
                removed += 1
            except RelayError as e:
                log.warning("古い撮影 %s を消せませんでした: %s", sid, e)
        return removed
