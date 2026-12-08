"""スパイクごとの「ここにいればブロックできた」位置（理想ブロック位置）。クロスブロックを基準にする。

6月バレー部の防衛方針 Ver 0.8 に従う。ブロックはスパイカー側のサイドラインから内側へ 1 マス〜3.5 マス
（サイドライン沿いの 1 マスはストレートとして空け、横 2.5 マスで締める）の、ネット際（中ジャンプは張り付き、
小ジャンプは 1 マス離れる）で跳ぶ。スパイカー側は、スパイクの接触点の横軸がどちらのサイドラインに近いかで決める。
実際のボールの行き先には合わせない（方針の位置をそのまま出す）。
方針はトスがアンテナまで届く前提なので、トスの終点（軌道と速さから予測した、打てる最後の所）がサイドラインから
内側へ入っていたら、そのぶんだけ範囲を内側（クロス側）へずらす。終点の筋から 1 マスをストレートとして空け、
その内側 2.5 マスを締める（ADR 0221。基準は dig.basis、ずらす量は dig.shift）。ボールの線がネットを通った点は、
ブロック範囲の中を通ったかを見るためだけに使う。

座標はすべて court の内部座標 (u, v)（マス単位）。u はネットから右が正、v は上端 0〜下端 18。
"""
from __future__ import annotations

import math

import numpy as np

from . import court
from .timebase import BASE_FPS, frames

BLOCK_NEAR = 1.0  # ブロック範囲の、スパイカー側サイドラインからの内側の端（マス）。ストレートを 1 マス空ける
BLOCK_FAR = 3.5  # 同じく外側の端。横移動ジャンプで動ける 2.5 マス
BLOCK_DEPTH = 2.0  # ブロック範囲の、ネットからの奥行き（マス）。張り付き（中ジャンプ）〜1 マス離れる（小ジャンプ）
BLOCK_U = BLOCK_DEPTH / 2  # 理想ブロック位置（範囲の真ん中）のネットからの距離
BLOCK_V = (BLOCK_NEAR + BLOCK_FAR) / 2  # 同じく、スパイカー側サイドラインからの距離
REACH_MAS = 0.5  # 足元円の中心が範囲からこの距離以内なら、位置どおりとする
EXTEND_MAX = 4.0  # ボールがネットを越えて見えないとき、ネットまで延ばしてよい距離（マス）
LOOK_AROUND = 5  # 守る側の足元円がスパイクのコマに写っていないとき、前後にさがすコマ数（30fps）


def _team(pid: str | None) -> str | None:
    return pid.split("-")[0] if pid else None


def _points(ball: np.ndarray, hit: tuple[float, float] | None, f0: int, f1: int) -> list[tuple[float, float, float]]:
    """(フレーム, u, v) の列。最初はスパイクの接触点 hit (u, v)、続いて f0 より後に見えたボール。"""
    out: list[tuple[float, float, float]] = []
    if hit is not None:
        out.append((float(f0), *hit))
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


def attack_side(players: np.ndarray | None, player_ids: list[str], team: str | None, f: int,
                su: float, fps: float = BASE_FPS) -> int | None:
    """攻めるチームがいる半面（-1 左 / +1 右）。スパイクのコマ（写っていなければ近いコマ）の、
    そのチームの足元円の縦軸の中央値で決める。スパイクの接触点はネット真上で符号が揺れるので、
    足元円が無いときだけ使う。決められなければ None。"""
    if players is not None and team:
        look = frames(LOOK_AROUND, fps)
        us = []
        for k, pid in enumerate(player_ids):
            if _team(pid) != team:
                continue
            for d in sorted(range(-look, look + 1), key=abs):
                uv = _foot(players, f + d, k)
                if uv is not None:
                    us.append(uv[0])
                    break
        if us:
            m = float(np.median(us))
            if m != 0:
                return -1 if m < 0 else 1
    if su == 0:
        return None
    return -1 if su < 0 else 1


def zone(side: int, sideline: float, sh: float = 0.0) -> tuple[tuple[float, float], tuple[float, float]]:
    """攻める側が side、スパイカー側サイドラインが sideline のときのブロック範囲。(u の範囲, v の範囲)。
    sh は打点に合わせて内側（クロス側）へずらす量（dig.shift）。"""
    inward = 1.0 if sideline == 0.0 else -1.0
    us = sorted((0.0, -side * BLOCK_DEPTH))
    vs = sorted((sideline + inward * (BLOCK_NEAR + sh), sideline + inward * (BLOCK_FAR + sh)))
    return (us[0], us[1]), (vs[0], vs[1])


