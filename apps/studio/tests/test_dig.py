import numpy as np
import pytest

from aegis import court
from aegis.dig import advice, assign, current, ideal_digs, spiker_sideline, targets
from aegis.project import PLAYER_IDS


FLOOR = np.full(200, np.nan, np.float32)
FLOOR[100] = 0.0  # 打点の高さ 0: 見下ろしで見えた位置がそのまま打点の真下。トスの高さは無い（打点が基準）


def px(u, v):
    return court.to_pixel(u, v)


def players_at(pos: dict, n=200):
    players = np.full((n, 8, 2), np.nan, np.float32)
    for pid, uv in pos.items():
        players[:, PLAYER_IDS.index(pid)] = px(*uv)
    return players


def spike_rally(ax=-2.0, ay=0.3, extra=()):
    x, y = px(ax, ay)
    tx, ty = px(-4.0, 9.0)
    plays = [{"frame": 80, "kind": "toss", "player": "blue-2", "team": "blue", "x": tx, "y": ty},
             {"frame": 100, "kind": "attack", "player": "blue-1", "team": "blue", "x": x, "y": y}, *extra]
    return {"start": 50, "end": 150, "plays": plays}


def uv(xy):
    return court.to_court(*xy)


def test_targets_follow_defense_policy_for_spike_from_top_side():
    # 左（青）が上のサイドから打つ → 右（赤）が守る
    t = targets(-1, 0.0)
    assert t["inner"] == pytest.approx((3.0, 9.0))  # 横の真ん中、ネットとアタックラインの中央
    assert t["cross"] == pytest.approx((7.0, 9.0))  # 横の真ん中、アタックラインの 1 マス後ろ
    assert t["straight"] == pytest.approx((5.5, 0.5))  # スパイカー側サイドラインの 1 マス、アタックラインの 1 マス前
    assert t["block"][0] == pytest.approx(1.0) and 1.0 <= t["block"][1] <= 3.5  # ネット張り付き〜1 マス離れの真ん中


def test_targets_mirror_for_other_side_and_sideline():
    t = targets(1, 18.0)
    assert t["inner"] == pytest.approx((-3.0, 9.0))
    assert t["cross"] == pytest.approx((-7.0, 9.0))
    assert t["straight"] == pytest.approx((-5.5, 17.5))
    assert 14.5 <= t["block"][1] <= 17.0


def test_spiker_sideline():
    assert spiker_sideline(2.0) == 0.0
    assert spiker_sideline(16.0) == 18.0


def test_assign_minimizes_total_movement():
    spots = targets(-1, 0.0)
    feet = {"red-1": (1.0, 2.5), "red-2": (3.5, 8.0), "red-3": (8.0, 10.0), "red-4": (6.0, 1.0)}
    who = assign(feet, spots)
    assert who == {"block": "red-1", "inner": "red-2", "cross": "red-3", "straight": "red-4"}


def test_assign_with_fewer_players():
    spots = targets(-1, 0.0)
    who = assign({"red-1": (6.0, 1.0)}, spots)
    assert who == {"straight": "red-1"}
    assert assign({}, spots) == {}


def test_ideal_digs_on_defending_side_with_assigned_players():
    players = players_at({"red-1": (1.0, 2.5), "red-2": (3.0, 9.5), "red-3": (8.6, 12.0), "red-4": (3.5, 0.5),
                          "blue-1": (-2.0, 2.0)})
    items = ideal_digs(spike_rally(), players, PLAYER_IDS, heights=FLOOR)
    assert len(items) == 1
    it = items[0]
    assert it["defend"] == "red" and it["sideline"] == 0.0 and it["side"] == -1
    assert it["since"] == 80 and it["frame"] == 100 and it["until"] == 150
    assert it["blocker"] == "red-1"
    spots = {s["role"]: s for s in it["spots"]}
    assert [s["role"] for s in it["spots"]] == ["inner", "cross", "straight"]
    inner, cross, straight = spots["inner"], spots["cross"], spots["straight"]
    assert uv(inner["ideal"]) == pytest.approx((3.0, 9.0), abs=1e-3)
    assert inner["who"] == "red-2" and inner["reached"] and advice(inner) == "位置どおり"
    # 対角後衛: 1.6 マス後ろ・3 マス下にいた → 上へ 3 マス・2 マス下がりすぎ
    assert cross["who"] == "red-3" and not cross["reached"]
    assert cross["dv"] == pytest.approx(-3.0, abs=1e-3)
    assert cross["back"] == pytest.approx(-1.6, abs=1e-3)
    assert advice(cross) == "上へ 3 マス・2 マス下がりすぎ"
    # ストレート: 前（ネット寄り）にいた → 後ろへ
    assert straight["who"] == "red-4"
    assert straight["back"] == pytest.approx(2.0, abs=1e-3)
    assert advice(straight) == "後ろへ 2 マス"
    assert straight["lateral"] is False and inner["lateral"] is True


