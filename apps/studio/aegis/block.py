"""スパイクごとの「ここにいればブロックできた」位置（理想ブロック位置）の推定。

見下ろしは正射影なので、スパイクから次の接触までのボールは画面上ほぼ直線で動く。
その線がネット（縦軸 u = 0）を通る点を「ネット通過点」とし、守る側の半面のネット際で、
横軸をその点に合わせた所を理想ブロック位置とする。
ボールの高さは使わない（見下ろしからは読めないため）。ブロックの手が届く高さかどうかは見ない。

座標はすべて court の内部座標 (u, v)（マス単位）。u はネットから右が正、v は上端 0〜下端 18。
"""
from __future__ import annotations

import math

import numpy as np

from . import court
from .timebase import BASE_FPS, frames

IDEAL_U = 0.5  # 理想ブロック位置の、ネットからの距離（マス）。ネット際の 1 マス目の真ん中
REACH_MAS = 1.5  # 足元円の中心がこの距離（マス）以内なら、手が届いた（間に合った）とみなす
EXTEND_MAX = 4.0  # ボールがネットを越えて見えないとき、ネットまで延ばしてよい距離（マス）
NET_SLACK = 1.5  # ネット際の 2 マス目までにいれば、ネットへ寄れとは言わない
LOOK_AROUND = 5  # 守る側の足元円が通過のコマに写っていないとき、前後にさがすコマ数（30fps）


def _team(pid: str | None) -> str | None:
    return pid.split("-")[0] if pid else None


def _points(ball: np.ndarray, attack: dict, f0: int, f1: int) -> list[tuple[float, float, float]]:
    """(フレーム, u, v) の列。最初はスパイクの接触点、続いて f0 より後に見えたボール。"""
    out: list[tuple[float, float, float]] = []
    if attack.get("x") is not None and attack.get("y") is not None:
        u, v = court.to_court(attack["x"], attack["y"])
        out.append((float(f0), u, v))
    for g in range(max(0, f0 + 1), min(len(ball) - 1, f1) + 1):
        xy = ball[g]
        if np.isnan(xy).any():
            continue
        u, v = court.to_court(float(xy[0]), float(xy[1]))
        out.append((float(g), u, v))
    return out


def net_crossing(points: list[tuple[float, float, float]], side: int) -> tuple[float, float, bool] | None:
    """攻める側（side = -1 左 / +1 右）から、ネットを越える点。(フレーム, v, 見えた線か)。

    ボールがネットの向こうに見えたら、その前後の点を線でつなぐ。向こうに見えないまま終わったら
    （ネット際でブロックされたなど）、ネットへ向かっていて EXTEND_MAX マス以内なら、
    最初の点から最後の点の向きにネットまで延ばす（見えた線か = False）。
    """
    if not points:
        return None
    for (fa, ua, va), (fb, ub, vb) in zip(points, points[1:]):
        if ua * side >= 0 and ub * side < 0:
            w = ua / (ua - ub) if ua != ub else 0.0
            return fa + w * (fb - fa), va + w * (vb - va), True
    if len(points) < 2:
        return None
    (f0, u0, v0), (f1, u1, v1) = points[0], points[-1]
    if u0 * side < 0 or u1 * side < 0:
        return None
    if abs(u1) >= abs(u0) or abs(u1) > EXTEND_MAX:
        return None  # ネットへ向かっていない、またはネットまで遠い
    w = u0 / (u0 - u1)
    return f0 + w * (f1 - f0), v0 + w * (v1 - v0), False


def _foot(players: np.ndarray, f: int, slot: int) -> tuple[float, float] | None:
    if not (0 <= f < len(players)):
        return None
    xy = players[f, slot]
    if np.isnan(xy).any():
        return None
    return court.to_court(float(xy[0]), float(xy[1]))


