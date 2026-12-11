"""ボールの追跡: コートの外に止まったままのボールがあっても、試合のボールを追う。"""
import cv2
import numpy as np

from aegis import analyze, detect
from aegis.analyze import static_balls, track_ball

N = 600
SPARE = [(752.0, 886.0), (1168.0, 886.0)]  # サイドラインの外に置いた予備のボール（中央合わせのテスト録画の位置）


def _rows(moving, gap=()):
    """フレームごとの検出の行。予備のボール 2 個は大きく写り、試合のボールは moving(f) の位置。"""
    rows = []
    for f in range(N):
        for x, y in SPARE:
            rows.append((f, x, y, 290.0, 0, 0))
        if f not in gap:
            x, y = moving(f)
            rows.append((f, x, y, 150.0, 0, 0))
    return np.array(rows, np.float32)


def _game_ball(f):
    return 900.0 + 0.5 * f, 400.0 + 0.3 * f


def test_spare_balls_are_static_and_game_ball_is_not():
    b = _rows(_game_ball)
    st = static_balls(b, N, 30.0)
    spare = b[:, 3] == 290.0
    assert st[spare].all()
    assert not st[~spare].any()


def test_ball_resting_for_a_few_seconds_is_still_tracked():
    # サーブの前に 3 秒ボールを持って立つ
    b = _rows(lambda f: (900.0, 400.0) if f < 90 else _game_ball(f))
    st = static_balls(b, N, 30.0)
    assert not st[(b[:, 3] == 150.0) & (b[:, 0] < 90)].any()


def test_tracker_does_not_jump_to_spare_ball_after_losing_game_ball():
    gap = range(200, 260)  # 2 秒見失う（人に隠れた）
    ball = track_ball(_rows(_game_ball, gap), N, 30.0)
    seen = ~np.isnan(ball[:, 0])
    assert seen[:200].all() and seen[260:].all()
    assert (ball[seen, 1] < 800).all()  # 予備のボール（y = 886）には移らない
    assert np.allclose(ball[300], _game_ball(300), atol=1)


def test_detection_keeps_enough_candidates_for_spare_balls():
    # 予備 2 個と試合のボールのほかに 1〜2 個写っても、試合のボールが押し出されない
    assert detect.BALL_MAX >= 5


def test_old_chunks_are_padded_as_green_detections():
    old4 = np.array([[0, 10, 20, 100]], np.float32)
    old6 = np.array([[0, 10, 20, 100, 5, 6]], np.float32)
    assert detect._pad_ball_rows(old4).tolist() == [[0, 10, 20, 100, 0, 0, 1]]
    assert detect._pad_ball_rows(old6).tolist() == [[0, 10, 20, 100, 5, 6, 1]]


def test_tracker_prefers_green_ball_over_red_white_candidate_nearby():
    # 確かな（緑の）ボールのすぐ近くに、赤と白だけの候補（えんじ色と白の服など）がある
    rows = []
    for f in range(60):
        x, y = 500.0 + 3 * f, 500.0
        rows.append((f, x, y, 100.0, 0, 0, 1.0))
        rows.append((f, x - 20.0, y + 25.0, 400.0, 0, 0, 0.0))
    ball = track_ball(np.array(rows, np.float32), 60, 30.0)
    assert np.allclose(ball[:, 1], 500.0)


def test_red_white_candidate_is_used_only_along_the_balls_path():
    # 緑が見えないコマは赤と白の候補でつなぐが、動きから外れた赤と白の候補には移らない
    rows = []
    for f in range(40):
        x = 500.0 + 10 * f
        rows.append((f, x, 500.0, 100.0, 0, 0, 1.0 if f < 10 else 0.0))
        if f >= 10:
            rows.append((f, x - 30.0, 530.0, 400.0, 0, 0, 0.0))
    ball = track_ball(np.array(rows, np.float32), 40, 30.0)
    assert np.allclose(ball[:, 0], 500.0 + 10 * np.arange(40))


def _frame_with(draw):
    img = np.full((1080, 1920, 3), (48, 150, 234), np.uint8)  # コートの橙
    draw(img)
    return cv2.cvtColor(img, cv2.COLOR_BGR2HSV)


