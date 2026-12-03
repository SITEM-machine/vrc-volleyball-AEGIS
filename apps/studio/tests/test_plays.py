import numpy as np

from vbstudio import court
from vbstudio.analyze import classify_rally, contact_candidates, find_serve, is_serve_miss, label_plays

L = court.to_pixel(-8, 9)  # 左半面の中ほど
R = court.to_pixel(8, 9)
NET_R = court.to_pixel(1, 9)


def _c(f, slot, xy):
    return (f, slot, xy[0], xy[1])


def kinds(plays):
    return [(p["kind"], p["player"]) for p in plays]


def test_serve_receive_toss_attack():
    # blue-1 サーブ → 赤 3 回 → 青 1 回
    contacts = [_c(0, 0, L), _c(40, 4, R), _c(70, 5, R), _c(90, 6, R), _c(130, 1, L)]
    assert kinds(label_plays(contacts)) == [
        ("serve", "blue-1"), ("receive", "red-1"), ("toss", "red-2"), ("attack", "red-3"), ("receive", "blue-2"),
    ]


def test_holding_before_serve_collapses_to_last_touch():
    contacts = [_c(0, 0, L), _c(10, 0, L), _c(30, 0, L), _c(70, 4, R)]
    plays = label_plays(contacts)
    assert kinds(plays) == [("serve", "blue-1"), ("receive", "red-1")]
    assert plays[0]["frame"] == 30


def test_block_right_after_attack_at_net():
    contacts = [_c(0, 4, R), _c(40, 0, L), _c(60, 1, L), _c(80, 2, L), _c(90, 5, NET_R), _c(120, 6, R)]
    k = kinds(label_plays(contacts))
    assert k[3] == ("attack", "blue-3")
    assert k[4] == ("block", "red-2")
    assert k[5] == ("receive", "red-3")


def test_two_touch_attack_over_net():
    contacts = [_c(0, 4, R), _c(40, 0, L), _c(60, 1, L), _c(100, 5, R)]
    assert kinds(label_plays(contacts))[1:3] == [("receive", "blue-1"), ("attack", "blue-2")]


def test_serve_miss_ends_at_the_serve_even_if_a_teammate_touches():
    # blue-1 のサーブがネットを越えず、味方の blue-2 が触る → 赤の得点
    plays = label_plays([_c(0, 0, L), _c(40, 1, L)])
    assert is_serve_miss(plays, "red")
    assert not is_serve_miss(plays, "blue")
    # 相手が触っていればサーブミスではない
    assert not is_serve_miss(label_plays([_c(0, 0, L), _c(40, 4, R)]), "red")


def test_classify_rally_cuts_teammate_touch_after_serve_miss():
    n = 80
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 0] = court.to_pixel(-17, 9)
    players[:, 1] = court.to_pixel(-5, 9)
    players[:, 4] = court.to_pixel(8, 9)
    ball = np.full((n, 2), np.nan, np.float32)
    s, t = np.array(court.to_pixel(-17, 9)), np.array(court.to_pixel(-5, 9))
    for f in range(n):
        if f <= 40:  # サーブ → 味方の手元へ
            ball[f] = s + (t - s) * f / 40
        else:  # 味方が触って後ろへ
            ball[f] = t + np.array([-15.0, 8.0]) * (f - 40)
    plays, outcome, who = classify_rally(players, ball, 0, n - 1, "red", serve=0, server=0)
    assert kinds(plays) == [("serve", "blue-1")]
    assert (outcome, who) == ("miss", "blue-1")


def test_straight_flight_with_drag_is_not_a_contact():
    # 等速で減速するだけの直線 → 接触なし。途中で向きが変わる → 接触
    t = np.arange(60, dtype=np.float32)
    speed = 30 * np.exp(-t / 40)
    x = 100 + np.cumsum(speed)
    ball = np.stack([x, np.full_like(x, 500)], 1)
    assert contact_candidates(ball, 0, 60) == []
    turn = ball.copy()
    turn[30:, 1] = 500 + (t[30:] - 30) * 12
    turn[30:, 0] = turn[29, 0]
    found = [f for f, _ in contact_candidates(turn, 0, 60)]
    assert any(abs(f - 29) <= 2 for f in found)


def _serve_scene(server_u: float):
    """blue-1 が (server_u, 9) でボールを持ち、20 フレーム目にネットへ打つ。ほかの人は遠く。"""
    n = 60
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 0] = court.to_pixel(server_u, 9)
    players[:, 4] = court.to_pixel(8, 9)
    ball = np.full((n, 2), np.nan, np.float32)
    sx, sy = court.to_pixel(server_u, 9)
    for f in range(n):
        ball[f] = (sx + (f % 4) * 0.5, sy) if f <= 20 else (sx + 25.0 * (f - 20), sy)
    return players, ball


def test_serve_from_known_server_who_steps_inside_the_endline():
    players, ball = _serve_scene(-16.5)
    assert find_serve(players, ball, 0, 59) is None  # 誰がサーバーか分からないとエンドライン内は拾わない
    f = find_serve(players, ball, 0, 59, server=0)
    assert f is not None and 15 <= f <= 25
    assert find_serve(players, ball, 0, 59, team="blue") == f
    assert find_serve(players, ball, 0, 59, server=1) is None  # 別の人の手元からは拾わない
