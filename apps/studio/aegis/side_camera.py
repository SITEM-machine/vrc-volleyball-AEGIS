"""横カメラ（2 画面並列の右半分）の写り方。床のコート上の点と高さを、横画像のピクセルへ写す。

横カメラは固定構図の、遠近のある映像である（ADR 0156）。この構図での床のコート四隅の基準ピクセルを
同梱し、そこからカメラの向き・位置・焦点距離を求める（主点は画像の中心、画素は正方形とする）。
ネットの支柱で確かめると、上端は床から約 5 マス（約 2.5 m）に出て、実際のネットの高さと合う。

座標は court の内部座標 (u, v)（マス単位、1 マス = 0.5 m）と、床からの高さ h（マス）。
横画像のピクセルは FHD（1920×1080）の横画像での値。
"""
from __future__ import annotations

from functools import lru_cache

import numpy as np

from . import camera_layout

SIDE_W, SIDE_H = 1920, 1080

# 床のコート四隅（ライン幅の真ん中）とアンテナの先の基準ピクセルは、カメラ配置ごとに camera_layout が持つ。
# カメラは手前のサイドライン（v = 18）の外、ネットの延長線上にいる。左半面が画像の左に写る。
# CORNERS・ANTENNA_TIP・ANTENNA_TOP・P は、このスレッドで使っている配置（camera_layout.use）の値を返す。


def _homography(src, dst) -> np.ndarray:
    rows = []
    for (u, v), (x, y) in zip(src, dst):
        rows.append([u, v, 1, 0, 0, 0, -x * u, -x * v, -x])
        rows.append([0, 0, 0, u, v, 1, -y * u, -y * v, -y])
    _, _, vt = np.linalg.svd(np.asarray(rows, float))
    h = vt[-1].reshape(3, 3)
    return h / h[2, 2]


def _camera(corners) -> np.ndarray:
    """床の四隅から、3×4 の写像行列 P（(u, v, h, 1) → 横画像）を作る。"""
    src = [c[0] for c in corners]
    dst = [c[1] for c in corners]
    hmg = _homography(src, dst)
    cx, cy = SIDE_W / 2, SIDE_H / 2
    a = np.linalg.inv(np.array([[1, 0, cx], [0, 1, cy], [0, 0, 1.0]])) @ hmg
    h1, h2 = a[:, 0], a[:, 1]
    # 床の 2 本の軸は長さが等しい: |K^-1 h1| = |K^-1 h2| から焦点距離を出す。
    # カメラがネットの延長線上にいて左右対称なので、直交の式は使えない。
    f = float(np.sqrt((h1[0] ** 2 + h1[1] ** 2 - h2[0] ** 2 - h2[1] ** 2) / (h2[2] ** 2 - h1[2] ** 2)))
    k = np.array([[f, 0, cx], [0, f, cy], [0, 0, 1.0]])
    m = np.linalg.inv(k) @ hmg
    lam = 2.0 / (np.linalg.norm(m[:, 0]) + np.linalg.norm(m[:, 1]))
    if m[2, 2] * lam < 0:  # カメラの前にコートがあるように
        lam = -lam
    r1, r2, t = m[:, 0] * lam, m[:, 1] * lam, m[:, 2] * lam
    r3 = np.cross(r1, r2)
    # 高さは上向きを正にする。r3 が下を向いていたら反転する
    p = k @ np.column_stack([r1, r2, r3, t])
    up = p @ np.array([0.0, 18.0, 1.0, 1.0])
    base = p @ np.array([0.0, 18.0, 0.0, 1.0])
    if up[1] / up[2] > base[1] / base[2]:
        p[:, 2] = -p[:, 2]
    return p


@lru_cache(maxsize=None)
def _for(lay: camera_layout.Layout) -> tuple[np.ndarray, float]:
    """配置ごとの写像行列と、アンテナの先の高さ（マス）。"""
    p = _camera(lay.side_corners)
    return p, _height_at(p, 0.0, 18.0, lay.antenna_tip[1])


def __getattr__(name: str):
    lay = camera_layout.current()
    if name == "P":
        return _for(lay)[0]
    if name == "ANTENNA_TOP":  # アンテナの先の高さ（マス）。約 5.9 マス（約 3 m）
        return _for(lay)[1]
    if name == "CORNERS":
        return lay.side_corners
    if name == "ANTENNA_TIP":
        return lay.antenna_tip
    raise AttributeError(name)


def antenna_top() -> float:
    """アンテナの先の高さ（マス）。約 5.9 マス（約 3 m）。"""
    return _for(camera_layout.current())[1]


def to_side(u: float, v: float, h: float = 0.0) -> tuple[float, float]:
    """コート上の (u, v) の、床から h マスの点が写る横画像のピクセル（FHD）。"""
    x, y, w = _for(camera_layout.current())[0] @ np.array([u, v, h, 1.0])
    return float(x / w), float(y / w)


def height_at(u: float, v: float, y: float) -> float:
    """(u, v) の真上の線で、横画像の行 y に写る高さ（マス）。"""
    return _height_at(_for(camera_layout.current())[0], u, v, y)


def _height_at(P: np.ndarray, u: float, v: float, y: float) -> float:
    # 真上の線は h について y が一次分数で変わる: y = (a + b h) / (c + d h)
    a, b = P[1, 0] * u + P[1, 1] * v + P[1, 3], P[1, 2]
    c, d = P[2, 0] * u + P[2, 1] * v + P[2, 3], P[2, 2]
    return float((a - y * c) / (y * d - b))