def ideal_blocks(rally: dict, players: np.ndarray | None, ball: np.ndarray | None,
                 player_ids: list[str], fps: float = BASE_FPS) -> list[dict]:
    """ラリーの中のスパイクごとに、理想ブロック位置と、そのとき一番近かった守る側の人。

    返す各要素:
      attack: スパイクのプレー, frame: スパイクのフレーム, until: 次のプレー（なければ得点）のフレーム,
      cross_frame: ネット通過のフレーム, seen: ネット通過を見えたボールで決めたか,
      defend: 守るチーム, ideal: 理想ブロック位置 (x, y)（見下ろし FHD ピクセル）, net: ネット通過点 (x, y),
      nearest: 一番近かった守る側の人の ID（いなければ None）, actual: その人の位置 (x, y),
      dist: 理想ブロック位置までのマス, du: ネットへ近づくべきマス（正 = ネットへ）,
      dv: 横軸で動くべきマス（正 = 下へ）, reached: 間に合っていたか
    スパイクの向きが分からない・ネットへ向かわないものは入れない。
    """
    start, end = rally.get("start"), rally.get("end")
    if ball is None or start is None or end is None:
        return []
    plays = sorted((p for p in rally.get("plays", []) if start <= p["frame"] <= end), key=lambda p: p["frame"])
    out = []
    for i, a in enumerate(plays):
        if a.get("kind") != "attack":
            continue
        nxt = plays[i + 1] if i + 1 < len(plays) else None
        f0, f1 = int(a["frame"]), int(nxt["frame"]) if nxt else int(end)
        pts = _points(ball, a, f0, f1)
        if not pts:
            continue
        side = -1 if pts[0][1] < 0 else 1
        if pts[0][1] == 0:
            continue
        cr = net_crossing(pts, side)
        if cr is None:
            continue
        cf, v, seen = cr
        v = min(max(v, 0.0), 18.0)
        attack_team = a.get("team") or _team(a.get("player"))
        defend = {"blue": "red", "red": "blue"}.get(attack_team or "")
        iu = -side * IDEAL_U
        item = {
            "attack": a, "frame": f0, "until": f1, "cross_frame": int(round(cf)), "seen": seen,
            "defend": defend, "ideal": court.to_pixel(iu, v), "net": court.to_pixel(0.0, v),
            "nearest": None, "actual": None, "dist": None, "du": None, "dv": None, "reached": False,
        }
        if players is not None and defend:
            item.update(_nearest(players, player_ids, defend, item["cross_frame"], iu, v, fps))
        out.append(item)
    return out


def _nearest(players: np.ndarray, player_ids: list[str], defend: str, f: int,
             iu: float, iv: float, fps: float) -> dict:
    """ネット通過のコマ（写っていなければ近いコマ）で、理想ブロック位置に一番近い守る側の人。"""
    slots = [k for k, pid in enumerate(player_ids) if _team(pid) == defend]
    look = frames(LOOK_AROUND, fps)
    for d in sorted(range(-look, look + 1), key=abs):
        feet = [(k, _foot(players, f + d, k)) for k in slots]
        feet = [(k, uv) for k, uv in feet if uv is not None]
        if not feet:
            continue
        k, (u, v) = min(feet, key=lambda t: math.hypot(t[1][0] - iu, t[1][1] - iv))
        dist = math.hypot(u - iu, v - iv)
        return {
            "nearest": player_ids[k], "actual": court.to_pixel(u, v), "dist": dist,
            # ネットへ近づく向きを正にする（守る側の半面で、ネットからの距離が縮む向き）
            "du": abs(u) - abs(iu) if u * iu > 0 else -(abs(u) + abs(iu)),
            "dv": iv - v, "reached": dist <= REACH_MAS,
        }
    return {}


def advice(item: dict) -> str:
    """「下へ 3 マス・ネットへ 2 マス」のような、理想ブロック位置までの動き。"""
    if item.get("dist") is None:
        return "守る側の人が写っていません"
    if item["reached"]:
        return "間に合っています"
    parts = []
    dv, du = _round(item["dv"]), _round(item["du"])
    if dv:
        parts.append(f"{'下' if dv > 0 else '上'}へ {abs(dv)} マス")
    if item["du"] >= NET_SLACK:
        parts.append(f"ネットへ {du} マス")
    elif du < 0:
        parts.append(f"自分のコートへ {-du} マス")  # 相手の半面へ出ていた
    return "・".join(parts) if parts else f"あと {max(1, _round(item['dist']))} マス"


def _round(x: float) -> int:
    """四捨五入（0.5 は遠い方へ）。"""
    return int(math.copysign(math.floor(abs(x) + 0.5), x))


def current(items: list[dict], f: int) -> dict | None:
    """フレーム f がスパイクから次のプレー（または得点）までに入っている理想ブロック位置。"""
    for it in items:
        if it["frame"] <= f <= it["until"]:
            return it
    return None
