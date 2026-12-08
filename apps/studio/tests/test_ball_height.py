"""ボールの高さ（横カメラ）と、作戦ボードに置く真下の位置（ADR 0219）。"""
import cv2
import numpy as np
import pytest

from aegis import ball_height as bh
from aegis import camera_layout as cl
from aegis import court, side_camera, vrchat

LAYOUTS = list(cl.LAYOUTS.values())


def seen_on_floor(u, v, h, lay):
    """空間の (u, v, h) のボールが、見下ろしで重なって写る床の (u, v)。カメラからの光線を床まで延ばした所。"""
    cu, cv, ch = lay.overhead_camera
    s = ch / (ch - h)
    return cu + (u - cu) * s, cv + (v - cv) * s


# ---------------------------------------------------------------- 幾何

def test_bundled_overhead_camera_matches_layout():
    # 同梱のカメラパスの見下ろし（ワールドの X, Y, Z、床は Y = 0、原点はコート中央）を、court のマスに直すと
    # 配置の overhead_camera になる
    top = [p for p in vrchat.load_paths(vrchat.source_dir() / vrchat.PATH_FILE) if p["PathIndex"] == 0]
    pos = top[0]["Position"]
    u, v, h = -2 * pos["Z"], 9 - 2 * pos["X"], 2 * pos["Y"]
    assert cl.CURRENT.overhead_camera == pytest.approx((u, v, h), abs=0.01)


def test_centered_overhead_camera_is_above_the_court_center():
    # 中央合わせは真下向きなので、カメラの真下（コート中央）は画面の真ん中に写る
    cu, cv, _ch = cl.CENTERED.overhead_camera
    with cl.use(cl.CENTERED):
        assert court.to_pixel(cu, cv) == pytest.approx((960, 540), abs=1.0)


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda lay: lay.id)
def test_overhead_camera_height_matches_the_floor_scale(layout):
    # 真下向きのカメラなら、焦点距離 = 床のマスの大きさ（px）× カメラの高さ。ワールドのカメラは
    # Zoom ≒ 焦点距離 27.3 px/単位（FHD）で写る（中央合わせの Zoom 45 で 1229 px）
    _cu, _cv, ch = layout.overhead_camera
    with cl.use(layout):
        f = court.MAS_X * ch
    assert f == pytest.approx(27.3 * 45, rel=0.02)


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda lay: lay.id)
@pytest.mark.parametrize("u,v,h", [(6.0, 3.0, 14.0), (-12.0, 15.0, 6.0), (0.5, 9.0, 3.0), (-16.0, 1.0, 0.4)])
def test_ground_undoes_the_overhead_perspective(layout, u, v, h):
    su, sv = seen_on_floor(u, v, h, layout)
    with cl.use(layout):
        assert bh.ground(su, sv, h) == pytest.approx((u, v), abs=1e-9)


def test_high_balls_are_seen_farther_from_the_camera():
    # 中央合わせで、エンドライン際（u = 16）の高さ 3 m（6 マス）のボールは、約 3.2 マス外に見える
    su, sv = seen_on_floor(16.0, 9.0, 6.0, cl.CENTERED)
    assert su - 16.0 == pytest.approx(3.2, abs=0.05)
    assert sv == pytest.approx(9.0)


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda lay: lay.id)
def test_ray_on_side_passes_through_the_ball(layout):
    u, v, h = -5.0, 7.0, 8.0
    su, sv = seen_on_floor(u, v, h, layout)
    with cl.use(layout):
        x, y = bh.ray_on_side(su, sv, np.array([h]))[0]
        assert (x, y) == pytest.approx(side_camera.to_side(u, v, h), abs=1e-6)


# ---------------------------------------------------------------- 横画像で高さを読む

def side_with_ball(x, y, distractors=()):
    img = np.full((1080, 1920, 3), (90, 40, 30), np.uint8)
    for cx, cy in [(x, y), *distractors]:
        c = (int(round(cx)), int(round(cy)))
        cv2.ellipse(img, c, (6, 6), 0, 0, 180, (40, 40, 200), -1)  # 赤
        cv2.ellipse(img, c, (6, 6), 0, 180, 360, (60, 180, 60), -1)  # 緑
    return img


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda lay: lay.id)
@pytest.mark.parametrize("u,v,h", [(-4.0, 6.0, 9.0), (10.0, 12.0, 3.0), (2.0, 3.0, 15.0), (-8.0, 10.0, 20.0)])
def test_height_candidates_triangulate(layout, u, v, h):
    su, sv = seen_on_floor(u, v, h, layout)
    bg = np.full((1080, 1920, 3), (90, 40, 30), np.uint8)
    with cl.use(layout):
        img = side_with_ball(*side_camera.to_side(u, v, h))
        got = bh.height_candidates(img, bg, su, sv)
    assert len(got) == 1
    assert got[0][0] == pytest.approx(h, abs=0.15)


