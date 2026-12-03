"""検出結果から、選手とボールの軌跡・ラリー・プレー・結末の提案を作る（二段目）。

見下ろしは正射影なので、ボールは接触と接触のあいだ画面上をほぼ等速直線で動く。
その速度が急に変わったフレームを「触れた」候補とし、近くの足元円の人に結びつける。
近くに誰もいない変化は床（またはネット）とみなし、最初の床をボールの落ち先にする。
"""
from __future__ import annotations

import uuid
from datetime import datetime

import numpy as np

from . import court
from .points import Point, SetSpan, extract_points
from .project import PLAYER_IDS
from .tracking import rally_spans, track_players

FPS_DEFAULT = 30.0

# ボール
BALL_GATE = 90.0  # 1 フレームあたりの最大移動（FHD px）
BALL_FILL = 6
# 接触
VEL_WIN = 5
CONTACT_ANGLE = 35.0  # 向きの変化（度）
CONTACT_SPEEDUP = 2.0  # 急に速くなる倍率
CONTACT_NMS = 8
REACH_PX = 95.0  # 足元円の中心からボールまで（真上から見て）


# ---------------------------------------------------------------- ボール

def track_ball(balls: np.ndarray, n: int) -> np.ndarray:
    out = np.full((n, 2), np.nan, np.float32)
    if len(balls) == 0:
        return out
    order = np.argsort(balls[:, 0], kind="stable")
    b = balls[order]
    fr = b[:, 0].astype(int)
    bounds = np.searchsorted(fr, np.arange(n + 1))
    last = None
    last_f = -100
    for f in range(n):
        c = b[bounds[f] : bounds[f + 1]]
        if len(c) == 0:
            continue
        if last is not None and f - last_f <= 15:
            d = np.hypot(c[:, 1] - last[0], c[:, 2] - last[1])
            k = int(np.argmin(d))
            if d[k] <= BALL_GATE * (f - last_f):
                pick = c[k]
            else:
                # 遠いが大きい候補は再出現として採る（3 フレーム連続で離れたら）
                continue
        else:
            pick = c[int(np.argmax(c[:, 3]))]
        out[f] = pick[1:3]
        last = (pick[1], pick[2])
        last_f = f
    # 短い欠けを補間
    valid = ~np.isnan(out[:, 0])
    idx = np.nonzero(valid)[0]
    for a, bb in zip(idx[:-1], idx[1:]):
        if 1 < bb - a <= BALL_FILL:
            for f in range(a + 1, bb):
                w = (f - a) / (bb - a)
                out[f] = (1 - w) * out[a] + w * out[bb]
    return out


def _velocity(seg: np.ndarray) -> np.ndarray | None:
    ok = ~np.isnan(seg[:, 0])
    if ok.sum() < 3:
        return None
    t = np.nonzero(ok)[0].astype(np.float32)
    xy = seg[ok]
    A = np.vstack([t, np.ones_like(t)]).T
    vx = np.linalg.lstsq(A, xy[:, 0], rcond=None)[0][0]
    vy = np.linalg.lstsq(A, xy[:, 1], rcond=None)[0][0]
    return np.array([vx, vy])


def _change_score(vb: np.ndarray, va: np.ndarray) -> float:
    """速度ベクトルの変化の「接触らしさ」。0 なら変化なし。

    空気抵抗でゆっくり減速するだけの変化は拾わず、向きが変わる・急に速くなる・急に止まるを拾う。
    """
    sb, sa = float(np.hypot(*vb)), float(np.hypot(*va))
    score = 0.0
    if sb > 1.5 and sa > 1.5:
        cos = float(np.dot(vb, va) / (sb * sa))
        ang = float(np.degrees(np.arccos(np.clip(cos, -1, 1))))
        if ang > CONTACT_ANGLE:
            score = max(score, ang / CONTACT_ANGLE * max(1.0, min(sa, sb) / 3))
    if sa > CONTACT_SPEEDUP * sb + 3.0:
        score = max(score, sa / (sb + 1.0))
    return score


def contact_candidates(ball: np.ndarray, f0: int, f1: int) -> list[tuple[int, float]]:
    """f0..f1 の中で、ボールの動きが接触らしく変わるフレームと、その強さ。"""
    scores = []
    for f in range(max(f0, VEL_WIN), min(f1, len(ball) - VEL_WIN)):
        if np.isnan(ball[f, 0]):
            continue
        vb = _velocity(ball[f - VEL_WIN : f + 1])
        va = _velocity(ball[f : f + VEL_WIN + 1])
        if vb is None or va is None:
            continue
        sc = _change_score(vb, va)
        if sc >= 1.0:
            scores.append((f, sc))
    picked: list[tuple[int, float]] = []
    for f, sc in sorted(scores, key=lambda s: -s[1]):
        if all(abs(f - g) > CONTACT_NMS for g, _ in picked):
            picked.append((f, sc))
    return sorted(picked)