def _clamp(x: float, lo: float, hi: float) -> float:
    return min(max(x, lo), hi)


def ideal_blocks(rally: dict, players: np.ndarray | None, ball: np.ndarray | None,
                 player_ids: list[str], fps: float = BASE_FPS,
                 heights: np.ndarray | None = None) -> list[dict]:
    """ラリーの中のスパイクごとに、クロスブロックの理想ブロック位置と、ブロック担当の人のずれ。

    返す各要素:
      attack: スパイクのプレー, frame: スパイクのフレーム, since: 表示を始めるフレーム（スパイクの前のプレー）,
      until: 次のプレー（なければ得点）のフレーム, defend: 守るチーム, side: 攻める側 (-1/+1),
      sideline: スパイカー側サイドライン (0/18), shift: 打点に合わせて内側へずらしたマス, zone: ブロック範囲の対角 2 点（ピクセル）,
      ideal: 範囲の真ん中（ピクセル）, net: ボールの線がネットを通った点（ピクセル。分からなければ None）,
      net_in: その点がブロック範囲の横幅に入っていたか（分からなければ None）, seen: 見えた線で決めたか,
      cross_frame: ネットを通ったフレーム（分からなければ None）,
      nearest: ブロック担当にした人の ID（いなければ None）, actual: その人の位置（ピクセル）,
      dist: 範囲までのマス, du: ネットへ近づくべきマス（正 = ネットへ、負 = 自分のコートへ戻る）,
      dv: 横軸で動くべきマス（正 = 下へ）, reached: 範囲に入っていたか
    スパイクの接触点が分からないもの、ネット上（縦軸 0）のものは入れない。
    ブロック担当は、理想ディグ位置（dig）と同じ割り当てで決める。
    ball はボールの真下の位置（高さで直したもの。ball_height.board_track）を渡す。
    heights はコマごとのボールの高さ（マス）。トスの終点の予測と、打点を真下へ直すのに使う。
    """
    from . import dig  # dig が block を読むので、ここで読む

    start, end = rally.get("start"), rally.get("end")
    if start is None or end is None:
        return []
    plays = sorted((p for p in rally.get("plays", []) if start <= p["frame"] <= end), key=lambda p: p["frame"])
    out = []
    for i, a in enumerate(plays):
        if a.get("kind") != "attack" or a.get("x") is None or a.get("y") is None:
            continue
        su, _sv = court.to_court(a["x"], a["y"])
        attack_team = a.get("team") or _team(a.get("player"))
        defend = {"blue": "red", "red": "blue"}.get(attack_team or "")
        side = attack_side(players, player_ids, attack_team, int(a["frame"]), su, fps)
        if defend is None or side is None:
            continue
        prev = plays[i - 1] if i > 0 else None
        b = dig.basis(a, prev, ball, heights, fps)
        hit = b["hit"]
        sideline = dig.spiker_sideline(b["end_v"])
        sh = dig.shift(b["end_v"], sideline)
        (u0, u1), (v0, v1) = zone(side, sideline, sh)
        iu, iv = -side * BLOCK_U, (v0 + v1) / 2
        nxt = plays[i + 1] if i + 1 < len(plays) else None
        f0, f1 = int(a["frame"]), int(nxt["frame"]) if nxt else int(end)
        item = {
            "attack": a, "frame": f0, "since": int(prev["frame"]) if prev else f0, "until": f1,
            "defend": defend, "side": side, "sideline": sideline, "shift": sh, "from_toss": b["from_toss"],
            "zone": (court.to_pixel(u0, v0), court.to_pixel(u1, v1)), "ideal": court.to_pixel(iu, iv),
            "net": None, "net_in": None, "seen": False, "cross_frame": None,
            "nearest": None, "actual": None, "dist": None, "du": None, "dv": None, "reached": False,
        }
        if ball is not None:
            cr = net_crossing(_points(ball, hit, f0, f1), side)
            if cr is not None:
                cf, cv, seen = cr
                cv = _clamp(cv, 0.0, 18.0)
                item.update({"net": court.to_pixel(0.0, cv), "net_in": v0 <= cv <= v1, "seen": seen,
                             "cross_frame": int(round(cf))})
        if players is not None:
            feet = dig._feet(players, player_ids, defend, f0, fps)
            pid = dig.assign(feet, dig.targets(side, sideline, sh)).get("block")
            if pid is not None:
                item.update({"nearest": pid, **measure(feet[pid], ((u0, u1), (v0, v1)), side)})
        out.append(item)
    return out