def test_ideal_digs_from_bottom_side_red_attack():
    x, y = px(2.0, 17.7)
    r = {"start": 0, "end": 100, "plays": [{"frame": 50, "kind": "attack", "player": "red-1", "team": "red", "x": x, "y": y}]}
    h = np.full(200, np.nan, np.float32)
    h[50] = 0.0
    items = ideal_digs(r, None, PLAYER_IDS, heights=h)
    it = items[0]
    assert it["defend"] == "blue" and it["sideline"] == 18.0 and it["since"] == 50
    spots = {s["role"]: s for s in it["spots"]}
    assert uv(spots["straight"]["ideal"]) == pytest.approx((-5.5, 17.5), abs=1e-3)
    assert spots["straight"]["who"] is None and advice(spots["straight"]) == "写っていません"
    # 守る範囲は、守る側の半面の、スパイカー側の前衛エリア
    (a0, a1) = it["area"]
    assert uv(a0) == pytest.approx((0.0, 18.0), abs=1e-3)
    assert uv(a1) == pytest.approx((-9.0, 9.0), abs=1e-3)


def test_skips_attack_without_position_or_team():
    r = {"start": 0, "end": 100, "plays": [{"frame": 50, "kind": "attack", "player": None, "x": None, "y": None},
                                          {"frame": 60, "kind": "toss", "player": "blue-1", "x": 1.0, "y": 1.0}]}
    assert ideal_digs(r, None, PLAYER_IDS) == []
    assert ideal_digs({"plays": []}, None, PLAYER_IDS) == []


def test_uses_nearby_frame_when_player_missing_at_spike():
    players = players_at({"red-4": (5.5, 0.5)})
    players[97:104, PLAYER_IDS.index("red-4")] = np.nan
    it = ideal_digs(spike_rally(), players, PLAYER_IDS, heights=FLOOR)[0]
    straight = it["spots"][2]
    assert straight["who"] == "red-4" and straight["reached"]


def test_current_prefers_after_spike():
    a = {"since": 80, "frame": 100, "until": 120}
    b = {"since": 100, "frame": 120, "until": 140}
    assert current([a, b], 90) is a
    assert current([a, b], 110) is a
    assert current([a, b], 130) is b
    assert current([a, b], 70) is None
    assert current([a, b], 150) is None


def test_gap_says_where_the_player_is_from_the_ideal():
    """ギャップは「理想位置から見て、どちらへ何マスずれていたか」という事実の言い方。"""
    from aegis.dig import gap

    players = players_at({"red-1": (1.0, 2.5), "red-2": (3.0, 9.5), "red-3": (8.6, 12.0), "red-4": (3.5, 0.5)})
    spots = {s["role"]: s for s in ideal_digs(spike_rally(), players, PLAYER_IDS, heights=FLOOR)[0]["spots"]}
    assert gap(spots["inner"]) == "位置通り"
    # 対角後衛: 理想 (7, 9) に対して (8.6, 12) → 下に 3 マス、右（自分のコートの奥）に 2 マス
    assert gap(spots["cross"]) == "下3マス、右2マス"
    # ストレート: 理想 (5.5, 0.5) に対して (3.5, 0.5) → 左（ネット寄り）に 2 マス
    assert gap(spots["straight"]) == "左2マス"
    assert gap({"dist": None}) == "写っていない"


def test_lane_and_inside_label():
    from aegis.dig import inside_label, lane

    # 左の半面から右を向いて打つと、上のサイドが左手（レフト）
    assert lane(-1, 0.0) == "レフト" and lane(-1, 18.0) == "ライト"
    assert lane(1, 18.0) == "レフト" and lane(1, 0.0) == "ライト"
    assert inside_label(2.2, 0.0) == "サイドから2マス内側"
    assert inside_label(17.8, 18.0) == "サイド際"


def test_hit_point_moves_high_contact_toward_the_camera():
    """見下ろしは透視なので、高い打点はサイドの外へずれて写る。高さで真下へ直す。"""
    from aegis.dig import HIT_H_DEFAULT, hit_point

    x, y = px(-1.0, -0.5)  # サイドの外に写った
    a = {"x": x, "y": y}
    hu, hv = hit_point(a, 6.0)
    assert hv > -0.5  # 内側へ戻る
    assert hit_point(a, None) == pytest.approx(hit_point(a, HIT_H_DEFAULT))
    assert hit_point(a, 0.0) == pytest.approx((-1.0, -0.5), abs=1e-3)


def test_shift_by_how_far_inside_the_contact_is():
    from aegis.dig import SHIFT_MAX, shift

    assert shift(0.3, 0.0) == 0.0  # アンテナの真下（読みの揺れのうち）
    assert shift(2.0, 0.0) == pytest.approx(2.0)
    assert shift(15.0, 18.0) == pytest.approx(3.0)
    assert shift(8.0, 0.0) == SHIFT_MAX  # 真ん中寄りは上限で止める


