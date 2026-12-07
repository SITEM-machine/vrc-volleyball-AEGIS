"""録画を解析する画面: ② で選んだ試合の範囲が、上のバーに色で示される。"""
import os
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _bar_colors(slider):
    """バーの縦の真ん中を左から右へなめて、各点の色を返す。"""
    img = slider.grab().toImage()
    y = img.height() // 2
    return [img.pixelColor(x, y) for x in range(img.width())]


def _is_accent(c):
    return c.red() > 200 and 90 < c.green() < 200 and c.blue() < 170


def test_chosen_range_is_painted_on_bar(qapp):
    from aegis.ui.app import ImportPage
    from aegis.ui.components import RangeSlider

    page = ImportPage(SimpleNamespace(show_home=lambda: None))
    page.info = SimpleNamespace(fps=30.0, frames=3000)
    page.slider.setRange(0, 2999)
    page.slider.resize(1000, 30)
    assert isinstance(page.slider, RangeSlider)

    page.start, page.end = 0, 2999
    page.cur = 1000
    page._set_start()
    page.cur = 2000
    page._set_end()
    assert (page.slider._lo, page.slider._hi) == (1000, 2000)

    page.slider.setValue(0)  # つまみは範囲の外に置いて、範囲の色だけを見る
    colors = _bar_colors(page.slider)
    w = len(colors)
    painted = [x for x, c in enumerate(colors) if _is_accent(c)]
    inside = [x for x in painted if w * 0.36 < x < w * 0.64]
    outside = [x for x in painted if w * 0.1 < x < w * 0.3 or w * 0.7 < x < w * 0.95]
    assert len(inside) > w * 0.2, "選んだ範囲に色が付いていない"
    assert not outside, "範囲の外まで色が付いている"