def measure(at: tuple[float, float], zone_uv: tuple[tuple[float, float], tuple[float, float]], side: int) -> dict:
    """足元円 at (u, v) の、ブロック範囲 zone_uv までのずれ。理想初期位置（initial）も同じ測り方で使う。
    actual: 位置（ピクセル）, dist: 範囲までのマス, du: ネットへ近づくべきマス, dv: 横軸で動くべきマス, reached。"""
    (u0, u1), (v0, v1) = zone_uv
    u, v = at
    du_out = u - _clamp(u, u0, u1)
    dv_out = v - _clamp(v, v0, v1)
    dist = math.hypot(du_out, dv_out)
    depth = u * (-side)  # 守る側の半面での、ネットからの距離（相手の半面にいたら負）
    return {
        "actual": court.to_pixel(u, v), "dist": dist,
        "du": depth - BLOCK_DEPTH if depth > BLOCK_DEPTH else (depth if depth < 0 else 0.0),
        "dv": -dv_out, "reached": dist <= REACH_MAS,
    }


def advice(item: dict) -> str:
    """「下へ 3 マス・ネットへ 2 マス」のような、理想ブロック位置までの動き。"""
    if item.get("dist") is None:
        return "ブロックの人が写っていません"
    if item["reached"]:
        return "位置どおり"
    parts = []
    dv, du = _round(item["dv"]), _round(item["du"])
    if dv:
        parts.append(f"{'下' if dv > 0 else '上'}へ {abs(dv)} マス")
    if du > 0:
        parts.append(f"ネットへ {du} マス")
    elif du < 0:
        parts.append(f"自分のコートへ {-du} マス")  # 相手の半面へ出ていた
    return "・".join(parts) if parts else f"あと {max(1, _round(item['dist']))} マス"


def gap_text(dx: float, dy: float) -> str:
    """理想位置から見て、いる位置がどれだけずれているか（事実の言い方）。dx は画面の右、dy は下を正（マス）。
    「下1マス、左1マス」。四捨五入で両方 0 になるときは、大きい方を 1 マスとして出す。"""
    rx, ry = _round(dx), _round(dy)
    if not rx and not ry:
        if abs(dy) >= abs(dx):
            ry = 1 if dy >= 0 else -1
        else:
            rx = 1 if dx >= 0 else -1
    parts = []
    if ry:
        parts.append(f"{'下' if ry > 0 else '上'}{abs(ry)}マス")
    if rx:
        parts.append(f"{'右' if rx > 0 else '左'}{abs(rx)}マス")
    return "、".join(parts)


def gap(item: dict) -> str:
    """ブロック担当が、理想ブロック位置（範囲）からどれだけずれていたか。「位置通り」「下1マス、左1マス」。"""
    if item.get("dist") is None:
        return "写っていない"
    if item["reached"]:
        return "位置通り"
    u, v = court.to_court(*item["actual"])
    (u0, v0), (u1, v1) = (court.to_court(*xy) for xy in item["zone"])
    (u0, u1), (v0, v1) = sorted((u0, u1)), sorted((v0, v1))
    return gap_text(u - _clamp(u, u0, u1), v - _clamp(v, v0, v1))


def _round(x: float) -> int:
    """四捨五入（0.5 は遠い方へ）。

    位置はピクセル（float32）とマスを行き来するので、ちょうど 0.5 が 0.4999… になることがある。
    わずかな誤差は 0.5 とみなす。"""
    return int(math.copysign(math.floor(abs(x) + 0.5 + 1e-3), x))


def current(items: list[dict], f: int) -> dict | None:
    """フレーム f が、スパイクの前のプレーから次のプレー（または得点）までに入っている理想ブロック位置。
    スパイクのあと（スパイク〜次のプレー）に入っているものを先に採る。"""
    for it in items:
        if it["frame"] <= f <= it["until"]:
            return it
    for it in items:
        if it["since"] <= f < it["frame"]:
            return it
    return None
