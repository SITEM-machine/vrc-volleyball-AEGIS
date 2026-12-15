"""録画を Google Drive へ上げる（録画係の側、ADR 0228）。追加のライブラリは使わず、Drive の API を直接呼ぶ。

課金の起きない置き場として、録画サーバーでサインインした Google アカウントのドライブを使う（容量を超えたら上げられなく
なるだけ）。録画は専用のフォルダ（FOLDER_NAME）に入れる。権限は「このアプリが作ったファイルだけ」（drive.file）
なので、そのアカウントのほかのファイルは見えず、消すこともない。
- 録画を上げ（途中で切れたら続きから）、「リンクを知っている人が見られる」にして、ファイルの id を中継ごしに
  頼んだ本人へ渡す。3 日過ぎた録画は消す。受け取る側は aegis/remote/gdrive.py。
- サインインは最初に 1 度だけ人がブラウザで行う（録画係の設定画面の「Google でサインイン」）。この PC に残すのは
  更新用のトークンだけで、パスワードは扱わない。OAuth クライアントは配布物に同梱する（bundled_client、ADR 0242）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlencode, urlparse

from ..paths import app_home, bundle_dir
from ..remote.gdrive import DriveError, _error, _open

log = logging.getLogger(__name__)

SCOPE = "https://www.googleapis.com/auth/drive.file"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"

CHUNK = 16 * 1024 * 1024  # 上げるときの 1 回分（256 KiB の倍数であること）
UPLOAD_TRIES = 6
TIMEOUT = 30
CHUNK_TIMEOUT = 600
KEEP = timedelta(days=3)
FOLDER_NAME = "AEGIS 録画"
FOLDER_MIME = "application/vnd.google-apps.folder"

# 配布物に同梱する OAuth クライアント（デスクトップ アプリ）。ビルドのときにシークレットから書き出す（packaging/recorder.spec）。
# デスクトップ アプリのクライアントの secret は、Google も秘密として扱わない（PKCE で守る）
CLIENT_FILE = "google_client.json"
CLIENT_ENV = "AEGIS_RECORDER_GOOGLE_CLIENT"  # 開発中に、クライアントの JSON のパスを指す


def credentials_path() -> Path:
    return app_home() / "recorder" / "google.json"


def bundled_client(env=None) -> Path | None:
    """同梱の OAuth クライアントの JSON。開発中は CLIENT_ENV で指せる。無ければ None。"""
    env = os.environ if env is None else env
    if env.get(CLIENT_ENV):
        p = Path(env[CLIENT_ENV])
        return p if p.is_file() else None
    b = bundle_dir()
    base = (b / "aegis") if b is not None else Path(__file__).resolve().parents[1]
    p = base / "assets" / "recorder" / CLIENT_FILE
    return p if p.is_file() else None


# ---------------------------------------------------------------------- サインイン（録画サーバーで最初に 1 度）

def read_client(path: Path) -> tuple[str, str]:
    """Google Cloud で作った「デスクトップ アプリ」の OAuth クライアントの JSON から、id と secret を読む。"""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8-sig"))
        c = d.get("installed") or d.get("web") or d
        return str(c["client_id"]), str(c["client_secret"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise DriveError(f"OAuth クライアントの JSON を読めませんでした（{path}）。Google Cloud の「認証情報」から"
                         "ダウンロードした、デスクトップ アプリ用のファイルを渡してください。") from e


def auth_url(client_id: str, redirect_uri: str, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def _token_request(fields: dict, opener=None) -> dict:
    req = urllib.request.Request(TOKEN_URL, data=urlencode(fields).encode(), method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    try:
        with _open(req, TIMEOUT, opener) as res:
            return json.loads(res.read(64 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise _error(e, "サインイン") from e
    except (OSError, ValueError) as e:
        raise DriveError(f"Google に届きませんでした（{e}）") from e


def login(client_json: Path | None = None, *, open_browser=webbrowser.open, opener=None, timeout: float = 900.0,
          save_to: Path | None = None, say=print) -> Path:
    """ブラウザで Google にサインインしてもらい、更新用のトークンを保存する。サインインそのものは人が行う。

    client_json を渡さなければ、同梱の OAuth クライアント（bundled_client）を使う。
    """
    client_json = client_json or bundled_client()
    if client_json is None:
        raise DriveError("この版には Google のサインインの設定が入っていません。OAuth クライアントの JSON を選んでください。")
    client_id, client_secret = read_client(client_json)
    state, verifier = secrets.token_urlsafe(16), secrets.token_urlsafe(48)
    got: dict = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 10  # ブラウザが先回りして開く、何も送ってこない接続で止まらないようにする

        def do_GET(self):  # noqa: N802
            q = parse_qs(urlparse(self.path).query)
            if q.get("state", [""])[0] == state:
                got.update(code=q.get("code", [""])[0], error=q.get("error", [""])[0])
            body = "AEGIS: サインインを受け取りました。この画面は閉じてかまいません。".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # 記録に URL（認可コード）を残さない
            pass

    # 接続ごとに別のスレッドで受ける。1 本ずつ受けると、ブラウザの空の接続に詰まって戻りの合図を読めない
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    redirect = f"http://127.0.0.1:{server.server_address[1]}"
    url = auth_url(client_id, redirect, state, verifier)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        say("この PC のブラウザで、録画を置く Google アカウントにサインインして、許可してください（15 分以内）。")
        say("許可のあと Google はこの PC の中へ戻ってくるので、ほかの PC やスマホで開いて許可しても届きません。")
        say(f"ブラウザが開かないときは、この URL を開いてください:\n{url}")
        open_browser(url)
        end = time.monotonic() + timeout
        while not got and time.monotonic() < end:
            time.sleep(0.2)
    finally:
        server.shutdown()
        server.server_close()
    if not got.get("code"):
        raise DriveError("サインインが済みませんでした" + (f"（{got['error']}）" if got.get("error") else "（時間切れ）") + "。")
    d = _token_request({"client_id": client_id, "client_secret": client_secret, "code": got["code"],
                        "code_verifier": verifier, "grant_type": "authorization_code", "redirect_uri": redirect}, opener)
    if not d.get("refresh_token"):
        raise DriveError("Google から更新用のトークンが返りませんでした。もう一度試してください。")
    path = save_to or credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"client_id": client_id, "client_secret": client_secret,
                                "refresh_token": d["refresh_token"]}), encoding="utf-8")
    return path


class Drive:
    """録画用の Google アカウントのドライブ。opener・clock・sleep はテストで差し替える。"""

    def __init__(self, credentials: dict, opener=None, clock=time.monotonic, sleep=time.sleep):
        self.cred = credentials
        self.opener = opener
        self.clock = clock
        self.sleep = sleep
        self._token = ""
        self._token_until = 0.0
        self._folder = ""
        self._lock = threading.Lock()

    @classmethod
    def load(cls, path: Path | None = None, **kw) -> "Drive":
        path = path or credentials_path()
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            if not all(d.get(k) for k in ("client_id", "client_secret", "refresh_token")):
                raise ValueError("足りない項目があります")
        except (OSError, ValueError, AttributeError) as e:
            raise DriveError("Google Drive へのサインインがまだです。録画係の設定画面で「Google でサインイン」を"
                             "押してください。") from e
        return cls(d, **kw)

    def _access_token(self) -> str:
        with self._lock:
            if not self._token or self.clock() >= self._token_until:
                d = _token_request({"client_id": self.cred["client_id"], "client_secret": self.cred["client_secret"],
                                    "refresh_token": self.cred["refresh_token"], "grant_type": "refresh_token"},
                                   self.opener)
                self._token = str(d["access_token"])
                self._token_until = self.clock() + max(60.0, float(d.get("expires_in", 3600)) - 300.0)
            return self._token

    def _request(self, method: str, url: str, data: bytes | None = None, headers: dict | None = None,
                 timeout: float = TIMEOUT):
        h = {"Authorization": f"Bearer {self._access_token()}"}
        h.update(headers or {})
        return _open(urllib.request.Request(url, data=data, method=method, headers=h), timeout, self.opener)

    def _json(self, method: str, url: str, body: dict | None = None, what: str = "アクセス") -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json; charset=utf-8"} if body is not None else {}
        try:
            with self._request(method, url, data, headers) as res:
                raw = res.read(4 * 1024 * 1024)
            return json.loads(raw.decode("utf-8")) if raw else {}
        except urllib.error.HTTPError as e:
            raise _error(e, what) from e
        except (OSError, ValueError) as e:
            raise DriveError(f"Google Drive に届きませんでした（{e}）") from e

    # ---- 置き場のフォルダ
    def folder(self) -> str:
        """録画を入れる専用のフォルダの id。無ければ作る（前に作ったものがあれば、それを使う）。"""
        if not self._folder:
            q = urlencode({"q": f"mimeType = '{FOLDER_MIME}' and name = '{FOLDER_NAME}' and trashed = false",
                           "fields": "files(id)", "pageSize": "10", "spaces": "drive"})
            found = self._json("GET", f"{API}/files?{q}").get("files", [])
            if found:
                self._folder = str(found[0]["id"])
            else:
                d = self._json("POST", f"{API}/files", {"name": FOLDER_NAME, "mimeType": FOLDER_MIME}, "フォルダを作ることが")
                self._folder = str(d["id"])
        return self._folder

    # ---- 上げる
    def upload(self, path: Path, name: str | None = None, progress=None, chunk: int = CHUNK) -> str:
        """録画を上げ、リンクを知っている人が受け取れるようにして、ファイルの id を返す。"""
        total = path.stat().st_size
        session = self._start_upload(name or path.name, total, self.folder())
        sent, failures, file_id = 0, 0, ""
        with open(path, "rb") as f:
            while not file_id:
                f.seek(sent)
                data = f.read(chunk)
                try:
                    done, sent = self._put_chunk(session, data, sent, total)
                    failures = 0
                    if progress:
                        progress(sent, total)
                    if done:
                        file_id = done
                except DriveError as e:
                    if e.status in (400, 401, 403, 404) or failures + 1 >= UPLOAD_TRIES:
                        raise
                    failures += 1
                    log.warning("Google Drive へ上げる途中で切れました。続きから送り直します: %s", e)
                    self.sleep(min(60.0, 3.0 * failures))
                    sent = self._uploaded_so_far(session, total, sent)
        try:
            self._json("POST", f"{API}/files/{quote(file_id)}/permissions", {"role": "reader", "type": "anyone"},
                       "共有の設定を")
        except DriveError as e:
            # 渡せない録画を Drive に残さない（録画は録画サーバーに残っている）
            try:
                self.delete(file_id)
            except DriveError:
                pass
            if e.status == 403:
                raise DriveError("録画を「リンクを知っている人が受け取れる」にできませんでした。Google Workspace の管理者の設定で、"
                                 "組織の外へのリンク共有が止められていないか確かめてください。", status=403, reason=e.reason) from e
            raise
        return file_id

    def _start_upload(self, name: str, total: int, folder: str) -> str:
        try:
            with self._request("POST", UPLOAD_API + "?uploadType=resumable",
                               json.dumps({"name": name, "parents": [folder]}).encode("utf-8"),
                               {"Content-Type": "application/json; charset=utf-8",
                                "X-Upload-Content-Type": "application/octet-stream",
                                "X-Upload-Content-Length": str(total)}) as res:
                session = res.headers.get("Location")
        except urllib.error.HTTPError as e:
            raise _error(e, "録画を上げ始めることが") from e
        except OSError as e:
            raise DriveError(f"Google Drive に届きませんでした（{e}）") from e
        if not session:
            raise DriveError("Google Drive が、上げる先を返しませんでした。")
        return session

    def _put_chunk(self, session: str, data: bytes, start: int, total: int) -> tuple[str, int]:
        """1 回分を送る。（全部届いたときのファイルの id, 届いた所まで）を返す。"""
        rng = f"bytes {start}-{start + len(data) - 1}/{total}" if data else f"bytes */{total}"
        req = urllib.request.Request(session, data=data, method="PUT",
                                     headers={"Content-Range": rng, "Content-Type": "application/octet-stream"})
        try:
            with _open(req, CHUNK_TIMEOUT, self.opener) as res:
                d = json.loads(res.read(1024 * 1024).decode("utf-8"))
                return str(d["id"]), total
        except urllib.error.HTTPError as e:
            if e.code == 308:  # まだ続きがある。Range が届いた所を教えてくれる
                r = e.headers.get("Range") or ""
                return "", int(r.rsplit("-", 1)[1]) + 1 if "-" in r else 0
            raise _error(e, "録画を上げることが") from e
        except (OSError, ValueError, KeyError) as e:
            raise DriveError(f"Google Drive へ上げる途中で切れました（{e}）") from e

    def _uploaded_so_far(self, session: str, total: int, fallback: int) -> int:
        try:
            done, sent = self._put_chunk(session, b"", 0, total)
            return total if done else sent
        except DriveError:
            return fallback

    # ---- 消す
    def delete(self, file_id: str) -> None:
        try:
            with self._request("DELETE", f"{API}/files/{quote(file_id)}") as res:
                res.read(1024)
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise _error(e, "録画を消すことが") from e
        except OSError as e:
            raise DriveError(f"Google Drive に届きませんでした（{e}）") from e

    def purge(self, now: datetime | None = None, keep: timedelta = KEEP) -> int:
        """上げてから 3 日過ぎた録画を消す（ごみ箱に残さない）。見えるのは、このアプリが上げたファイルだけ。

        専用のフォルダの中だけを対象にし、フォルダそのものは消さない。
        """
        cutoff = ((now or datetime.now(timezone.utc)) - keep).strftime("%Y-%m-%dT%H:%M:%SZ")
        q = urlencode({"q": f"'{self.folder()}' in parents and mimeType != '{FOLDER_MIME}' and "
                            f"createdTime < '{cutoff}' and trashed = false", "fields": "files(id,name)",
                       "pageSize": "200", "spaces": "drive"})
        removed = 0
        for f in self._json("GET", f"{API}/files?{q}").get("files", []):
            self.delete(str(f["id"]))
            log.info("Google Drive の古い録画を消しました: %s", f.get("name"))
            removed += 1
        return removed

    def whoami(self) -> tuple[str, int, int]:
        """（アカウントのメールアドレス, 使っている量, 上限）。サインインの確かめに使う。"""
        d = self._json("GET", f"{API}/about?fields=user(emailAddress),storageQuota(limit,usage)")
        quota = d.get("storageQuota") or {}
        return str((d.get("user") or {}).get("emailAddress") or ""), int(quota.get("usage") or 0), int(quota.get("limit") or 0)