def nearest_player(players: np.ndarray, ball_xy: np.ndarray, f: int) -> tuple[int | None, float]:
    best, bd = None, 1e9
    for k in range(-2, 3):
        g = f + k
        if not (0 <= g < len(players)):
            continue
        d = np.hypot(players[g, :, 0] - ball_xy[0], players[g, :, 1] - ball_xy[1])
        if np.all(np.isnan(d)):
            continue
        j = int(np.nanargmin(d))
        if d[j] < bd:
            best, bd = j, float(d[j])
    return best, bd


# ---------------------------------------------------------------- ラリー

def _team(slot: int) -> str:
    return "blue" if slot < 4 else "red"


def _side_of_team(players: np.ndarray, f0: int, f1: int, team: str) -> str | None:
    sl = slice(0, 4) if team == "blue" else slice(4, 8)
    xs = players[f0:f1, sl, 0]
    if np.all(np.isnan(xs)):
        return None
    return "left" if np.nanmedian(xs) < court.NET_X else "right"


def _landing(ball: np.ndarray, after: int, end: int) -> tuple[float, float] | None:
    """最後の触球のあと、ボールが落ちた（止まった・消えた）位置。得点表示の変化より前を見る。"""
    seg = ball[after + 3 : end + 1]
    idx = np.nonzero(~np.isnan(seg[:, 0]))[0]
    if len(idx) < 3:
        return None
    for k in range(2, len(idx)):
        a, b = idx[k - 2], idx[k]
        if b - a <= 3:
            sp = float(np.hypot(*(seg[b] - seg[a]))) / (b - a)
            if sp < 1.0:
                return float(seg[a, 0]), float(seg[a, 1])
    # 止まらないまま得点になったら、得点 0.5 秒前の位置
    k = idx[np.searchsorted(idx, max(0, len(seg) - 16)) if np.searchsorted(idx, max(0, len(seg) - 16)) < len(idx) else -1]
    return float(seg[k, 0]), float(seg[k, 1])


def find_serve(players: np.ndarray, ball: np.ndarray, f0: int, f1: int) -> int | None:
    """サーブ: コート外（エンドラインの後ろ）の人から、ボールがネットへ向かって離れていく最初のフレーム。

    サーブ前にボールをつく・持つ動きでも速度は変わるので、離れていくことを確かめる。
    """
    for f, _dv in contact_candidates(ball, f0, f1):
        slot, d = nearest_player(players, ball[f], f)
        if slot is None or d > REACH_PX:
            continue
        x, y = players[f, slot]
        u, _v = court.to_court(x, y)
        if abs(u) < 17.0:
            continue
        ahead = ball[f + 5 : min(f + 30, len(ball))]
        ahead = ahead[~np.isnan(ahead[:, 0])]
        if len(ahead) < 5:
            continue
        dist = np.hypot(ahead[:, 0] - x, ahead[:, 1] - y)
        au = np.abs((ahead[:, 0] - court.NET_X) / court.MAS_X)
        if dist.max() > 250 and au.min() < abs(u) - 6:
            return f
    return None


def _possession_kinds(n: int, crossed: bool) -> list[str]:
    """同じチームが続けて触った n 回の呼び名。crossed はその後ボールが相手へ渡ったか。"""
    if n == 1:
        return ["receive"]
    kinds = ["receive"] + ["touch"] * (n - 1)
    kinds[-1] = "attack"
    if n >= 3:
        kinds[-2] = "toss"
    elif not crossed:
        kinds[-1] = "toss"
    return kinds


def label_plays(contacts: list[tuple[int, int, float, float]]) -> list[dict]:
    """人に結びついた接触の列に、サーブ/レシーブ/トス/スパイク/ブロックの名前を付ける。"""
    # 同じ人が続けて触ったことにはならない（ボールを持つ・つく動き）。最後の 1 回だけ残す
    merged: list[tuple[int, int, float, float]] = []
    for c in contacts:
        if merged and merged[-1][1] == c[1] and c[0] - merged[-1][0] < 45:
            merged[-1] = c
        else:
            merged.append(c)
    if not merged:
        return []
    plays = [{"frame": int(f), "kind": "touch", "player": PLAYER_IDS[sl], "team": _team(sl), "x": x, "y": y}
             for f, sl, x, y in merged]
    plays[0]["kind"] = "serve"
    # 残りをチームの続き（ポゼッション）に分ける
    groups: list[list[int]] = []
    for i in range(1, len(plays)):
        if groups and plays[groups[-1][-1]]["team"] == plays[i]["team"]:
            groups[-1].append(i)
        else:
            groups.append([i])
    # サーブと同じチームの続き（サーブ前の動きの取り残し）は触球扱い
    prev_last = 0
    for gi, g in enumerate(groups):
        first = plays[g[0]]
        prev = plays[prev_last]
        if gi > 0 or first["team"] != plays[0]["team"]:
            u, _ = court.to_court(first["x"], first["y"])
            if (
                first["team"] != prev["team"]
                and prev["kind"] in ("attack", "serve")
                and abs(u) < 3.5
                and first["frame"] - prev["frame"] < 20
                and prev["kind"] != "serve"
            ):
                first["kind"] = "block"
                g = g[1:]
            crossed = gi + 1 < len(groups)
            for i, k in zip(g, _possession_kinds(len(g), crossed)):
                plays[i]["kind"] = k
        prev_last = groups[gi][-1]
    return plays


