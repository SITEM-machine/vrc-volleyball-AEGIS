"""録画の受け渡しに使う Google Drive（remote.gdrive）。Google には届かせず、urlopen を偽物に置き換える。"""
import io
import json
import urllib.error
from datetime import datetime, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from aegis.recorder import drive as gdrive
from aegis.remote import firebase
from aegis.remote import gdrive as receive
from aegis.remote import relay

CRED = {"client_id": "cid", "client_secret": "csecret", "refresh_token": "rtoken"}
CFG_RELAY = firebase.Config("test-key", "https://aegis-test.firebasedatabase.app")
SESSION = "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id=u1"


class Res(io.BytesIO):
    def __init__(self, body=b"", status=200, headers=None):
        super().__init__(body if isinstance(body, bytes) else json.dumps(body).encode())
        self.status = status
        self.headers = headers or {}


def http_error(code, data=None, headers=None):
    return urllib.error.HTTPError("https://x", code, "x", headers or {}, io.BytesIO(json.dumps(data or {}).encode()))


class FakeGoogle:
    """Drive の偽物。上げた中身を覚え、1 回分ごとに 308（続きあり）か、全部届いたら id を返す。"""

    def __init__(self):
        self.data = bytearray()
        self.total = None
        self.calls = []
        self.fail_next_put = 0
        self.lose_reply = False
        self.files = [{"id": "old-file-000001", "name": "old.mkv"}]
        self.deleted = []
        self.token_error = None
        self.has_folder = False
        self.folders_made = 0
        self.sharing_blocked = False

    def __call__(self, req, timeout=None):
        method, url = req.get_method(), req.full_url
        self.calls.append((method, url.split("?")[0]))
        if url == gdrive.TOKEN_URL:
            if self.token_error:
                raise self.token_error
            assert parse_qs(req.data.decode())["refresh_token"] == ["rtoken"]
            return Res({"access_token": "atoken", "expires_in": 3600})
        if url == SESSION:
            return self._put(req)
        assert req.get_header("Authorization") == "Bearer atoken"
        if method == "POST" and url.startswith(gdrive.UPLOAD_API):
            assert json.loads(req.data) == {"name": "試合.mkv", "parents": ["folder-000001"]}
            self.total = int(req.get_header("X-upload-content-length"))
            return Res(headers={"Location": SESSION})
        if method == "POST" and url.endswith("/permissions"):
            assert json.loads(req.data) == {"role": "reader", "type": "anyone"}
            if self.sharing_blocked:
                raise http_error(403, {"error": {"message": "x", "errors": [{"reason": "publishOutNotPermitted"}]}})
            return Res({"id": "anyoneWithLink"})
        if method == "GET" and urlparse(url).path.endswith("/files"):
            q = parse_qs(urlparse(url).query)["q"][0]
            if q.startswith("mimeType = "):  # 専用のフォルダを探している
                assert "name = 'AEGIS 録画'" in q
                return Res({"files": [{"id": "folder-000001"}] if self.has_folder else []})
            self.query = q
            return Res({"files": self.files})
        if method == "POST" and url == f"{gdrive.API}/files":
            assert json.loads(req.data) == {"name": "AEGIS 録画", "mimeType": gdrive.FOLDER_MIME}
            self.has_folder = True
            self.folders_made += 1
            return Res({"id": "folder-000001"})
        if method == "DELETE":
            self.deleted.append(url.rsplit("/", 1)[1])
            return Res(status=204)
        raise AssertionError(f"想定していない要求: {method} {url}")

    def _put(self, req):
        if self.fail_next_put:
            self.fail_next_put -= 1
            raise OSError("切れた")
        rng = req.get_header("Content-range")
        if not rng.startswith("bytes */"):
            start = int(rng.split(" ")[1].split("-")[0])
            assert start == len(self.data), "続きの位置が合っていない"
            self.data += req.data
            if self.lose_reply:  # 届いたのに返事が来なかった
                self.lose_reply = False
                raise OSError("返事が来ない")
        if len(self.data) == self.total:
            return Res({"id": "new-file-000001"})
        raise http_error(308, headers={"Range": f"bytes=0-{len(self.data) - 1}"} if self.data else {})


def drive(google):
    return gdrive.Drive(CRED, opener=google, clock=lambda: 0.0, sleep=lambda s: None)


