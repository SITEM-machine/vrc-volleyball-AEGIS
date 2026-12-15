"""Firebase（Authentication と Realtime Database）を REST で使う（ADR 0243）。

録画サーバーへの中継は、サーバーのプログラムを持たない。利用者の AEGIS と録画係が、Firebase の
Realtime Database を直に読み書きし、誰が何を書けるかはデータベースの決まり（services/recorder-firebase）で守る。
無料の Spark プランは支払い方法を登録しないので、課金は起きない（枠を超えたら止まるだけ）。

- 名乗り: 利用コード（録画係は合言葉）から決まったメールアドレスを作り、コードそのものをパスワードにして
  Firebase Authentication にサインインする。アカウントは運営者が `python -m aegis.recorder admin` で作る。
- 数え方: Spark の枠は「回数」ではなく「通信量（月 10GB）」と「同時接続（100）」。録画係は指示を
  つなぎっぱなし（Server-Sent Events）で受け取り、数秒おきに聞きに行かない。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import email.utils
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Callable, Iterator
from urllib.parse import parse_qsl, quote, urlencode, urlparse

from .. import __version__

log = logging.getLogger(__name__)

# Firebase のプロジェクト（aegis-relay-8db7d、sitem.jp の組織、Spark プラン）。どちらも公開してよい値（守りはデータベースの決まりで行う）。
# 空のあいだは「録画サーバーに頼む」を出さない。環境変数で差し替えられる（試験ではエミュレーターを指す）
API_KEY = "AIzaSyDKktAySzbaT0h5Qy-usaCyQrS86_LjtRY"
DATABASE_URL = "https://aegis-relay-8db7d-default-rtdb.asia-southeast1.firebasedatabase.app"
ENV_API_KEY = "AEGIS_FIREBASE_API_KEY"
ENV_DATABASE_URL = "AEGIS_FIREBASE_DATABASE_URL"  # 例 https://aegis-recorder-default-rtdb.asia-southeast1.firebasedatabase.app
ENV_AUTH_EMULATOR = "AEGIS_FIREBASE_AUTH_EMULATOR"  # 例 http://127.0.0.1:9099（試験のみ）

EMAIL_DOMAIN = "codes.aegis-recorder.example.com"  # 実在しない宛先。コードからアカウントを引くためだけに使う
TIMEOUT = 15  # 秒
STREAM_TIMEOUT = 90  # 秒。つなぎっぱなしのあいだ、Firebase は 30 秒おきに keep-alive を送ってくる
TOKEN_MARGIN = 300  # 秒。ID トークン（1 時間）が切れるこれだけ前に取り直す

SERVER_TIME = {".sv": "timestamp"}


def increment(n: int = 1) -> dict:
    return {".sv": {"increment": n}}


class FirebaseError(Exception):
    """Firebase とやり取りできなかった・断られた。status は HTTP の番号（届かなかったら 0）。"""

    def __init__(self, message: str, status: int = 0, reason: str = ""):
        super().__init__(message)
        self.status = status
        self.reason = reason  # Authentication の理由（INVALID_LOGIN_CREDENTIALS など）


@dataclass(frozen=True)
class Config:
    api_key: str
    database_url: str  # 末尾の / なし。エミュレーターなら ?ns=… を含んでよい
    auth_emulator: str = ""

    @staticmethod
    def load(env=None) -> "Config":
        env = os.environ if env is None else env
        # 環境変数があれば、空でもそちらを使う（空なら「中継なし」。試験で使う）
        return Config(api_key=env.get(ENV_API_KEY, API_KEY).strip(),
                      database_url=env.get(ENV_DATABASE_URL, DATABASE_URL).strip().rstrip("/"),
                      auth_emulator=(env.get(ENV_AUTH_EMULATOR) or "").strip().rstrip("/"))

    @property
    def ready(self) -> bool:
        return bool(self.api_key and self.database_url)

    def identity(self, op: str) -> str:
        base = f"{self.auth_emulator}/identitytoolkit.googleapis.com" if self.auth_emulator else "https://identitytoolkit.googleapis.com"
        return f"{base}/v1/accounts:{op}?key={quote(self.api_key)}"

    def securetoken(self) -> str:
        base = f"{self.auth_emulator}/securetoken.googleapis.com" if self.auth_emulator else "https://securetoken.googleapis.com"
        return f"{base}/v1/token?key={quote(self.api_key)}"


def _allowed(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))


def email_for(code: str) -> str:
    """利用コード（合言葉）から、Firebase のアカウントのメールアドレスを作る。コードそのものは入れない。"""
    h = hashlib.sha256(f"aegis-recorder:{code.strip()}".encode("utf-8")).hexdigest()[:32]
    return f"c{h}@{EMAIL_DOMAIN}"


def new_code() -> str:
    """配る利用コード・合言葉。推測されない長さにする（Firebase のパスワードは 6 文字以上）。"""
    return secrets.token_urlsafe(18)


def ordered_key(prefix: str, clock: Callable[[], float] = time.time) -> str:
    """時刻の順に並ぶ鍵（指示や進み具合の行）。同じミリ秒でも重ならないよう乱数を足す。"""
    return f"{prefix}{int(clock() * 1000):013d}{secrets.token_hex(4)}"


def _read_error(e: urllib.error.HTTPError) -> dict:
    try:
        d = json.loads(e.read(64 * 1024).decode("utf-8"))
        return d if isinstance(d, dict) else {}
    except (ValueError, OSError):
        return {}


def _open(opener, req, timeout):
    try:
        return (opener or urllib.request.urlopen)(req, timeout=timeout)
    except urllib.error.HTTPError:
        raise
    except Exception as e:  # noqa: BLE001 ネットが無い・相手が答えない など
        raise FirebaseError(f"Firebase に届きませんでした（{e}）") from e


class Auth:
    """利用コード（合言葉）で Firebase Authentication にサインインし、ID トークンを持ち続ける。"""

    def __init__(self, config: Config, code: str, opener=None, clock: Callable[[], float] = time.time):
        self.config = config
        self.code = code.strip()
        self.opener = opener
        self.clock = clock
        self.uid = ""
        self._id_token = ""
        self._refresh = ""
        self._expires = 0.0
        self._lock = threading.Lock()
        if not config.ready:
            raise FirebaseError("録画サーバーの中継がまだ決まっていません。")
        if len(self.code) < 8:
            raise FirebaseError("利用コードが短すぎます。", status=401)

    def _post(self, url: str, body: bytes, content_type: str) -> dict:
        if not _allowed(url):
            raise FirebaseError(f"送り先が安全ではありません: {url}")
        req = urllib.request.Request(url, data=body, method="POST", headers={
            "Content-Type": content_type, "User-Agent": f"AEGIS/{__version__}"})
        try:
            with _open(self.opener, req, TIMEOUT) as res:
                return json.loads(res.read(1024 * 1024).decode("utf-8"))
        except urllib.error.HTTPError as e:
            d = _read_error(e)
            err = d.get("error")
            reason = str((err.get("message") if isinstance(err, dict) else err) or "")
            raise FirebaseError(f"サインインできませんでした（{reason or e.code}）", status=e.code, reason=reason) from e
        except ValueError as e:
            raise FirebaseError("Firebase の返事を読めませんでした。") from e

    def _take(self, d: dict) -> None:
        self._id_token = str(d.get("idToken") or d.get("id_token") or "")
        self._refresh = str(d.get("refreshToken") or d.get("refresh_token") or self._refresh)
        self.uid = str(d.get("localId") or d.get("user_id") or self.uid)
        self._expires = self.clock() + float(d.get("expiresIn") or d.get("expires_in") or 3600)
        if not self._id_token or not self.uid:
            raise FirebaseError("Firebase の返事を読めませんでした。")

    def _account(self, op: str) -> None:
        body = json.dumps({"email": email_for(self.code), "password": self.code, "returnSecureToken": True}).encode("utf-8")
        self._take(self._post(self.config.identity(op), body, "application/json"))

    def sign_in(self) -> None:
        try:
            self._account("signInWithPassword")
        except FirebaseError as e:
            if e.reason.startswith(("INVALID_LOGIN_CREDENTIALS", "EMAIL_NOT_FOUND", "INVALID_PASSWORD", "INVALID_EMAIL")):
                raise FirebaseError("利用コードが違います。", status=401, reason=e.reason) from e
            if e.reason.startswith(("USER_DISABLED",)):
                raise FirebaseError("この利用コードは止められています。", status=403, reason=e.reason) from e
            if e.reason.startswith("TOO_MANY_ATTEMPTS"):
                raise FirebaseError("サインインを何度も試したため、しばらく使えません。少し待ってから試してください。",
                                    status=429, reason=e.reason) from e
            raise

    def sign_up(self) -> None:
        """このコードのアカウントを作る（運営者の道具だけが使う）。もうあれば、サインインする。"""
        try:
            self._account("signUp")
        except FirebaseError as e:
            if not e.reason.startswith("EMAIL_EXISTS"):
                raise
            self.sign_in()

    def token(self) -> str:
        with self._lock:
            if self._id_token and self.clock() < self._expires - TOKEN_MARGIN:
                return self._id_token
            if self._refresh:
                try:
                    body = urlencode({"grant_type": "refresh_token", "refresh_token": self._refresh}).encode("ascii")
                    self._take(self._post(self.config.securetoken(), body, "application/x-www-form-urlencoded"))
                    return self._id_token
                except FirebaseError as e:
                    if e.status == 0:
                        raise
                    log.info("トークンを取り直せなかったので、サインインし直します: %s", e)
            self.sign_in()
            return self._id_token

    def invalidate(self) -> None:
        with self._lock:
            self._expires = 0.0


class Db:
    """Realtime Database の REST。path は "sessions/s_…" の形（先頭の / なし）。"""

    def __init__(self, config: Config, auth: Auth, opener=None, clock: Callable[[], float] = time.time):
        self.config = config
        self.auth = auth
        self.opener = opener
        self.clock = clock
        self.offset_ms = 0  # Firebase の時計 − この PC の時計
        base = urlparse(config.database_url)
        self._base = f"{base.scheme}://{base.netloc}{base.path}".rstrip("/")
        self._ns = dict(parse_qsl(base.query))  # エミュレーターの ?ns=…
        if not _allowed(self._base):
            raise FirebaseError(f"中継の送り先が安全ではありません: {self._base}")

    def url(self, path: str, query: dict | None = None) -> str:
        q = dict(self._ns)
        q.update(query or {})
        q["auth"] = self.auth.token()
        p = "/".join(quote(x, safe="") for x in path.strip("/").split("/") if x)
        return f"{self._base}/{p}.json?{urlencode(q)}"

    def now_ms(self) -> int:
        """Firebase の時計での今（ミリ秒）。"""
        return int(self.clock() * 1000) + self.offset_ms

    def _learn_time(self, res) -> None:
        try:
            date = res.headers.get("Date") if getattr(res, "headers", None) is not None else None
            if date:
                server = email.utils.parsedate_to_datetime(date).timestamp()
                self.offset_ms = int((server - self.clock()) * 1000)
        except (TypeError, ValueError, OverflowError):
            pass

    def learn_server_ms(self, server_ms: int) -> None:
        self.offset_ms = int(server_ms - self.clock() * 1000)

    def _call(self, method: str, path: str, body=None, query: dict | None = None, retry: bool = True):
        data = None if body is None and method == "GET" else json.dumps(body, ensure_ascii=False).encode("utf-8")
        q = dict(query or {})
        if method in ("PUT", "PATCH", "DELETE") and q.pop("silent", False):
            q["print"] = "silent"
        req = urllib.request.Request(self.url(path, q), data=data, method=method, headers={
            "User-Agent": f"AEGIS/{__version__}", "Content-Type": "application/json; charset=utf-8"})
        try:
            with _open(self.opener, req, TIMEOUT) as res:
                self._learn_time(res)
                raw = res.read(4 * 1024 * 1024)
        except urllib.error.HTTPError as e:
            d = _read_error(e)
            detail = str(d.get("error") or "")
            if e.code == 401 and retry and "expired" in detail.lower():
                self.auth.invalidate()
                return self._call(method, path, body, query, retry=False)
            raise FirebaseError(detail or f"Firebase に断られました（{e.code}）", status=e.code, reason=detail) from e
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except ValueError as e:
            raise FirebaseError("Firebase の返事を読めませんでした。") from e

    def get(self, path: str, **query):
        q = {k: (json.dumps(v) if k in ("orderBy", "equalTo", "startAt", "endAt") else v) for k, v in query.items()}
        return self._call("GET", path, query=q)

    def put(self, path: str, value, silent: bool = False):
        return self._call("PUT", path, value, {"silent": silent})

    def patch(self, path: str, values: dict, silent: bool = False):
        return self._call("PATCH", path, values, {"silent": silent})

    def delete(self, path: str) -> None:
        self._call("DELETE", path, query={"silent": True})

    def stream(self, path: str, stop: threading.Event | None = None) -> Iterator[tuple[str, str, object]]:
        """path の変化を Server-Sent Events で受け取り続ける。(event, path, data) を返す。

        event は put / patch / keep-alive。トークンが切れた（auth_revoked）・決まりで読めなくなった（cancel）・
        切れたときは FirebaseError で終わるので、呼ぶ側がつなぎ直す。
        """
        req = urllib.request.Request(self.url(path), method="GET", headers={
            "Accept": "text/event-stream", "User-Agent": f"AEGIS/{__version__}"})
        try:
            res = _open(self.opener, req, STREAM_TIMEOUT)
        except urllib.error.HTTPError as e:
            d = _read_error(e)
            raise FirebaseError(str(d.get("error") or f"Firebase に断られました（{e.code}）"), status=e.code) from e
        with res:
            self._learn_time(res)
            event = ""
            while not (stop and stop.is_set()):
                try:
                    raw = res.readline()
                except Exception as e:  # noqa: BLE001 切れた・keep-alive が来ない
                    raise FirebaseError(f"つなぎっぱなしが切れました（{e}）") from e
                if not raw:
                    raise FirebaseError("つなぎっぱなしが切れました。")
                line = raw.decode("utf-8").rstrip("\r\n")
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    payload = line[5:].strip()
                    if event == "keep-alive":
                        yield event, "", None
                    elif event in ("put", "patch"):
                        try:
                            d = json.loads(payload)
                        except ValueError as e:
                            raise FirebaseError("Firebase の知らせを読めませんでした。") from e
                        yield event, str(d.get("path") or "/"), d.get("data")
                    elif event == "auth_revoked":
                        self.auth.invalidate()
                        raise FirebaseError("トークンが切れたので、つなぎ直します。", status=401)
                    elif event == "cancel":
                        raise FirebaseError("Firebase に読むのを止められました。", status=403)
                elif not line:
                    event = ""
