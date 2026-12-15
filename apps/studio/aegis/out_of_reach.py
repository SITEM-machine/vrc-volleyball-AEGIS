"""手の届かない高さにあるボールへの接触を、プレーの流れから外す。

解析は見下ろしの映像だけで接触を探す。見下ろしのカメラは透視なので、高く上がったボールは上がるときに
カメラの真下から外へ、落ちるときに内へ動いて見え、頂点のあたりで向きが変わったように写る。
その下を人が歩いていると、頂点でその人が触ったことになる（2026-12-10 23-34-45 のラリー 1 では、
レシーブが約 7 m まで上がった頂点で Leon のトスになっていた）。
横カメラから読んだボールの高さ（ball_height）が分かったら、そういう接触を外し、残りのプレーの名前を付け直す。

外すのは、接触のフレームの前後 WINDOW コマのあいだ、ボールがずっと MAX_ABOVE_ANTENNA より高いもの。
接触のフレームは見下ろしの速度の変化から決めるので、本当の接触より 0.5 秒ほど遅れる・早まることがある。
そのあいだにボールが手の届く高さを通っていれば、本当に触ったものとして残す。
高く跳んだサーブやスパイクでもアンテナの先の 2 マス上ほどまでなので、それより 1 マス余裕を見る。
高さが半分以上読めていないところでは決めない（残す）。サーブと、人が決めたプレー（by_hand）、
人が確かめたラリーのプレーは外さない。
"""
from __future__ import annotations

import numpy as np

from . import side_camera
from .analyze import REACH_PX, nearest_player, rename_plays
from .project import PLAYER_IDS, outcome_from_plays
from .timebase import BASE_FPS, frames

MAX_ABOVE_ANTENNA = 3.0  # 届く高さの上限は、アンテナの先からこれ（マス）上。約 9 マス（約 4.5 m）
WINDOW = 15  # 接触のフレームの前後、これだけのコマ（30fps）で一番低い高さを見る
MIN_READ = 0.5  # そのうちこの割合以上のコマで高さが読めていなければ決めない
LOOK_BACK = 45  # 外す接触の前、これだけのコマ（30fps）のうちにボールが低い所から上がってきていれば、そこへ移す
AFTER_PREV = 9  # ただし前のプレーからこれだけのコマ（30fps）は、前のプレーの接触そのものなので見ない
RISE = 2.0  # 低い所から外す接触まで、これ（マス）以上上がっていること


def max_reach() -> float:
    """人が触れるボールの高さの上限（マス）。カメラ配置ごとに横画像から読んだアンテナの先から求める。"""
    return side_camera.antenna_top() + MAX_ABOVE_ANTENNA


def is_out_of_reach(heights: np.ndarray, done: np.ndarray | None, f: int, fps: float = BASE_FPS) -> bool | None:
    """フレーム f の接触のまわりで、ボールがずっと手の届かない高さにあるか。高さが読めていなければ None。"""
    n = len(heights)
    w = frames(WINDOW, fps)
    a, b = max(0, f - w), min(n, f + w + 1)
    if a >= b:
        return None
    near = heights[a:b]
    ok = ~np.isnan(near)
    if done is not None:
        ok &= done[a:b]
    if ok.sum() < MIN_READ * (2 * w + 1):
        return None
    return float(near[ok].min()) > max_reach()


def touched_low(heights: np.ndarray, done: np.ndarray | None, f: int, prev: int | None,
                fps: float = BASE_FPS) -> int | None:
    """f の接触が、少し前に低い所で触ったボールの上がりきったところを読んだものなら、その低い所のフレーム。

    見下ろしの速度の変化は、高く上げたボールの頂点の近くで出ることがある。そのときは本当の接触（レシーブなど）を
    取りこぼし、頂点の近くを接触にしている。前のプレーから少しあとから f までで一番低い所が手の届く高さで、
    そこから f まで上がってきていれば、そこで触ったとみなす。
    """
    lo = max(0, f - frames(LOOK_BACK, fps))
    if prev is not None:
        lo = max(lo, prev + frames(AFTER_PREV, fps))
    if lo >= f:
        return None
    seg = heights[lo:f + 1].astype(float)
    if done is not None:
        seg = np.where(done[lo:f + 1], seg, np.nan)
    if np.isnan(seg).all():
        return None
    g = int(np.nanargmin(seg))
    if g == 0 and lo > 0 and not np.isnan(heights[lo - 1]) and heights[lo - 1] < seg[0]:
        return None  # まだ前から上がってきている途中。一番低い所は見ている範囲より前
    low = float(seg[g])
    if low > max_reach() - RISE or float(np.nanmax(seg[g:])) - low < RISE:
        return None
    return lo + g


def _move(p: dict, g: int, players: np.ndarray, ball: np.ndarray, fps: float) -> None:
    """プレー p を、フレーム g のボールの位置での接触にし、同じチームのそのとき一番近い人にする。"""
    p["frame"] = int(g)
    if not np.isnan(ball[g, 0]):
        p["x"], p["y"] = float(ball[g, 0]), float(ball[g, 1])
        slot, d = nearest_player(players, ball[g], g, p.get("team"), fps)
        if slot is not None and d <= 2 * REACH_PX:
            p["player"] = PLAYER_IDS[slot]


def drop(rallies: list[dict], heights: np.ndarray | None, done: np.ndarray | None, fps: float = BASE_FPS,
         players: np.ndarray | None = None, ball: np.ndarray | None = None) -> bool:
    """手の届かない高さでの接触を外し、そのラリーのプレーの名前と決まり手を付け直す。変えたら True。

    players と ball（見下ろしの軌跡）があれば、少し前に低い所で触って上げたボールを読んだ接触は、外さずに
    その低い所へ移し、そこで一番近い人のプレーにする（touched_low）。
    """
    if heights is None or done is None:
        return False
    changed = False
    for r in rallies:
        if not r.get("provisional", True):
            continue  # 人が見て確かめたラリーは変えない
        ps = sorted(r.get("plays") or [], key=lambda p: p.get("frame", 0))
        keep: list[dict] = []
        touched = False
        for k, p in enumerate(ps):
            f = p.get("frame")
            if (k > 0 and p.get("kind") != "serve" and not p.get("by_hand") and f is not None
                    and 0 <= f < len(heights) and is_out_of_reach(heights, done, int(f), fps)):
                touched = True
                prev = int(keep[-1]["frame"]) if keep else None
                g = touched_low(heights, done, int(f), prev, fps) if players is not None and ball is not None else None
                if g is not None:
                    _move(p, g, players, ball, fps)
                    keep.append(p)
                continue
            keep.append(p)
        if not touched:
            continue
        for p in keep:
            p.pop("under_net", None)  # 名前を付け直すので、ネット下の返球の判定はこのあとやり直す
        r["plays"] = rename_plays(keep, fps)
        outcome_from_plays(r)
        changed = True
    return changed