def test_contact_short_of_antenna_moves_everything_toward_cross():
    """トスの高さが無く打点が基準のとき、サイドから 3 マス内側で打った → ブロック・3 人・守る範囲が 3 マス内側へ。"""
    from aegis import block

    players = players_at({})
    at_line = ideal_digs(spike_rally(ay=0.0), players, PLAYER_IDS, heights=FLOOR)[0]
    short = ideal_digs(spike_rally(ay=3.0), players, PLAYER_IDS, heights=FLOOR)[0]
    assert at_line["shift"] == 0.0 and short["shift"] == pytest.approx(3.0)
    assert short["hit_v"] == pytest.approx(3.0, abs=1e-3)
    for s0, s1 in zip(at_line["spots"], short["spots"]):
        (u0, v0), (u1, v1) = uv(s0["ideal"]), uv(s1["ideal"])
        assert u1 == pytest.approx(u0, abs=1e-3) and v1 - v0 == pytest.approx(3.0, abs=1e-3)
    assert uv(short["spots"][2]["ideal"])[1] == pytest.approx(3.5, abs=1e-3)  # ストレートは打点の筋
    (a0, a1) = short["area"]
    assert uv(a0)[1] == pytest.approx(3.0, abs=1e-3) and uv(a1)[1] == pytest.approx(12.0, abs=1e-3)
    it = block.ideal_blocks(spike_rally(ay=3.0), players, None, PLAYER_IDS, heights=FLOOR)[0]
    (x0, y0), (x1, y1) = it["zone"]
    vs = sorted((uv((x0, y0))[1], uv((x1, y1))[1]))
    assert vs == [pytest.approx(4.0, abs=1e-3), pytest.approx(6.5, abs=1e-3)]  # 打点から 1〜3.5 マス内側
    assert it["shift"] == pytest.approx(3.0)


def toss_flight(board, heights, f0, f1, v0, vv, h0=3.0, vz=8.0, u=-2.0, fps=30.0):
    """f0 から f1 まで、横軸 v0 から秒 vv マスで横へ、高さ h0 から上向き vz で放物線を描くトス。"""
    from aegis.toss import GRAVITY

    for g in range(f0, f1 + 1):
        t = (g - f0) / fps
        board[g] = px(u, v0 + vv * t)
        heights[g] = h0 + vz * t - GRAVITY * t * t / 2


def test_toss_end_point_where_the_ball_falls_to_hitting_height():
    from aegis.toss import END_H, GRAVITY, end_point

    board = np.full((200, 2), np.nan, np.float32)
    h = np.full(200, np.nan, np.float32)
    toss_flight(board, h, 80, 100, 9.0, -4.0)
    eu, ev = end_point(board, h, 80, 100)
    te = (8.0 + (8.0 ** 2 - 2 * GRAVITY * (END_H - 3.0)) ** 0.5) / GRAVITY
    assert ev == pytest.approx(9.0 - 4.0 * te, abs=1e-2) and eu == pytest.approx(-2.0, abs=1e-2)
    low = np.full(200, np.nan, np.float32)
    toss_flight(board, low, 80, 100, 9.0, -4.0, vz=3.0)  # 打てる高さまで上がらない
    assert end_point(board, low, 80, 100) is None
    assert end_point(board, np.full(200, np.nan, np.float32), 80, 100) is None  # 高さが読めない


def test_toss_decides_not_where_the_spiker_hit():
    """スパイカーはトスのどこで打つか分からない。速いトスがアンテナまで届くなら、手前で打っても方針の位置。
    トスが届かないなら、終点に合わせて内側へずらす。"""
    from aegis.toss import END_H, GRAVITY

    te = (8.0 + (8.0 ** 2 - 2 * GRAVITY * (END_H - 3.0)) ** 0.5) / GRAVITY
    players = players_at({})
    board = np.full((200, 2), np.nan, np.float32)
    h = np.full(200, np.nan, np.float32)
    toss_flight(board, h, 80, 99, 9.0, -12.0)  # 速いトス: 終点はサイドの外 → アンテナ
    h[100] = 0.0  # 打点は見えたままの位置
    it = ideal_digs(spike_rally(ay=4.0), players, PLAYER_IDS, board=board, heights=h)[0]
    assert it["from_toss"] and it["end_v"] == 0.0 and it["shift"] == 0.0
    assert it["hit_v"] == pytest.approx(4.0, abs=0.5)  # 打点は 4 マス内側だったが、基準はトス
    slow = 9.0 / te * 0.6  # 終点が横 3.6 で止まる遅いトス
    toss_flight(board, h, 80, 99, 9.0, -slow)
    it = ideal_digs(spike_rally(ay=4.0), players, PLAYER_IDS, board=board, heights=h)[0]
    assert it["from_toss"] and it["end_v"] == pytest.approx(3.6, abs=0.05)
    assert it["shift"] == pytest.approx(3.6, abs=0.05)