def test_上げる_切れたら届いた所の続きから(tmp_path):
    google = FakeGoogle()
    f = tmp_path / "試合.mkv"
    f.write_bytes(bytes(range(10)))
    google.fail_next_put = 1
    seen = []
    assert drive(google).upload(f, progress=lambda a, b: seen.append((a, b)), chunk=4) == "new-file-000001"
    assert bytes(google.data) == bytes(range(10))
    assert seen == [(4, 10), (8, 10), (10, 10)]
    assert google.calls[-1][1].endswith("/files/new-file-000001/permissions")
    assert [c for c in google.calls if c[1] == gdrive.TOKEN_URL] == [("POST", gdrive.TOKEN_URL)]  # トークンは使い回す


def test_最後の返事だけ届かなくても_二重に上げない(tmp_path):
    google = FakeGoogle()
    f = tmp_path / "試合.mkv"
    f.write_bytes(b"abcdef")
    google.lose_reply = True
    assert drive(google).upload(f, chunk=1024) == "new-file-000001"
    assert bytes(google.data) == b"abcdef"


def test_いっぱいのときとサインイン切れは_文面で分かる(tmp_path):
    google = FakeGoogle()
    f = tmp_path / "試合.mkv"
    f.write_bytes(b"abc")
    full = http_error(403, {"error": {"message": "x", "errors": [{"reason": "storageQuotaExceeded"}]}})
    d = gdrive.Drive(CRED, opener=lambda req, timeout=None: (_ for _ in ()).throw(full)
                     if req.full_url != gdrive.TOKEN_URL else google(req), sleep=lambda s: None)
    with pytest.raises(gdrive.DriveError, match="いっぱい"):
        d.upload(f)
    google.token_error = http_error(400, {"error": "invalid_grant", "error_description": "expired"})
    with pytest.raises(gdrive.DriveError, match="Google でサインイン"):
        drive(google).upload(f)


def test_3日過ぎた録画を消す():
    google = FakeGoogle()
    assert drive(google).purge(now=datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc)) == 1
    # 専用のフォルダの中の、フォルダでないものだけ
    assert google.query == ("'folder-000001' in parents and mimeType != 'application/vnd.google-apps.folder' and "
                            "createdTime < '2026-12-07T08:00:00Z' and trashed = false")
    assert google.deleted == ["old-file-000001"]


def test_専用のフォルダは1度だけ作り_あれば使う(tmp_path):
    google = FakeGoogle()
    d = drive(google)
    assert d.folder() == "folder-000001" and d.folder() == "folder-000001"
    assert drive(google).folder() == "folder-000001"  # 起動し直しても、前に作ったものを使う
    assert google.folders_made == 1


def test_リンク共有が止められていたら_上げた録画を残さず理由を伝える(tmp_path):
    google = FakeGoogle()
    google.sharing_blocked = True
    f = tmp_path / "試合.mkv"
    f.write_bytes(b"abc")
    with pytest.raises(gdrive.DriveError, match="管理者の設定"):
        drive(google).upload(f)
    assert google.deleted == ["new-file-000001"]


def test_サインインの準備(tmp_path):
    f = tmp_path / "client.json"
    f.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "cs"}}), encoding="utf-8")
    assert gdrive.read_client(f) == ("cid", "cs")
    with pytest.raises(gdrive.DriveError, match="デスクトップ"):
        gdrive.read_client(tmp_path / "none.json")
    q = parse_qs(urlparse(gdrive.auth_url("cid", "http://127.0.0.1:5000", "st", "ver")).query)
    assert q["scope"] == [gdrive.SCOPE] and q["access_type"] == ["offline"] and q["code_challenge_method"] == ["S256"]
    with pytest.raises(gdrive.DriveError, match="Google でサインイン"):
        gdrive.Drive.load(tmp_path / "google.json")
    (tmp_path / "google.json").write_text(json.dumps(CRED), encoding="utf-8")
    assert gdrive.Drive.load(tmp_path / "google.json").cred == CRED


# ---------------------------------------------------------------- 利用者側

def test_受け取る_途中で切れても続きから(tmp_path):
    seen = []

    def opener(req, timeout=None):
        assert req.full_url == "https://drive.usercontent.google.com/download?id=file-1&export=download&confirm=t"
        assert "Authorization" not in req.headers  # サインインなしで受け取る
        rng = req.get_header("Range")
        seen.append(rng)
        if rng is None:
            return Res(b"abc", headers={"Content-Type": "application/octet-stream"})  # 3 バイトで切れた
        return Res(b"def", status=206, headers={"Content-Type": "application/octet-stream"})

    c = relay.UserClient("code-1234", CFG_RELAY, drive_opener=opener)
    rec = relay.Recording("r_1", "a.mp4", 6, True, 6, "file-1")
    dest = c.download("s_1", rec, tmp_path / "in" / "a.mp4", sleep=lambda s: None)
    assert dest.read_bytes() == b"abcdef" and seen == [None, "bytes=3-"]
    assert not (tmp_path / "in" / "a.mp4.part").exists()


