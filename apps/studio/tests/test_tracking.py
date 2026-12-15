import numpy as np

from aegis import court
from aegis.points import Point, SetSpan
from aegis.tracking import RallySpan, Tracklet, find_formation, follow_rotation, rally_spans, side_outs

# 片面の 4 区画（見下ろし画像の向き）。左半面は u<0、右半面は u>0
LEFT = {"TL": (-13, 4), "TR": (-4, 4), "BR": (-4, 13), "BL": (-13, 13)}
RIGHT = {"TL": (4, 4), "TR": (13, 4), "BR": (13, 13), "BL": (4, 13)}
CLOCKWISE = ["TL", "TR", "BR", "BL"]


def _feat(person: int) -> np.ndarray:
    f = np.zeros(56, np.float32)
    f[person] = 1.0
    return f


def _tracklet(team: int, pid: int, f0: int, f1: int, uv, person: int) -> Tracklet:
    t = Tracklet(team)
    x, y = court.to_pixel(*uv)
    for f in range(f0, f1):
        t.add(f, x, y, _feat(team * 4 + person))
    t.pid = pid
    return t


def _pids_by_person(tracklets: list[Tracklet], f0: int) -> dict[int, int]:
    """f0 以降に始まるトラックレットの、人（見た目）→ ID。"""
    return {int(np.argmax(t.feat)) % 4: t.pid for t in tracklets if t.start >= f0}


def test_serving_side_that_scored_keeps_its_ids():
    # ラリー 1: 青がサーブ（人 0 がサーバー、空き区画は BL）。青が得点。
    # ラリー 2: 青が続けてサーブ。回らないので同じ人が同じ区画に戻るが、見た目の ID はサーバーと BR が入れ替わった。
    blue = [
        _tracklet(0, 0, 0, 100, (-20, 13), 0),
        _tracklet(0, 1, 0, 100, LEFT["TL"], 1),
        _tracklet(0, 2, 0, 100, LEFT["TR"], 2),
        _tracklet(0, 3, 0, 100, LEFT["BR"], 3),
        _tracklet(0, 3, 101, 200, (-20, 13), 0),
        _tracklet(0, 1, 101, 200, LEFT["TL"], 1),
        _tracklet(0, 2, 101, 200, LEFT["TR"], 2),
        _tracklet(0, 0, 101, 200, LEFT["BR"], 3),
    ]
    red = [_tracklet(1, k, 0, 200, RIGHT[q], k) for k, q in enumerate(CLOCKWISE)]
    spans = [RallySpan(0, 100, None, False), RallySpan(101, 200, 0, True)]

    follow_rotation([blue, red], spans, 201)

    assert _pids_by_person(blue, 101) == {0: 0, 1: 1, 2: 2, 3: 3}
    assert _pids_by_person(red, 101) == {0: 0, 1: 1, 2: 2, 3: 3}


def test_side_that_wins_serve_rotates_one_step():
    # ラリー 1: 青がサーブ、赤が得点。ラリー 2: 赤がサーブ権を取って時計回りに一つ回る。
    red1 = {0: "TL", 1: "TR", 2: "BR", 3: "BL"}
    red = [_tracklet(1, k, 0, 100, RIGHT[q], k) for k, q in red1.items()]
    # 回ったあと: 人 k は一つ先の区画へ。後衛の右（右半面では TR）に回った人 0 がサーバーになる
    nxt = {k: CLOCKWISE[(CLOCKWISE.index(q) + 1) % 4] for k, q in red1.items()}
    assert nxt[0] == "TR"
    # 見た目の ID はずれている（人 0 → 2 → 1 → 0 と入れ替わった）
    red += [
        _tracklet(1, 2, 101, 200, (20, 4), 0),
        _tracklet(1, 0, 101, 200, RIGHT[nxt[1]], 1),
        _tracklet(1, 1, 101, 200, RIGHT[nxt[2]], 2),
        _tracklet(1, 3, 101, 200, RIGHT[nxt[3]], 3),
    ]
    blue = [
        _tracklet(0, 0, 0, 100, (-20, 13), 0),
        _tracklet(0, 1, 0, 100, LEFT["TL"], 1),
        _tracklet(0, 2, 0, 100, LEFT["TR"], 2),
        _tracklet(0, 3, 0, 100, LEFT["BR"], 3),
        _tracklet(0, 0, 101, 200, LEFT["BL"], 0),
        _tracklet(0, 1, 101, 200, LEFT["TL"], 1),
        _tracklet(0, 2, 101, 200, LEFT["TR"], 2),
        _tracklet(0, 3, 101, 200, LEFT["BR"], 3),
    ]
    spans = [RallySpan(0, 100, None, False), RallySpan(101, 200, 1, True)]

    follow_rotation([blue, red], spans, 201)

    assert _pids_by_person(red, 101) == {0: 0, 1: 1, 2: 2, 3: 3}
    assert _pids_by_person(blue, 101) == {0: 0, 1: 1, 2: 2, 3: 3}


