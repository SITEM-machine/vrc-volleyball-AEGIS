"""録画サーバーへの中継とのやり取り（ADR 0228、0243）。

中継は Firebase の Realtime Database（firebase.py）。サーバーのプログラムは無く、利用者の AEGIS と録画係が
データベースを直に読み書きする。誰が何を書けるかは、データベースの決まり（services/recorder-firebase）で守る。
利用者の AEGIS は利用コードで、録画係は台ごとの合言葉でサインインする。録画そのものは中継を通さず、
Google Drive（gdrive.py）で受け渡し、中継にはその場所だけを知らせる。

データベースの形:
  recorders/<録画係>        seen（最後に生きていた時刻）・session（いま受けている撮影）
  sessions/<撮影>           owner・recorder・vrchat_name・state・rev・lines/<鍵>・recordings/<鍵>・client_seen …
  commands/<録画係>/<鍵>    利用者から録画係への指示（prepare / start / stop / finish）
  users/<利用者>/active     その人が最後に頼んだ撮影

画面（Qt）には依存しない。
"""
from __future__ import annotations

import logging
import random
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import firebase, gdrive

log = logging.getLogger(__name__)

# 録画サーバーで動く VRChat のアカウント（録画アカウント）の表示名。主催者がこの名前を招待する
RECORDER_ACCOUNT = "aegis-staff"
# 録画アカウントのプロフィール（フレンド申請を送る先）。招待はフレンドからしか送れない
RECORDER_PROFILE_URL = "https://vrchat.com/home/user/usr_27f948fd-09da-47f0-84eb-bd3f0a9c6863"
# 録画係が「招待を送ってよい」と知らせる行に入れる言葉。利用者の画面は、この言葉を見てから招待を促す
INVITE_WAITING = "招待を待っています"

IDLE, BUSY, OFFLINE = "idle", "busy", "offline"
PREPARING, READY, RECORDING, FINISHED, FAILED = "preparing", "ready", "recording", "finished", "failed"
ACTIVE_STATES = (PREPARING, READY, RECORDING)
ENDED_STATES = (FINISHED, FAILED)
USER_COMMANDS = ("start", "stop", "finish")

# 録画係は HEARTBEAT 秒おきに seen を書く。OFFLINE_AFTER_MS 途絶えたら「停止中」。
# データベースの決まり（services/recorder-firebase/build_rules.py の OFFLINE_AFTER_MS）と同じ値にする
HEARTBEAT = 15.0
OFFLINE_AFTER_MS = 45_000
KEEP_MS = 3 * 24 * 3600 * 1000  # 終わった撮影の記録を残す長さ（録画係が片付ける）
MAX_LINES = 60  # 利用者に見せる進み具合の行
CLIENT_SEEN_EVERY = 30.0  # 利用者の AEGIS が「まだ見ている」と書く間隔（秒）
FULL_READ_EVERY = 10.0  # 変わっていなくても、撮影の全部を読み直す間隔（秒）
CLAIM_TRIES = 3  # 空いている録画係を取り合って負けたとき、別の台で試す回数


class RelayError(Exception):
    """中継とやり取りできなかった・断られた。文面はそのまま人に見せる。"""

    def __init__(self, message: str, status: int = 0, data: dict | None = None):
        super().__init__(message)
        self.status = status
        self.data = data or {}


def relay_enabled() -> bool:
    return firebase.Config.load().ready


def new_session_id() -> str:
    return "s_" + secrets.token_hex(12)


def _error(e: firebase.FirebaseError) -> "RelayError":
    """Firebase の失敗を、人に見せる文にする。サインインの失敗（firebase.Auth）は、その文のまま。"""
    if e.reason and e.reason.isupper() or str(e).startswith(("利用コード", "この利用コード", "サインイン")):
        return RelayError(str(e), status=e.status)
    if e.status in (401, 403):
        return RelayError("この利用コードでは使えません（まだ登録されていないか、止められています）。", status=e.status)
    if e.status == 429:
        return RelayError("中継が混み合っています。少し待ってからもう一度試してください。", status=429)
    if e.status >= 500:
        return RelayError(f"中継が答えられませんでした（{e.status}）。少し待ってからもう一度試してください。", status=e.status)
    return RelayError(str(e), status=e.status)


