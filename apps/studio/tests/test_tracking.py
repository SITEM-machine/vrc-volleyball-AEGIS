import numpy as np

from vbstudio import court
from vbstudio.tracking import RallySpan, Tracklet, find_formation, follow_rotation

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
