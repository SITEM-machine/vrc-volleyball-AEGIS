"""ボールの追跡: コートの外に止まったままのボールがあっても、試合のボールを追う。"""
import numpy as np

from aegis import detect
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