def test_height_candidates_ignore_blobs_off_the_ray():
    u, v, h = -4.0, 6.0, 9.0
    su, sv = seen_on_floor(u, v, h, cl.CENTERED)
    bg = np.full((1080, 1920, 3), (90, 40, 30), np.uint8)
    with cl.use(cl.CENTERED):
        x, y = side_camera.to_side(u, v, h)
        img = side_with_ball(x, y, distractors=[(x + 200, y), (x - 80, y + 150)])
        got = bh.height_candidates(img, bg, su, sv)
    assert [round(g[0]) for g in got] == [9]


# ---------------------------------------------------------------- 候補の選び方

def arc(n, h0=2.0, vz=0.6, g=0.012):
    return h0 + vz * np.arange(n) - g * np.arange(n) ** 2


def test_choose_follows_the_arc_past_wrong_candidates():
    true = arc(80, vz=0.5, g=0.0065)
    cands = [[(float(t), 1.0)] for t in true]
    for i in range(30, 42):  # 人の靴を取り違えた低い塊が続く。線分にはこちらの方が近い
        cands[i].append((1.1, 0.2))
    for i in (55, 56, 57):  # ボールが隠れて、靴だけが見える
        cands[i] = [(1.0, 0.5)]
    got = bh.choose(cands, 30.0)
    assert np.nanmax(np.abs(got - true)) < 0.1


def test_choose_fills_short_gaps_and_leaves_long_ones_unknown():
    true = arc(120, vz=0.3, g=0.0025)
    cands = [[(float(t), 1.0)] for t in true]
    for i in range(20, 26):  # 6 コマ隠れた
        cands[i] = []
    for i in range(60, 110):  # 長く隠れた
        cands[i] = []
    got = bh.choose(cands, 30.0)
    assert np.all(~np.isnan(got[20:26]))
    assert np.max(np.abs(got[20:26] - true[20:26])) < 0.2
    assert np.isnan(got[70:100]).all()


def test_choose_without_any_candidate():
    assert np.isnan(bh.choose([[] for _ in range(10)], 30.0)).all()


def test_choose_keeps_contacts():
    # 触れた瞬間に向きが変わっても、高さはつながっているので捨てない
    a = arc(40, h0=8.0, vz=-0.2, g=0.0)
    b = 0.2 + 0.5 * np.arange(1, 40)
    true = np.r_[a, b]
    got = bh.choose([[(float(t), 1.0)] for t in true], 30.0)
    assert np.nanmax(np.abs(got - true)) < 1e-6
    assert not np.isnan(got).any()


# ---------------------------------------------------------------- 作戦ボードの位置・保存

def test_board_track_moves_only_known_heights():
    with cl.use(cl.CENTERED):
        ball = np.array([court.to_pixel(*seen_on_floor(14.0, 4.0, 10.0, cl.CENTERED)),
                         court.to_pixel(14.0, 4.0), (np.nan, np.nan)], np.float32)
        heights = np.array([10.0, np.nan, 3.0])
        out = bh.board_track(ball, heights)
        assert court.to_court(*out[0]) == pytest.approx((14.0, 4.0), abs=0.01)
    assert tuple(out[1]) == tuple(ball[1])  # 高さが分からないフレームは、見えたまま
    assert np.isnan(out[2]).all()


def test_save_and_load(tmp_path):
    h = np.array([1.0, np.nan, 3.5], np.float32)
    done = np.array([True, True, False])
    bh.save(tmp_path, h, done)
    got_h, got_done = bh.load(tmp_path, 5)
    assert got_h[0] == 1.0 and np.isnan(got_h[1]) and got_h[2] == 3.5 and np.isnan(got_h[3:]).all()
    assert got_done.tolist() == [True, True, False, False, False]


def test_load_ignores_other_versions(tmp_path):
    np.savez(tmp_path / bh.FILE_NAME, version=np.int64(bh.VERSION + 1), heights=np.ones(3), done=np.ones(3, bool))
    h, done = bh.load(tmp_path, 3)
    assert np.isnan(h).all() and not done.any()
    h, done = bh.load(tmp_path / "missing", 3)
    assert not done.any()


def test_rally_spans_skip_rallies_without_scenes():
    data = {"rallies": [{"start": 10, "end": 50}, {"start": None, "end": None}, {"start": 70, "end": 90}]}
    assert bh.rally_spans(data) == [(10, 50), (70, 90)]
    assert bh.rally_spans(None) == []
