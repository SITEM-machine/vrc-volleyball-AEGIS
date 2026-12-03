"""見下ろし画像（FHD）のピクセルとコート上のマスの対応。

コートは片面 18×18 マス。縦軸（ネットに直角）は画像の左右、横軸は上下。
内部座標 (u, v) はマス単位: u はネットから右向きを正（左半面は負）、v は上端から下向き 0〜18。
"""
from __future__ import annotations

import math

LEFT_X, RIGHT_X = 347.0, 1573.0
TOP_Y, BOTTOM_Y = 231.0, 838.0
NET_X = (LEFT_X + RIGHT_X) / 2
MAS_X = (RIGHT_X - LEFT_X) / 36.0
MAS_Y = (BOTTOM_Y - TOP_Y) / 18.0


def to_court(x: float, y: float) -> tuple[float, float]:
    return (x - NET_X) / MAS_X, (y - TOP_Y) / MAS_Y


def to_pixel(u: float, v: float) -> tuple[float, float]:
    return u * MAS_X + NET_X, v * MAS_Y + TOP_Y


def half_of(x: float) -> str:
    return "left" if x < NET_X else "right"


def mas(x: float, y: float) -> tuple[str, int, int] | None:
    """(半面, 縦マス 1=ネット際〜18=エンドライン, 横マス 1=上〜18=下)。升の外は None。"""
    u, v = to_court(x, y)
    if not (0 <= v < 18) or not (-18 < u < 18):
        return None
    vert = int(math.floor(abs(u))) + 1
    horiz = int(math.floor(v)) + 1
    return ("left" if u < 0 else "right"), vert, horiz


def mas_label(x: float | None, y: float | None) -> str:
    if x is None or y is None:
        return "—"
    m = mas(x, y)
    if m is None:
        return "コート外"
    half, vert, horiz = m
    return f"{'左' if half == 'left' else '右'} {vert}-{horiz}"


def in_court(x: float, y: float) -> bool:
    return mas(x, y) is not None
