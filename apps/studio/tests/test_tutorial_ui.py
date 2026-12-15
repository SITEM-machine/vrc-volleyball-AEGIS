"""チュートリアルの画面と、撮影の準備への道筋（画面を実際に組み立てて確かめる）。"""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _fake_win():
    calls = []
    win = SimpleNamespace(
        calls=calls,
        show_home=lambda: calls.append("home"),
        show_capture=lambda: calls.append("capture"),
        show_setup=lambda back="home": calls.append(("setup", back)),
        finish_tutorial=lambda: calls.append("finish"),
        home=SimpleNamespace(show_tutorial_hint=lambda: calls.append("hint")),
    )
    return win


def test_page_dots_stay_centered(qapp, monkeypatch):
    """下の丸は、1 ページ目（「戻る」が無い）でも 2 ページ目以降でも同じ場所にある。"""
    from aegis import settings
    from aegis.ui.tutorial import TutorialPage

    monkeypatch.setattr(settings, "set_flag", lambda *a, **k: None)
    page = TutorialPage(_fake_win())
    page.resize(1400, 900)
    page.show()
    page.start()
    qapp.processEvents()
    first = page.dots.geometry().center().x()
    assert not page.back.isVisible()
    page._go(1)
    qapp.processEvents()
    assert page.back.isVisible()
    assert page.dots.geometry().center().x() == first
    page.close()


def test_finish_goes_to_setup_and_skip_goes_home(qapp, monkeypatch):
    from aegis import settings
    from aegis.ui.tutorial import TutorialPage

    monkeypatch.setattr(settings, "set_flag", lambda *a, **k: None)
    win = _fake_win()
    page = TutorialPage(win)
    page._finish()
    page._skip()
    assert win.calls == ["finish", "home", "hint"]


@pytest.mark.parametrize("use_server, remaining, expected", [
    (True, 3, "home"), (False, 3, ("setup", "home")), (False, 0, "home")])
def test_after_tutorial_setup_first_only_when_recording_here(tmp_path, monkeypatch, use_server, remaining, expected):
    """見終えたら、ふつう（録画サーバーに頼む）はホームへ。この PC で録画すると選んでいて準備が済んでいなければ、
    撮影の準備へ（戻るとホーム）。ADR 0233。"""
    from aegis import obs, settings
    from aegis.remote import session
    from aegis.ui.app import MainWindow

    monkeypatch.setenv("AEGIS_HOME", str(tmp_path))
    monkeypatch.setenv("AEGIS_FIREBASE_API_KEY", "test-key")
    monkeypatch.setenv("AEGIS_FIREBASE_DATABASE_URL", "https://aegis-test.firebasedatabase.app")
    if not use_server:
        settings.set_flag(session.KEY_USE, False)
    monkeypatch.setattr(obs, "readiness", lambda cfg=None: SimpleNamespace(remaining=remaining))
    win = _fake_win()
    win._tutorial_hint_pending = False
    MainWindow.finish_tutorial(win)
    assert win.calls == [expected]
    assert win._tutorial_hint_pending


def test_setup_back_returns_to_where_it_came_from(qapp):
    """「試合を録画する」から来たときだけ録画の画面へ戻り、ほか（チュートリアル・ホーム）はホームへ戻る。"""
    from aegis.ui.setup import SetupPage

    win = _fake_win()
    s = SetupPage(win)
    s.set_back("capture")
    assert "試合を録画する" in s.b_back.text()
    s._go_back()
    s.set_back("home")
    assert "ホーム" in s.b_back.text()
    s._go_back()
    assert win.calls == ["capture", "home"]
