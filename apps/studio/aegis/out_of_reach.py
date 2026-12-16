"""すべてのプレーの接触を、横カメラから読んだボールの高さで確かめる。

解析は見下ろしの映像だけで接触を探す。見下ろしのカメラは透視なので、高く上がったボールは上がるときに
カメラの真下から外へ、落ちるときに内へ動いて見え、頂点のあたりで向きが変わったように写る。
その下を人が歩いていると、頂点でその人が触ったことになる（2026-12-10 23-34-45 のラリー 1 では、
レシーブが約 7 m まで上がった頂点で Leon のトスになっていた）。床で跳ねたボールのそばに人がいると、
そこもディグやトスになる。

人が触れる高さは決まっているので（白金さんの方針、2026-12-15）、サーブ・レシーブ・ディグ・トス・スパイク・
ブロックのどれも、触ったときのボールの高さが届く範囲に無ければ触っていないとする。

- 触ったときの高さは、接触のフレームの前後 CONTACT_WIN コマで読めた高さ。そのうち一番低い所でも
  max_reach（アンテナの先の MAX_ABOVE_ANTENNA 上）より高ければ、手が届かない。
  一番高い所でも FLOOR より低ければ、ボールは床にある（床で跳ねた・転がった）。
- 届かない接触は、接触のフレームがずれただけのことがある（見下ろしの速度の変化は、高く上げたボールの
  頂点の近くや、落ちてくる途中で出ることがある）。前後のプレーとのあいだで、ボールが届く高さで向きを
  上へ変えた所（触って上げた所）があれば、一番近いその所へ移し、同じチームでそこに一番近い人のプレーにする。
  無ければ外す。サーブは外さない（移せるときだけ移す）。
- 外したり移したりしたラリーは、残りのプレーの名前と決まり手を付け直す。
- 高さが半分以上読めていないところでは決めない（そのまま）。人が決めたプレー（by_hand）と、
  人が確かめたラリーは変えない。
"""
from __future__ import annotations

import numpy as np

from . import side_camera
from .analyze import REACH_PX, rename_plays, teammate_near
from .project import PLAYER_IDS, outcome_from_plays
from .timebase import BASE_FPS, frames

MAX_ABOVE_ANTENNA = 2.5  # 届く高さの上限は、アンテナの先からこれ（マス）上。約 8.5 マス（約 4.2 m）
FLOOR = 0.4  # ボールの中心がこれ（マス、約 20 cm）より低いままなら、ボールは床にある
CONTACT_WIN = 3  # 触ったときの高さを読む、接触のフレームの前後のコマ数（30fps）
MIN_READ = 0.5  # そのうちこの割合以上のコマで高さが読めていなければ決めない
LOOK = 45  # 届かない接触を移す先を探す、前後のコマ数（30fps）
AFTER_PREV = 9  # 前後のプレーからこれだけのコマ（30fps）は、そのプレーの接触そのものなので見ない
RISE = 2.0  # 移す先は、そこからボールがこれ（マス）以上上がった所
RISE_WIN = 30  # 上がるのを見るコマ数（30fps）


def max_reach() -> float:
    """人が触れるボールの高さの上限（マス）。カメラ配置ごとに横画像から読んだアンテナの先から求める。"""
    return side_camera.antenna_top() + MAX_ABOVE_ANTENNA


def _read(heights: np.ndarray, done: np.ndarray | None, a: int, b: int) -> np.ndarray:
    """a..b-1 の高さ。読めていないコマは NaN。"""
    b = min(b, len(heights))
    seg = heights[a:b].astype(float)
    if done is not None:
        seg = np.where(done[a:b], seg, np.nan)
    return seg


def reach(heights: np.ndarray, done: np.ndarray | None, f: int, fps: float = BASE_FPS) -> str | None:
    """フレーム f の接触のときのボールの高さ。"ok"（届く）、"high"（手が届かない）、"floor"（床にある）。
    高さが読めていなければ None。"""
    w = frames(CONTACT_WIN, fps)
    a, b = max(0, f - w), min(len(heights), f + w + 1)
    if a >= b:
        return None
    seg = _read(heights, done, a, b)
    ok = ~np.isnan(seg)
    if ok.sum() < MIN_READ * (2 * w + 1):
        return None
    if float(seg[ok].min()) > max_reach():
        return "high"
    if float(seg[ok].max()) < FLOOR:
        return "floor"
    return "ok"


