"""横カメラのスコア表示（Blue Team / Red Team）を読む。

スコア帯は固定カメラの固定位置にあり、数字は常に2桁（04 など）で
決まったスロットに描かれる。スロットごとに色マスクを取り、
この映像から作った数字テンプレートと最近傍で照合する。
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
_MAX_DIST = 0.12

_TEMPLATES = [
    (t["digit"], np.array(t["mask"], dtype=np.float32))
    for t in json.loads(Path(__file__).with_name("slot_templates.json").read_text())
]


def _team_mask(crop_bgr: np.ndarray, team: str) -> np.ndarray:
    c = crop_bgr.astype(np.int16)
    b, r = c[..., 0], c[..., 2]
    bright = c.max(axis=2) > 150
    return (bright & ((b > r + 20) if team == "blue" else (r > b + 20))).astype(np.float32)


def _digit(patch: np.ndarray) -> int | None:
    best, best_d = None, 1e9
    for d, t in _TEMPLATES:
        dist = float(np.abs(t - patch).mean())
        if dist < best_d:
            best, best_d = d, dist
    return best if best_d <= _MAX_DIST else None


def read_side(crop_bgr: np.ndarray, team: str) -> int | None:
    """team='blue' は左の数字、'red' は右の数字。読めなければ None。"""
    m = _team_mask(crop_bgr, team)[_ROWS[0] : _ROWS[1]]
    digits = [_digit(m[:, x0:x1]) for x0, x1 in _SLOTS[team]]
    if any(d is None for d in digits):
        return None
    return digits[0] * 10 + digits[1]


def read_score(crop_bgr: np.ndarray) -> tuple[int | None, int | None]:
    return read_side(crop_bgr, "blue"), read_side(crop_bgr, "red")