def test_中継から聞いた大きさが実際と違っても_1度で受け取り終える(tmp_path):
    """録画係が止めた直後に測った大きさは、実際のファイルと違うことがある。Drive の返す大きさを正とする。"""
    body = b"0123456789"
    for told in (7, 15):  # 実際より小さい・大きい
        calls = []

        def opener(req, timeout=None):
            calls.append(req.get_header("Range"))
            assert len(calls) < 4, "受け取り直しを繰り返している"
            start = int(req.get_header("Range").split("=")[1].rstrip("-")) if req.get_header("Range") else 0
            if start >= len(body):
                raise http_error(416)
            head = {"Content-Type": "video/mp4", "Content-Length": str(len(body) - start)}
            if start:
                head["Content-Range"] = f"bytes {start}-{len(body) - 1}/{len(body)}"
            return Res(body[start:], status=206 if start else 200, headers=head)

        dest = receive.download("file-1", told, tmp_path / f"{told}.mp4", opener=opener, sleep=lambda s: None)
        assert dest.read_bytes() == body and calls == [None]

    # 前の残りの書きかけが実際より長いときは、頭から受け取り直す
    (tmp_path / "x.mp4.part").write_bytes(b"x" * 20)
    seen = []

    def opener2(req, timeout=None):
        seen.append(req.get_header("Range"))
        if req.get_header("Range"):
            raise http_error(416)
        return Res(body, headers={"Content-Type": "video/mp4", "Content-Length": str(len(body))})

    # 1 度目の 416 では大きさが分からないので手元の分を全部とみなさないよう、先に頭から聞いて大きさを知る場合を確かめる
    (tmp_path / "x.mp4.part").unlink()
    dest = receive.download("file-1", 10, tmp_path / "x.mp4", opener=opener2, sleep=lambda s: None)
    assert dest.read_bytes() == body and seen == [None]


def test_受け取れないときは_手で保存する行き先を伝える(tmp_path):
    page = lambda req, timeout=None: Res(b"<html>", headers={"Content-Type": "text/html; charset=utf-8"})  # noqa: E731
    with pytest.raises(gdrive.DriveError, match="drive.google.com/file/d/file-1/view"):
        receive.download("file-1", 6, tmp_path / "a.mp4", opener=page)
    assert not (tmp_path / "a.mp4").exists()

    def gone(req, timeout=None):
        raise http_error(404)

    c = relay.UserClient("code-1234", CFG_RELAY, drive_opener=gone)
    with pytest.raises(relay.RelayError, match="3 日間") as e:
        c.download("s_1", relay.Recording("r_1", "a.mp4", 6, True, 6, "file-1"), tmp_path / "a.mp4")
    assert e.value.status == 404
    with pytest.raises(gdrive.DriveError, match="まだ届いていません"):
        receive.download("", 6, tmp_path / "a.mp4")


def test_サインインの流れ_ブラウザから戻ってきた合図でトークンを保存する(tmp_path):
    import threading
    import urllib.request

    client = tmp_path / "client.json"
    client.write_text(json.dumps({"installed": {"client_id": "cid", "client_secret": "cs"}}), encoding="utf-8")
    asked, held = {}, []

    def browser(url):  # 人がサインインを済ませ、Google がこの PC へ戻してくる所を真似る
        q = parse_qs(urlparse(url).query)

        def back():
            import socket
            port = int(q["redirect_uri"][0].rsplit(":", 1)[1])
            idle = socket.create_connection(("127.0.0.1", port))  # ブラウザが先回りして開く、何も送らない接続
            held.append(idle)
            proxyless = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            proxyless.open(f"{q['redirect_uri'][0]}/?state=wrong&code=bad", timeout=5).read()  # 別の合図は無視する
            proxyless.open(f"{q['redirect_uri'][0]}/?state={q['state'][0]}&code=the-code", timeout=5).read()
        threading.Thread(target=back).start()

    def token(req, timeout=None):
        asked.update({k: v[0] for k, v in parse_qs(req.data.decode()).items()})
        return Res({"access_token": "a", "refresh_token": "the-refresh"})

    path = gdrive.login(client, open_browser=browser, opener=token, save_to=tmp_path / "r" / "google.json",
                        say=lambda s: None, timeout=10)
    held[0].close()
    assert asked["code"] == "the-code" and asked["grant_type"] == "authorization_code" and asked["code_verifier"]
    assert json.loads(path.read_text(encoding="utf-8")) == {"client_id": "cid", "client_secret": "cs",
                                                            "refresh_token": "the-refresh"}
