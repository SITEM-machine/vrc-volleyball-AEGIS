import numpy as np
import pytest

from aegis import court
from aegis.block import advice, current, ideal_blocks, net_crossing
from aegis.project import PLAYER_IDS


def px(u, v):
    return court.to_pixel(u, v)


def make(n=200):
    ball = np.full((n, 2), np.nan, np.float32)
    players = np.full((n, 8, 2), np.nan, np.float32)
    return ball, players


def line(ball, f0, f1, a, b):
    """f0..f1 でボールを (u, v) a から b へ直線で動かす。"""
    for g in range(f0, f1 + 1):
        w = (g - f0) / (f1 - f0)
        ball[g] = px(a[0] + w * (b[0] - a[0]), a[1] + w * (b[1] - a[1]))


def spike_rally(ax=-4.0, ay=6.0, end=150, extra=()):
    x, y = px(ax, ay)
    plays = [{"frame": 80, "kind": "toss", "player": "blue-2", "team": "blue", "x": x, "y": y},
             {"frame": 100, "kind": "attack", "player": "blue-1", "team": "blue", "x": x, "y": y}, *extra]
    return {"start": 50, "end": end, "plays": plays}


def test_net_crossing_interpolates_between_seen_points():
    pts = [(100.0, -4.0, 6.0), (110.0, -1.0, 9.0), (114.0, 3.0, 13.0)]
    f, v, seen = net_crossing(pts, -1)
    assert seen
    assert f == pytest.approx(111.0)
    assert v == pytest.approx(10.0)


def test_net_crossing_extends_when_ball_stops_short_of_net():
    # 向こうに見えないまま（ネット際でブロック）: ネットまで延ばす
    pts = [(100.0, -6.0, 4.0), (110.0, -2.0, 8.0)]
    f, v, seen = net_crossing(pts, -1)
    assert not seen
    assert f == pytest.approx(115.0) and v == pytest.approx(10.0)


def test_no_crossing_when_ball_goes_away_from_net_or_too_far():
    assert net_crossing([(0.0, -4.0, 6.0), (5.0, -8.0, 6.0)], -1) is None
    assert net_crossing([(0.0, -16.0, 6.0), (5.0, -12.0, 6.0)], -1) is None
    assert net_crossing([(0.0, -4.0, 6.0)], -1) is None


def test_ideal_block_on_defending_side_at_net_crossing():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 6.2), (4.0, 14.0))  # 左の青から右の赤へ
    red1 = PLAYER_IDS.index("red-1")
    red2 = PLAYER_IDS.index("red-2")
    for g in range(200):
        players[g, red1] = px(1.0, 5.0)  # ネット際だが横にずれている
        players[g, red2] = px(9.0, 10.0)
    items = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)
    assert len(items) == 1
    it = items[0]
    assert it["defend"] == "red"
    iu, iv = court.to_court(*it["ideal"])
    assert iu == pytest.approx(0.5)  # 守る側（右）のネット際の 1 マス目
    assert iv == pytest.approx(10.0, abs=0.2)
    nu, _ = court.to_court(*it["net"])
    assert nu == pytest.approx(0.0, abs=1e-4)
    assert it["seen"]
    assert it["nearest"] == "red-1"
    assert it["dist"] == pytest.approx(5.0, abs=0.2)
    assert court.mas_label(*it["ideal"]).startswith("右 1-")
    assert not it["reached"]
    assert advice(it) == "下へ 5 マス"
    assert it["until"] == 150  # 次のプレーがないので得点まで


def test_reached_when_blocker_was_there():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 6.2), (4.0, 14.0))
    for g in range(200):
        players[g, PLAYER_IDS.index("red-3")] = px(1.5, 10.5)
    it = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert it["reached"]
    assert advice(it) == "間に合っています"


def test_advice_toward_net_and_from_opponent_half():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 6.2), (4.0, 14.0))
    for g in range(200):
        players[g, PLAYER_IDS.index("red-1")] = px(5.0, 10.0)
    it = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert advice(it) == "ネットへ 5 マス"
    players[:] = np.nan
    for g in range(200):
        players[g, PLAYER_IDS.index("red-1")] = px(-2.2, 10.0)  # 相手の半面に出ていた
    it = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert advice(it) == "自分のコートへ 3 マス"


def test_nearest_looks_at_nearby_frames_when_missing():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 6.2), (4.0, 14.0))
    cf = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]["cross_frame"]
    players[cf + 2, PLAYER_IDS.index("red-4")] = px(1.0, 10.0)
    it = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert it["nearest"] == "red-4" and it["reached"]


def test_no_defender_visible():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 6.2), (4.0, 14.0))
    it = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert it["nearest"] is None and it["dist"] is None
    assert advice(it) == "守る側の人が写っていません"


def test_segment_ends_at_next_play_and_blocked_spike_is_extended():
    ball, players = make()
    line(ball, 101, 106, (-3.8, 6.2), (-1.5, 8.0))  # ネットの手前で止まる（ブロックされた）
    bx, by = px(-1.0, 8.4)
    block = {"frame": 107, "kind": "block", "player": "red-2", "team": "red", "x": bx, "y": by}
    rally = spike_rally(extra=[block])
    it = ideal_blocks(rally, players, ball, PLAYER_IDS)[0]
    assert it["until"] == 107
    assert not it["seen"]
    _, iv = court.to_court(*it["ideal"])
    assert 8.0 < iv < 10.0
    assert current([it], 104) is it
    assert current([it], 99) is None and current([it], 108) is None


def test_skips_rallies_without_scenes_or_spikes():
    ball, players = make()
    assert ideal_blocks({"start": None, "end": None, "plays": []}, players, ball, PLAYER_IDS) == []
    assert ideal_blocks(spike_rally(), players, None, PLAYER_IDS) == []
    r = spike_rally()
    r["plays"] = r["plays"][:1]  # トスだけ
    assert ideal_blocks(r, players, ball, PLAYER_IDS) == []


def test_right_side_attack_puts_ideal_on_left():
    ball, players = make()
    line(ball, 101, 120, (4.0, 3.0), (-4.0, 3.0))
    x, y = px(4.0, 3.0)
    rally = {"start": 50, "end": 150, "plays": [{"frame": 100, "kind": "attack", "player": "red-1", "team": "red", "x": x, "y": y}]}
    it = ideal_blocks(rally, players, ball, PLAYER_IDS)[0]
    assert it["defend"] == "blue"
    iu, iv = court.to_court(*it["ideal"])
    assert iu == pytest.approx(-0.5) and iv == pytest.approx(3.0, abs=0.1)


def test_no_net_advice_when_already_near_net():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 6.2), (4.0, 14.0))
    for g in range(200):
        players[g, PLAYER_IDS.index("red-1")] = px(1.3, 6.0)  # ネット際 2 マス目
    it = ideal_blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert advice(it) == "下へ 4 マス"
