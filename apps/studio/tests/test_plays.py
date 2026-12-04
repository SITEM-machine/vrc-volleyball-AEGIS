import numpy as np

from aegis import court
from aegis.analyze import (
    classify_rally,
    contact_candidates,
    find_serve,
    is_serve_miss,
    label_plays,
    trail_touches,
)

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


def test_trail_color_change_is_a_touch_by_the_new_team():
    trail = np.zeros(80, np.int8)
    trail[5:30] = 1
    trail[30:60] = 2
    trail[45] = 0  # 読めないフレームは飛ばす
    assert trail_touches(trail, 0, 79) == [(29, "red")]
    # 2 フレームだけの読み違いは触れたことにしない
    flicker = np.ones(80, np.int8)
    flicker[40:42] = 2
    assert trail_touches(flicker, 0, 79) == []
    assert trail_touches(None, 0, 79) == []


def _block_scene(hard: bool):
    """赤のサーブ → 青 3 回（最後はネット際のスパイク）→ 赤のブロック → 赤のレシーブ。

    ブロックは 105 フレーム目、ボールはネットから 3.5 マス（ブロッカーの足元円は 1.2 マス）。
    hard でないときは向きがほとんど変わらないワンタッチ、hard のときは大きく跳ね返る。
    """
    keys = [  # (フレーム, u, v)
        (0, 17, 9), (40, -8, 9), (70, -2, 5), (100, -1, 12), (105, 3.5, 12),
        (140, 12, 10) if not hard else (125, 3, 2), (175, 8, 4),
    ]
    n = 190
    ball = np.full((n, 2), np.nan, np.float32)
    for (fa, ua, va), (fb, ub, vb) in zip(keys, keys[1:]):
        a, b = np.array(court.to_pixel(ua, va)), np.array(court.to_pixel(ub, vb))
        for f in range(fa, fb + 1):
            ball[f] = a + (b - a) * (f - fa) / (fb - fa)
    last = keys[-1]
    for f in range(last[0] + 1, n):
        ball[f] = ball[last[0]] + (ball[last[0]] - ball[last[0] - 1]) * (f - last[0])
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 4] = court.to_pixel(17, 9)  # red-1 サーバー
    players[:, 0] = court.to_pixel(-8, 9)  # blue-1
    players[:, 1] = court.to_pixel(-2, 5)  # blue-2
    players[:, 2] = court.to_pixel(-1, 12)  # blue-3 アタッカー
    players[:, 5] = court.to_pixel(1.2, 12)  # red-2 ブロッカー
    players[:, 6] = court.to_pixel(12, 10) if not hard else court.to_pixel(3, 2)  # red-3
    trail = np.full(n, 2, np.int8)
    trail[41:106] = 1  # 青が触っているあいだは青。ブロックで赤に変わる
    return players, ball, trail


def test_one_touch_block_found_from_trail_color():
    players, ball, trail = _block_scene(hard=False)
    plays, _o, _w = classify_rally(players, ball, 0, 189, "blue", serve=0, server=4, trail=trail)
    assert kinds(plays) == [
        ("serve", "red-1"), ("receive", "blue-1"), ("toss", "blue-2"), ("attack", "blue-3"),
        ("block", "red-2"), ("receive", "red-3"),
    ]
    assert plays[4]["frame"] == 105
    # トレイルの色が無いと、向きのほとんど変わらないワンタッチは見えない
    plays, _o, _w = classify_rally(players, ball, 0, 189, "blue", serve=0, server=4)
    assert ("block", "red-2") not in kinds(plays)


def test_attack_just_before_a_block_is_not_swallowed():
    # スパイクの 5 フレーム後に大きく跳ね返るブロック。速度の窓がまたがってもスパイクは残る
    players, ball, trail = _block_scene(hard=True)
    plays, _o, _w = classify_rally(players, ball, 0, 189, "blue", serve=0, server=4, trail=trail)
    k = kinds(plays)
    assert ("attack", "blue-3") in k
    assert k[k.index(("attack", "blue-3")) + 1] == ("block", "red-2")


def test_touch_goes_to_the_trail_team_even_if_a_rival_stands_closer():
    # トスの場所で赤の人の足元円のほうがボールに近くても、そのあとトレイルが青のままなら青の人が触れた
    players, ball, trail = _block_scene(hard=False)
    players[:, 1] = court.to_pixel(-2.6, 5)  # blue-2 は少し離れる
    players[:, 7] = court.to_pixel(-2, 5.2)  # red-4 がすぐそば
    plays, _o, _w = classify_rally(players, ball, 0, 189, "blue", serve=0, server=4)
    assert any(p == "red-4" for _k, p in kinds(plays))  # トレイルが無いと近い赤の人にしてしまう
    plays, _o, _w = classify_rally(players, ball, 0, 189, "blue", serve=0, server=4, trail=trail)
    assert kinds(plays)[2] == ("toss", "blue-2")