@dataclass(frozen=True)
class Recording:
    id: str
    name: str
    size: int
    ready: bool
    uploaded: int = 0
    file_id: str = ""  # Google Drive のファイルの id。上げ終わるまでは空


@dataclass(frozen=True)
class SessionView:
    """利用者から見た撮影の今。lines は (ok/warn/ng/info, 文) の並び。"""
    id: str
    state: str
    rev: int = 0
    lines: tuple[tuple[str, str], ...] = ()
    error: str = ""
    recorder_online: bool = True
    recordings: tuple[Recording, ...] = ()

    @property
    def active(self) -> bool:
        return self.state in ACTIVE_STATES

    @staticmethod
    def parse(d: dict) -> "SessionView":
        try:
            return SessionView(
                id=str(d["id"]), state=str(d["state"]), rev=int(d.get("rev", 0)),
                lines=tuple((str(ln.get("level", "info")), str(ln.get("text", ""))) for ln in d.get("lines", [])),
                error=str(d.get("error", "")), recorder_online=bool(d.get("recorder_online", True)),
                recordings=tuple(Recording(id=str(r["id"]), name=str(r.get("name", "")), size=int(r.get("size", 0)),
                                           ready=bool(r.get("ready")), uploaded=int(r.get("uploaded", 0)),
                                           file_id=str(r.get("file_id") or ""))
                                 for r in d.get("recordings", [])),
            )
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise RelayError("中継の返事を読めませんでした。AEGIS を新しい版にしてください。") from e


@dataclass(frozen=True)
class ServerStatus:
    recorder: str  # IDLE / BUSY / OFFLINE
    session: SessionView | None = None  # 自分の撮影が進行中なら、その今
    idle: int = 0  # 空いている録画サーバーの台数
    online: int = 0  # 動いている録画サーバーの台数


def is_online(rec: dict | None, now_ms: int) -> bool:
    seen = rec.get("seen") if isinstance(rec, dict) else None
    return isinstance(seen, (int, float)) and now_ms - seen < OFFLINE_AFTER_MS


def session_view(sid: str, s: dict, online: bool) -> SessionView:
    """データベースの撮影（sessions/<id>）を、利用者から見た形にする。"""
    if not isinstance(s, dict):
        raise RelayError("中継の返事を読めませんでした。")
    lines = s.get("lines") if isinstance(s.get("lines"), dict) else {}
    recs = s.get("recordings") if isinstance(s.get("recordings"), dict) else {}
    return SessionView.parse({
        "id": sid, "state": s.get("state", ""), "rev": s.get("rev", 0), "error": s.get("error", ""),
        "recorder_online": online,
        "lines": [lines[k] for k in sorted(lines) if isinstance(lines[k], dict)][-MAX_LINES:],
        "recordings": [dict(recs[k], id=k, file_id=recs[k].get("file_id", "") if recs[k].get("ready") else "")
                       for k in sorted(recs) if isinstance(recs[k], dict)],
    })


