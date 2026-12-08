import numpy as np
import pytest

from aegis import court, dig
from aegis.initial import current, halves, ideal_initials, targets, toss_lean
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

def test_between_setter_and_own_sideline():
    # 左（青）が攻め、右（赤）が守る。前衛はネットから 2.5 マス、後衛は 7.5 マス
    hv = {"block": 0.0, "inner": 18.0, "straight": 18.0, "cross": 0.0}
    t = targets(-1, 9.0, hv)  # センターセット → 各側の半面の真ん中
    assert t["block"] == pytest.approx((2.5, 4.5))
    assert t["inner"] == pytest.approx((2.5, 13.5))
    assert t["straight"] == pytest.approx((7.5, 13.5))
    assert t["cross"] == pytest.approx((7.5, 4.5))
    t = targets(-1, 6.0, hv)  # 上へ寄ったセット → セッターと自分の側のサイドラインの中間
    assert t["block"] == pytest.approx((2.5, 3.0))
    assert t["inner"] == pytest.approx((2.5, 12.0))
    t = targets(1, 6.0, hv)
    assert t["block"] == pytest.approx((-2.5, 3.0)) and t["cross"] == pytest.approx((-7.5, 3.0))


def test_stays_between_center_and_first_mas():
    hv = {"block": 0.0, "inner": 18.0, "straight": 18.0, "cross": 0.0}
    t = targets(-1, 0.0, hv)  # サイドライン上のセット
    assert t["block"][1] == pytest.approx(1.0)  # サイドの 1 マス目の端で止まる
    assert t["inner"][1] == pytest.approx(9.0)  # 逆側はセンターまで
    t = targets(-1, 20.0, hv)  # コートの外
    assert t["block"][1] == pytest.approx(9.0)
    assert t["inner"][1] == pytest.approx(17.0)


def test_halves_follow_spawn_side_per_pair():
    # 前衛 2 人・後衛 2 人それぞれで、ラリー開始時にいた側
    assert halves({"block": 15.0, "inner": 3.0, "cross": 3.0, "straight": 15.0}, 9.0) == \
        {"block": 18.0, "inner": 0.0, "cross": 0.0, "straight": 18.0}
    # 同じ側なら、サイドラインに近い方がその側、もう 1 人は逆側
    assert halves({"block": 6.0, "inner": 2.0, "cross": 12.0, "straight": 17.0}, 9.0) == \
        {"inner": 0.0, "block": 18.0, "straight": 18.0, "cross": 0.0}
    # 1 人だけ分かれば、もう 1 人は逆側
    hv = halves({"inner": 14.0, "cross": 3.0}, 9.0)
    assert hv["inner"] == 18.0 and hv["block"] == 0.0 and hv["cross"] == 0.0 and hv["straight"] == 18.0
    # 2 人とも分からなければ、ブロックとストレートがトスの側
    assert halves({}, 15.0) == {"block": 18.0, "inner": 0.0, "straight": 18.0, "cross": 0.0}
    assert halves({}, -3.0) == {"block": 0.0, "inner": 18.0, "straight": 0.0, "cross": 18.0}


# ---------------------------------------------------------------- ラリーから

SPIKE_POS = {"red-1": (1.0, 2.5), "red-2": (3.0, 9.5), "red-3": (7.0, 9.0), "red-4": (5.5, 0.5),
             "blue-1": (-2.0, 2.0), "blue-2": (-4.0, 4.5)}


def test_judged_0_2_seconds_before_toss_with_spike_assignment():
    players = players_at(SPIKE_POS)
    # 判定のフレーム（トス 80 の 0.2 秒前 = 74）まで（ラリー開始 50 も含む）の位置
    # トスは横 4.5 → 上の側は横 2.25、下の側は横 11.25
    before = {"red-1": (2.0, 3.0),  # ブロック: 上の側のネット際
              "red-2": (2.5, 11.0),  # 逆サイド前衛: 下の側
              "red-3": (8.0, 11.5),  # 対角後衛: 下の側
              "red-4": (9.5, 3.0)}  # ストレート: 上の側の、下がりすぎ
    for pid, p in before.items():
        players[:75, PLAYER_IDS.index(pid)] = px(*p)
    items = ideal_initials(toss_rally(), players, PLAYER_IDS)
    assert len(items) == 1
    it = items[0]
    assert it["frame"] == 80 and it["judge"] == 74 and it["since"] == 60
    assert it["defend"] == "red" and it["side"] == -1
    assert it["toss_v"] == pytest.approx(4.5)
    spots = {s["role"]: s for s in it["spots"]}
    assert [s["role"] for s in it["spots"]] == ["block", "inner", "cross", "straight"]
    # トスの前は打つサイドが決まっていないので、ブロック・逆サイドではなく初期前衛・初期後衛と呼ぶ
    assert [s["name"] for s in it["spots"]] == ["初期前衛", "初期前衛", "初期後衛", "初期後衛"]
    assert [s["short"] for s in it["spots"]] == ["初期前衛", "初期前衛", "初期後衛", "初期後衛"]
    # 担当はスパイクのときの割り当て（理想ディグ位置・理想ブロック位置と同じ）
    assert [spots[r]["who"] for r in ("block", "inner", "cross", "straight")] == ["red-1", "red-2", "red-3", "red-4"]
    assert uv(spots["block"]["ideal"]) == pytest.approx((2.5, 2.25), abs=1e-3) and spots["block"]["reached"]
    assert uv(spots["inner"]["ideal"]) == pytest.approx((2.5, 11.25), abs=1e-3) and spots["inner"]["reached"]
    assert uv(spots["cross"]["ideal"]) == pytest.approx((7.5, 11.25), abs=1e-3) and spots["cross"]["reached"]
    straight = spots["straight"]
    assert uv(straight["ideal"]) == pytest.approx((7.5, 2.25), abs=1e-3)
    assert uv(straight["actual"]) == pytest.approx((9.5, 3.0), abs=1e-3)  # スパイクではなく判定のフレームの位置
    assert not straight["reached"]
    assert dig.advice(straight) == "上へ 1 マス・2 マス下がりすぎ"
    assert dig.advice(spots["block"]) == "位置どおり"


def test_block_far_from_its_spot():
    players = players_at(SPIKE_POS)  # ブロック（red-1）はネット際の (1, 2.5) のまま → センターセットなら (2.5, 4.5) へ
    b = ideal_initials(toss_rally(toss_v=9.0), players, PLAYER_IDS)[0]["spots"][0]
    assert b["role"] == "block" and b["who"] == "red-1" and not b["reached"]
    assert dig.advice(b) == "下へ 2 マス・後ろへ 2 マス"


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
    assert all(s["who"] is None for s in it["spots"])
    assert dig.advice(it["spots"][0]) == "写っていません"


def test_current_until_toss():
    it = {"since": 60, "frame": 80}
    assert current([it], 59) is None
    assert current([it], 60) is it
    assert current([it], 79) is it
    assert current([it], 80) is None


def test_toss_lean():
    assert toss_lean(3.0) == "上寄り"
    assert toss_lean(9.5) == "中央"
    assert toss_lean(15.0) == "下寄り"
