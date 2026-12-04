"""自動更新: 版の比較、latest.json の検査、落としたファイルの SHA-256 照合。"""
import hashlib
import json
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import pytest

from aegis import update
from aegis.update import Release, UpdateError


@pytest.mark.parametrize("cand,cur,newer", [
    ("0.2.0", "0.1.0", True), ("0.1.1", "0.1.0", True), ("1.0", "0.9.9", True),
    ("0.1.0", "0.1.0", False), ("0.1", "0.1.0", False), ("0.0.9", "0.1.0", False), ("v0.10.0", "0.9.0", True),
])
def test_is_newer(cand, cur, newer):
    assert update.is_newer(cand, cur) is newer


def _manifest(**kw):
    d = dict(version="0.2.0", url="https://example.com/AEGIS-Setup-0.2.0.exe", sha256="a" * 64, size=10)
    d.update(kw)
    return json.dumps(d).encode()


def test_parse_manifest_ok():
    r = update.parse_manifest(_manifest(sha256="A" * 64))
    assert r == Release("0.2.0", "https://example.com/AEGIS-Setup-0.2.0.exe", "a" * 64, 10)


@pytest.mark.parametrize("bad", [
    b"not json", _manifest(sha256="xyz"), _manifest(version="latest"),
    _manifest(url="http://example.com/setup.exe"),  # 外への http は許さない
    json.dumps({"version": "0.2.0"}).encode(),
])
def test_parse_manifest_rejects(bad):
    with pytest.raises(UpdateError):
        update.parse_manifest(bad)


@pytest.fixture
def server(tmp_path):
    handler = partial(SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield tmp_path, f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def _publish(root, base, version="0.2.0", body=b"installer-bytes" * 1000, sha=None):
    (root / f"AEGIS-Setup-{version}.exe").write_bytes(body)
    (root / "latest.json").write_text(json.dumps(dict(
        version=version, url=f"{base}/AEGIS-Setup-{version}.exe",
        sha256=sha or hashlib.sha256(body).hexdigest(), size=len(body))), encoding="utf-8")
    return f"{base}/latest.json"


def test_check_and_download(server, tmp_path, monkeypatch):
    root, base = server
    monkeypatch.setattr(update, "__version__", "0.1.0")
    r = update.check(_publish(root, base))
    assert r and r.version == "0.2.0"
    seen = []
    out = update.download(r, progress=lambda x: seen.append(x) or True, dest=tmp_path / "dl")
    assert out.read_bytes() == (root / "AEGIS-Setup-0.2.0.exe").read_bytes()
    assert seen[-1] == pytest.approx(1.0)


def test_check_returns_none_when_current(server, monkeypatch):
    root, base = server
    monkeypatch.setattr(update, "__version__", "0.2.0")
    assert update.check(_publish(root, base)) is None


def test_download_rejects_wrong_sha(server, tmp_path, monkeypatch):
    root, base = server
    monkeypatch.setattr(update, "__version__", "0.1.0")
    r = update.check(_publish(root, base, sha="0" * 64))
    with pytest.raises(UpdateError, match="SHA-256"):
        update.download(r, dest=tmp_path / "dl")
    assert list((tmp_path / "dl").iterdir()) == []  # 壊れたものは残さない


def test_download_can_be_cancelled(server, tmp_path, monkeypatch):
    root, base = server
    monkeypatch.setattr(update, "__version__", "0.1.0")
    monkeypatch.setattr(update, "CHUNK", 1024)
    r = update.check(_publish(root, base))
    with pytest.raises(InterruptedError):
        update.download(r, progress=lambda x: x < 0.3, dest=tmp_path / "dl")
    assert list((tmp_path / "dl").iterdir()) == []


def test_offline_is_update_error():
    with pytest.raises(UpdateError, match="確かめられません"):
        update.check("http://127.0.0.1:9/latest.json")


def test_check_asks_not_to_use_cached_answer(server, monkeypatch):
    # GitHub は releases/latest/download の転送先を User-Agent ごとにしばらく覚えていて、
    # 新しい版を出した直後も古い版の latest.json へ送ることがある。キャッシュを使わないよう頼む
    root, base = server
    monkeypatch.setattr(update, "__version__", "0.1.0")
    sent = []
    real = update.urllib.request.urlopen
    monkeypatch.setattr(update.urllib.request, "urlopen", lambda req, timeout: sent.append(req) or real(req, timeout=timeout))
    update.check(_publish(root, base))
    assert sent[0].get_header("Cache-control") == "no-cache"
    assert sent[0].get_header("Pragma") == "no-cache"
