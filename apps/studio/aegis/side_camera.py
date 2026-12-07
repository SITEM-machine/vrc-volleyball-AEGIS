"""横カメラ（2 画面並列の右半分）の写り方。床のコート上の点と高さを、横画像のピクセルへ写す。

横カメラは固定構図の、遠近のある映像である（ADR 0156）。この構図での床のコート四隅の基準ピクセルを
同梱し、そこからカメラの向き・位置・焦点距離を求める（主点は画像の中心、画素は正方形とする）。
ネットの支柱で確かめると、上端は床から約 5 マス（約 2.5 m）に出て、実際のネットの高さと合う。

座標は court の内部座標 (u, v)（マス単位、1 マス = 0.5 m）と、床からの高さ h（マス）。
横画像のピクセルは FHD（1920×1080）の横画像での値。
"""
from __future__ import annotations

import numpy as np

SIDE_W, SIDE_H = 1920, 1080

# 床のコート四隅（ライン幅の真ん中）の、横画像でのピクセル。(u, v) → (x, y)。
# カメラは手前のサイドライン（v = 18）の外、ネットの延長線上にいる。左半面が画像の左に写る。
CORNERS = (
    ((-18.0, 18.0), (110.0, 757.0)),
    ((18.0, 18.0), (1809.2, 757.0)),
    ((18.0, 0.0), (1339.3, 636.5)),
    ((-18.0, 0.0), (579.0, 636.5)),
)

# 手前（v = 18）のアンテナの先が写るピクセル。赤白の縞（1 本 10 cm）で、ネットの上へ約 0.5 m 出ている
ANTENNA_TIP = (959.6, 476.0)


def _homography(src, dst) -> np.ndarray:
    rows = []
    for (u, v), (x, y) in zip(src, dst):
        rows.append([u, v, 1, 0, 0, 0, -x * u, -x * v, -x])
        rows.append([0, 0, 0, u, v, 1, -y * u, -y * v, -y])
    _, _, vt = np.linalg.svd(np.asarray(rows, float))
    h = vt[-1].reshape(3, 3)
    return h / h[2, 2]


def _camera() -> np.ndarray:
    """床の四隅から、3×4 の写像行列 P（(u, v, h, 1) → 横画像）を作る。"""
    src = [c[0] for c in CORNERS]
    dst = [c[1] for c in CORNERS]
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


P = _camera()


def to_side(u: float, v: float, h: float = 0.0) -> tuple[float, float]:
    """コート上の (u, v) の、床から h マスの点が写る横画像のピクセル（FHD）。"""
    x, y, w = P @ np.array([u, v, h, 1.0])
    return float(x / w), float(y / w)


def height_at(u: float, v: float, y: float) -> float:
    """(u, v) の真上の線で、横画像の行 y に写る高さ（マス）。"""
    # 真上の線は h について y が一次分数で変わる: y = (a + b h) / (c + d h)
    a, b = P[1, 0] * u + P[1, 1] * v + P[1, 3], P[1, 2]
    c, d = P[2, 0] * u + P[2, 1] * v + P[2, 3], P[2, 2]
    return float((a - y * c) / (y * d - b))


ANTENNA_TOP = height_at(0.0, 18.0, ANTENNA_TIP[1])  # アンテナの先の高さ（マス）。約 5.9 マス（約 3 m）
