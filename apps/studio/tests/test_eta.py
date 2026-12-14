"""解析の進み具合と残り時間の見積もり（ADR 0239）。"""
import pytest

from aegis import eta


def test_読み取りの途中は_読み取りの残りと仕上げの見込みを足す():
    e = eta.AnalysisEta(0.6)
    assert e.estimate(0.0).remaining is None
    e.detect(0.0, 0.0)
    e.detect(0.05, 10.0)
    assert e.estimate(10.0).remaining is None  # 測り始めの数秒は出さない
    e.detect(0.10, 20.0)  # 1 秒に 0.5% → 読み取り全体で 200 秒
    est = e.estimate(20.0)
    assert est.stage == eta.DETECT
    assert est.remaining == pytest.approx(0.9 / 0.005 + 0.6 * 200)
    assert est.fraction == pytest.approx(0.10 / 1.6)  # 全体のうち読み取りは 1 / (1 + 0.6)


def test_読み取りを終えても100にならず_仕上げは読み取りの速さから見込む():
    e = eta.AnalysisEta(0.5)
    for t in range(0, 201, 10):
        e.detect(t / 200, float(t))
    e.finish(0.0, 200.0)
    est = e.estimate(200.0)
    assert est.stage == eta.FINISH
    assert est.fraction == pytest.approx(1 / 1.5)
    assert est.remaining == pytest.approx(100.0)  # 読み取り 200 秒 × 0.5
    e.finish(0.12, 230.0)
    assert e.estimate(230.0).remaining == pytest.approx(0.88 * 100 / 0.12 * 0.3, rel=0.01)  # 測れたら実際の速さで
    assert e.estimate(230.0).fraction < 1.0


def test_仕上げまで測れたときだけ比を学ぶ(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path))
    assert eta.load_ratio() == eta.DEFAULT_FINISH_RATIO
    e = eta.AnalysisEta()
    e.finish(0.0, 0.0)  # 前の回で読み取りを終えていた
    assert e.measured_ratio(300.0) is None
    e = eta.AnalysisEta()
    for t in range(0, 401, 20):
        e.detect(t / 400, float(t))
    e.finish(0.0, 400.0)
    assert e.measured_ratio(640.0) == pytest.approx(0.6)
    v = eta.learn_ratio(1.0)
    assert v == pytest.approx(0.8) and eta.load_ratio() == pytest.approx(0.8)  # 前の比と半々で混ぜる
    assert eta.learn_ratio(50.0) == eta.RATIO_RANGE[1]


def test_途中から続けた回は_この回に進んだぶんの速さで見積もる():
    e = eta.AnalysisEta(0.6)
    e.detect(0.40, 0.0)  # 録画中に休んでいた試合の続き
    e.detect(0.50, 20.0)
    assert e.estimate(20.0).remaining == pytest.approx(0.5 / 0.005 + 0.6 * 200)


def test_古い進みは窓から外し_いまの速さに追いつく():
    e = eta.AnalysisEta(0.0)
    e.detect(0.0, 0.0)
    e.detect(0.5, 100.0)  # はじめは速い
    e.detect(0.6, 300.0)  # いまは遅い（0.0005 / 秒）
    assert e.estimate(300.0).remaining == pytest.approx(0.4 / 0.0005)


@pytest.mark.parametrize("secs, text", [
    (None, "残り時間を計っています"),
    (30, "まもなく終わります"),
    (61, "残り 約 2 分"),
    (8 * 60, "残り 約 8 分"),
    (60 * 60, "残り 約 1 時間"),
    (75 * 60 + 5, "残り 約 1 時間 16 分"),
])
def test_残り時間の文(secs, text):
    assert eta.remaining_text(secs) == text