def _positions(rows: list[tuple[int, list]]) -> np.ndarray:
    """(フレーム数, 8 人の (u, v) か None) の列を、区間ごとに並べた (n, 8, 2)。"""
    out = []
    for n, row in rows:
        frame = [court.to_pixel(*uv) if uv is not None else (np.nan, np.nan) for uv in row]
        out += [frame] * n
    return np.array(out, np.float32)


RECV = [RIGHT[q] for q in CLOCKWISE]


def test_formation_is_read_after_the_warp():
    # ワープ前、ネット際の blue-4 がボールを追ってエンドラインの後ろへ出て、サーブ時配置に見える。
    # ワープで全員が飛び、blue-1 がサーバー（後衛の右 = BL）の並びになる。
    before = [LEFT["TL"], LEFT["TR"], LEFT["BR"], (-20, 3)] + RECV
    after = [(-20, 13), LEFT["TL"], LEFT["TR"], LEFT["BR"]] + [RIGHT[q] for q in ["TR", "BR", "BL", "TL"]]
    players = _positions([(60, before), (40, after)])

    form = find_formation(players, RallySpan(0, 100, 0, True))

    assert form.frame == 60 and form.server == 0
    assert form.homes[0] == {0: 3, 1: 0, 2: 1, 3: 2}


def test_formation_is_read_at_landing_even_if_a_player_walks_out_of_zone():
    # ワープで着地した直後、後衛の上（TL）の blue-2 が前へ歩いて前衛の上（TR）に入り、
    # サーブを待つあいだ blue-4 と同じ区画にいる。着地した瞬間の並びで読む。
    before = [LEFT["TL"], LEFT["TR"], LEFT["BR"], (-1, 1)] + RECV
    landed = [(-19, 13), (-12, 5), (-5, 13), (-5, 5)] + [(5, 5), (12, 5), (12, 13), (5, 13)]
    walked = [(-19, 13), (-7.5, 5), (-5, 13), (-5, 5)] + [(5, 5), (12, 5), (12, 13), (5, 13)]
    players = _positions([(30, before), (8, landed), (200, walked)])

    form = find_formation(players, RallySpan(0, 238, 0, True))

    assert form.frame == 30 and form.server == 0
    assert form.homes[0] == {0: 3, 1: 0, 2: 2, 3: 1}
    assert form.homes[1] == {0: 0, 1: 1, 2: 2, 3: 3}


def test_formation_allows_one_unseen_player():
    # red-4 の足元円が写っていない。残りの区画を受け持つとして並びを決める。
    row = [LEFT[q] for q in CLOCKWISE] + [(20, 4), RIGHT["TL"], RIGHT["BL"], None]
    players = _positions([(40, row)])

    form = find_formation(players, RallySpan(0, 40, 1, True))

    assert form.server == 4
    assert form.homes[1] == {0: 1, 1: 0, 2: 3, 3: 2}


def test_tracklet_across_point_is_split_at_next_rally():
    t = _tracklet(0, 2, 90, 120, LEFT["TL"], 0)
    tail = t.split(101)
    assert (t.start, t.end, tail.start, tail.end) == (90, 100, 101, 119)
    assert tail.pid == 2 and t.feat_n == 11 and tail.feat_n == 19


def test_side_outs_follow_the_score():
    # 青のサーブで赤が得点（赤が回る）、赤のサーブで赤が得点（回らない）、赤のサーブで青が得点（青が回る）
    assert side_outs(0, [1, 1, 0]) == [1, 1]
    # サーブ側が続けて得点したら、どちらも回らない
    assert side_outs(0, [0, 0]) == [0, 0]
    # 最初のサーブ側が分からないと、最初の得点側が回ったかは分からない
    assert side_outs(None, [1, 0]) == [1, None]


def _pt(frame, team, score, inferred=False):
    return Point(frame, team, score, 0, inferred)


def test_rally_spans_carry_inferred_points_and_mark_missing_ones():
    points = [
        _pt(100, "blue", (1, 0)),
        _pt(200, "red", (1, 1)),
        _pt(300, "red", (1, 2), True),  # 2 増えたので補った 1 点
        _pt(300, "red", (1, 3)),
        _pt(400, "blue", (3, 4)),  # 両方増えた読み落としのあと
        _pt(500, "blue", (4, 4)),
    ]
    spans = rally_spans(points, [SetSpan(0, 0, 600)])
    assert [(s.end, s.serving, s.scorer, s.follows, s.between, s.gap) for s in spans] == [
        (100, None, 0, False, (), False),
        (200, 0, 1, True, (), False),
        (300, 1, 1, True, (1,), False),
        (400, None, 0, False, (), True),
        (500, 0, 0, True, (), False),
    ]
    assert spans[2].merged and spans[3].merged and not spans[4].merged


