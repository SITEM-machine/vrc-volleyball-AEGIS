import numpy as np
import pytest
from aegis import block, court, dig
from aegis.initial import current, ideal_initials, targets, zone
from aegis.project import PLAYER_IDS


def px(u, v):
    return court.to_pixel(u, v)


def uv(xy):
    return court.to_court(*xy)


def players_at(pos: dict, n=200):
    players = np.full((n, 8, 2), np.nan, np.float32)
    for pid, p in pos.items():
        players[:, PLAYER_IDS.index(pid)] = px(*p)
    return players


def toss_rally(toss_v=4.5, attack_team="blue", attack_player="blue-1", before=True):
    tx, ty = px(-4.0, toss_v)
    ax, ay = px(-2.0, 2.0)
    plays = [{"frame": 80, "kind": "toss", "player": "blue-2", "team": "blue", "x": tx, "y": ty},
             {"frame": 100, "kind": "attack", "player": attack_player, "team": attack_team, "x": ax, "y": ay}]
    if before:
        rx, ry = px(-8.0, 9.0)
        plays.insert(0, {"frame": 60, "kind": "receive", "player": "blue-3", "team": "blue", "x": rx, "y": ry})
    return {"start": 50, "end": 150, "plays": plays}


# ---------------------------------------------------------------- 位置の計算

def test_center_set_is_halfway_between_both_sides():
    # 左（青）が攻め、右（赤）が守る。トスが横の真ん中
    t = targets(-1, 9.0)
    assert t["inner"] == pytest.approx((3.0, 9.0))
    assert t["cross"] == pytest.approx((7.0, 9.0))
    assert t["straight"] == pytest.approx((5.5, 9.0))  # 上 0.5 と下 17.5 のちょうど中間
    (u0, u1), (v0, v1) = zone(-1, 9.0)
    assert (u0, u1) == pytest.approx((0.0, 2.0))
    assert (v0, v1) == pytest.approx((7.75, 10.25))


def test_set_on_sideline_equals_ideal_for_that_side():
    for v, sideline in ((0.0, 0.0), (18.0, 18.0)):
        t, d = targets(1, v), dig.targets(1, sideline)
        for role in ("inner", "cross", "straight"):
            assert t[role] == pytest.approx(d[role])
        (u0, u1), (v0, v1) = zone(1, v)
        (bu0, bu1), (bv0, bv1) = block.zone(1, sideline)
        assert (u0, u1, v0, v1) == pytest.approx((bu0, bu1, bv0, bv1))


def test_set_shifts_linearly_toward_its_side():
    t = targets(-1, 4.5)  # 上から 1/4
    assert t["straight"] == pytest.approx((5.5, 0.5 + 17.0 * 0.25))
    (_, _), (v0, v1) = zone(-1, 4.5)
    assert (v0, v1) == pytest.approx((1.0 + 13.5 * 0.25, 3.5 + 13.5 * 0.25))


def test_toss_outside_court_counts_as_on_sideline():
    assert targets(-1, -2.0) == pytest.approx(targets(-1, 0.0))
    assert zone(-1, 20.0) == zone(-1, 18.0)


# ---------------------------------------------------------------- ラリーから

SPIKE_POS = {"red-1": (1.0, 2.5), "red-2": (3.0, 9.5), "red-3": (7.0, 9.0), "red-4": (5.5, 0.5),
             "blue-1": (-2.0, 2.0), "blue-2": (-4.0, 4.5)}


def test_judged_0_2_seconds_before_toss_with_spike_assignment():
    players = players_at(SPIKE_POS)
    # 判定のフレーム（トス 80 の 0.2 秒前 = 74）までは、ストレート担当（red-4）は真ん中寄りの後ろにいた
    players[:75, PLAYER_IDS.index("red-4")] = px(7.5, 5.0)
    items = ideal_initials(toss_rally(), players, PLAYER_IDS)
    assert len(items) == 1
    it = items[0]
    assert it["frame"] == 80 and it["judge"] == 74 and it["since"] == 60
    assert it["defend"] == "red" and it["side"] == -1
    assert it["toss_v"] == pytest.approx(4.5)
    spots = {s["role"]: s for s in it["spots"]}
    assert [s["role"] for s in it["spots"]] == ["inner", "cross", "straight"]
    # 担当はスパイクのときの割り当て（理想レシーブ位置と同じ）
    assert spots["inner"]["who"] == "red-2" and spots["cross"]["who"] == "red-3"
    straight = spots["straight"]
    assert straight["who"] == "red-4"
    assert uv(straight["ideal"]) == pytest.approx((5.5, 4.75), abs=1e-3)
    assert uv(straight["actual"]) == pytest.approx((7.5, 5.0), abs=1e-3)  # スパイクではなく判定のフレームの位置
    assert not straight["reached"]
    assert dig.advice(straight) == "2 マス下がりすぎ"
    assert spots["inner"]["reached"] and dig.advice(spots["inner"]) == "位置どおり"


def test_block_measured_against_shifted_zone():
    players = players_at(SPIKE_POS)
    it = ideal_initials(toss_rally(toss_v=9.0), players, PLAYER_IDS)[0]
    b = it["block"]
    assert b["who"] == "red-1"
    (x0, y0), (x1, y1) = b["zone"]
    assert sorted((uv((x0, y0))[1], uv((x1, y1))[1])) == pytest.approx([7.75, 10.25], abs=1e-3)
    # red-1 は (1, 2.5)。範囲は横 7.75〜 → 下へ 5.25 マス
    assert b["dv"] == pytest.approx(5.25, abs=1e-3) and not b["reached"]
    assert block.advice(b) == "下へ 5 マス"

    near = players_at({**SPIKE_POS})
    near[:75, PLAYER_IDS.index("red-1")] = px(1.0, 7.4)  # 範囲から 0.35 マス → 位置どおり
    b = ideal_initials(toss_rally(toss_v=9.0), near, PLAYER_IDS)[0]["block"]
    assert b["reached"] and block.advice(b) == "位置どおり"


def test_judge_frame_follows_fps():
    players = players_at(SPIKE_POS)
    it = ideal_initials(toss_rally(), players, PLAYER_IDS, fps=60.0)[0]
    assert it["judge"] == 80 - 12


def test_only_toss_followed_by_same_team_spike():
    players = players_at(SPIKE_POS)
    # 次のプレーが相手チームのスパイク（ありえないが、読み違いのとき）
    assert ideal_initials(toss_rally(attack_team="red", attack_player="red-1"), players, PLAYER_IDS) == []
    # トスのあとがスパイクでない
    r = toss_rally()
    r["plays"][-1]["kind"] = "receive"
    assert ideal_initials(r, players, PLAYER_IDS) == []
    # スパイクだけでトスが無い
    r = toss_rally()
    r["plays"] = [p for p in r["plays"] if p["kind"] != "toss"]
    assert ideal_initials(r, players, PLAYER_IDS) == []


def test_without_players_still_shows_positions():
    it = ideal_initials(toss_rally(before=False), None, PLAYER_IDS)[0]
    assert it["since"] == it["judge"] == 74
    assert all(s["who"] is None for s in it["spots"]) and it["block"]["who"] is None
    assert dig.advice(it["spots"][0]) == "写っていません"


def test_current_until_toss():
    it = {"since": 60, "frame": 80}
    assert current([it], 59) is None
    assert current([it], 60) is it
    assert current([it], 79) is it
    assert current([it], 80) is None
