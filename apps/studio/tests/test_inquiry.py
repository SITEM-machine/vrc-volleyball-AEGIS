"""問い合わせ: 入力の確かめ、ログのユーザー名を伏せる、中継への送信、ブラウザで開く URL。"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import pytest

from aegis import inquiry
from aegis.inquiry import Inquiry, InquiryError


def _q(**kw):
    d = dict(category="bug", title="取り込みが止まる", body="解析をはじめるを押すと 0% のまま進みません。")
    d.update(kw)
    return Inquiry(**d)


def test_validate_ok():
    assert inquiry.validate(_q()) == []


@pytest.mark.parametrize("kw,word", [
    (dict(category="spam"), "種類"),
    (dict(title="  "), "件名"),
    (dict(title="あ" * (inquiry.TITLE_MAX + 1)), "件名"),
    (dict(body="短い"), "内容"),
    (dict(body="あ" * (inquiry.BODY_MAX + 1)), "内容"),
])
def test_validate_ng(kw, word):
    errs = inquiry.validate(_q(**kw))
    assert len(errs) == 1 and word in errs[0]


@pytest.mark.parametrize("body,text", [
    ("", "0 / 4000"),
    ("  abc\n", "3 / 4000"),  # 前後の空白・改行は数えない
    ("あいう", "3 / 4000"),  # 日本語も 1 文字ずつ
])
def test_body_count_text(body, text):
    assert inquiry.body_count_text(body) == (text, False)


def test_body_count_text_limit():
    assert inquiry.body_count_text("あ" * inquiry.BODY_MAX) == (f"{inquiry.BODY_MAX} / {inquiry.BODY_MAX}", False)
    assert inquiry.body_count_text("あ" * (inquiry.BODY_MAX + 1))[1] is True


@pytest.mark.parametrize("n", [inquiry.BODY_MAX, inquiry.BODY_MAX + 1])
def test_body_count_matches_validate(n):
    """画面の「超えている」と、送るときの「長すぎる」が同じ入力で食い違わない。"""
    body = "\n " + "あ" * n + " \n"
    over = inquiry.body_count_text(body)[1]
    too_long = any("までにしてください" in e for e in inquiry.validate(_q(body=body)))
    assert over == too_long == (n > inquiry.BODY_MAX)


def test_mask_personal(monkeypatch):
    monkeypatch.setenv("USERNAME", "sanad")
    text = r"C:\Users\sanad\AppData\Local\AEGIS\matches\a.mp4 と /home/taro/x と C:/Users/Bob Smith/y と SANAD"
    out = inquiry.mask_personal(text)
    assert "sanad" not in out.lower() and "taro" not in out and "Bob Smith" not in out
    assert r"C:\Users\<user>\AppData" in out and "/home/<user>/x" in out


def test_read_log_tail(tmp_path, monkeypatch):
    monkeypatch.setenv("USERNAME", "someone")
    p = tmp_path / "aegis.log"
    p.write_text("\n".join(f"line {i} C:\\Users\\someone\\x" for i in range(500)), encoding="utf-8")
    tail = inquiry.read_log_tail(p, lines=5)
    assert tail.splitlines()[0].startswith("line 495") and len(tail.splitlines()) == 5
    assert "someone" not in tail
    assert inquiry.read_log_tail(tmp_path / "none.log") == ""


def test_payload_has_no_log_unless_attached():
    assert "log" not in inquiry.payload(_q())
    assert inquiry.payload(_q(log_tail="x"))["log"] == "x"


class _Relay(BaseHTTPRequestHandler):
    status = 201
    reply = {"number": 42, "url": "https://github.com/x/y/issues/42"}
    received: list = []

    def do_POST(self):  # noqa: N802
        n = int(self.headers["Content-Length"])
        type(self).received.append(json.loads(self.rfile.read(n).decode("utf-8")))
        body = json.dumps(self.reply if self.status < 400 else {"error": "bad"}).encode()
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def relay():
    _Relay.received = []
    _Relay.status = 201
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Relay)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/inquiry"
    srv.shutdown()


def test_send_ok(relay):
    s = inquiry.send(_q(), relay)
    assert (s.number, s.url) == (42, "https://github.com/x/y/issues/42")
    got = _Relay.received[0]
    assert got["category"] == "bug" and got["title"] == "取り込みが止まる" and got["app_version"]


def test_send_rate_limited(relay):
    _Relay.status = 429
    with pytest.raises(InquiryError, match="しばらく待って"):
        inquiry.send(_q(), relay)


def test_send_error_detail(relay):
    _Relay.status = 400
    with pytest.raises(InquiryError, match="400：bad"):
        inquiry.send(_q(), relay)


def test_send_rejects_invalid_and_unsafe():
    with pytest.raises(InquiryError, match="件名"):
        inquiry.send(_q(title=""), "https://example.com")
    with pytest.raises(InquiryError, match="安全"):
        inquiry.send(_q(), "http://example.com/inquiry")


def test_relay_enabled_by_env(monkeypatch):
    monkeypatch.setattr(inquiry, "INQUIRY_URL", "")
    monkeypatch.delenv("AEGIS_INQUIRY_URL", raising=False)
    assert not inquiry.relay_enabled()
    monkeypatch.setenv("AEGIS_INQUIRY_URL", "https://relay.example.com/inquiry")
    assert inquiry.relay_enabled()


def test_browser_url():
    url = inquiry.browser_url(_q(log_tail="ログ"))
    u = urlparse(url)
    assert u.netloc == "github.com" and u.path == f"/{inquiry.REPO}/issues/new"
    qs = parse_qs(u.query)
    assert qs["title"] == ["[不具合の報告] 取り込みが止まる"]
    assert "解析をはじめる" in qs["body"][0] and "ログ" in qs["body"][0] and "labels" not in qs


def test_browser_url_shrinks_long_body():
    url = inquiry.browser_url(_q(body="あ" * inquiry.BODY_MAX, log_tail="x" * 5000))
    assert len(url) <= inquiry.BROWSER_URL_MAX
    assert "途中まで" in parse_qs(urlparse(url).query)["body"][0]
