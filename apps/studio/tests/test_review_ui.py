"""ラリー確認画面: 再生位置の帯は映像の下に横幅いっぱい、ON/OFF は「重ね表示」プルダウン 1 つにまとまる。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def flags(monkeypatch):
    from aegis import settings

    saved: dict[str, bool] = {}
    monkeypatch.setattr(settings, "flag", lambda k, d=False: saved.get(k, d))
    monkeypatch.setattr(settings, "set_flag", lambda k, on: saved.__setitem__(k, bool(on)))
    return saved


def _page(qapp):
    from aegis.ui.review import ReviewPage

    page = ReviewPage(QtWidgets.QMainWindow())
    page.resize(1600, 1000)
    page.show()
    qapp.processEvents()
    return page


def test_timeline_spans_video_width(qapp, flags):
    page = _page(qapp)
    v, t = page.view.geometry(), page.timeline.geometry()
    assert t.top() >= v.bottom()
    assert t.left() == v.left() and t.width() == v.width()
    assert page.timeline.parent() is page.view.parent()


def test_toggles_live_in_one_dropdown(qapp, flags):
    from PySide6.QtWidgets import QPushButton

    from aegis.ui.review import VIEW_TOGGLES

    page = _page(qapp)
    texts = [b.text() for b in page.findChildren(QPushButton)]
    assert not any("ON" in s or "OFF" in s for s in texts)
    assert page.shown == {"path": False, "block": True, "dig": True, "initial": True, "overlay": True}
    assert page.view_btn.text().startswith("重ね表示")

    page._set_view("path", True)
    page._set_view("overlay", False)
    assert page.shown["path"] and not page.view.show_overlay
    assert page.view_btn.text().startswith("重ね表示")
    assert flags["review_ball_path"] is True and flags["review_overlay"] is False

    # 設定に残り、次に開いたときも同じ
    again = _page(qapp)
    assert again.shown["path"] and not again.view.show_overlay


def test_keyboard_shortcuts_still_toggle(qapp, flags):
    from PySide6.QtGui import QShortcut

    page = _page(qapp)
    keys = {s.key().toString(): s for s in page.findChildren(QShortcut)}
    for key, name in [("T", "path"), ("B", "block"), ("D", "dig"), ("S", "initial")]:
        before = page.shown[name]
        keys[key].activated.emit()
        assert page.shown[name] is (not before)


def test_ideal_initial_is_in_dropdown(qapp, flags):
    """理想初期位置は専用のボタンを持たず、「重ね表示」プルダウンの 1 項目として切り替える。"""
    from PySide6.QtWidgets import QPushButton

    from aegis.ui.review import VIEW_TOGGLES

    page = _page(qapp)
    assert [t.key for t in VIEW_TOGGLES if t.shortcut == "S"] == ["initial"]
    assert not any("理想初期" in b.text() for b in page.findChildren(QPushButton))
    page._set_view("initial", False)
    assert flags["review_ideal_initial"] is False
    assert not _page(qapp).shown["initial"]


def test_dropdown_says_what_it_shows(qapp, flags):
    """ぱっと見で何の表示か分かる: ボタンはレイヤーの絵つきの「重ね表示」、中は出る場所ごとの見出しの下に並ぶ。"""
    from aegis.ui.review import VIEW_TOGGLES

    page = _page(qapp)
    assert page.view_btn.text().startswith("重ね表示") and not page.view_btn.icon().isNull()
    assert "/" not in page.view_btn.text()
    assert "理想のブロック位置" in page.view_btn.toolTip()
    assert all(t.group and t.tip for t in VIEW_TOGGLES)

    menu = page._build_view_menu()
    items = [(x.text(), x.isEnabled(), x.isCheckable()) for x in menu.actions() if not x.isSeparator()]
    heads = [t for t, en, chk in items if not en]
    assert heads == ["理想位置のガイド（作戦ボードと映像）", "作戦ボード", "映像"]
    checks = [t for t, en, chk in items if chk]
    assert checks[0] == "理想のブロック位置（スパイク時）\tB"
    assert "選手とボールの検出マーカー" in checks
