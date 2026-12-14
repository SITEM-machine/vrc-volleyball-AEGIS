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
    from aegis import eta
    monkeypatch.setattr(type(win.queue), "estimate", lambda self: eta.Estimate(eta.DETECT, 0.42, 7.5 * 60))
    win._show_analysis_status()
    t = win.status.text("analysis")
    assert "練習試合" in t and "42%" in t and "残り 約 8 分" in t and "2 試合" in t
    monkeypatch.setattr(type(win.queue), "paused", property(lambda self: True))
    win._show_analysis_status()
    assert "休んで" in win.status.text("analysis") and win.status.item("analysis").progress is None


def _analyzing(win, monkeypatch, tmp_path, n=1):
    """n 試合を作り、いちばん古い試合を解析中にする（ホームではいちばん下に並ぶ）。"""
    from aegis import eta
    from aegis.project import Match
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x")
    ms = [Match.create(f"試合{i}", str(src), 0, 99, 30.0, 3840, 1080) for i in range(n)]
    for i, m in enumerate(ms):
        (m.folder / "thumb.jpg").write_bytes(b"")
        m.created = f"2026-12-{10 + i:02d}T00:00:00"
        m.save()
        m.set_analysis("done", 1.0)
    cur = ms[0]
    cur.set_analysis("detecting", 0.3)
    monkeypatch.setattr(type(win.queue), "current", property(lambda self: cur))
    monkeypatch.setattr(type(win.queue), "waiting", property(lambda self: 0))
    monkeypatch.setattr(type(win.queue), "estimate", lambda self: eta.Estimate(eta.DETECT, 0.3, 12 * 60))
    return cur


def test_解析中のカードがホームに見えていれば_進み具合はカードに出し帯には出さない(win, tmp_path, monkeypatch):
    cur = _analyzing(win, monkeypatch, tmp_path)
    win.resize(1400, 900)
    win.show()
    win.show_home()
    QtWidgets.QApplication.processEvents()
    win._show_analysis_status()
    card = win.home.cards[str(cur.folder)]
    assert card.progress.pct.text() == "30%" and card.progress.left.text() == "残り 約 12 分"
    assert card.progress.bar.value() == 300
    assert win.home.progress_visible(str(cur.folder))
    assert win.status.text("analysis") == ""
    # ほかの画面へ行くと帯に出す
    win.show_capture()
    QtWidgets.QApplication.processEvents()
    t = win.status.text("analysis")
    assert "試合0" in t and "30%" in t and "残り 約 12 分" in t
    win.hide()


def test_解析中のカードが一覧の外にあれば_帯に出す(win, tmp_path, monkeypatch):
    cur = _analyzing(win, monkeypatch, tmp_path, n=9)
    win.resize(1000, 640)  # 2 列で 5 段。いちばん古い（解析中の）カードは下のほうで見えない
    win.show()
    win.show_home()
    QtWidgets.QApplication.processEvents()
    win._show_analysis_status()
    folder = str(cur.folder)
    assert not win.home.progress_visible(folder)
    assert "30%" in win.status.text("analysis")
    # スクロールしてカードが見えたら、帯から外す
    bar = win.home.scroll.verticalScrollBar()
    bar.setValue(bar.maximum())
    QtWidgets.QApplication.processEvents()
    assert win.home.progress_visible(folder)
    assert win.status.text("analysis") == ""
    win.hide()
