"""カメラ配置ごとの写り方（ADR 0218）。"""
import json
import threading
from pathlib import Path

import cv2
import numpy as np
import pytest

from aegis import camera_layout as cl
from aegis import court, side_camera, vrchat
from aegis.project import Match

LAYOUTS = list(cl.LAYOUTS.values())


def bundled_points() -> list[dict]:
    return vrchat.load_paths(vrchat.source_dir() / vrchat.PATH_FILE)


def camera_center(p: np.ndarray) -> np.ndarray:
    """写像行列の零空間 = カメラの位置（court の (u, v, h)、マス）。"""
    _, _, vt = np.linalg.svd(p)
    c = vt[-1]
    return c[:3] / c[3]


def test_bundled_path_is_the_centered_layout():
    pts = bundled_points()
    top = [p for p in pts if p["PathIndex"] == 0]
    side = [p for p in pts if p["PathIndex"] == 1]
    for p in top:
        assert (p["Position"]["X"], p["Position"]["Z"]) == (0.0, 0.0)
        assert (p["Rotation"]["X"], p["Rotation"]["Y"], p["Rotation"]["Z"]) == (90.0, 90.0, 0.0)
    for p in side:
        assert p["Position"]["Y"] == pytest.approx(2.982, abs=1e-3)
        assert p["Zoom"] == pytest.approx(24.58, abs=0.01)
    assert cl.CURRENT is cl.CENTERED


def test_centered_overhead_court_is_in_the_middle():
    # 見下ろしは真上・真下向きなので、コートの中心は画面の中心
    lay = cl.CENTERED
    assert (lay.court_left_x + lay.court_right_x) / 2 == pytest.approx(960, abs=0.5)
    assert (lay.court_top_y + lay.court_bottom_y) / 2 == pytest.approx(540, abs=0.5)
    # 18 m × 9 m のコートなので、縦横のマスの大きさは（ほぼ）同じ
    with cl.use(lay):
        assert court.MAS_X == pytest.approx(court.MAS_Y, rel=0.01)


@pytest.mark.parametrize("layout,height_m", [(cl.LEGACY, 2.298), (cl.CENTERED, 2.982)], ids=["legacy", "centered"])
def test_side_reference_pixels_match_camera_height(layout, height_m):
    # 四隅の基準ピクセルから求めたカメラの高さが、カメラパスの Y（床が 0）とそろう
    with cl.use(layout):
        u, v, h = camera_center(side_camera.P)
    assert h * 0.5 == pytest.approx(height_m, abs=0.06)
    assert u == pytest.approx(0.0, abs=0.1)  # ネットの延長線上


def test_layouts_switch_per_thread():
    seen = {}

    def run():
        with cl.use(cl.LEGACY):
            seen["legacy"] = court.TOP_Y

    with cl.use(cl.CENTERED):
        t = threading.Thread(target=run)
        t.start()
        t.join()
        assert court.TOP_Y == cl.CENTERED.court_top_y
    assert seen["legacy"] == cl.LEGACY.court_top_y
    assert court.TOP_Y == cl.CURRENT.court_top_y  # 何も指定していないときはいまの標準


def test_unknown_or_missing_layout():
    assert cl.get("") is cl.LEGACY      # 配置を書く前の試合は旧配置
    assert cl.get(None) is cl.LEGACY
    assert cl.get("centered") is cl.CENTERED
    assert cl.get("someday") is cl.CURRENT


def test_old_match_json_reads_as_legacy(tmp_path):
    folder = tmp_path / "m"
    folder.mkdir()
    (folder / "match.json").write_text(json.dumps({
        "name": "m", "video": "video.mp4", "start_frame": 0, "end_frame": 10, "fps": 60.0,
        "width": 3840, "height": 1080, "app": "aegis", "version": 1,
    }), encoding="utf-8")
    m = Match.load(folder)
    assert m.camera_layout == "" and cl.get(m.camera_layout) is cl.LEGACY
    m.camera_layout = "centered"
    m.save()
    assert Match.load(folder).camera_layout == "centered"


def side_image(far_y: float) -> np.ndarray:
    img = np.full((1080, 1920, 3), (40, 30, 20), np.uint8)
    cv2.rectangle(img, (0, int(far_y) - 60), (1919, 1079), (220, 200, 60), -1)  # 床（水色）
    pts = np.array([[579, far_y], [1339, far_y], [1809, 900], [110, 900]], np.int32)
    cv2.fillPoly(img, [pts], (40, 150, 240))  # コート面（オレンジ）
    return img


@pytest.mark.parametrize("layout", LAYOUTS, ids=lambda lay: lay.id)
def test_detect_layout_from_side_view(layout):
    assert cl.detect([side_image(layout.side_far_line_y + 1)] * 3) is layout


def test_detect_gives_up_without_court():
    assert cl.detect([np.zeros((1080, 1920, 3), np.uint8)]) is None
    assert cl.detect([side_image(600)]) is None  # どの配置とも違う


def test_centered_values_come_from_the_bundled_path():
    # 中央合わせの写り方は、録画ではなく同梱のカメラパスの位置・向き・Zoom から計算する（ADR 0219）
    pts = bundled_points()
    for idx, cam, rot in ((0, cl.CENTERED_TOP, (90.0, 90.0, 0.0)), (1, cl.CENTERED_SIDE, (0.0, 90.0, 0.0))):
        for p in (q for q in pts if q["PathIndex"] == idx):
            assert (p["Position"]["X"], p["Position"]["Y"], p["Position"]["Z"], p["Zoom"]) == pytest.approx(cam)
            assert (p["Rotation"]["X"], p["Rotation"]["Y"], p["Rotation"]["Z"]) == rot


@pytest.mark.parametrize("u,v,h", [(0, 9, 10), (-10, 4, 6), (12, 15, 3), (-17, 1, 0.5), (5, 20, 2)])
def test_centered_side_camera_is_the_path_camera(u, v, h):
    # 四隅から組み立てた横カメラの写像が、カメラパスのピンホールカメラと同じ所に写す
    with cl.use(cl.CENTERED):
        assert side_camera.to_side(u, v, h) == pytest.approx(cl.side_pixel(cl.CENTERED_SIDE, u, v, h), abs=0.3)


def test_centered_overhead_is_the_path_camera():
    with cl.use(cl.CENTERED):
        for u, v in ((-18, 0), (18, 18), (7, 3), (-4, 12)):
            assert court.to_pixel(u, v) == pytest.approx(cl.top_pixel(cl.CENTERED_TOP, u, v), abs=0.1)
