"""スパイクごとの、ディグ（レシーブ）担当それぞれの理想位置（理想レシーブ位置）。

6月バレー部の防衛方針 Ver 0.8 に従う。守るのは、コートを十字に 4 分割したうちの
スパイカー側の前衛エリア（1/4）。ブロックが 1 人、ディグが 3 人:

- 逆サイド前衛: コートの横の真ん中（センターライン）で、ネットとアタックラインの中央。横か後ろへ動く。
- 対角後衛: 横の真ん中で、アタックラインの 1 マス後ろ。横か後ろへ動く。
- ストレート: スパイカー側のサイドラインに接する 1 マスで、アタックラインの 1 マス前。後ろへだけ動く。

ディグは前へは動かない（減速判定が 1 人分遅れてついてくるため）。だから、スパイクの時点で
理想位置より後ろにいたら、前へは取り返さない「下がりすぎ」として扱う。

座標は court の内部座標 (u, v)（マス単位）。1 マス = 0.5 m、アタックラインはネットから 6 マス。
"""
from __future__ import annotations

import itertools
import math

import numpy as np

from . import court
from .block import BLOCK_U, BLOCK_V, _foot, _round, _team, attack_side, gap_text
from .timebase import BASE_FPS, frames

ATTACK_LINE = 6.0  # ネットからアタックラインまで（マス）
CENTER_V = 9.0  # 横の真ん中（コートセンターライン）
HALF_DEPTH = 9.0  # 4 分割の前衛エリアの奥行き（マス）
REACH_MAS = 1.5  # 足元円の中心がこの距離以内なら、位置どおりとする
LOOK_AROUND = 5  # スパイクのコマに写っていないとき、前後にさがすコマ数（30fps）

# (担当, 表示名, 輪に添える短い名前, ネットからの距離, 横の位置（None = 真ん中、数字 = スパイカー側サイドラインから）, 横にも動くか)
ROLES = [
    ("inner", "逆サイド前衛", "逆サイド", ATTACK_LINE / 2, None, True),
    ("cross", "対角後衛", "対角", ATTACK_LINE + 1.0, None, True),
    ("straight", "ストレート", "ストレート", ATTACK_LINE - 0.5, 0.5, False),
]


def spiker_sideline(v: float) -> float:
    """スパイカーに近い方のサイドライン（横軸 0 = 上 / 18 = 下）。真ん中ちょうどは上とみなす。"""
    return 0.0 if v <= CENTER_V else 18.0


def lane(side: int, sideline: float) -> str:
    """スパイカーから見た打った側。ネットを向いて左手側のサイドならレフト、右手側ならライト。
    左の半面（side -1）から右を向くと左手は上（横軸 0）、右の半面（side +1）から左を向くと左手は下（横軸 18）。"""
    return "レフト" if (side < 0) == (sideline == 0.0) else "ライト"


def inside_label(v: float, sideline: float) -> str:
    """スパイクの接触点の、スパイカー側サイドラインからの内側への距離。「サイドから2マス内側」。"""
    n = _round(abs(v - sideline))
    return "サイド際" if n == 0 else f"サイドから{n}マス内側"


def targets(side: int, sideline: float) -> dict[str, tuple[float, float]]:
    """攻める側が side（-1 左 / +1 右）、スパイカー側サイドラインが sideline のときの、
    守る側の各担当の理想位置 (u, v)。ブロック（block）も割り当て用に入れる。"""
    inward = 1.0 if sideline == 0.0 else -1.0
    out = {}
    for role, _name, _short, depth, lat, _ in ROLES:
        v = CENTER_V if lat is None else sideline + inward * lat
        out[role] = (-side * depth, v)
    out["block"] = (-side * BLOCK_U, sideline + inward * BLOCK_V)
    return out


