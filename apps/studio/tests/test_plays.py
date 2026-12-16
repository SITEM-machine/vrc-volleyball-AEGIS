import numpy as np

from aegis import court
from aegis.analyze import (
    classify_rally,
    contact_candidates,
    find_serve,
    from_serving_team,
    is_serve_miss,
    label_plays,
    separate_repeats,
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
    # blue-1 サーブ → 赤 3 回 → 青 1 回。サーブを受けたらレシーブ、スパイクを受けたらディグ
    contacts = [_c(0, 0, L), _c(40, 4, R), _c(70, 5, R), _c(90, 6, R), _c(130, 1, L)]
    assert kinds(label_plays(contacts)) == [
        ("serve", "blue-1"), ("receive", "red-1"), ("toss", "red-2"), ("attack", "red-3"), ("dig", "blue-2"),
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
    assert k[5] == ("dig", "red-3")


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


def _jump_then_serve_scene():
    """blue-1 が (-19, 13) でボールをついている。ボールが手に隠れたあいだに、追跡が味方 blue-2（(-5, 13) に立つ）の
    飾りへ飛び移り（補間で一直線）、そこに 40 コマ留まってから blue-1 の手元へ戻る。本当のサーブは 90 コマ目。"""
    n = 150
    players = np.full((n, 8, 2), np.nan, np.float32)
    sx, sy = court.to_pixel(-19, 13)
    mx, my = court.to_pixel(-5, 13)
    players[:, 0] = (sx, sy)
    players[:, 1] = (mx, my)
    players[:, 4] = court.to_pixel(8, 9)
    ball = np.full((n, 2), np.nan, np.float32)
    for f in range(n):
        if f <= 20 or 66 <= f <= 90:
            ball[f] = (sx + (f % 4) * 0.5, sy)  # 手元でつく
        elif f <= 26:
            w = (f - 20) / 6
            ball[f] = (sx + (mx - 60 - sx) * w, sy)  # 飛び移り（補間）
        elif f <= 65:
            ball[f] = (mx - 60 + (f % 3), my)  # 味方の飾りの上で、ほとんど動かない
        else:
            ball[f] = (sx + 25.0 * (f - 90), sy)  # サーブ
    return players, ball


def test_jump_to_a_teammate_while_holding_the_ball_is_not_the_serve():
    players, ball = _jump_then_serve_scene()
    f = find_serve(players, ball, 0, 149, server=0)
    assert f is not None and 85 <= f <= 95
    assert find_serve(players, ball, 0, 149, team="blue") == f


def test_serve_into_the_net_falling_near_a_teammate_is_still_a_serve():
    # ネットにかかって手前に落ち、前衛の味方の近くで止まる
    n = 90
    players = np.full((n, 8, 2), np.nan, np.float32)
    sx, sy = court.to_pixel(-19, 9)
    players[:, 0] = (sx, sy)
    players[:, 1] = court.to_pixel(-2, 9)
    players[:, 4] = court.to_pixel(8, 9)
    nx = court.to_pixel(0, 9)[0]
    ball = np.full((n, 2), np.nan, np.float32)
    for f in range(n):
        if f <= 20:
            ball[f] = (sx + (f % 4) * 0.5, sy)
        else:
            ball[f] = (min(sx + 25.0 * (f - 20), nx), sy)
    for f in range(n):
        if ball[f, 0] >= nx and f > 20:
            ball[f:, 0] = court.to_pixel(-2.5, 9)[0]  # ネットで跳ね返って手前に落ちる
            break
    f = find_serve(players, ball, 0, 89, server=0)
    assert f is not None and 15 <= f <= 25


def _stuck_then_serve_scene():
    """red-1 が (19, 9) でボールを持っている。20 コマ目に追跡が相手 blue-2（(-5, 13)）の飾りへ飛び移って張り付き、
    本当のサーブは 130 コマ目。追跡は飛んでいるボールのトレイルが読めた 140 コマ目から、飛ぶボールへ戻る。"""
    n = 200
    players = np.full((n, 8, 2), np.nan, np.float32)
    sx, sy = court.to_pixel(19, 9)
    mx, my = court.to_pixel(-5, 13)
    players[:, 4] = (sx, sy)
    players[:, 1] = (mx, my)
    players[:, 0] = court.to_pixel(-8, 9)
    ball = np.full((n, 2), np.nan, np.float32)
    trail = np.zeros(n, np.int8)
    for f in range(n):
        if f <= 20:
            ball[f] = (sx + (f % 4) * 0.5, sy)  # 手元で持つ
        elif f <= 26:
            w = (f - 20) / 6
            ball[f] = (sx + (mx - 60 - sx) * w, sy + (my - sy) * w)  # 飛び移り（補間）
        elif f < 140:
            ball[f] = (mx - 60 + (f % 3), my)  # 飾りの上で、ほとんど動かない（トレイルなし）
        else:
            ball[f] = (sx - 25.0 * (f - 130), sy)  # 飛んでいるサーブ
            trail[f] = 2
    return players, ball, trail


def test_serve_while_the_tracker_is_stuck_on_an_avatar_is_found_from_the_trail():
    players, ball, trail = _stuck_then_serve_scene()
    # トレイルを見ないと、手元から飾りへの飛び移りをサーブと取り違える（2026-12-10 23-34-45 のラリー 6）
    old = find_serve(players, ball, 0, 199, server=4)
    assert old is None or old < 100
    f = find_serve(players, ball, 0, 199, server=4, trail=trail)
    assert f is not None and 125 <= f <= 135


def test_a_jump_to_an_avatar_without_trail_is_not_the_serve():
    # サーバーの手元から飾りへの飛び移り（トレイルなし）は、トレイルが読める試合ではサーブにしない
    players, ball, trail = _stuck_then_serve_scene()
    f = find_serve(players, ball, 0, 199, server=4, trail=trail)
    assert f is None or f > 100


def test_serve_without_a_readable_trail_is_still_found():
    # トレイルが読める試合でも、そのサーブだけトレイルが読めなければトレイルを問わずに探す
    players, ball = _jump_then_serve_scene()
    trail = np.zeros(len(ball), np.int8)
    trail[0] = 1
    f = find_serve(players, ball, 0, 149, server=0, trail=trail)
    assert f is not None and 85 <= f <= 95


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
    """赤のサーブ → 青 3 回（最後はネット際のスパイク）→ 赤のブロック → 赤のディグ。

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
        ("block", "red-2"), ("dig", "red-3"),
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


def _repeat_scene(spots):
    """spots: [(フレーム, u, v)] のフレームにボールがそこにある。人はフレームごとに players で置く。"""
    n = 120
    players = np.full((n, 8, 2), np.nan, np.float32)
    ball = np.full((n, 2), np.nan, np.float32)
    for f, u, v in spots:
        ball[f] = court.to_pixel(u, v)
    return players, ball


def _slots(contacts):
    return [c[1] for c in contacts]


def test_ambiguous_second_touch_goes_to_the_overlapping_teammate():
    # blue-1 が一人でレシーブ → blue-1 と blue-2 の足元円が重なるところでトス。
    # 近さだけだと blue-1 が続けて触ったことになるので、重なっていた blue-2 にする
    players, ball = _repeat_scene([(0, 17, 9), (30, -8, 9), (70, -2.05, 5)])
    players[:, 4] = court.to_pixel(17, 9)
    players[:50, 0] = court.to_pixel(-8, 9)
    players[50:, 0] = court.to_pixel(-2, 5)
    players[:, 1] = court.to_pixel(-2.4, 5)
    hints = [{"fixed": True}, {"team": None, "reach": 95.0}, {"team": None, "reach": 95.0}]
    cs = [(0, 4, *ball[0]), (30, 0, *ball[30]), (70, 0, *ball[70])]
    assert _slots(separate_repeats(players, ball, cs, hints)) == [4, 0, 1]


def test_ambiguous_first_touch_is_fixed_when_the_second_is_certain():
    # 重なって見えたのはレシーブのほう。トスは blue-1 が一人で触っている
    players, ball = _repeat_scene([(0, 17, 9), (30, -8.05, 9), (70, -2, 5)])
    players[:, 4] = court.to_pixel(17, 9)
    players[:50, 0] = court.to_pixel(-8, 9)
    players[50:, 0] = court.to_pixel(-2, 5)
    players[:, 1] = court.to_pixel(-8.4, 9)
    hints = [{"fixed": True}, {"team": None, "reach": 95.0}, {"team": None, "reach": 95.0}]
    cs = [(0, 4, *ball[0]), (30, 0, *ball[30]), (70, 0, *ball[70])]
    assert _slots(separate_repeats(players, ball, cs, hints)) == [4, 1, 0]


def test_repeat_stays_when_no_one_else_is_near():
    players, ball = _repeat_scene([(0, 17, 9), (30, -8, 9), (70, -2, 5)])
    players[:, 4] = court.to_pixel(17, 9)
    players[:50, 0] = court.to_pixel(-8, 9)
    players[50:, 0] = court.to_pixel(-2, 5)
    players[:, 1] = court.to_pixel(-12, 15)  # 遠い
    hints = [{"fixed": True}, {"team": None, "reach": 95.0}, {"team": None, "reach": 95.0}]
    cs = [(0, 4, *ball[0]), (30, 0, *ball[30]), (70, 0, *ball[70])]
    assert _slots(separate_repeats(players, ball, cs, hints)) == [4, 0, 0]


def test_known_team_limits_the_replacement():
    # 付け替え先は、触れたと分かっているチームの人だけ
    players, ball = _repeat_scene([(0, 17, 9), (30, -8, 9), (70, -2.05, 5)])
    players[:, 4] = court.to_pixel(17, 9)
    players[:50, 0] = court.to_pixel(-8, 9)
    players[50:, 0] = court.to_pixel(-2, 5)
    players[:, 5] = court.to_pixel(-2.4, 5)  # 近いのは赤の人だけ
    hints = [{"fixed": True}, {"team": "blue", "reach": 95.0}, {"team": "blue", "reach": 95.0}]
    cs = [(0, 4, *ball[0]), (30, 0, *ball[30]), (70, 0, *ball[70])]
    assert _slots(separate_repeats(players, ball, cs, hints)) == [4, 0, 0]


def test_blocker_may_touch_again_after_the_block():
    # 赤のスパイク → 青のブロック（ネット際の blue-1）→ blue-1 がもう一度触る。これは直さない
    players, ball = _repeat_scene([(0, 2, 9), (8, -1, 9), (50, -2, 9.2)])
    players[:, 4] = court.to_pixel(2, 9)
    players[:, 0] = court.to_pixel(-1, 9)
    players[40:, 0] = court.to_pixel(-2, 9)
    players[:, 1] = court.to_pixel(-2.3, 9.2)
    hints = [{"team": None, "reach": 95.0}] * 3
    cs = [(0, 4, *ball[0]), (8, 0, *ball[8]), (50, 0, *ball[50])]
    assert _slots(separate_repeats(players, ball, cs, hints)) == [4, 0, 0]


def test_classify_rally_does_not_give_two_touches_in_a_row_to_one_player():
    # 赤のサーブ → blue-1 のレシーブ → blue-1 と blue-2 が重なるところでトス → blue-3 のスパイク
    keys = [(0, 17, 9), (40, -8, 9), (70, -2.05, 5), (100, -1, 12), (130, 10, 10)]
    n = 140
    ball = np.full((n, 2), np.nan, np.float32)
    for (fa, ua, va), (fb, ub, vb) in zip(keys, keys[1:]):
        a, b = np.array(court.to_pixel(ua, va)), np.array(court.to_pixel(ub, vb))
        for f in range(fa, fb + 1):
            ball[f] = a + (b - a) * (f - fa) / (fb - fa)
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 4] = court.to_pixel(17, 9)
    players[:55, 0] = court.to_pixel(-8, 9)
    players[55:, 0] = court.to_pixel(-2, 5)
    players[:, 1] = court.to_pixel(-2.4, 5)
    players[:, 2] = court.to_pixel(-1, 12)
    players[:, 6] = court.to_pixel(10, 10)
    plays, _o, _w = classify_rally(players, ball, 0, n - 1, "blue", serve=0, server=4)
    assert kinds(plays)[:4] == [("serve", "red-1"), ("receive", "blue-1"), ("toss", "blue-2"), ("attack", "blue-3")]


def test_ball_back_from_a_block_is_a_dig():
    # 青のスパイクが赤のブロックで青へ戻る → 青が拾うのもディグ
    contacts = [_c(0, 4, R), _c(40, 0, L), _c(60, 1, L), _c(80, 2, L), _c(90, 5, NET_R), _c(120, 0, L)]
    k = kinds(label_plays(contacts))
    assert k[4] == ("block", "red-2")
    assert k[5] == ("dig", "blue-1")


def test_chance_ball_over_the_net_is_a_receive():
    # 青が 1 回で返した（スパイクではない）ボールを受けるのはレシーブ
    contacts = [_c(0, 4, R), _c(40, 0, L), _c(100, 5, R)]
    assert kinds(label_plays(contacts))[1:] == [("receive", "blue-1"), ("receive", "red-2")]


def test_old_receive_after_a_spike_becomes_a_dig():
    from aegis.project import name_digs

    plays = [{"frame": 0, "kind": "serve"}, {"frame": 30, "kind": "receive"}, {"frame": 50, "kind": "toss"},
             {"frame": 70, "kind": "attack"}, {"frame": 90, "kind": "receive"}]
    name_digs(plays)
    assert [p["kind"] for p in plays] == ["serve", "receive", "toss", "attack", "dig"]


def test_without_a_found_serve_the_rally_starts_from_the_serving_team():
    # サーブが見つからなかった。前のラリーのあとで青がボールを渡し合い、赤のサーバーがボールをついてから打った
    contacts = [_c(0, 2, L), _c(30, 1, L), _c(200, 5, R), _c(260, 5, R), _c(320, 4, R), _c(400, 3, L)]
    kept = from_serving_team(contacts, "red")
    assert [c[0] for c in kept] == [320, 400]
    assert kinds(label_plays(kept)) == [("serve", "red-1"), ("receive", "blue-4")]
    # サーブ側の接触が無ければ、そのまま
    assert from_serving_team(contacts[:2], "red") == contacts[:2]
