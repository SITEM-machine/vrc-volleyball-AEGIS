"""ボールの軌道のトレイルを手がかりに、色の似たアバターではなく試合のボールを追う。"""
import cv2
import numpy as np

from aegis import detect
from aegis.analyze import track_ball, trail_heads

COURT = (48, 150, 234)  # コートの橙（BGR）
BLUE_TRAIL = tuple(int(v) for v in cv2.cvtColor(np.uint8([[[145, 100, 235]]]), cv2.COLOR_HSV2BGR)[0, 0])  # コート上の青のトレイル（紫）


def _frame(draw):
    img = np.full((1080, 1920, 3), COURT, np.uint8)
    draw(img)
    return img


def _ball(img, x, y):
    cv2.circle(img, (x, y), 9, (255, 255, 255), -1)
    cv2.ellipse(img, (x, y), (9, 9), 0, 0, 120, (40, 30, 200), -1)
    cv2.ellipse(img, (x, y), (9, 9), 0, 200, 300, (40, 30, 200), -1)


def _trail(img, head=(900, 500), tail=(600, 600)):
    """ボールの側が太く（直径ほど）、尾の側ほど細い帯。"""
    hx, hy = head
    tx, ty = tail
    d = np.array([hx - tx, hy - ty], float)
    d /= np.hypot(*d)
    side = np.array([-d[1], d[0]])
    pts = np.array([np.array(head) + side * 9, np.array(head) - side * 9, np.array(tail)], np.int32)
    cv2.fillPoly(img, [pts], BLUE_TRAIL)


def _cands(img):
    small = cv2.resize(img, (960, 540), interpolation=cv2.INTER_AREA)
    hs = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    return detect._with_trail_heads(detect._ball_candidates(hsv, hs, limit=False), hsv, hs, [])


def test_ball_at_the_wide_end_of_the_trail_is_a_trail_candidate():
    img = _frame(lambda im: (_trail(im), _ball(im, 906, 498)))
    c = _cands(img)
    head = [x for x in c if x[3] == 2.0]
    assert len(head) == 1
    assert abs(head[0][0] - 906) < 5 and abs(head[0][1] - 498) < 5
    assert c[0] is head[0]  # 押し出されないよう先頭に置く


def test_ball_missed_by_colors_is_found_from_the_trail():
    # 白線と重なるなどして色の候補にならなかったボールも、トレイルの先端から見つける
    def draw(im):
        _trail(im)
        _ball(im, 906, 498)
        cv2.line(im, (906, 300), (906, 700), (255, 255, 255), 3)

    head = [x for x in _cands(_frame(draw)) if x[3] == 2.0]
    assert len(head) == 1 and abs(head[0][0] - 906) < 8 and abs(head[0][1] - 498) < 8


def test_trail_without_a_ball_at_its_head_gives_nothing():
    assert [x for x in _cands(_frame(_trail)) if x[3] == 2.0] == []


def test_thin_end_of_the_trail_is_not_the_head():
    # 尾の側にボールの色（赤と白の服など）があっても、先端とはみなさない
    img = _frame(lambda im: (_trail(im), _ball(im, 590, 604)))
    assert [x for x in _cands(img) if x[3] == 2.0] == []


def test_detect_frame_marks_the_trail_ball():
    img = _frame(lambda im: (_trail(im), _ball(im, 906, 498)))
    sb = np.zeros((detect.SB_H, detect.SB_W, 3), np.uint8)
    _circles, balls, _score = detect.detect_frame(img, sb)
    assert any(k == 2.0 and abs(x - 906) < 5 for x, _y, _a, _tb, _tr, k in balls)


def _rows_avatar_and_flying_ball(n, fly_from, fake_heads=()):
    """アバターの緑（確かな候補）が 1 か所で揺れ、fly_from から試合のボールがトレイル付きで飛ぶ。"""
    rows = []
    for f in range(n):
        rows.append((f, 300.0 + 2 * f, 300.0, 600.0, 0, 0, 1.0))
        if f >= fly_from:
            rows.append((f, 1000.0 + 8 * (f - fly_from), 700.0, 200.0, 120, 0, 2.0))
        if f in fake_heads:
            rows.append((f, 700.0, 500.0, 200.0, 0, 50, 2.0))
    return np.array(rows, np.float32)


def test_tracker_leaves_the_avatar_for_the_ball_with_a_trail():
    b = _rows_avatar_and_flying_ball(120, 40)
    ball = track_ball(b, 120, 30.0)
    assert ball[30, 1] == 300.0  # 飛ぶ前は、ほかに無いのでアバターの緑を追う
    assert np.allclose(ball[45:, 0], 1000.0 + 8 * (np.arange(45, 120) - 40))
    assert np.allclose(ball[45:, 1], 700.0)


