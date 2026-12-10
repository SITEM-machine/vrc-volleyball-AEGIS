"""中継（services/recorder-relay）とのやり取り（ADR 0228）。

利用者の AEGIS は利用コードで、録画係は専用の合言葉で名乗る。どちらも HTTPS の JSON で、
数秒おきに聞きに行く形（つなぎっぱなしにしない）。録画は分割して上げ、続きから受け取れる。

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

log = logging.getLogger(__name__)

# 中継の URL。空のあいだは「録画サーバーに頼む」を出さない（AEGIS_RECORDER_RELAY_URL で差し替えられる）
RELAY_URL = ""
# 録画サーバーで動く VRChat のアカウント（録画アカウント）の表示名。主催者がこの名前を招待する
RECORDER_ACCOUNT = "aegis-staff"
TIMEOUT = 15  # 秒
PART_BYTES = 32 * 1024 * 1024  # 録画を上げるときの分割の大きさ（中継の上限は 64 MB）
PART_TIMEOUT = 600
PART_TRIES = 5
DOWNLOAD_CHUNK = 1024 * 1024
DOWNLOAD_TRIES = 8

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
                                           ready=bool(r.get("ready")), uploaded=int(r.get("uploaded", 0)))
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

    def __init__(self, code: str, url: str | None = None, opener=None):
        self.http = _Http(url if url is not None else relay_url(), code.strip(), opener)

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
        """録画を dest へ受け取る。途中で切れたら、受け取れた所の続きから取り直す。

        書きかけは dest に「.part」を付けた名前で持ち、全部そろってから dest にする。
        """
        part = dest.with_name(dest.name + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)
        path = f"/sessions/{quote(session_id)}/recordings/{quote(rec.id)}"
        failures = 0
        while True:
            have = part.stat().st_size if part.exists() else 0
            if have > rec.size:
                part.unlink()
                have = 0
            if have == rec.size:
                break
            try:
                headers = {"Range": f"bytes={have}-"} if have else {}
                with self.http.request("GET", path, headers=headers, timeout=60) as res:
                    if have and getattr(res, "status", 206) != 206:
                        have = 0  # 続きを返してくれなかったので、頭から受け取り直す
                    with open(part, "ab" if have else "wb") as f:
                        while True:
                            chunk = res.read(DOWNLOAD_CHUNK)
                            if not chunk:
                                break
                            f.write(chunk)
                            have += len(chunk)
                            if progress:
                                progress(have, rec.size)
                failures = 0
            except (RelayError, OSError) as e:
                if isinstance(e, RelayError) and e.status in (401, 404):
                    raise
                failures += 1
                if failures >= DOWNLOAD_TRIES:
                    raise RelayError(f"録画を受け取れませんでした（{e}）。あとでもう一度試してください。") from e
                log.warning("録画の受け取りが途中で切れました。続きから取り直します: %s", e)
                sleep(min(30.0, 2.0 * failures))
        part.replace(dest)
        return dest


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

    def __init__(self, token: str, url: str | None = None, opener=None):
        self.http = _Http(url if url is not None else relay_url(), token.strip(), opener)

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
        d = self.http.json("POST", "/recorder/uploads",
                           {"session_id": session_id, "name": path.name, "size": path.stat().st_size})
        return str(d["recording_id"])

    def upload(self, session_id: str, recording_id: str, path: Path, progress=None, sleep=time.sleep,
               part_bytes: int = PART_BYTES) -> None:
        """録画を分割して上げ、最後に 1 本にまとめてもらう。分割ごとに、失敗したら送り直す。"""
        base = f"/recorder/uploads/{quote(session_id)}/{quote(recording_id)}"
        total = path.stat().st_size
        sent = 0
        with open(path, "rb") as f:
            n = 0
            while True:
                chunk = f.read(part_bytes)
                if not chunk:
                    break
                n += 1
                for attempt in range(1, PART_TRIES + 1):
                    try:
                        self._put(f"{base}/{n}", chunk)
                        break
                    except RelayError as e:
                        if e.status in (401, 404, 409, 413) or attempt == PART_TRIES:
                            raise
                        log.warning("録画の分割 %d を送り直します: %s", n, e)
                        sleep(min(60.0, 3.0 * attempt))
                sent += len(chunk)
                if progress:
                    progress(sent, total)
        self.http.json("POST", f"{base}/complete")

    def _put(self, path: str, chunk: bytes) -> None:
        with self.http.request("PUT", path, chunk, headers={"Content-Type": "application/octet-stream"},
                               timeout=PART_TIMEOUT) as res:
            res.read(64 * 1024)
