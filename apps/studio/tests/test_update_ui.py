"""右下の「最新版にする」: 押したら必ず答えが出る・作業中に小窓で割り込まない・録画中は更新しない。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import update  # noqa: E402
from aegis.update import Release  # noqa: E402

R = Release("9.9.9", "https://example.com/AEGIS-Setup-9.9.9.exe", "a" * 64, 90_000_000)


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    monkeypatch.setattr(update, "auto_check_enabled", lambda: False)
    from aegis import settings, tutorial
    settings.set_flag(tutorial.SEEN_FLAG, True)  # 初回のチュートリアルを飛ばしてホームから始める
    from aegis.ui import app
    w = app.MainWindow()
    w.offers = []
    monkeypatch.setattr(w, "_offer_update", lambda r: w.offers.append(r))
    w.boxes = []
    monkeypatch.setattr(app.QMessageBox, "information", lambda *a, **k: w.boxes.append(("info", a[2])))
    monkeypatch.setattr(app.QMessageBox, "warning", lambda *a, **k: w.boxes.append(("warn", a[2])))
    yield w
    w.capture_page.shutdown()
    w.deleteLater()


def _run_check(qapp, w, manual):
    w.check_update(manual=manual)
    th = w._update_thread
    th.wait(5000)
    qapp.processEvents()
    qapp.processEvents()


def test_manual_click_during_startup_check_reports_result(qapp, win, monkeypatch):
    """起動時の確認がまだ答えを待っているあいだに押しても、無視せず結果を知らせる。"""
    import threading
    gate = threading.Event()
    monkeypatch.setattr(update, "check", lambda: (gate.wait(5), None)[1])
    win.check_update(manual=False)
    win.on_update_button()  # 起動時の確認の途中で押す
    # 探していることは窓の下のステータスにだけ出す（ボタンの文字は変えない）
    assert win.status.text("update") == "新しい版を探しています…"
    assert win.home.update_button.text() == "最新版にする"
    assert not win.home.update_button.isEnabled()
    gate.set()
    win._update_thread.wait(5000)
    qapp.processEvents()
    qapp.processEvents()
    assert win.boxes and win.boxes[0][0] == "info" and "最新" in win.boxes[0][1]
    assert win.home.update_button.text() == "最新版にする" and win.home.update_button.isEnabled()
    assert win.status.text("update") == ""


def test_startup_check_failure_is_silent(qapp, win, monkeypatch):
    def fail():
        raise update.UpdateError("更新を確かめられませんでした（オフライン）")
    monkeypatch.setattr(update, "check", fail)
    _run_check(qapp, win, manual=False)
    assert win.boxes == []


def test_manual_check_failure_tells_what_to_do(qapp, win, monkeypatch):
    def fail():
        raise update.UpdateError("更新を確かめられませんでした（オフライン）")
    monkeypatch.setattr(update, "check", fail)
    _run_check(qapp, win, manual=True)
    kind, text = win.boxes[0]
    assert kind == "warn" and "インターネット" in text and "そのまま使えます" in text


def test_startup_found_on_home_asks(qapp, win, monkeypatch):
    monkeypatch.setattr(update, "check", lambda: R)
    win.show_home()
    _run_check(qapp, win, manual=False)
    assert win.offers == [R]


def test_startup_found_elsewhere_waits_for_home(qapp, win, monkeypatch):
    """撮影や見直しの最中には小窓で割り込まない。ボタンに残し、ホームに戻ったときに一度だけ尋ねる。"""
    monkeypatch.setattr(update, "check", lambda: R)
    win.show_capture()
    _run_check(qapp, win, manual=False)
    assert win.offers == []
    assert win.home.update_button.text() == "v9.9.9 に更新"
    win.show_home()
    win._ask_update_on_home = True  # _offer_update を差し替えているので、尋ねた印は手で戻さない
    from PySide6.QtTest import QTest
    QTest.qWait(500)
    assert win.offers == [R]


def test_no_ask_while_recording(qapp, win, monkeypatch):
    from aegis import capture
    win.capture_page._status = capture.Status(True, True, True)
    win.show_home()
    assert not win._can_ask_update()