def test_a_head_seen_in_a_single_frame_is_ignored():
    b = _rows_avatar_and_flying_ball(60, 1000, fake_heads=(20,))
    ball = track_ball(b, 60, 30.0)
    assert np.allclose(ball[:, 1], 300.0)


def test_trail_heads_counts_the_frames_of_each_flight():
    b = _rows_avatar_and_flying_ball(60, 30, fake_heads=(10, 11))
    b = b[np.argsort(b[:, 0], kind="stable")]
    chain = trail_heads(b, 30.0)
    assert (chain[b[:, 6] < 1.5] == 0).all()
    assert (chain[(b[:, 6] > 1.5) & (b[:, 2] == 500.0)] == 2).all()
    assert (chain[(b[:, 6] > 1.5) & (b[:, 2] == 700.0)] == 30).all()


# ---------------------------------------------------------------- トレイルの色で選ぶ候補（先端が見つからないコマ）
# 列: フレーム, x, y, 面積, 青のトレイルの画素, 赤のトレイルの画素, 見つけ方（0 = 赤と白, 1 = 緑, 2 = トレイルの先端）


def _players(n, *xy):
    p = np.full((n, 8, 2), np.nan, np.float32)
    for s, (x, y) in enumerate(xy):
        p[:, s] = (x, y)
    return p


def test_spiked_ball_is_followed_by_its_trail_not_the_hand_nearby():
    """スパイクのあと、先端は数コマおきにしか見つからなくても、赤いトレイルを引いて飛ぶボールを追う（手に残らない）。"""
    n, hit = 60, 40
    rows = []
    for f in range(n):
        rows.append((f, 1000.0, 300.0, 300.0, 60, 20, 1.0))  # 打った人の近くの手（緑。トレイルは少し）
        if f < hit:
            rows.append((f, 600.0 + 10 * f, 300.0, 200.0, 0, 0, 1.0))  # トスで近づくボール
        else:
            # 強いスパイクは 1 コマに 100 px ほど進む。赤いトレイルを引き、先端は数コマおきにしか見つからない
            x, y = 1000.0 - 90 * (f - hit), 300.0 + 45 * (f - hit)
            rows.append((f, x, y, 200.0, 0, 320, 2.0 if f % 9 == 0 else 1.0))
    b = np.array(rows, np.float32)
    ball = track_ball(b, n, 30.0, _players(n, (1030, 330)))
    after = np.arange(hit + 3, n - 1)  # 最後のコマは、後ろのトレイルの候補が無いので確かめられない
    assert np.allclose(ball[after, 0], 1000.0 - 90 * (after - hit))


def test_avatar_in_trail_colors_is_not_taken_for_the_ball():
    """トレイルと同じ色の服のアバター（人といっしょに動き、トレイルの色の画素が多い）より、試合のボールを追う。"""
    n = 150
    rows = []
    for f in range(n):
        px = 400.0 + 0.5 * f
        rows.append((f, px + 20, 600.0, 300.0, 250, 0, 0.0))  # 服（人から見て同じ所）
        rows.append((f, 1200.0 + 3 * f, 400.0, 200.0, 0, 0, 1.0))  # 試合のボール（緑）
    b = np.array(rows, np.float32)
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 0, 0] = 400.0 + 0.5 * np.arange(n)
    players[:, 0, 1] = 600.0
    ball = track_ball(b, n, 30.0, players)
    assert np.allclose(ball[20:, 1], 400.0)


def test_trail_left_where_the_ball_was_hit_does_not_hold_the_tracker():
    """打った所に残るトレイルの帯の上で揺れる先端より、トレイルを引いて飛んでいくボールを追う。"""
    n, hit = 100, 30
    rows = []
    rng = np.random.default_rng(0)
    for f in range(n):
        if f < hit:
            rows.append((f, 400.0 + 15 * f, 500.0, 200.0, 0, 300, 2.0))  # 飛んでくるボール
            continue
        jx, jy = rng.uniform(-15, 15, 2)
        rows.append((f, 850.0 + jx, 500.0 + jy, 200.0, 0, 400, 2.0))  # 打った所に残る帯の上の先端
        rows.append((f, 850.0 + 14 * (f - hit), 500.0 - 6 * (f - hit), 200.0, 0, 300, 1.0))  # 飛んでいくボール
    b = np.array(rows, np.float32)
    ball = track_ball(b, n, 30.0)
    after = np.arange(hit + 10, n)
    assert np.allclose(ball[after, 0], 850.0 + 14 * (after - hit))
