"""トスの直前に、守る側の 4 人（ブロック 1 人・ディグ 3 人）が立っているべき位置（理想初期位置）。

前衛 2 人（ブロック・逆サイド前衛）と後衛 2 人（対角後衛・ストレート）は、それぞれ 2 人で左右の半面を
受け持つ。受け持つ側は、ラリー開始時に立っていた側（右サイドでスポーンしたら右サイド）。理想初期位置の横軸は、
セッター（トスの接触点）と自分の側のサイドラインのちょうど中間で、センターからサイドの 1 マス目の端まで
（上の側なら横 1〜9、下の側なら 9〜17 マス）に収める。開始位置より逆サイドへ行く意味は無いので、センターは越えない。
ネットからの距離は前衛 2.5 マス（ネットから 2〜3 マス）、後衛 7.5 マス（アタックラインから 1〜2 マス後ろ）。

- 2 人が同じ側にいたら、サイドラインに近い方がその側、もう 1 人は逆側。
- ラリー開始時の位置が分からない人は、もう 1 人の逆側。2 人とも分からなければ、ブロックとストレートが
  トスの側（スパイカー側を守る担当）、逆サイド前衛と対角後衛が逆側。

表示ではこの 4 人を、まだ攻める側のサイドが決まっていないので「初期前衛」2 人・「初期後衛」2 人と呼ぶ。

判定はトスの接触フレームの 0.2 秒前。対象は、次のプレーが同じチームのスパイクになるトスだけ。
担当は、そのスパイクで理想ディグ位置が割り当てた担当をそのまま使う（同じ人を「初期 → スパイク時」と追える）。
足元円が輪から 1.5 マス以内なら位置どおり。理想初期位置より後ろにいたら「下がりすぎ」。

座標は court の内部座標 (u, v)（マス単位）。
"""
from __future__ import annotations

import numpy as np

from . import block, court, dig
from .timebase import BASE_FPS, frames

JUDGE_BEFORE = 6  # トスの接触フレームの何コマ前で判定するか（30fps で 0.2 秒）
TOP, BOTTOM = 0.0, 18.0  # 横軸の上端・下端（サイドライン）
FRONT_DEPTH = 2.5  # 前衛の理想初期位置の、ネットからの距離（ネットから 2〜3 マスの真ん中）
BACK_DEPTH = dig.ATTACK_LINE + 1.5  # 後衛の理想初期位置の、ネットからの距離（アタックラインから 1〜2 マス後ろの真ん中）
# 半面を分け合う 2 人組。先の役がトスの側（2 人とも開始位置が分からないとき）
PAIRS = (("block", "inner"), ("straight", "cross"))
# (担当, 表示名, 輪に添える短い名前, ネットからの距離, 未使用, 横にも動くか)。dig.spot に渡す形。
# トスの前は、まだどちらのサイドから打つか決まっていないので、ブロック・逆サイドなどの役ではなく
# 「初期前衛」「初期後衛」と呼ぶ（中では続くスパイクの担当で前衛・後衛の組を分ける）
FRONT_NAME, BACK_NAME = "初期前衛", "初期後衛"
ROWS = [
    ("block", FRONT_NAME, FRONT_NAME, FRONT_DEPTH, None, True),
    ("inner", FRONT_NAME, FRONT_NAME, FRONT_DEPTH, None, True),
    ("cross", BACK_NAME, BACK_NAME, BACK_DEPTH, None, True),
    ("straight", BACK_NAME, BACK_NAME, BACK_DEPTH, None, False),
]
EDGE = 1.0  # サイドラインから、この内側までしか寄らない（サイドの 1 マス目の端）
DEPTH = {"block": FRONT_DEPTH, "inner": FRONT_DEPTH, "cross": BACK_DEPTH, "straight": BACK_DEPTH}


def _half(v: float) -> float:
    """横軸 v がどちらの半面か（上 = TOP / 下 = BOTTOM）。真ん中ちょうどは上とみなす。"""
    return TOP if v <= dig.CENTER_V else BOTTOM


def _other(half: float) -> float:
    return BOTTOM if half == TOP else TOP


def _pair_halves(pair: tuple[str, str], spawn: dict[str, float | None], toss_v: float) -> dict[str, float]:
    known = {r: spawn[r] for r in pair if spawn.get(r) is not None}
    if len(known) == 2:
        (r0, v0), (r1, v1) = known.items()
        h0, h1 = _half(v0), _half(v1)
        if h0 != h1:
            return {r0: h0, r1: h1}
        # 同じ側にいたら、サイドラインに近い方がその側
        near, far = (r0, r1) if abs(v0 - h0) <= abs(v1 - h1) else (r1, r0)
        return {near: h0, far: _other(h0)}
    if len(known) == 1:
        (r, v), = known.items()
        other = pair[1] if r == pair[0] else pair[0]
        return {r: _half(v), other: _other(_half(v))}
    h = _half(min(max(toss_v, TOP), BOTTOM))
    return {pair[0]: h, pair[1]: _other(h)}


