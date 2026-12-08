"""カメラ配置ごとの、映像上の写り方の固定値（ADR 0218）。

AEGIS は VRChat の 2 視点（見下ろし・横）を決まった位置から撮る前提で、コート四隅や横カメラの基準ピクセル、
スコア帯の切り抜き位置をアプリに同梱している（ADR 0019・0020・0157・0213）。カメラの位置を変えると
これらも変わるので、配置ごとにまとめて持ち、試合ごとにどの配置で撮ったかを match.json に残す。

- ``centered``（2026-12〜、いまの標準）: 見下ろしはコート中央の真上から真下向き、横は高さ 2.98 m。
- ``legacy``（〜2026-12）: 見下ろしは 5° 傾き、横は高さ 2.30 m。配置を書いていない古い試合はこれとみなす。

使う側は ``court`` ・ ``side_camera`` ・ ``scoreboard`` を通して読む。どの配置を使うかはスレッドごとに
``use()`` で切り替える（解析は別スレッド、見直しは画面のスレッドで、同時に別の試合を扱うため）。
何も指定していないスレッドは、いまの標準（CURRENT）を使う。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from dataclasses import dataclass, field

import numpy as np


@dataclass(frozen=True)
class Layout:
    id: str
    label: str
    # 見下ろし（FHD）のコート四隅: 左右の x、上下の y（ライン幅の真ん中）
    court_left_x: float
    court_right_x: float
    court_top_y: float
    court_bottom_y: float
    # 横（FHD）の床のコート四隅。((u, v), (x, y))
    side_corners: tuple
    # 横（FHD）で、手前（v = 18）のアンテナの先が写るピクセル
    antenna_tip: tuple[float, float]
    # 横（FHD）のスコア帯 (x, y, w, h)。w, h は scoreboard のスロットに合わせて全配置で同じ
    scoreboard_crop: tuple[int, int, int, int]
    # 横（FHD）で、奥のサイドライン（v = 0）が写る行。録画の配置を見分けるのに使う
    side_far_line_y: float = field(default=0.0)
    # 見下ろしカメラの位置 (u, v, h)（マス）。ボールの高さで、見下ろしの位置を真下へ直すのに使う（ball_height）。
    # ワールドの X が v（v = 9 - 2X）、Z が u（u = -2Z）、Y が h（h = 2Y）にあたる
    overhead_camera: tuple[float, float, float] = field(default=(0.0, 9.0, 35.84))


LEGACY = Layout(
    id="legacy",
    label="旧配置（〜2026年12月）",
    court_left_x=347.0, court_right_x=1573.0, court_top_y=231.0, court_bottom_y=838.0,
    side_corners=(
        ((-18.0, 18.0), (110.0, 757.0)),
        ((18.0, 18.0), (1809.2, 757.0)),
        ((18.0, 0.0), (1339.3, 636.5)),
        ((-18.0, 0.0), (579.0, 636.5)),
    ),
    antenna_tip=(959.6, 476.0),
    scoreboard_crop=(920, 486, 200, 32),
    side_far_line_y=636.5,
    overhead_camera=(0.012, 12.477, 35.841),  # (-1.7387, 17.9203, -0.0059)
)

# ---------------------------------------------------------------- 中央合わせ（カメラパスから計算）
# 中央合わせは、同梱のカメラパス（vrchat/AEGIS用_2視点録画.json）のカメラの位置・向き・Zoom から、
# ピンホールカメラとして写り方を計算する。録画から合わせた値は使わない（この配置で撮った試合がまだ無く、
# 旧配置の録画に合わせると旧配置の癖が残るため）。tests/test_camera_layout.py で、パスの値と同じか確かめる。
# ワールド（m、床は Y = 0、原点はコート中央）と court のマスは、u = -2Z、v = 9 - 2X、h = 2Y。
ZOOM_PX = 27.3  # ワールドのカメラの焦点距離（FHD の px）は Zoom × これ。VRChat のカメラの性質で、配置によらない
ANTENNA_TOP_M = 2.976  # アンテナの先の高さ（m、床から）。ワールドの大きさで、カメラによらない（ADR 0213 で読んだ値）

# カメラパスの値（X, Y, Z, Zoom）。見下ろしは向き (90, 90, 0) = 真下向き・画面の上が +X、
# 横は向き (0, 90, 0) = 水平に +X 向き・画面の右が -Z
CENTERED_TOP = (0.0, 17.9203, 0.0, 45.0000038)
CENTERED_SIDE = (-11.5915117, 2.98209953, 0.0, 24.5823689)


def top_pixel(cam: tuple[float, float, float, float], u: float, v: float) -> tuple[float, float]:
    """真下向きの見下ろしカメラ cam で、床の (u, v)（マス）が写る FHD の px。"""
    x0, y0, z0, zoom = cam
    f = ZOOM_PX * zoom
    wx, wz = (9.0 - v) / 2, -u / 2
    right, down = -(wz - z0), -(wx - x0)  # 画面の右 = -Z、画面の下 = -X
    return 960.0 + f * right / y0, 540.0 + f * down / y0


def side_pixel(cam: tuple[float, float, float, float], u: float, v: float, h: float) -> tuple[float, float]:
    """水平に +X を向いた横カメラ cam で、(u, v)・床から h（マス）の点が写る FHD の px。"""
    x0, y0, z0, zoom = cam
    f = ZOOM_PX * zoom
    wx, wy, wz = (9.0 - v) / 2, h / 2, -u / 2
    depth, right, up = wx - x0, -(wz - z0), wy - y0
    return 960.0 + f * right / depth, 540.0 - f * up / depth


def _r(p: tuple[float, float]) -> tuple[float, float]:
    return round(p[0], 1), round(p[1], 1)


def _centered() -> Layout:
    t, s = CENTERED_TOP, CENTERED_SIDE
    (left, top), (right, bottom) = top_pixel(t, -18.0, 0.0), top_pixel(t, 18.0, 18.0)
    return Layout(
        id="centered",
        label="中央合わせ（2026年12月〜）",
        court_left_x=round(left, 1), court_right_x=round(right, 1),
        court_top_y=round(top, 1), court_bottom_y=round(bottom, 1),
        side_corners=tuple(((u, v), _r(side_pixel(s, u, v, 0.0)))
                           for u, v in ((-18.0, 18.0), (18.0, 18.0), (18.0, 0.0), (-18.0, 0.0))),
        antenna_tip=_r(side_pixel(s, 0.0, 18.0, 2 * ANTENNA_TOP_M)),
        scoreboard_crop=(920, 508, 200, 32),  # スコア帯はワールドの看板なので、テスト録画で位置を確かめた
        side_far_line_y=round(side_pixel(s, 0.0, 0.0, 0.0)[1], 1),
        overhead_camera=(round(-2 * t[2], 3) + 0.0, round(9.0 - 2 * t[0], 3), round(2 * t[1], 3)),
    )


# 見下ろしはコート中央の真上から真下向き。コートが画面の中央に、台形ではなく長方形に写る。
# 横は高さ 2.98 m。床は手前ほど大きく下がり、アンテナの先（約 3 m）は画面の高さの真ん中に来る。
CENTERED = _centered()

LAYOUTS = {lay.id: lay for lay in (CENTERED, LEGACY)}
CURRENT = CENTERED

_local = threading.local()


def get(layout_id: str | None) -> Layout:
    """id から配置を引く。空（配置を書いていない古い試合）は旧配置。知らない id はいまの標準。"""
    if not layout_id:
        return LEGACY
    return LAYOUTS.get(layout_id, CURRENT)


def current() -> Layout:
    return getattr(_local, "layout", None) or CURRENT


def set_thread(layout: Layout | str | None) -> Layout:
    """このスレッドで、これから先 layout の写り方を使う（見直しの画面で、開いた試合に合わせる）。"""
    lay = layout if isinstance(layout, Layout) else get(layout)
    _local.layout = lay
    return lay


@contextmanager
def use(layout: Layout | str | None):
    """このスレッドで、ブロックのあいだだけ layout の写り方を使う。"""
    lay = layout if isinstance(layout, Layout) else get(layout)
    prev = getattr(_local, "layout", None)
    _local.layout = lay
    try:
        yield lay
    finally:
        _local.layout = prev


# ---------------------------------------------------------------- 録画から見分ける

def _orange(bgr: np.ndarray) -> np.ndarray:
    import cv2

    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, (5, 120, 120), (25, 255, 255)) > 0


def far_line_y(side_bgr: np.ndarray) -> float | None:
    """FHD の横画像で、オレンジのコート面が始まる行（奥のサイドラインの少し手前）。見えなければ None。

    真ん中の支柱と人に隠れにくいよう、ネットの左右（コート奥の 1/4 あたり）の列だけを見る。
    """
    m = _orange(side_bgr)
    cols = np.r_[640:900, 1020:1280]
    frac = m[:, cols].mean(axis=1)
    rows = np.where(frac > 0.6)[0]
    rows = rows[rows > 560]
    if len(rows) < 20:
        return None
    return float(rows[0])


def detect(side_frames: list[np.ndarray]) -> Layout | None:
    """横画像（FHD、BGR）の何コマかから、どの配置で撮ったかを見分ける。分からなければ None。"""
    ys = [y for y in (far_line_y(f) for f in side_frames) if y is not None]
    if not ys:
        return None
    y = float(np.median(ys))
    best = min(LAYOUTS.values(), key=lambda lay: abs(lay.side_far_line_y - y))
    return best if abs(best.side_far_line_y - y) <= 10 else None
