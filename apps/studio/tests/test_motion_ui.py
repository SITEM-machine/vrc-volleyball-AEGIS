"""画面の演出（ADR 0226）: 切り替えはすぐ済み、録画のあいだは止まり、いまやる手順が目立つ。"""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import capture, obs  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def _resume():
    from aegis.ui import motion
    yield
    motion.suspend(False)


def test_switch_changes_page_at_once(qapp):
    """見た目は遅れて追っても、今の画面はすぐ替わる（ほかの処理が今の画面を見て動くため）。"""
    from aegis.ui import motion

    stack = QtWidgets.QStackedWidget()
    a, b = QtWidgets.QWidget(), QtWidgets.QWidget()
    stack.addWidget(a)
    stack.addWidget(b)
    stack.resize(400, 300)
    stack.show()
    motion.switch(stack, b)
    assert stack.currentWidget() is b
    motion.switch(stack, a)
    assert stack.currentWidget() is a
    stack.close()
    stack.deleteLater()
    qapp.processEvents()


def test_suspended_motion_shows_final_values(qapp):
    from aegis.ui import motion

    motion.suspend(True)
    assert not motion.enabled()
    lb = QtWidgets.QLabel()
    lb.show()
    motion.count_up(lb, 72.5, lambda v: f"{v} 点", start=100.0)
    assert lb.text() == "72.5 点"
    lb.close()


def _capture_page(monkeypatch):
    from aegis.ui.capture import CapturePage

    monkeypatch.setattr(obs, "readiness", lambda cfg=None: SimpleNamespace(remaining=0))
    q = SimpleNamespace(pause=lambda: None, resume=lambda: None)
    win = SimpleNamespace(queue=q, show_home=lambda: None, show_setup=lambda back: None)
    return CapturePage(win)


def test_recording_suspends_motion_and_marks_current_step(qapp, monkeypatch):
    """録画のあいだは演出を止める。いまやる手順のカードだけ枠を付け、録画中は赤い枠にする。"""
    from aegis.ui import motion

    page = _capture_page(monkeypatch)
    page._set_status(capture.Status(False, False, False))
    page._render()
    assert page.prep.property("selected") == "true" and page.rec.property("selected") != "true"
    assert motion.enabled()

    page._set_status(capture.Status(True, True, False))
    page._render()
    assert page.rec.property("selected") == "true" and page.prep.property("selected") == "false"

    page._set_status(capture.Status(True, True, True, 1000))
    page._render()
    assert not motion.enabled()
    assert page.rec.property("live") == "true"

    page._set_status(capture.Status(True, True, False))
    page._render()
    assert motion.enabled() and page.rec.property("live") == "false"
    page.shutdown()
