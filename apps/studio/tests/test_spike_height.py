"""スパイクの打点の高さ（横カメラ）と高打点スパイクの判定。"""
import json

import cv2
import numpy as np
import pytest

from aegis import camera_layout, court, side_camera, spike_height as sh


# ---------------------------------------------------------------- 横カメラの写り方

def test_court_corners_land_on_reference_pixels():
    for (u, v), (x, y) in side_camera.CORNERS:
        px, py = side_camera.to_side(u, v, 0.0)
        assert px == pytest.approx(x, abs=0.5)
        assert py == pytest.approx(y, abs=0.5)


@pytest.mark.parametrize("u,v,h", [(0, 18, 0), (-3, 9, 5.5), (2, 4, 7.0), (-1, 15, 3.2)])
def test_height_at_inverts_to_side(u, v, h):
    _x, y = side_camera.to_side(u, v, h)
    assert side_camera.height_at(u, v, y) == pytest.approx(h, abs=1e-6)


def test_higher_points_are_higher_on_screen():
    assert side_camera.to_side(0, 9, 6)[1] < side_camera.to_side(0, 9, 2)[1]


def test_net_post_height_matches_real_net():
    # 旧配置: 手前の支柱（v ≒ 20）の上端は横画像の y ≒ 519。実際のネット（約 2.43 m = 4.9 マス）とそろう
    with camera_layout.use(camera_layout.LEGACY):
        assert side_camera.height_at(0.0, 20.0, 519.0) == pytest.approx(5.0, abs=0.15)


@pytest.mark.parametrize("layout", list(camera_layout.LAYOUTS.values()), ids=lambda lay: lay.id)
def test_antenna_top_is_about_three_meters(layout):
    with camera_layout.use(layout):
        assert 5.6 < sh.ANTENNA_TOP < 6.3


def test_centered_side_camera_sees_antenna_at_eye_level():
    # 中央合わせの横カメラは高さ 2.98 m で、アンテナの先（約 3 m）とほぼ同じ高さ。画面の真ん中の行に写る
    with camera_layout.use(camera_layout.CENTERED):
        assert abs(side_camera.to_side(0.0, 18.0, sh.ANTENNA_TOP)[1] - 540) < 3
        assert abs(side_camera.to_side(0.0, 0.0, sh.ANTENNA_TOP)[1] - 540) < 3


# ---------------------------------------------------------------- 打点の求め方

def test_fit_contact_ignores_outliers_off_the_line():
    pts = [(g, 6.6 - 0.1 * (g - 92)) for g in range(92, 101)]
    pts += [(95, 4.0), (97, 3.8), (99, 9.5)]  # 服やスコアの数字を取り違えた塊
    assert sh.fit_contact(pts, 100) == pytest.approx(5.8, abs=0.05)


def test_fit_contact_needs_enough_frames():
    assert sh.fit_contact([(98, 6.0), (99, 6.0)], 100) is None
    assert sh.fit_contact([], 100) is None


def test_fit_contact_rejects_too_steep_lines():
    # 1 コマで 2 マスも動く並びはトスのボールではない
    assert sh.fit_contact([(97, 3.0), (98, 5.0), (99, 7.0)], 100) is None


def _ball_frames(f, heights, u, v, size=(1080, 1920)):
    """背景（暗い青）に、赤と緑のボールを高さ heights[g] で描いた横画像。"""
    rng = np.random.default_rng(0)
    base = np.full((*size, 3), (90, 40, 30), np.uint8)
    base = cv2.add(base, rng.integers(0, 6, base.shape, dtype=np.uint8))
    # 動かない赤と緑の塊（スコアの数字のつもり）。背景と同じなので無視されること
    cv2.circle(base, *(((int(side_camera.to_side(u, v, 6.0)[0]) + 12, int(side_camera.to_side(u, v, 6.0)[1])), 5)),
               (40, 40, 230), -1)
    cv2.circle(base, (int(side_camera.to_side(u, v, 6.0)[0]) + 18, int(side_camera.to_side(u, v, 6.0)[1])), 4,
               (40, 200, 40), -1)
    sides = {}
    for g in range(*sh.window(f)):
        img = base.copy()
        if g in heights:
            x, y = side_camera.to_side(u, v, heights[g])
            c = (int(round(x)), int(round(y)))
            cv2.ellipse(img, c, (6, 6), 0, 0, 180, (40, 40, 200), -1)  # 赤
            cv2.ellipse(img, c, (6, 6), 0, 180, 360, (60, 180, 60), -1)  # 緑
        sides[g] = img
    return sides


def test_contact_height_from_synthetic_side_frames():
    f, u, v = 100, -1.0, 6.0
    heights = {g: 6.8 - 0.08 * (g - (f - 8)) for g in range(f - 8, f + 1)}
    sides = _ball_frames(f, heights, u, v)
    ball = np.full((200, 2), np.nan, np.float32)
    for g in range(80, 110):
        ball[g] = court.to_pixel(u, v)
    got = sh.contact_height(sides, ball, f)
    assert got == pytest.approx(heights[f], abs=0.15)
    assert sh.is_high(got)


def test_contact_height_unknown_when_ball_hidden():
    f, u, v = 100, 1.0, 9.0
    sides = _ball_frames(f, {}, u, v)
    ball = np.full((200, 2), np.nan, np.float32)
    ball[80:110] = court.to_pixel(u, v)
    assert sh.contact_height(sides, ball, f) is None


def test_window_scales_with_fps():
    a30, b30 = sh.window(1000, 30.0)
    a60, b60 = sh.window(1000, 60.0)
    assert 1000 - a60 == 2 * (1000 - a30)
    assert b60 - 1000 == 2 * (b30 - 1000)


# ---------------------------------------------------------------- 判定と言葉

def test_is_high_compares_with_antenna_top():
    assert sh.is_high(sh.ANTENNA_TOP + 0.2) is True
    assert sh.is_high(sh.ANTENNA_TOP - 0.2) is False
    assert sh.is_high(None) is None


def test_labels_do_not_show_height_numbers():
    for h in (None, 4.0, 7.0):
        text = sh.label(h)
        assert not any(ch.isdigit() for ch in text)
    assert "高打点" in sh.label(7.0)
    assert "下" in sh.label(4.0)


def test_block_note_tells_whether_it_was_preventable():
    assert "位置どおりでも" in sh.block_note(7.0, True)
    assert "ずれ" in sh.block_note(7.0, False)
    assert "防げた" in sh.block_note(4.0, False)
    assert sh.block_note(4.0, True) == ""
    assert sh.block_note(None, True) == ""


# ---------------------------------------------------------------- 残し方

def test_attack_frames_from_rallies():
    data = {"rallies": [
        {"plays": [{"kind": "toss", "frame": 10}, {"kind": "attack", "frame": 20}]},
        {"plays": [{"kind": "attack", "frame": 50}, {"kind": "attack", "frame": 20}]},
    ]}
    assert sh.attack_frames(data) == [20, 50]
    assert sh.attack_frames(None) == []


def test_save_and_load_roundtrip(tmp_path):
    sh.save(tmp_path, {20: 6.123456, 50: None})
    assert sh.load(tmp_path) == {20: pytest.approx(6.123, abs=1e-3), 50: None}


def test_load_ignores_other_versions(tmp_path):
    (tmp_path / sh.FILE_NAME).write_text(json.dumps({"version": sh.VERSION + 1, "heights": {"1": 6.0}}))
    assert sh.load(tmp_path) == {}
    assert sh.load(tmp_path / "missing") == {}