def _blue_two_rallies(f1: int = 200) -> list[Tracklet]:
    """青: 1 本目は人 0 がサーバー、2 本目以降は回らずに同じ区画（サーブ権は赤へ）。"""
    first = {1: "TL", 2: "TR", 3: "BR"}
    blue = [_tracklet(0, 0, 0, 100, (-20, 13), 0)] + [_tracklet(0, k, 0, 100, LEFT[q], k) for k, q in first.items()]
    again = {0: "BL", 1: "TL", 2: "TR", 3: "BR"}
    for f0 in range(101, f1, 100):
        blue += [_tracklet(0, k, f0, f0 + 99, LEFT[q], k) for k, q in again.items()]
    return blue


def test_rotation_direction_comes_from_the_rule_not_from_looks():
    # 赤がサーブ権を取って回る。見た目は逆向きに回ったように見える（区画ごとの見た目が逆回りの並び）が、
    # 回る向きは毎回同じなので、規則どおり時計回りに一つ回したとして ID を付ける。
    red1 = {0: "TL", 1: "TR", 2: "BR", 3: "BL"}
    nxt = {k: CLOCKWISE[(CLOCKWISE.index(q) + 1) % 4] for k, q in red1.items()}
    red = [_tracklet(1, k, 0, 100, RIGHT[q], k) for k, q in red1.items()]
    # 人 k は nxt[k] に回ったが、逆回りならそこに来るはずの人 (k+2) の見た目をしている
    red += [_tracklet(1, k, 101, 200, (20, 4) if k == 0 else RIGHT[nxt[k]], (k + 2) % 4) for k in range(4)]
    spans = [RallySpan(0, 100, 0, False, 1), RallySpan(101, 200, 1, True, 0)]

    follow_rotation([_blue_two_rallies(), red], spans, 201)

    for t in red:
        if t.start >= 101:
            u, v = court.to_court(*t.xy[0])
            q = "server" if abs(u) >= 18 else [k for k, uv in RIGHT.items() if np.allclose(uv, (u, v), atol=0.5)][0]
            assert q == ("server" if t.pid == 0 else nxt[t.pid])


def test_rotation_continues_through_an_inferred_point():
    # ラリー 1: 青がサーブ、赤が得点（赤が回る）。補った 1 点も赤（赤のサーブで赤が得点、回らない）。
    # 2 本目の区間には補った得点のラリーも入っていて、配置がどちらのものか分からないので使わない。
    # 3 本目: 赤のサーブ。赤は 1 回だけ回っている。見た目の ID はずれている。
    red1 = {0: "TL", 1: "TR", 2: "BR", 3: "BL"}
    nxt = {k: CLOCKWISE[(CLOCKWISE.index(q) + 1) % 4] for k, q in red1.items()}
    red = [_tracklet(1, k, 0, 100, RIGHT[q], k) for k, q in red1.items()]
    for f0, shift in ((101, 1), (201, 2)):
        red += [_tracklet(1, (k + shift) % 4, f0, f0 + 99, (20, 4) if k == 0 else RIGHT[nxt[k]], k) for k in range(4)]
    spans = [
        RallySpan(0, 100, 0, False, 1),
        RallySpan(101, 200, 1, True, 1, (1,)),
        RallySpan(201, 300, 1, True, 0),
    ]

    follow_rotation([_blue_two_rallies(300), red], spans, 301)

    assert _pids_by_person(red, 201) == {0: 0, 1: 1, 2: 2, 3: 3}


def test_first_rally_without_formation_is_placed_by_position():
    # 録画の最初のラリー: 赤（レシーブ側）は試合前の立ち位置で、1 人がネット際のコート外にいるのでサーブ時配置に
    # ならない。青が得点して続けてサーブするので、赤は 2 本目も同じ区画に同じ人が戻る。
    # 1 本目は人 1 と人 2 の見た目が取り違えられているが、2 本目の区画から逆にたどった立ち位置で付ける。
    first_pos = {0: (1.5, -0.5), 1: (11, 5), 2: (12.5, 12), 3: (11, 15)}  # 人 k は CLOCKWISE[k] の区画あたり
    looks = {0: 0, 1: 2, 2: 1, 3: 3}
    red = [_tracklet(1, k, 0, 100, uv, looks[k]) for k, uv in first_pos.items()]
    red += [_tracklet(1, k, 101, 200, RIGHT[q], k) for k, q in enumerate(CLOCKWISE)]
    serve = {0: (-20, 13), 1: LEFT["TL"], 2: LEFT["TR"], 3: LEFT["BR"]}  # 青は 2 本とも同じ人がサーブ
    blue = [_tracklet(0, k, f0, f0 + 100, uv, k) for f0 in (0, 101) for k, uv in serve.items()]
    spans = [RallySpan(0, 100, None, False, 0), RallySpan(101, 200, 0, True, 0)]

    follow_rotation([blue, red], spans, 201)

    first = [t.pid for t in red if t.start < 101]
    second = [t.pid for t in red if t.start >= 101]
    assert first == second
