"""解析のしきい値を、映像の毎秒コマ数（30 または 60）に合わせる。

しきい値は 30fps の映像で決めたので、コマ数や 1 コマあたりの量は 30fps のときの値で書き、
使うところでここの関数を通して、その映像の fps での値に直す。
"""
from __future__ import annotations

BASE_FPS = 30.0


def frames(n30: float, fps: float) -> int:
    """30fps で n30 コマぶんの時間を、fps でのコマ数にする（1 以上）。"""
    return max(1, int(round(n30 * fps / BASE_FPS)))


def per_frame(v30: float, fps: float) -> float:
    """30fps の 1 コマあたりの量（動ける距離など）を、fps の 1 コマあたりにする。"""
    return v30 * BASE_FPS / fps


def to_base(v: float, fps: float) -> float:
    """fps の 1 コマあたりの量を、30fps の 1 コマあたりにする（per_frame の逆）。"""
    return v * fps / BASE_FPS
