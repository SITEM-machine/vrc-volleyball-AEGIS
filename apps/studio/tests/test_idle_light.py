"""待機中も軽く: 解析中のホームは変わった試合のカードだけ作り直し、サムネイルは重ねて作らない。"""
import os
import threading
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import detect  # noqa: E402
from aegis.project import Match  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_progress_rebuilds_only_that_card(qapp, tmp_path, monkeypatch):
    from aegis.ui import app as app_mod
    from aegis.ui.app import HomePage

    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x")
    ms = [Match.create(f"試合{i}", str(src), 0, 99, 30.0, 3840, 1080) for i in range(3)]
    for m in ms:
        (m.folder / "thumb.jpg").write_bytes(b"")
    win = SimpleNamespace(show_tutorial=None, show_capture=None, show_import=None, pick_share_file=None, on_update_button=None,
                          show_inquiry=None, queue=None, open_match=lambda m: None)
    home = HomePage(win)
    home.refresh()
    before = dict(home.cards)

    listed = []
    real = app_mod.list_matches
    monkeypatch.setattr(app_mod, "list_matches", lambda: listed.append(1) or real())
    ms[1].set_analysis("detecting", 0.4)
    home.update_match(str(ms[1].folder))
    assert listed == []  # 一覧ぜんぶは読み直さない
    key = str(ms[1].folder)
    assert home.cards[key] is not before[key]
    assert all(home.cards[k] is before[k] for k in before if k != key)
    texts = [lb.text() for lb in home.cards[key].findChildren(QtWidgets.QLabel)]
    assert "解析中" in texts
    assert not any("40%" in t for t in texts)  # 何 % かは窓の下のステータスにだけ出す


def test_thumbnail_is_not_made_twice_at_once(qapp):
    from aegis.ui.components import Thumbnailer

    gate, calls = threading.Event(), []

    def make():
        calls.append(1)
        gate.wait(2)
        return None
    t = Thumbnailer()
    t.request("a", make)
    t.request("a", make)
    gate.set()
    threading.Event().wait(0.1)
    assert len(calls) == 1


def test_detection_workers_run_below_normal(monkeypatch, tmp_path):
    """検出の子プロセスは優先度を下げて走らせる（VRChat に CPU を先に回す）。"""
    seen = {}

    class FakePool:
        def __init__(self, max_workers, initializer=None):
            seen["init"] = initializer

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def submit(self, fn, *a):
            return SimpleNamespace(done=lambda: True, result=lambda: None)

    monkeypatch.setattr(detect, "ProcessPoolExecutor", FakePool)
    monkeypatch.setattr(detect, "probe", lambda v: detect.VideoInfo(3840, 1080, 30.0, 10))
    monkeypatch.setattr(detect, "merge_chunks", lambda *a: None)
    detect.run_detection("v.mp4", 0, 9, tmp_path)
    assert seen["init"] is detect._lower_priority
