from pathlib import Path

import numpy as np

from aegis.scoreboard import read_score

DATA = Path(__file__).with_name("data") / "scoreboard_crops.npz"


def test_reads_real_scoreboard_crops():
    # 2026-12-08・12-10 の試合の録画から切り出したスコア帯（200×32、BGR）と、目で確かめた点数
    d = np.load(DATA)
    got = [read_score(c) for c in d["crops"]]
    assert got == [tuple(int(v) for v in s) for s in d["scores"]]


def test_blank_scoreboard_is_unreadable():
    assert read_score(np.zeros((32, 200, 3), np.uint8)) == (None, None)