def _ball_without_green(img, x=900, y=500):
    cv2.circle(img, (x, y), 8, (255, 255, 255), -1)  # 白
    cv2.ellipse(img, (x, y), (8, 8), 0, 0, 120, (40, 30, 200), -1)  # 赤（色相 178 前後）
    cv2.ellipse(img, (x, y), (8, 8), 0, 200, 300, (40, 30, 200), -1)


def test_ball_without_green_face_is_found_by_red_and_white():
    c = detect._ball_candidates(_frame_with(_ball_without_green))
    assert len(c) == 1 and abs(c[0][0] - 900) < 3 and abs(c[0][1] - 500) < 3
    assert c[0][3] == 0.0  # 赤と白だけの、弱い候補


def test_cyan_hair_is_not_a_ball():
    def hair(img):
        cv2.ellipse(img, (700, 400), (25, 6), 20, 0, 360, (200, 220, 140), -1)  # 水色の髪（色相 88）
        cv2.circle(img, (690, 398), 1, (90, 160, 120), -1)  # 髪の中の黄緑の点
    assert detect._ball_candidates(_frame_with(hair)) == []


def test_red_stick_on_white_line_is_not_a_ball():
    def stick(img):
        cv2.line(img, (1000, 300), (1000, 500), (255, 255, 255), 3)  # 白線
        cv2.line(img, (970, 420), (1030, 380), (40, 30, 200), 3)  # 赤い棒
    assert detect._ball_candidates(_frame_with(stick)) == []


def test_green_parts_of_an_avatar_are_not_tracked_as_the_ball():
    # 緑の服・飾りのアバター（blue-3）の近くに、その人といっしょに動く緑の候補が試合中ずっと写る。
    # 試合のボールはそこから離れた所を動いている。ボールはアバターに張り付かず、試合のボールを追う
    n = 1200
    players = np.full((n, 8, 2), np.nan, np.float32)
    walk = lambda f: (400.0 + 100 * np.sin(f / 50), 300.0 + 0.1 * f)  # noqa: E731
    rows = []
    for f in range(n):
        px, py = walk(f)
        players[f, 2] = (px, py)
        rows.append((f, px + 30.0, py - 35.0, 600.0, 0, 0, 1.0))  # アバターの緑（大きい）
        rows.append((f, px - 20.0, py - 40.0, 300.0, 0, 0, 1.0))
        rows.append((f, 1200.0 + 300 * np.sin(f / 40), 600.0, 150.0, 0, 0, 1.0))  # 試合のボール
    b = np.array(rows, np.float32)
    att = analyze.attached_balls(b, players, 30.0)
    assert att[b[:, 3] >= 300].all() and not att[b[:, 3] == 150].any()
    ball = track_ball(b, n, 30.0, players)
    assert np.nanmax(np.abs(ball[:, 1] - 600.0)) < 1


def test_ball_held_before_the_serve_is_still_tracked():
    # サーバーが 13 秒ボールを持ってついてから打つ。持っているあいだもボールは外さない
    n = 1500
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 4] = (1700.0, 400.0)
    rows = []
    for f in range(n):
        x, y = (1700.0 + 20, 400.0 - 10) if f < 390 else (1720.0 - 8 * (f - 390), 390.0)
        if x > 0:
            rows.append((f, x, y, 150.0, 0, 0, 1.0))
    b = np.array(rows, np.float32)
    assert not analyze.attached_balls(b, players, 30.0).any()


def test_ball_near_the_carrier_with_a_trail_is_kept():
    n = 1200
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 0] = (500.0, 500.0)
    rows = [(f, 530.0, 500.0, 600.0, 0, 0, 1.0) for f in range(n)]
    rows.append((600, 480.0, 520.0, 150.0, 0, 300, 1.0))  # その人が触れた試合のボール（赤のトレイル）
    b = np.array(rows, np.float32)
    att = analyze.attached_balls(b, players, 30.0)
    assert att[:-1].all() and not att[-1]