def classify_rally(
    players: np.ndarray,
    ball: np.ndarray,
    start: int,
    end: int,
    scorer: str | None,
    serve: int | None = None,
) -> tuple[list[dict], str, str | None]:
    """プレーの列と、結末（種類・選手）を返す。serve より前の動きはプレーにしない。"""
    team_side = {
        t: _side_of_team(players, start, end, t) for t in ("blue", "red")
    }
    contacts = []  # (frame, slot|None, x, y)
    for f, _dv in contact_candidates(ball, start, end):
        if serve is not None and f < serve:
            continue
        slot, d = nearest_player(players, ball[f], f)
        bx, by = float(ball[f, 0]), float(ball[f, 1])
        contacts.append((f, slot if (slot is not None and d <= REACH_PX) else None, bx, by))

    plays = label_plays([c for c in contacts if c[1] is not None])

    landing = _landing(ball, plays[-1]["frame"] if plays else start, end)
    outcome, who = "unknown", None
    if plays and scorer:
        loser = "red" if scorer == "blue" else "blue"
        last = plays[-1]
        scorer_plays = [p for p in plays if p["team"] == scorer]
        loser_plays = [p for p in plays if p["team"] == loser]
        landed_in_loser = None
        if landing is not None and team_side.get(loser):
            m = court.mas(*landing)
            landed_in_loser = m is not None and m[0] == team_side[loser]
        if landed_in_loser is None:
            landed_in_loser = last["team"] == scorer
        if landed_in_loser and scorer_plays:
            sp = scorer_plays[-1]
            outcome = sp["kind"] if sp["kind"] in ("serve", "attack", "block") else "attack"
            who = sp["player"]
        elif loser_plays:
            outcome, who = "miss", loser_plays[-1]["player"]
    return plays, outcome, who


def build_rallies(
    points: list[Point], sets: list[SetSpan], players: np.ndarray, ball: np.ndarray
) -> list[dict]:
    rallies = []
    prev_end_by_set: dict[int, int] = {}
    for p in points:
        set_start = sets[p.set_index].start
        prev = prev_end_by_set.get(p.set_index, set_start)
        if p.inferred:
            rallies.append({
                "id": uuid.uuid4().hex[:10], "set": p.set_index, "start": None, "end": None,
                "scorer": p.team, "outcome": "unknown", "outcome_player": None,
                "plays": [], "provisional": True, "inferred": True,
            })
            continue
        end = p.frame
        search0 = prev + 30
        serve = find_serve(players, ball, search0, end)
        start = max(search0, (serve if serve is not None else prev + 120) - 45)
        start = min(start, end - 1)
        plays, outcome, who = classify_rally(players, ball, start, end, p.team, serve)
        rallies.append({
            "id": uuid.uuid4().hex[:10], "set": p.set_index, "start": int(start), "end": int(end),
            "scorer": p.team, "outcome": outcome, "outcome_player": who,
            "plays": plays, "provisional": True, "inferred": False,
        })
        prev_end_by_set[p.set_index] = end
    return rallies


def analyze(detections_path, tracks_out, n_frames: int | None = None) -> dict:
    d = np.load(detections_path)
    scores = d["scores"]
    n = n_frames or len(scores)
    points, sets = extract_points(scores)
    players, _ = track_players(
        d["circles"], d["feats"], n, [s.start for s in sets], rally_spans(points, sets)
    )
    ball = track_ball(d["balls"], n)
    np.savez_compressed(tracks_out, players=players, ball=ball)
    rallies = build_rallies(points, sets, players, ball)
    return {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "sets": [{"index": s.index, "start": s.start, "end": s.end} for s in sets],
        "rallies": rallies,
    }


def score_after(rallies: list[dict]) -> list[tuple[int, int]]:
    """各ラリー直後の (blue, red)。セットが変わると 0 から数え直す。"""
    out = []
    cur_set = None
    b = r = 0
    for ra in rallies:
        if ra["set"] != cur_set:
            cur_set = ra["set"]
            b = r = 0
        if ra.get("scorer") == "blue":
            b += 1
        elif ra.get("scorer") == "red":
            r += 1
        out.append((b, r))
    return out
