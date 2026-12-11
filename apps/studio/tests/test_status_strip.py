"""進行中の作業は、窓の下端のステータス 1 か所にだけ出す（ADR 0230）。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import capture  # noqa: E402
from aegis.remote import relay, session  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_何も無いときは待機中と出し_出したものだけ並べる(qapp):
    from aegis.ui.status import Item, StatusStrip
    s = StatusStrip()
    assert not s.idle.isHidden()
    s.set("receive", Item("録画を受け取っています", 0.5))
    assert s.idle.isHidden() and s.text("receive") == "録画を受け取っています"
    assert not s._entries["receive"].bar.isHidden() and s._entries["receive"].bar.value() == 500
    s.set("analysis", Item("2 試合が解析の順番待ち"))
    assert s._entries["analysis"].bar.isHidden()
    s.clear("receive")
    s.set("analysis", None)
    assert not s.idle.isHidden() and s.text("receive") == "" and s.text("analysis") == ""


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    from aegis import settings, tutorial, update
    monkeypatch.setattr(update, "auto_check_enabled", lambda: False)
    settings.set_flag(tutorial.SEEN_FLAG, True)
    from aegis.ui import app
    w = app.MainWindow()
    yield w
    w.capture_page.shutdown()
    w.deleteLater()


def test_帯は画面の束の外にあり_どの画面でも見える(win):
    assert win.status.parent() is win.centralWidget()
    assert not win.stack.isAncestorOf(win.status)
    for show in (win.show_capture, win.show_inquiry, win.show_home):
        show()
        assert not win.status.isHidden()


class _Rec:
    def __init__(self, rv):
        self.rv = rv
        self.saved = []

    def receiving(self):
        return self.rv


def test_録画の受け取りは録画の枠ではなく下のステータスに出す(win, monkeypatch):
    from aegis.remote.session import Receiving
    p = win.capture_page
    p.mode = "remote"
    p.remote = _Rec(Receiving(1, "match.mp4", 512 * 1024 ** 2, 1024 ** 3))
    p._set_status(capture.Status(True, True, False))
    p._render()
    assert "受け取っています" in win.status.text("receive")
    assert "受け取" not in p.rec_saved.text() and "受け取" not in p.rec_state.text()
    assert win.status.item("receive").progress == pytest.approx(0.5)
    # 受け取り終えたら消える
    p.remote = _Rec(Receiving(0))
    p._render()
    assert win.status.text("receive") == ""


def test_準備の途中の文も下のステータスに出す(win):
    p = win.capture_page
    p._choose_mode("local")
    p._busy = "prepare"
    p._render()
    assert "準備しています" in win.status.text("capture")
    assert "準備しています" not in p.rec_state.text()
    p._busy = None
    p._render()
    assert win.status.text("capture") == ""


def test_解析の進み具合は下のステータスに出す(win, tmp_path, monkeypatch):
    from types import SimpleNamespace
    m = SimpleNamespace(name="練習試合", analysis=SimpleNamespace(status="detecting", progress=0.42))
    monkeypatch.setattr(type(win.queue), "current", property(lambda self: m))
    monkeypatch.setattr(type(win.queue), "waiting", property(lambda self: 2))
    win._show_analysis_status()
    t = win.status.text("analysis")
    assert "練習試合" in t and "42%" in t and "2 試合" in t
    monkeypatch.setattr(type(win.queue), "paused", property(lambda self: True))
    win._show_analysis_status()
    assert "休んで" in win.status.text("analysis") and win.status.item("analysis").progress is None
