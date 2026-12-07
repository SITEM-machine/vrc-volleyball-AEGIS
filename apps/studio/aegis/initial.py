"""トスの直前に、守る側の 4 人（ブロック 1 人・ディグ 3 人）が立っているべき位置（理想初期位置）。

トスの時点では、どちらのサイドから打たれるかはまだ分からない。そこで、上のサイドから打たれたときの
理想位置（理想レシーブ位置・理想ブロック位置）と、下のサイドから打たれたときの理想位置を、トスの接触点の
横の位置で線形に混ぜる。サイドライン上のトスならそちら側の理想位置そのもの、横の真ん中（9 マス）なら
ちょうど中間。コートの外からのトスはサイドライン上とみなす。

- 逆サイド前衛・対角後衛は、どちらのサイドでも横の真ん中なので動かない。
- ストレートは、サイドライン沿い（横 0.5 / 17.5 マス）のあいだを動く。センターセットでは横の真ん中。
- ブロックは、クロスブロックの範囲（横幅 2.5 マス、ネットから 0〜2 マス）ごと寄せる。

判定はトスの接触フレームの 0.2 秒前。対象は、次のプレーが同じチームのスパイクになるトスだけ。
担当は、そのスパイクで理想レシーブ位置が割り当てた担当をそのまま使う（同じ人を「初期 → スパイク時」と追える）。
位置どおりは、ディグは輪から 1.5 マス、ブロックは範囲から 0.5 マス以内（理想レシーブ位置・理想ブロック位置と同じ）。

座標は court の内部座標 (u, v)（マス単位）。
"""
from __future__ import annotations

import numpy as np

from . import block, court, dig
from .timebase import BASE_FPS, frames

JUDGE_BEFORE = 6  # トスの接触フレームの何コマ前で判定するか（30fps で 0.2 秒）
TOP, BOTTOM = 0.0, 18.0  # 横軸の上端・下端（サイドライン）


def _weight(toss_v: float) -> float:
    """下のサイドへの寄り具合（0 = 上のサイドライン、1 = 下のサイドライン）。コートの外は端とみなす。"""
    return min(max(toss_v, TOP), BOTTOM) / BOTTOM


def targets(side: int, toss_v: float) -> dict[str, tuple[float, float]]:
    """攻める側が side（-1 左 / +1 右）、トスの接触点の横軸が toss_v のときの、ディグ担当 3 人の理想初期位置 (u, v)。"""
    w = _weight(toss_v)
    top, bottom = dig.targets(side, TOP), dig.targets(side, BOTTOM)
    return {role: ((1 - w) * top[role][0] + w * bottom[role][0], (1 - w) * top[role][1] + w * bottom[role][1])
            for role, *_ in dig.ROLES}


def zone(side: int, toss_v: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """同じく、ブロックの理想初期位置の範囲。(u の範囲, v の範囲)。"""
    w = _weight(toss_v)
    us, (t0, t1) = block.zone(side, TOP)
    _, (b0, b1) = block.zone(side, BOTTOM)
    return us, ((1 - w) * t0 + w * b0, (1 - w) * t1 + w * b1)


def ideal_initials(rally: dict, players: np.ndarray | None, player_ids: list[str],
                   fps: float = BASE_FPS) -> list[dict]:
    """ラリーの中の、スパイクにつながるトスごとに、守る側 4 人の理想初期位置と、判定のフレームでのずれ。

    返す各要素:
      toss: トスのプレー, attack: 続くスパイクのプレー, frame: トスのフレーム, judge: 判定のフレーム（0.2 秒前）,
      since: 表示を始めるフレーム（トスの前のプレー。なければ判定のフレーム）, defend: 守るチーム,
      side: 攻める側 (-1/+1), toss_v: トスの接触点の横軸（マス）,
      spots: ディグ担当ごとの dict のリスト（dig.spot と同じ形。逆サイド前衛・対角後衛・ストレートの順）,
      block: {"zone": 範囲の対角 2 点（ピクセル）, "ideal": 範囲の真ん中（ピクセル）, "who": 担当の人の ID,
              と block.measure の actual, dist, du, dv, reached（いなければ None / False）}
    表示は since からトスのフレームの手前まで。トスのあとは理想レシーブ位置に任せる。
    """
    start, end = rally.get("start"), rally.get("end")
    if start is None or end is None:
        return []
    plays = sorted((p for p in rally.get("plays", []) if start <= p["frame"] <= end), key=lambda p: p["frame"])
    digs = {d["frame"]: d for d in dig.ideal_digs(rally, players, player_ids, fps)}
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
        feet = dig._feet(players, player_ids, defend, judge, fps) if players is not None else {}
        spots_uv = targets(side, toss_v)
        spots = []
        for row, sp in zip(dig.ROLES, d["spots"]):
            pid = sp.get("who")
            spots.append(dig.spot(row, spots_uv[row[0]], pid, feet.get(pid) if pid else None, side))
        (u0, u1), (v0, v1) = zone(side, toss_v)
        blk = {"zone": (court.to_pixel(u0, v0), court.to_pixel(u1, v1)),
               "ideal": court.to_pixel((u0 + u1) / 2, (v0 + v1) / 2), "who": d.get("blocker"),
               "actual": None, "dist": None, "du": None, "dv": None, "reached": False}
        if blk["who"] is not None and blk["who"] in feet:
            blk.update(block.measure(feet[blk["who"]], ((u0, u1), (v0, v1)), side))
        out.append({
            "toss": t, "attack": a, "frame": f0, "judge": judge, "since": min(since, judge),
            "defend": defend, "side": side, "toss_v": toss_v, "spots": spots, "block": blk,
        })
    return out


def current(items: list[dict], f: int) -> dict | None:
    """フレーム f が、トスの前のプレーからトスの手前までに入っている理想初期位置。"""
    for it in items:
        if it["since"] <= f < it["frame"]:
            return it
    return None
