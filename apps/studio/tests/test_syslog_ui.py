"""撮影の準備のログ（ADR 0229）: 途中の行は次が来たら OK に、終わりの報告で印を合わせ、録画中は打ち出さない。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import capture  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def _no_motion():
    from aegis.ui import motion
    motion.suspend(True)  # 打ち出しを待たずに最後の形を見る
    yield
    motion.suspend(False)


def test_途中の行は_次が来たら済みになり_最後の行だけ進行中(qapp):
    from aegis.ui.syslog import PENDING, RUNNING, SYS, SystemLog
    lg = SystemLog()
    lg.begin("録画サーバーに撮影の準備を頼みます")
    lg.set_lines([("info", "はっきん さんからの招待を待っています")])
    lg.set_lines([("info", "はっきん さんからの招待を待っています"), ("ok", "VRChat を起動しています")])
    assert lg.state == RUNNING
    assert [lv for lv, _ in lg.lines()] == [SYS, capture.OK, PENDING]


def test_終わりの報告で印を合わせ_足りない行を足して_終わりの一文を出す(qapp):
    from aegis.ui.syslog import CHECK, SYS, SystemLog
    lg = SystemLog()
    lg.begin("はじめ")
    lg.set_lines([("ok", "a"), ("ok", "b")])
    lg.end(CHECK, "おわり", [(capture.OK, "a"), (capture.WARN, "b"), (capture.OK, "c")])
    assert lg.lines() == [(SYS, "はじめ"), (capture.OK, "a"), (capture.WARN, "b"), (capture.OK, "c"), (SYS, "おわり")]
    assert lg.state == CHECK


def test_準備の結果から状態を決める():
    from aegis.ui.capture import prep_outcome
    from aegis.ui.syslog import CHECK, FAILED, READY
    assert prep_outcome(capture.Report([(capture.OK, "x")], camera_ok=True, test_ok=True))[0] == READY
    assert prep_outcome(capture.Report([(capture.WARN, "x")]))[0] == CHECK
    assert prep_outcome(capture.Report([(capture.OK, "x")], camera_ok=False))[0] == CHECK
    assert prep_outcome(capture.Report([(capture.OK, "x")], test_ok=False))[0] == FAILED
