import numpy as np
import pytest

from aegis import court
from aegis.block import advice, current, ideal_blocks, net_crossing
from aegis.project import PLAYER_IDS


FLOOR = np.full(200, np.nan, np.float32)
FLOOR[100] = 0.0  # 打点の高さ 0: 見下ろしで見えた位置がそのまま打点の真下。トスの高さは無い（打点が基準）


def blocks(rally, players, ball, ids, heights=FLOOR):
    return ideal_blocks(rally, players, ball, ids, heights=heights)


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


def zone_uv(it):
    (x0, y0), (x1, y1) = it["zone"]
    (u0, v0), (u1, v1) = court.to_court(x0, y0), court.to_court(x1, y1)
    return sorted((u0, u1)), sorted((v0, v1))


def put(players, pid, u, v):
    players[:, PLAYER_IDS.index(pid)] = px(u, v)


def test_cross_block_zone_from_spiker_sideline_not_ball():
    # 左の青が上のサイドライン寄り（横 2）から打つ。ボールはクロスへ大きく抜けても、範囲は方針どおり
    ball, players = make()
    line(ball, 101, 120, (-3.8, 2.0), (6.0, 16.0))
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["defend"] == "red" and it["sideline"] == 0.0
    (u0, u1), (v0, v1) = zone_uv(it)
    assert (u0, u1) == (pytest.approx(0.0, abs=1e-4), pytest.approx(2.0))  # ネット張り付き〜1 マス離れ
    assert (v0, v1) == (pytest.approx(1.0), pytest.approx(3.5))  # ストレート 1 マスを空け、横 2.5 マス
    iu, iv = court.to_court(*it["ideal"])
    assert iu == pytest.approx(1.0) and iv == pytest.approx(2.25)
    assert it["net_in"] is False  # ボールはブロック範囲の外（クロス奥）を通った
    assert it["since"] == 80 and it["until"] == 150


def test_bottom_sideline_and_right_side_attack():
    ball, players = make()
    x, y = px(4.0, 17.7)
    rally = {"start": 50, "end": 150, "plays": [{"frame": 100, "kind": "attack", "player": "red-1", "team": "red", "x": x, "y": y}]}
    it = blocks(rally, players, ball, PLAYER_IDS)[0]
    assert it["defend"] == "blue" and it["sideline"] == 18.0
    (u0, u1), (v0, v1) = zone_uv(it)
    assert (u0, u1) == (pytest.approx(-2.0), pytest.approx(0.0, abs=1e-4))
    assert (v0, v1) == (pytest.approx(14.5), pytest.approx(17.0))
    assert it["net"] is None and it["net_in"] is None  # ボールが見えない


def test_ball_through_block_zone():
    ball, players = make()
    line(ball, 101, 120, (-3.8, 2.0), (4.0, 3.0))  # ストレート寄りに抜ける
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["net_in"] is True and it["seen"]


def test_blocker_is_assigned_like_dig_and_advice():
    ball, players = make()
    put(players, "red-1", 1.0, 7.2)  # ネット際だがクロス寄りすぎ
    put(players, "red-2", 3.0, 9.0)
    put(players, "red-3", 7.0, 9.0)
    put(players, "red-4", 5.5, 0.5)
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["nearest"] == "red-1"
    assert not it["reached"]
    assert advice(it) == "上へ 4 マス"  # 横 3.5 まで


def test_reached_inside_zone_and_toward_net():
    ball, players = make()
    put(players, "red-1", 0.4, 3.0)
    put(players, "red-2", 3.0, 9.0)
    put(players, "red-3", 7.0, 9.0)
    put(players, "red-4", 5.5, 0.5)
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["reached"] and advice(it) == "位置どおり"
    put(players, "red-1", 4.0, 2.0)
    put(players, "red-2", 3.0, 9.0)
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["nearest"] == "red-1"
    assert advice(it) == "ネットへ 2 マス"


def test_advice_from_opponent_half():
    ball, players = make()
    put(players, "red-1", -1.2, 2.0)  # 相手の半面に出ていた
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["nearest"] == "red-1"
    assert advice(it) == "自分のコートへ 1 マス"


def test_no_defender_visible():
    ball, players = make()
    it = blocks(spike_rally(), players, ball, PLAYER_IDS)[0]
    assert it["nearest"] is None and it["dist"] is None
    assert advice(it) == "ブロックの人が写っていません"


def test_current_prefers_after_spike_then_before():
    ball, players = make()
    bx, by = px(-1.0, 8.4)
    block = {"frame": 107, "kind": "block", "player": "red-2", "team": "red", "x": bx, "y": by}
    it = blocks(spike_rally(extra=[block]), players, ball, PLAYER_IDS)[0]
    assert it["until"] == 107
    assert current([it], 104) is it
    assert current([it], 85) is it  # トスのあいだから出す
    assert current([it], 79) is None and current([it], 108) is None


def test_skips_rallies_without_scenes_spikes_or_contact_point():
    ball, players = make()
    assert blocks({"start": None, "end": None, "plays": []}, players, ball, PLAYER_IDS) == []
    r = spike_rally()
    r["plays"] = r["plays"][:1]  # トスだけ
    assert blocks(r, players, ball, PLAYER_IDS) == []
    r = spike_rally()
    r["plays"][1]["x"] = None
    assert blocks(r, players, ball, PLAYER_IDS) == []
    # ボールが無くても範囲は出す
    assert len(blocks(spike_rally(), players, None, PLAYER_IDS)) == 1


@pytest.mark.parametrize("au", [0.0, 0.3])
def test_side_comes_from_attacking_team_when_contact_is_over_net(au):
    # 接触点がネット真上（や少し相手側）でも、青が左にいれば守るのは右の赤
    ball, players = make()
    for pid, uv in {"blue-1": (-1.0, 2.0), "blue-2": (-6.0, 9.0), "blue-3": (-12.0, 4.0), "blue-4": (-12.0, 14.0),
                    "red-1": (1.0, 2.0)}.items():
        put(players, pid, *uv)
    it = blocks(spike_rally(ax=au, ay=0.3), players, ball, PLAYER_IDS)[0]
    assert it["side"] == -1 and it["defend"] == "red"
    (u0, u1), _ = zone_uv(it)
    assert u0 >= -1e-4 and u1 == pytest.approx(2.0)
    assert it["nearest"] == "red-1" and it["reached"]


def test_contact_on_net_without_players_is_skipped():
    ball, _players = make()
    assert blocks(spike_rally(ax=0.0), None, ball, PLAYER_IDS) == []


def test_gap_from_block_zone():
    """ギャップはブロック範囲から見て、いる位置がどちらへ何マスずれていたか。"""
    from aegis.block import gap, gap_text

    ball, players = make()
    put(players, "red-1", 1.0, 7.2)
    put(players, "red-2", 3.0, 9.0)
    put(players, "red-3", 7.0, 9.0)
    put(players, "red-4", 5.5, 0.5)
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert gap(it) == "下4マス"  # 範囲の下端は横 3.5
    put(players, "red-1", 4.0, 2.0)
    it = blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]
    assert gap(it) == "右2マス"  # 範囲の奥は 2 マス
    put(players, "red-1", 0.4, 3.0)
    assert gap(blocks(spike_rally(ay=0.3), players, ball, PLAYER_IDS)[0]) == "位置通り"
    assert gap_text(-0.3, 0.4) == "下1マス"  # 四捨五入で両方 0 でも、ずれは出す
    assert gap_text(-1.2, -2.6) == "上3マス、左1マス"
