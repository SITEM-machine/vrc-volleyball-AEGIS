"""横カメラのスコア表示（Blue Team / Red Team）を読む。

スコア帯は固定カメラの固定位置にあり、数字は常に2桁（04 など）で
決まったスロットに描かれる。スロットごとに色マスクを取り、
実際の試合の録画から作った数字の見本と最近傍で照合する。

見本（slot_templates.json）は、試合の録画で確かに読めたマスクを見本ごとに平均したもの（0〜1 の濃さ）。
録画によって数字が 1 画素ずれることがあるので、上下左右 1 画素ずらした位置も試して一番近いものを取る。
一番近い数字と二番目の差が小さいとき（0 と 6・8・9 の取り違えやすい形）は読めなかったことにする。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import camera_layout

# FHD の横カメラ画像上のスコア帯 (x, y, w, h)。位置はカメラ配置で違う（camera_layout）。
# 4K は 2 倍の位置を切り抜いて 200×32 に縮める。大きさ（200×32）はどの配置でも同じ。
SB_SIZE = (200, 32)


def crop() -> tuple[int, int, int, int]:
    """このスレッドで使っている配置（camera_layout.use）のスコア帯。"""
    return camera_layout.current().scoreboard_crop


def __getattr__(name: str):
    if name == "SCOREBOARD_CROP":
        return crop()
    raise AttributeError(name)

_ROWS = (10, 32)
_SLOTS = {
    "blue": ((6, 20), (20, 34)),
    "red": ((69, 83), (83, 97)),
}
_MAX_DIST = 0.15  # 見本との平均の差。これより遠いと読めない（ボールや人が重なったコマなど）
_MIN_MARGIN = 0.02  # 一番近い数字と、別の数字で一番近いものとの差。これより小さいと読めない
_SHIFT = 1  # 上下左右に試すずれ（画素）
_H, _W = _ROWS[1] - _ROWS[0], 14

_TEMPLATES = [
    (t["digit"], np.array(t["mask"], dtype=np.float32))
    for t in json.loads(Path(__file__).with_name("slot_templates.json").read_text())
]
_DIGITS = np.array([d for d, _ in _TEMPLATES])
_STACK = np.stack([t for _, t in _TEMPLATES])  # (見本の数, 22, 14)


def _team_mask(crop_bgr: np.ndarray, team: str) -> np.ndarray:
    c = crop_bgr.astype(np.int16)
    b, r = c[..., 0], c[..., 2]
    bright = c.max(axis=2) > 150
    return (bright & ((b > r + 20) if team == "blue" else (r > b + 20))).astype(np.float32)


def _digit(mask: np.ndarray, x0: int) -> int | None:
    """スロットの左端 x0 から 1 文字読む。mask はスコア帯全体の色マスク。"""
    best = np.full(10, np.inf, dtype=np.float32)
    for dy in range(-_SHIFT, _SHIFT + 1):
        y0 = _ROWS[0] + dy
        for dx in range(-_SHIFT, _SHIFT + 1):
            patch = mask[y0 : y0 + _H, x0 + dx : x0 + dx + _W]
            if patch.shape != (_H, _W):
                continue
            dist = np.abs(_STACK - patch).mean(axis=(1, 2))
            np.minimum.at(best, _DIGITS, dist)
    order = np.argsort(best)
    first, second = best[order[0]], best[order[1]]
    if first > _MAX_DIST or second - first < _MIN_MARGIN:
        return None
    return int(order[0])


def read_side(crop_bgr: np.ndarray, team: str) -> int | None:
    """team='blue' は左の数字、'red' は右の数字。読めなければ None。"""
    m = _team_mask(crop_bgr, team)
    digits = [_digit(m, x0) for x0, _x1 in _SLOTS[team]]
    if any(d is None for d in digits):
        return None
    return digits[0] * 10 + digits[1]


def read_score(crop_bgr: np.ndarray) -> tuple[int | None, int | None]:
    return read_side(crop_bgr, "blue"), read_side(crop_bgr, "red")
