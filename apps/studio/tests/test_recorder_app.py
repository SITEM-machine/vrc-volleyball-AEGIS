"""録画係の設定画面（recorder.app）の、画面に依存しない部分と、画面が開くこと（ADR 0242）。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aegis import update  # noqa: E402
from aegis.recorder import app, autostart, drive  # noqa: E402


def test_合言葉は前後の空白を外して保存し_形が違えば断る(tmp_path):
    path = tmp_path / "recorder" / "token.txt"
    assert not app.token_saved(path)
    with pytest.raises(ValueError, match="形が違います"):
        app.save_token("short", path)
    with pytest.raises(ValueError):
        app.save_token("abcdefgh ijklmnopqrst", path)  # 途中に空白（2 つ貼った など）
    app.save_token("  0123456789abcdef0123  \n", path)
    assert path.read_text(encoding="utf-8") == "0123456789abcdef0123\n"
    assert app.token_saved(path)


def test_VRChatのログから最後にログインしたアカウントを読む(tmp_path):
    assert app.vrchat_account(tmp_path) is None
    (tmp_path / "output_log_2026-12-14_10-00-00.txt").write_text(
        "2026.12.14 10:00:01 Log - post login checks for 古い人 (usr_11111111-1111-1111-1111-111111111111)\n", encoding="utf-8")
    (tmp_path / "output_log_2026-12-15_10-00-00.txt").write_text(
        "2026.12.15 10:00:01 Log - post login checks for aegis-staff (usr_27f948fd-09da-47f0-84eb-bd3f0a9c6863)\n",
        encoding="utf-8")
    assert app.vrchat_account(tmp_path) == "aegis-staff"


def test_録画係が動いているかは_serveの鍵で見る(tmp_path):
    lock = tmp_path / "serve.lock"
    assert not app.serve_running(lock)
    import subprocess
    import sys
    from pathlib import Path
    # 別のプロセスが鍵を持っているあいだは「動いている」
    p = subprocess.Popen([sys.executable, "-c",
                          "import sys,time; from pathlib import Path; from aegis.recorder import autostart as a\n"
                          "with a.single_instance(Path(sys.argv[1])) as ok:\n print('held', flush=True); time.sleep(30)",
                          str(lock)], cwd=Path(__file__).resolve().parents[1], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "held"
        assert app.serve_running(lock)
    finally:
        p.kill()
        p.wait()


def test_記録の終わりの数行(tmp_path):
    log = tmp_path / "recorder.log"
    assert app.log_tail(log) == []
    log.write_text("\n".join(f"行 {i}" for i in range(20)), encoding="utf-8")
    assert app.log_tail(log, 3) == ["行 17", "行 18", "行 19"]


def test_更新は録画係の版と_録画係用のlatestで比べる(monkeypatch):
    monkeypatch.delenv("AEGIS_RECORDER_UPDATE_URL", raising=False)
    assert "recorder-latest" in app.manifest_url() and app.manifest_url() != update.MANIFEST_URL
    assert update.is_newer("1.0.1", "1.0.0") and not update.is_newer("0.1.99", "1.0.0")
    seen = {}

    class Res:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return (b'{"version": "1.0.1", "url": "https://example.com/AEGIS-Recorder-Setup-1.0.1.exe",'
                    b' "sha256": "' + b"0" * 64 + b'", "size": 10}')

    monkeypatch.setattr(update, "_open", lambda url: seen.setdefault("url", url) and Res())
    assert update.check("https://example.com/recorder-latest.json", current="1.0.0").version == "1.0.1"
    assert update.check("https://example.com/recorder-latest.json", current="1.0.1") is None
    assert seen["url"] == "https://example.com/recorder-latest.json"


def test_同梱のOAuthクライアントを探す(tmp_path, monkeypatch):
    f = tmp_path / "c.json"
    assert drive.bundled_client({drive.CLIENT_ENV: str(f)}) is None
    f.write_text('{"installed": {"client_id": "cid", "client_secret": "cs"}}', encoding="utf-8")
    assert drive.bundled_client({drive.CLIENT_ENV: str(f)}) == f
    with pytest.raises(drive.DriveError, match="サインインの設定が入っていません"):
        monkeypatch.setattr(drive, "bundled_client", lambda env=None: None)
        drive.login(None)


def test_自動起動の様子は_Windows以外では_オフとして扱う(monkeypatch):
    def boom(*a, **k):
        raise autostart.AutostartError("schtasks が無い")

    monkeypatch.setattr(autostart, "query", boom)
    assert app.autostart_on() is False


def test_設定画面が開く(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication

    monkeypatch.setenv("AEGIS_HOME", str(tmp_path))
    monkeypatch.setattr(app, "autostart_on", lambda: False)
    monkeypatch.setattr(app, "google_state", lambda: None)
    qapp = QApplication.instance() or QApplication([])
    w = app.RecorderWindow()
    w.show()
    qapp.processEvents()
    assert "止まっています" in w.state.text()
    assert w.s_token.state.text() == "まだです"
    w.close()
