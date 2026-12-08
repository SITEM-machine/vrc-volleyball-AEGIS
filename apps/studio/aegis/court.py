"""見下ろし画像（FHD）のピクセルとコート上のマスの対応。

コートは片面 18×18 マス。縦軸（ネットに直角）は画像の左右、横軸は上下。
内部座標 (u, v) はマス単位: u はネットから右向きを正（左半面は負）、v は上端から下向き 0〜18。

四隅のピクセルはカメラ配置で違う（camera_layout）。LEFT_X・NET_X などは、このスレッドで使っている
配置（camera_layout.use）の値を返す。
"""
from __future__ import annotations

import math
from functools import lru_cache

from . import camera_layout


@lru_cache(maxsize=None)
def _geom(lay: camera_layout.Layout) -> dict[str, float]:
    left, right = lay.court_left_x, lay.court_right_x
    top, bottom = lay.court_top_y, lay.court_bottom_y
    return {
        "LEFT_X": left, "RIGHT_X": right, "TOP_Y": top, "BOTTOM_Y": bottom,
        "NET_X": (left + right) / 2,
        "MAS_X": (right - left) / 36.0,
        "MAS_Y": (bottom - top) / 18.0,
    }


def __getattr__(name: str) -> float:
    g = _geom(camera_layout.current())
    if name in g:
        return g[name]
    raise AttributeError(name)


def to_court(x: float, y: float) -> tuple[float, float]:
    g = _geom(camera_layout.current())
    return (x - g["NET_X"]) / g["MAS_X"], (y - g["TOP_Y"]) / g["MAS_Y"]


def to_pixel(u: float, v: float) -> tuple[float, float]:
    g = _geom(camera_layout.current())
    return u * g["MAS_X"] + g["NET_X"], v * g["MAS_Y"] + g["TOP_Y"]


def half_of(x: float) -> str:
    return "left" if x < _geom(camera_layout.current())["NET_X"] else "right"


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
