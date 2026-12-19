"""録画を解析する画面: 「解析をはじめる」は押したら取り込みが終わるまで押せない（二重に取り込まない）。"""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class _Sig:
    def __init__(self):
        self.slots = []

    def connect(self, f):
        self.slots.append(f)


class _FakeCopy:
    made = []

    def __init__(self, args):
        self.args = args
        self.cancelled = False
        self.match = None
        self.progressed, self.failed, self.finished = _Sig(), _Sig(), _Sig()
        _FakeCopy.made.append(self)

    def start(self):
        pass  # 取り込みは「まだ終わっていない」ままにしておく


def test_commit_button_is_disabled_until_copy_ends(qapp, monkeypatch):
    from aegis.ui import app

    monkeypatch.setattr(app, "_CopyThread", _FakeCopy)
    _FakeCopy.made.clear()
    page = app.ImportPage(SimpleNamespace(show_home=lambda: None))
    page.info = SimpleNamespace(fps=30.0, frames=3000, width=1920, height=1080)
    page.path = "C:/rec/match.mp4"
    page.start, page.end = 0, 2999

    assert page.commit_btn.isEnabled()
    page.commit_btn.click()
    page.commit_btn.click()  # すばやく 2 回押しても
    page._commit()  # 押せないボタンを飛ばして直接呼ばれても
    assert len(_FakeCopy.made) == 1, "取り込みが 2 回始まった"
    assert not page.commit_btn.isEnabled()

    # 取りやめ・失敗で戻ってきたら、また押せる
    th = _FakeCopy.made[0]
    th.finished.slots[0]()
    assert page.commit_btn.isEnabled()
    assert page.commit_btn.text() == "解析をはじめる"
    page.commit_btn.click()
    assert len(_FakeCopy.made) == 2