def is_out_of_reach(heights: np.ndarray, done: np.ndarray | None, f: int, fps: float = BASE_FPS) -> bool | None:
    """フレーム f の接触が、届かない高さ（高すぎる・床）か。高さが読めていなければ None。"""
    r = reach(heights, done, f, fps)
    return None if r is None else r != "ok"


def touch_point(heights: np.ndarray, done: np.ndarray | None, f: int, prev: int | None, nxt: int | None,
                fps: float = BASE_FPS) -> int | None:
    """f の近く（前後のプレーのあいだ）で、ボールが届く高さで向きを上へ変えた所のうち f に一番近いフレーム。

    落ちてきた（または低い所にあった）ボールが、そこから RISE 以上上がっていれば、そこで触って上げたとみなす。
    床で跳ねた所は FLOOR より低いので選ばない。
    """
    lo = max(0, f - frames(LOOK, fps))
    hi = min(len(heights) - 1, f + frames(LOOK, fps))
    if prev is not None:
        lo = max(lo, prev + frames(AFTER_PREV, fps))
    if nxt is not None:
        hi = min(hi, nxt - frames(AFTER_PREV, fps))
    if lo >= hi:
        return None
    near = frames(CONTACT_WIN, fps)
    rise = frames(RISE_WIN, fps)
    top = max_reach()
    best = None
    for g in range(lo, hi + 1):
        h = float(heights[g])
        if np.isnan(h) or (done is not None and not done[g]) or not (FLOOR <= h <= top - RISE):
            continue
        if float(np.nanmin(_read(heights, done, max(0, g - near), g + near + 1))) < h:
            continue  # 谷の底ではない
        if float(np.nanmax(_read(heights, done, g, g + rise + 1))) - h < RISE:
            continue
        if best is None or abs(g - f) < abs(best - f):
            best = g
    return best


def _move(p: dict, g: int, players: np.ndarray, ball: np.ndarray, fps: float, ban: tuple = ()) -> None:
    """プレー p を、フレーム g のボールの位置での接触にし、同じチームのそのとき一番近い人にする。
    ban（前後のプレーの人）は選ばない。同じ人は続けて触れないので（VRC Volleyball のワールドの決まり）。"""
    p["frame"] = int(g)
    if not np.isnan(ball[g, 0]):
        p["x"], p["y"] = float(ball[g, 0]), float(ball[g, 1])
        slots = {pid: i for i, pid in enumerate(PLAYER_IDS)}
        slot, _d = teammate_near(players, ball, g, p.get("team"), {slots[b] for b in ban if b in slots},
                                 2 * REACH_PX, fps)
        if slot is not None:
            p["player"] = PLAYER_IDS[slot]


def drop(rallies: list[dict], heights: np.ndarray | None, done: np.ndarray | None, fps: float = BASE_FPS,
         players: np.ndarray | None = None, ball: np.ndarray | None = None) -> bool:
    """届かない高さでの接触を、近くの触って上げた所へ移すか外し、ラリーのプレーの名前と決まり手を付け直す。
    変えたら True。players と ball（見下ろしの軌跡）が無ければ移さずに外す（サーブはそのまま）。"""
    if heights is None or done is None:
        return False
    can_move = players is not None and ball is not None
    changed = False
    for r in rallies:
        if not r.get("provisional", True):
            continue  # 人が見て確かめたラリーは変えない
        ps = sorted(r.get("plays") or [], key=lambda p: p.get("frame", 0))
        keep: list[dict] = []
        touched = False
        for k, p in enumerate(ps):
            f = p.get("frame")
            if (p.get("by_hand") or f is None or not (0 <= f < len(heights))
                    or not is_out_of_reach(heights, done, int(f), fps)):
                keep.append(p)
                continue
            prev = int(keep[-1]["frame"]) if keep else None
            nxt = int(ps[k + 1]["frame"]) if k + 1 < len(ps) else None
            g = touch_point(heights, done, int(f), prev, nxt, fps) if can_move else None
            if g is not None:
                ban = tuple(q.get("player") for q in (keep[-1] if keep else None,
                                                      ps[k + 1] if k + 1 < len(ps) else None) if q)
                _move(p, g, players, ball, fps, ban)
                keep.append(p)
                touched = True
            elif k == 0 or p.get("kind") == "serve":
                keep.append(p)  # サーブを外すとラリーの形が崩れるので残す
            else:
                touched = True
        if not touched:
            continue
        for p in keep:
            p.pop("under_net", None)  # 名前を付け直すので、ネット下の返球の判定はこのあとやり直す
        r["plays"] = rename_plays(keep, fps, players, ball)
        outcome_from_plays(r)
        changed = True
    return changed