def area(side: int, sideline: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """守る範囲（スパイカー側の前衛エリア 1/4）の対角 2 点 (u, v)。"""
    return (0.0, sideline), (-side * HALF_DEPTH, CENTER_V)


def assign(feet: dict[str, tuple[float, float]], spots: dict[str, tuple[float, float]]) -> dict[str, str]:
    """守る側の人を担当へ割り当てる（担当 → 人の ID）。動く距離の合計が一番小さい組み合わせ。"""
    roles = list(spots)
    pids = list(feet)
    k = min(len(roles), len(pids))
    if k == 0:
        return {}
    best, best_cost = {}, math.inf
    for rs in itertools.permutations(roles, k):
        for ps in itertools.permutations(pids, k):
            cost = sum(math.dist(feet[p], spots[r]) for r, p in zip(rs, ps))
            if cost < best_cost - 1e-9:
                best_cost, best = cost, dict(zip(rs, ps))
    return best


def _feet(players: np.ndarray, player_ids: list[str], team: str, f: int, fps: float) -> dict[str, tuple[float, float]]:
    """スパイクのコマ（写っていなければ近いコマ）での、そのチームの足元円 (u, v)。人ごとに一番近いコマ。"""
    look = frames(LOOK_AROUND, fps)
    out: dict[str, tuple[float, float]] = {}
    for k, pid in enumerate(player_ids):
        if _team(pid) != team:
            continue
        for d in sorted(range(-look, look + 1), key=abs):
            uv = _foot(players, f + d, k)
            if uv is not None:
                out[pid] = uv
                break
    return out


def ideal_digs(rally: dict, players: np.ndarray | None, player_ids: list[str],
               fps: float = BASE_FPS) -> list[dict]:
    """ラリーの中のスパイクごとに、守る側のディグ担当それぞれの理想位置と、そのときの実際の位置。

    返す各要素:
      attack: スパイクのプレー, frame: スパイクのフレーム, since: 表示を始めるフレーム（スパイクの前のプレー）,
      until: 次のプレー（なければ得点）のフレーム, defend: 守るチーム, sideline: スパイカー側サイドライン (0/18),
      side: 攻める側 (-1/+1), area: 守る範囲の対角 2 点（ピクセル）, spiker: スパイクの接触点（ピクセル）,
      blocker: ブロック担当にした人の ID（いなければ None）,
      spots: 担当ごとの dict のリスト（逆サイド前衛・対角後衛・ストレートの順）:
        role, name, short: 輪に添える短い名前, ideal (x, y), lateral: 横にも動けるか, who: 担当にした人の ID（いなければ None）,
        actual (x, y) | None, dist: マス, dv: 横に動くべきマス（正 = 下へ）,
        back: 後ろへ動くべきマス（正 = 後ろへ、負 = 下がりすぎ）, reached: 位置どおりか
    スパイクの接触点が分からないもの、ネット上（縦軸 0）のものは入れない。
    """
    start, end = rally.get("start"), rally.get("end")
    if start is None or end is None:
        return []
    plays = sorted((p for p in rally.get("plays", []) if start <= p["frame"] <= end), key=lambda p: p["frame"])
    out = []
    for i, a in enumerate(plays):
        if a.get("kind") != "attack" or a.get("x") is None or a.get("y") is None:
            continue
        su, sv = court.to_court(a["x"], a["y"])
        attack_team = a.get("team") or _team(a.get("player"))
        defend = {"blue": "red", "red": "blue"}.get(attack_team or "")
        side = attack_side(players, player_ids, attack_team, int(a["frame"]), su, fps)
        if side is None:
            continue
        if defend is None:
            continue
        sideline = spiker_sideline(sv)
        spots_uv = targets(side, sideline)
        f0 = int(a["frame"])
        prev = plays[i - 1] if i > 0 else None
        nxt = plays[i + 1] if i + 1 < len(plays) else None
        feet = _feet(players, player_ids, defend, f0, fps) if players is not None else {}
        who = assign(feet, spots_uv)
        (a0u, a0v), (a1u, a1v) = area(side, sideline)
        item = {
            "attack": a, "frame": f0, "since": int(prev["frame"]) if prev else f0,
            "until": int(nxt["frame"]) if nxt else int(end),
            "defend": defend, "sideline": sideline, "side": side,
            "area": (court.to_pixel(a0u, a0v), court.to_pixel(a1u, a1v)),
            "spiker": (float(a["x"]), float(a["y"])),
            "blocker": who.get("block"), "spots": [],
        }
        for row in ROLES:
            pid = who.get(row[0])
            item["spots"].append(spot(row, spots_uv[row[0]], pid, feet.get(pid) if pid else None, side))
        out.append(item)
    return out


def spot(row: tuple, ideal: tuple[float, float], pid: str | None, at: tuple[float, float] | None,
         side: int) -> dict:
    """担当 1 つ分の、理想位置と担当の人のずれ。row は ROLES の 1 行、ideal と at は (u, v)。
    理想初期位置（initial）も同じ形で使う。"""
    role, name, short, _depth, _lat, lateral = row
    iu, iv = ideal
    out = {"role": role, "name": name, "short": short, "ideal": court.to_pixel(iu, iv), "lateral": lateral,
           "who": pid, "actual": None, "dist": None, "dv": None, "back": None, "reached": False}
    if pid is not None and at is not None:
        u, v = at
        # 守る側の半面での、ネットからの距離（相手の半面にいたら負）
        depth = u * (-side)
        out.update({
            "actual": court.to_pixel(u, v), "dist": math.hypot(u - iu, v - iv),
            "dv": iv - v, "back": abs(iu) - depth,
        })
        out["reached"] = out["dist"] <= REACH_MAS
    return out


def advice(spot: dict) -> str:
    """「下へ 2 マス・後ろへ 1 マス」「2 マス下がりすぎ」のような、理想位置までのずれ。"""
    if spot.get("dist") is None:
        return "写っていません"
    if spot["reached"]:
        return "位置どおり"
    parts = []
    dv, back = _round(spot["dv"]), _round(spot["back"])
    if dv:
        parts.append(f"{'下' if dv > 0 else '上'}へ {abs(dv)} マス")
    if back > 0:
        parts.append(f"後ろへ {back} マス")
    elif back < 0:
        parts.append(f"{-back} マス下がりすぎ")  # 前へは動かないので、最初の位置から直す
    return "・".join(parts) if parts else f"あと {max(1, _round(spot['dist']))} マス"


def gap(spot: dict) -> str:
    """担当の人が、理想位置からどれだけずれていたか（事実の言い方）。「位置通り」「下1マス、左1マス」。
    理想初期位置（initial）も同じ形で使う。"""
    if spot.get("dist") is None:
        return "写っていない"
    if spot["reached"]:
        return "位置通り"
    u, v = court.to_court(*spot["actual"])
    iu, iv = court.to_court(*spot["ideal"])
    return gap_text(u - iu, v - iv)


def current(items: list[dict], f: int) -> dict | None:
    """フレーム f が、スパイクの前のプレーから次のプレー（または得点）までに入っている理想レシーブ位置。
    スパイクのあと（スパイク〜次のプレー）に入っているものを先に採る。"""
    for it in items:
        if it["frame"] <= f <= it["until"]:
            return it
    for it in items:
        if it["since"] <= f < it["frame"]:
            return it
    return None
