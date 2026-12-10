"""中継（services/recorder-relay）とのやり取り（ADR 0228）。

利用者の AEGIS は利用コードで、録画係は専用の合言葉で名乗る。どちらも HTTPS の JSON で、
数秒おきに聞きに行く形（つなぎっぱなしにしない）。録画そのものは中継を通さず、Google Drive（gdrive.py）で
受け渡し、中継にはその場所だけを知らせる。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import json
import logging
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import quote, urlparse

from .. import __version__
from . import gdrive

log = logging.getLogger(__name__)

# 中継の URL（Cloudflare のサブドメイン vrc-volleyball-aegis、Worker の名前 aegis-recorder-relay）。
# 空にすると「録画サーバーに頼む」を出さない。AEGIS_RECORDER_RELAY_URL で差し替えられる
RELAY_URL = "https://aegis-recorder-relay.vrc-volleyball-aegis.workers.dev"
# 録画サーバーで動く VRChat のアカウント（録画アカウント）の表示名。主催者がこの名前を招待する
RECORDER_ACCOUNT = "aegis-staff"
# 録画アカウントのプロフィール（フレンド申請を送る先）。招待はフレンドからしか送れない
RECORDER_PROFILE_URL = "https://vrchat.com/home/user/usr_27f948fd-09da-47f0-84eb-bd3f0a9c6863"
# 録画係が「招待を送ってよい」と知らせる行に入れる言葉。利用者の画面は、この言葉を見てから招待を促す
INVITE_WAITING = "招待を待っています"
TIMEOUT = 15  # 秒
PROGRESS_EVERY = 5.0  # 録画を上げている量を中継に知らせる間隔（秒）

IDLE, BUSY, OFFLINE = "idle", "busy", "offline"
PREPARING, READY, RECORDING, FINISHED, FAILED = "preparing", "ready", "recording", "finished", "failed"
ACTIVE_STATES = (PREPARING, READY, RECORDING)


class RelayError(Exception):
    """中継とやり取りできなかった・断られた。文面はそのまま人に見せる。"""

    def __init__(self, message: str, status: int = 0, data: dict | None = None):
        super().__init__(message)
        self.status = status
        self.data = data or {}


def relay_url() -> str:
    return os.environ.get("AEGIS_RECORDER_RELAY_URL", RELAY_URL).strip().rstrip("/")


def relay_enabled() -> bool:
    return bool(relay_url())


def _allowed(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))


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


@dataclass
class _Http:
    base: str
    token: str
    opener: object = field(default=None, repr=False)  # テストでは差し替える（urlopen と同じ形）

    def __post_init__(self):
        self.base = self.base.rstrip("/")
        if not self.base:
            raise RelayError("録画サーバーの中継がまだ決まっていません。")
        if not _allowed(self.base):
            raise RelayError(f"中継の送り先が安全ではありません: {self.base}")

    def request(self, method: str, path: str, data: bytes | None = None, *, headers: dict | None = None,
                timeout: float = TIMEOUT):
        h = {"User-Agent": f"AEGIS/{__version__}", "Authorization": f"Bearer {self.token}"}
        h.update(headers or {})
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            return (self.opener or urllib.request.urlopen)(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            raise _http_error(e) from e
        except Exception as e:  # noqa: BLE001 ネットが無い・相手が答えない など
            raise RelayError(f"中継に届きませんでした（{e}）") from e

    def json(self, method: str, path: str, body: dict | None = None) -> dict:
        data = None
        headers = {}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        elif method != "GET":
            data = b""
        with self.request(method, path, data, headers=headers) as res:
            raw = res.read(1024 * 1024)
        try:
            d = json.loads(raw.decode("utf-8"))
        except ValueError as e:
            raise RelayError("中継の返事を読めませんでした。") from e
        if not isinstance(d, dict):
            raise RelayError("中継の返事を読めませんでした。")
        return d


def _http_error(e: "urllib.error.HTTPError") -> RelayError:
    data: dict = {}
    try:
        d = json.loads(e.read(64 * 1024).decode("utf-8"))
        if isinstance(d, dict):
            data = d
    except (ValueError, OSError):
        pass
    detail = str(data.get("error") or "")
    if e.code == 401:
        msg = detail or "利用コードが違います。"
    elif e.code == 429:
        msg = "中継が混み合っています。少し待ってからもう一度試してください。"
    elif e.code >= 500 and not detail:
        msg = f"中継が答えられませんでした（{e.code}）。少し待ってからもう一度試してください。"
    else:
        msg = detail or f"中継に断られました（{e.code}）。"
    return RelayError(msg, status=e.code, data=data)


class UserClient:
    """利用者の AEGIS から中継へ。"""

    def __init__(self, code: str, url: str | None = None, opener=None, drive_opener=None):
        self.http = _Http(url if url is not None else relay_url(), code.strip(), opener)
        self.drive_opener = drive_opener  # テストでは差し替える

    def status(self) -> ServerStatus:
        d = self.http.json("GET", "/status")
        s = d.get("session")
        return ServerStatus(recorder=str(d.get("recorder", OFFLINE)), session=SessionView.parse(s) if s else None)

    def request_session(self, vrchat_name: str) -> SessionView:
        """撮影準備を頼む。使用中（409）・停止中（503）なら RelayError。"""
        return SessionView.parse(self.http.json("POST", "/sessions", {"vrchat_name": vrchat_name}))

    def session(self, session_id: str) -> SessionView:
        return SessionView.parse(self.http.json("GET", f"/sessions/{quote(session_id)}"))

    def command(self, session_id: str, command: str) -> SessionView:
        return SessionView.parse(self.http.json("POST", f"/sessions/{quote(session_id)}/commands", {"command": command}))

    def download(self, session_id: str, rec: Recording, dest: Path, progress=None, sleep=time.sleep) -> Path:
        """録画を dest へ受け取る。録画は中継ではなく Google Drive にあり、途中で切れたら続きから取り直す。"""
        try:
            return gdrive.download(rec.file_id, rec.size, dest, progress=progress, sleep=sleep, opener=self.drive_opener)
        except gdrive.DriveError as e:
            raise RelayError(str(e), status=e.status) from e


@dataclass(frozen=True)
class Command:
    seq: int
    session_id: str
    command: str
    args: dict


@dataclass(frozen=True)
class Poll:
    session_id: str | None  # 中継がいま進行中としている撮影
    client_idle_ms: int
    commands: tuple[Command, ...] = ()


class RecorderClient:
    """録画係から中継へ。"""

    def __init__(self, token: str, url: str | None = None, opener=None, drive=None):
        self.http = _Http(url if url is not None else relay_url(), token.strip(), opener)
        self.drive = drive  # gdrive.Drive。録画を上げる先

    def poll(self) -> Poll:
        d = self.http.json("POST", "/recorder/poll")
        try:
            cmds = tuple(Command(seq=int(c["seq"]), session_id=str(c["session_id"]), command=str(c["command"]),
                                 args=dict(c.get("args") or {})) for c in d.get("commands", []))
        except (KeyError, TypeError, ValueError) as e:
            raise RelayError("中継の指示を読めませんでした。") from e
        return Poll(session_id=d.get("session") or None, client_idle_ms=int(d.get("client_idle_ms") or 0), commands=cmds)

    def event(self, session_id: str, *, state: str | None = None, lines=(), error: str | None = None) -> None:
        body: dict = {"session_id": session_id, "lines": [{"level": lv, "text": t} for lv, t in lines]}
        if state is not None:
            body["state"] = state
        if error is not None:
            body["error"] = error
        self.http.json("POST", "/recorder/events", body)

    def upload_start(self, session_id: str, path: Path) -> str:
        """これから上げる録画を中継に知らせる（利用者に「あと 1 本ある」と見せる）。"""
        d = self.http.json("POST", "/recorder/recordings",
                           {"session_id": session_id, "name": path.name, "size": path.stat().st_size})
        return str(d["recording_id"])

    def upload(self, session_id: str, recording_id: str, path: Path, progress=None, clock=time.monotonic) -> str:
        """録画を Google Drive へ上げ、その場所を中継に知らせる。途中の量も、ときどき知らせる。"""
        if self.drive is None:
            raise RelayError("録画を上げる先（Google Drive）が決まっていません。")
        base = f"/recorder/recordings/{quote(session_id)}/{quote(recording_id)}"
        told = [clock()]

        def step(sent: int, total: int) -> None:
            if progress:
                progress(sent, total)
            if sent < total and clock() - told[0] >= PROGRESS_EVERY:
                told[0] = clock()
                try:
                    self.http.json("POST", base, {"uploaded": sent})
                except RelayError as e:  # 途中の量が伝わらなくても、上げるのは続ける
                    log.warning("上げている量を中継に知らせられませんでした: %s", e)

        try:
            file_id = self.drive.upload(path, progress=step)
        except gdrive.DriveError as e:
            raise RelayError(str(e), status=e.status) from e
        self.http.json("POST", base, {"file_id": file_id})
        return file_id
