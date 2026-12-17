"""処理が動いているあいだの印（回る輪・解析中のサムネイルをなぞる光の帯、ADR 0232）。"""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis.project import Match  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def _motion_on():
    from aegis.ui import motion
    motion.suspend(False)
    yield
    motion.suspend(False)


def test_時計は見えている印があるときだけ動き_録画中は止まる(qapp):
    from aegis.ui import motion
    host = QtWidgets.QWidget()
    sp = motion.Spinner(14, parent=host)
    assert not motion.ticker_running()
    host.show()
    assert motion.ticker_running()
    motion.suspend(True)  # 録画のあいだ
    assert not motion.ticker_running()
    sp.grab()  # 止まった形でも描ける
    motion.suspend(False)
    assert motion.ticker_running()
    host.hide()
    assert not motion.ticker_running()
    host.deleteLater()


def _home(tmp_path, monkeypatch):
    from aegis.ui.app import HomePage
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x")
    ms = [Match.create(f"試合{i}", str(src), 0, 99, 30.0, 3840, 1080) for i in range(3)]
    for m in ms:
        (m.folder / "thumb.jpg").write_bytes(b"")
    win = SimpleNamespace(show_tutorial=None, show_capture=None, show_import=None, pick_share_file=None, on_update_button=None,
                          show_inquiry=None, queue=None, open_match=lambda m: None)
    return HomePage(win), ms


def test_解析中のカードだけ光の帯と回る輪が付く(qapp, tmp_path, monkeypatch):
    from aegis.ui import motion
    home, ms = _home(tmp_path, monkeypatch)
    ms[0].set_analysis("detecting", 0.4)
    ms[1].set_analysis("analyzing", 1.0)
    # ms[2] は順番待ち（待っているだけなので動かさない）
    home.refresh()
    for m, busy in ((ms[0], True), (ms[1], True), (ms[2], False)):
        card = home.cards[str(m.folder)]
        assert (card.scan is not None) is busy
        assert bool(card.findChildren(motion.Spinner)) is busy
        texts = [lb.text() for lb in card.findChildren(QtWidgets.QLabel)]
        assert ("解析中" if busy else "順番待ち") in texts
        # 解析中のカードだけ、全体の % ・残り時間・バーの欄を持つ（ADR 0239）
        assert (card.progress is not None) is busy
        assert any(t.endswith("%") for t in texts) is busy


def test_ステータスの帯は動いている作業だけ輪を回す(qapp):
    from aegis.ui.status import Item, StatusStrip
    s = StatusStrip()
    s.set("analysis", Item("「練習」を解析中", 0.3, spin=True))
    e = s._entries["analysis"]
    assert not e.spinner.isHidden() and e.ic.isHidden()
    s.set("analysis", Item("2 試合が解析の順番待ち", icon="pause"))
    assert e.spinner.isHidden() and not e.ic.isHidden()


def test_映像が届くまで輪を回し_届いたら消す(qapp):
    from PySide6.QtGui import QImage
    from aegis.ui.widgets import VideoView
    v = VideoView()
    assert not v._loading.isHidden()
    v.set_image(QImage(64, 18, QImage.Format.Format_RGB888))
    assert v._loading.isHidden()