def halves(spawn: dict[str, float | None], toss_v: float) -> dict[str, float]:
    """4 人それぞれが受け持つ半面（TOP / BOTTOM）。spawn は担当 → ラリー開始時の横軸（分からなければ無いか None）。"""
    out: dict[str, float] = {}
    for pair in PAIRS:
        out.update(_pair_halves(pair, spawn, toss_v))
    return out


def targets(side: int, toss_v: float, hv: dict[str, float] | None = None) -> dict[str, tuple[float, float]]:
    """攻める側が side（-1 左 / +1 右）、トスの接触点の横軸が toss_v、受け持つ側が hv のときの、4 人の理想初期位置 (u, v)。
    横軸はセッターと自分の側のサイドラインの中間を、センター〜サイドの 1 マス目の端に収めたもの。
    hv を省くと、ラリー開始時の位置が分からないときの決め方になる。"""
    hv = hv or halves({}, toss_v)
    out = {}
    for role, *_ in ROWS:
        line = hv[role]
        lo, hi = sorted((dig.CENTER_V, line + (EDGE if line == TOP else -EDGE)))
        out[role] = (-side * DEPTH[role], min(max((toss_v + line) / 2, lo), hi))
    return out


def ideal_initials(rally: dict, players: np.ndarray | None, player_ids: list[str],
                   fps: float = BASE_FPS, board: np.ndarray | None = None,
                   heights: np.ndarray | None = None) -> list[dict]:
    """ラリーの中の、スパイクにつながるトスごとに、守る側 4 人の理想初期位置と、判定のフレームでのずれ。

    返す各要素:
      toss: トスのプレー, attack: 続くスパイクのプレー, frame: トスのフレーム, judge: 判定のフレーム（0.2 秒前）,
      since: 表示を始めるフレーム（トスの前のプレー。なければ判定のフレーム）, defend: 守るチーム,
      side: 攻める側 (-1/+1), toss_v: トスの接触点の横軸（マス）,
      spots: 担当ごとの dict のリスト（dig.spot と同じ形。初期前衛 2 人・初期後衛 2 人の順。
             中の role は続くスパイクの担当で、ブロック・逆サイド前衛・対角後衛・ストレートの順。
             half: 受け持つ側のサイドライン（TOP / BOTTOM））
    表示は since からトスのフレームの手前まで。トスのあとは理想ディグ位置に任せる。
    """
    start, end = rally.get("start"), rally.get("end")
    if start is None or end is None:
        return []
    plays = sorted((p for p in rally.get("plays", []) if start <= p["frame"] <= end), key=lambda p: p["frame"])
    digs = {d["frame"]: d for d in dig.ideal_digs(rally, players, player_ids, fps, board, heights)}
    out = []
    for i, t in enumerate(plays):
        if t.get("kind") != "toss" or t.get("x") is None or t.get("y") is None or i + 1 >= len(plays):
            continue
        a = plays[i + 1]
        team = t.get("team") or block._team(t.get("player"))
        if a.get("kind") != "attack" or team is None or (a.get("team") or block._team(a.get("player"))) != team:
            continue
        d = digs.get(int(a["frame"]))
        if d is None:
            continue  # スパイクの位置や攻める側が分からない
        side, defend = d["side"], d["defend"]
        f0 = int(t["frame"])
        judge = max(int(start), f0 - frames(JUDGE_BEFORE, fps))
        since = int(plays[i - 1]["frame"]) if i > 0 else judge
        toss_v = court.to_court(t["x"], t["y"])[1]
        who = {"block": d.get("blocker"), **{sp["role"]: sp.get("who") for sp in d["spots"]}}
        feet, spawn = {}, {}
        if players is not None:
            feet = dig._feet(players, player_ids, defend, judge, fps)
            at_start = dig._feet(players, player_ids, defend, int(start), fps)
            spawn = {role: at_start[pid][1] for role, pid in who.items() if pid in at_start}
        hv = halves(spawn, toss_v)
        spots_uv = targets(side, toss_v, hv)
        spots = [dig.spot(row, spots_uv[row[0]], who.get(row[0]), feet.get(who.get(row[0])), side) for row in ROWS]
        for sp in spots:
            sp["half"] = hv[sp["role"]]  # 受け持つ側のサイドライン（TOP / BOTTOM）。採点でセンター寄りかを見る
        out.append({
            "toss": t, "attack": a, "frame": f0, "judge": judge, "since": min(since, judge),
            "defend": defend, "side": side, "toss_v": toss_v, "spots": spots,
        })
    return out


def toss_lean(toss_v: float) -> str:
    """トスの接触点が、コートの横のどちら寄りか。真ん中から 1.5 マス以内は「中央」。"""
    if abs(toss_v - dig.CENTER_V) <= 1.5:
        return "中央"
    return "上寄り" if toss_v < dig.CENTER_V else "下寄り"


def current(items: list[dict], f: int) -> dict | None:
    """フレーム f が、トスの前のプレーからトスの手前までに入っている理想初期位置。"""
    for it in items:
        if it["since"] <= f < it["frame"]:
            return it
    return None