class UserClient:
    """利用者の AEGIS から中継へ。"""

    def __init__(self, code: str, config: firebase.Config | None = None, opener=None, drive_opener=None,
                 clock=time.time, monotonic=time.monotonic):
        config = config or firebase.Config.load()
        try:
            self.auth = firebase.Auth(config, code, opener, clock=clock)
            self.db = firebase.Db(config, self.auth, opener, clock=clock)
        except firebase.FirebaseError as e:
            raise _error(e) from e
        self.drive_opener = drive_opener  # テストでは差し替える
        self.monotonic = monotonic
        self._lock = threading.Lock()
        self._cache: dict[str, tuple[dict, float]] = {}  # 撮影ごとの、最後に全部読んだ中身と時刻
        self._told: dict[str, float] = {}  # 撮影ごとの、最後に client_seen を書いた時刻

    def _do(self, fn, *args, **kw):
        try:
            return fn(*args, **kw)
        except firebase.FirebaseError as e:
            raise _error(e) from e

    @property
    def uid(self) -> str:
        if not self.auth.uid:
            self._do(self.auth.token)
        return self.auth.uid

    def _recorders(self) -> dict:
        d = self._do(self.db.get, "recorders")
        return d if isinstance(d, dict) else {}

    def _my_active(self, recs: dict) -> SessionView | None:
        sid = self._do(self.db.get, f"users/{self.uid}/active")
        if not isinstance(sid, str) or not sid:
            return None
        try:
            s = self.db.get(f"sessions/{sid}")
        except firebase.FirebaseError as e:
            if e.status not in (401, 403):
                raise _error(e) from e
            # 録画係が 3 日たった撮影を片付けると、撮影は消えて印だけが残る。消えた撮影は決まりで読めない（403）ので、
            # 利用コードの誤りとは見なさず、印を消して「続いている撮影は無い」とする
            log.info("前に頼んだ撮影 %s はもう読めないので、印を消します: %s", sid, e)
            try:
                self.db.delete(f"users/{self.uid}/active")
            except firebase.FirebaseError as e2:
                log.info("印を消せませんでした（次に頼むときに上書きされる）: %s", e2)
            return None
        if not isinstance(s, dict) or s.get("state") not in ACTIVE_STATES:
            return None
        self._cache[sid] = (s, self.monotonic())
        return session_view(sid, s, is_online(recs.get(s.get("recorder")), self.db.now_ms()))

    def status(self) -> ServerStatus:
        recs = self._recorders()
        now = self.db.now_ms()
        online = [r for r in recs.values() if is_online(r, now)]
        idle = [r for r in online if not r.get("session")]
        mine = self._my_active(recs)
        state = IDLE if idle else BUSY if online else OFFLINE
        return ServerStatus(recorder=state, session=mine, idle=len(idle), online=len(online))

    def request_session(self, vrchat_name: str, hide_avatars: bool = False) -> SessionView:
        """撮影準備を頼む。空いている録画サーバーを 1 台取り、そこへ準備の指示を置く。

        hide_avatars: 録画アカウントから見たほかの人のアバターを非表示（ロボットの見た目）にして撮る。

        自分の撮影が続いていれば 409（data に session_id）。どれも使用中なら 409、どれも止まっていれば 503。
        """
        name = " ".join(vrchat_name.split())[:64]
        if not name:
            raise RelayError("VRChat の表示名を入れてください", status=400)
        args = {"inviter": name, **({"avatars": "hide"} if hide_avatars else {})}  # 表示のときは送らない（古い決まりでも通る）
        tried: set[str] = set()
        for _ in range(CLAIM_TRIES):
            recs = self._recorders()
            mine = self._my_active(recs)
            if mine is not None:
                raise RelayError("前に頼んだ撮影が続いています。", status=409, data={"session_id": mine.id})
            now = self.db.now_ms()
            online = [rid for rid, r in recs.items() if is_online(r, now)]
            idle = [rid for rid in online if not recs[rid].get("session") and rid not in tried]
            if not online:
                raise RelayError("録画サーバーはいま止まっています", status=503)
            if not idle:
                raise RelayError("録画サーバーはいま使用中です", status=409)
            rid = random.choice(idle)
            tried.add(rid)
            sid = new_session_id()
            ts = firebase.SERVER_TIME
            session = {"owner": self.uid, "recorder": rid, "vrchat_name": name, "state": PREPARING, "rev": 1,
                       "error": "", "created": ts, "updated": ts, "client_seen": ts}
            try:
                # 撮影を作る・録画係を取る・準備の指示を置く を一度に書く。決まりで断られたら、別の人に先を越された
                self.db.patch("", {
                    f"sessions/{sid}": session,
                    f"recorders/{rid}/session": sid,
                    f"users/{self.uid}/active": sid,
                    f"commands/{rid}/{firebase.ordered_key('c')}": {
                        "session_id": sid, "command": "prepare", "args": args, "at": ts},
                }, silent=True)
            except firebase.FirebaseError as e:
                if e.status in (401, 403):
                    log.info("録画サーバー %s を取れませんでした（先を越された・止まった）: %s", rid, e)
                    continue
                raise _error(e) from e
            self._told[sid] = self.monotonic()
            return self.session(sid, full=True)
        raise RelayError("録画サーバーはいま使用中です", status=409)

    def _read(self, sid: str, full: bool) -> dict:
        """撮影を読む。変わっていなければ（rev が同じなら）前に読んだものを使い、通信を小さくする。"""
        cached = self._cache.get(sid)
        if cached and not full and self.monotonic() - cached[1] < FULL_READ_EVERY:
            rev = self._do(self.db.get, f"sessions/{sid}/rev")
            if rev == cached[0].get("rev"):
                return cached[0]
        s = self._do(self.db.get, f"sessions/{sid}")
        if not isinstance(s, dict) or s.get("owner") != self.uid:
            raise RelayError("その撮影は見つかりません", status=404)
        self._cache[sid] = (s, self.monotonic())
        return s

    def session(self, session_id: str, full: bool = False) -> SessionView:
        with self._lock:
            s = self._read(session_id, full)
            rec = self._do(self.db.get, f"recorders/{s['recorder']}")
            if s.get("state") in ACTIVE_STATES and self.monotonic() - self._told.get(session_id, -1e9) >= CLIENT_SEEN_EVERY:
                self._told[session_id] = self.monotonic()
                try:  # 録画係は、利用者の AEGIS が長く見に来なくなったら撮影を終える
                    self.db.put(f"sessions/{session_id}/client_seen", firebase.SERVER_TIME, silent=True)
                except firebase.FirebaseError as e:
                    log.warning("見ている印を書けませんでした: %s", e)
            return session_view(session_id, s, is_online(rec, self.db.now_ms()))

    def command(self, session_id: str, command: str) -> SessionView:
        if command not in USER_COMMANDS:
            raise RelayError("その指示は受け付けていません", status=400)
        with self._lock:
            s = self._read(session_id, full=True)
            if s.get("state") not in ACTIVE_STATES:
                raise RelayError("この撮影はもう終わっています", status=409)
            rid = s["recorder"]
            rec = self._do(self.db.get, f"recorders/{rid}")
            online = is_online(rec, self.db.now_ms())
            ts = firebase.SERVER_TIME
            if online:
                self._do(self.db.put, f"commands/{rid}/{firebase.ordered_key('c')}",
                         {"session_id": session_id, "command": command, "at": ts}, silent=True)
            elif command != "finish":
                raise RelayError("録画サーバーと連絡が取れません", status=503)
            else:
                # 録画係が落ちているあいだに「撮影終了」されたら、利用者の側で撮影を閉じて、録画係を空ける。
                # 録画係は戻ってきたとき、自分の撮影が無くなっているのを見て自分で片付ける
                self._do(self.db.patch, "", {
                    f"sessions/{session_id}/state": FINISHED, f"sessions/{session_id}/ended": ts,
                    f"sessions/{session_id}/updated": ts, f"sessions/{session_id}/rev": firebase.increment(),
                    f"recorders/{rid}/session": None,
                }, silent=True)
        return self.session(session_id, full=True)

    def download(self, session_id: str, rec: Recording, dest: Path, progress=None, sleep=time.sleep) -> Path:
        """録画を dest へ受け取る。録画は中継ではなく Google Drive にあり、途中で切れたら続きから取り直す。"""
        try:
            return gdrive.download(rec.file_id, rec.size, dest, progress=progress, sleep=sleep, opener=self.drive_opener)
        except gdrive.DriveError as e:
            raise RelayError(str(e), status=e.status) from e
