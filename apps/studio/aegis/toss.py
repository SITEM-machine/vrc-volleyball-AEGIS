"""トスの終点（スパイカーが打てる最後の所）を、トスの軌道と速さから予測する。

スパイカーはトスのどこで打つか分からないので、ブロックと守る範囲の基準はトスにする（ADR 0221）。
トスのボールが床の上で動いた向きと速さ（横軸・縦軸の一次式）と、高さの放物線から、
ボールが落ちてきて END_H の高さになる所を終点とする。そこより先では、ネットの上で打てない。

ボールの位置は高さで真下へ直したもの（ball_height.board_track）を使い、高さが読めたフレームだけを使う。
高さの放物線は重力を GRAVITY に決めて、最初の高さと上向きの速さだけを合わせる（コマ数が少なくても崩れない）。

座標は court の内部座標 (u, v)（マス）と高さ h（マス）。時間は秒。
"""
from __future__ import annotations

import math

import numpy as np

from . import court
from .timebase import BASE_FPS

END_H = 5.5  # これより低く落ちたら打てないとみなす高さ（マス、約 2.75 m）。アンテナの先とネットの上端のあいだ
GRAVITY = 10.2  # ボールの落ちる加速度（マス/秒²）。実試合のトス 40 本の放物線の中央値（ワールドは現実より軽い）
MIN_POINTS = 5  # 放物線を合わせるのに要る、高さが読めたコマの数
SKIP = 2  # トスの接触のコマの直後は、手に重なって読み違えやすいので使わない（30fps）


def end_point(board: np.ndarray, heights: np.ndarray, f0: int, f1: int,
              fps: float = BASE_FPS) -> tuple[float, float] | None:
    """f0（トスの接触）から f1（次の接触）までのボールから、トスの終点 (u, v)。予測できなければ None。

    board はボールの真下の位置（見下ろしの px）、heights はコマごとの高さ（マス、NaN = 分からない）。"""
    skip = max(1, round(SKIP * fps / BASE_FPS))
    ts, us, vs, hs = [], [], [], []
    for g in range(max(0, f0 + skip), min(f1, len(board), len(heights))):
        h = heights[g]
        if not math.isfinite(float(h)) or np.isnan(board[g]).any():
            continue
        u, v = court.to_court(float(board[g][0]), float(board[g][1]))
        ts.append((g - f0) / fps)
        us.append(u)
        vs.append(v)
        hs.append(float(h))
    if len(ts) < MIN_POINTS:
        return None
    t = np.asarray(ts)
    # h(t) = h0 + vz t - GRAVITY t² / 2 の h0・vz を最小二乗で
    a = np.c_[np.ones_like(t), t]
    h0, vz = np.linalg.lstsq(a, np.asarray(hs) + GRAVITY * t * t / 2, rcond=None)[0]
    disc = vz * vz - 2 * GRAVITY * (END_H - h0)
    if disc < 0:
        return None  # 打てる高さまで上がらない（低いトス）
    te = (vz + math.sqrt(disc)) / GRAVITY  # 落ちてきて END_H になる時刻
    if te <= 0:
        return None
    pu, pv = np.polyfit(t, us, 1), np.polyfit(t, vs, 1)
    return float(np.polyval(pu, te)), float(np.polyval(pv, te))
