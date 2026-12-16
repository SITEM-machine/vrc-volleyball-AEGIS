"""同じ人が続けて触ったことになっているプレーを、見下ろしと横の両方から確かめて直す。

VRC Volleyball のワールドでは、同じ人は続けてボールに触れない（システムで止めている）。ただしブロックの
あとは、ブロックした人がもう一度触れる（白金さんの指摘、2026-12-16）。

それでも解析で同じ人が続いたときは、たいてい片方は誰も触っていない（白金さんの方針）。見下ろしの速度の
変化は、ボールを持つ・つく動き、人のそばを通るボール、高いボールの頂点（透視で向きが変わって見える）でも
出る。そこで横カメラで読んだボールの高さで、ボールの上下の動きが急に変わったか（触って上げた・打ち下ろした）
を見る。重力だけで飛んでいるボールは、上下の速さがなめらかにしか変わらない。

- 上下の速さの変わり方（touch_kick）は、接触の前と後の CONTACT_WIN コマずつに引いた直線の傾きの差から、
  重力の分（GRAVITY_KICK）を引いたもの。接触のフレームのずれを見込んで、前後 SHIFT コマのうち一番大きい所。
- 片方だけ変わり方が KICK より小さければ、そちらは誰も触っていないので外す。
- 両方とも小さければ、どちらも外す（ボールを持っている・転がっている所）。
- 両方とも触っていれば、触った人の取り違え。そのとき近くにいた同じチームの別の人（前後のプレーの人を除く）
  に付け替える（付け替え先の確かさは analyze.separate_repeats と同じ、距離の差で比べる）。いなければ、
  変わり方をその人の足元からボールまでの遠さで割り引いた確かさの小さいほうを外す。
- 高さが読めていない接触は、見下ろしだけで見る（top_change）。前も後もボールがほとんど動いていなければ
  （持っている・止まっている）触っていない。そうでなければ、横で確かめられないので付け替えはせず、
  見下ろしの速度の変わり方が小さいほうを外す。
- 人が決めたプレー（by_hand）と、人が確かめたラリーは変えない。ラリーの最初のサーブは外さない。
"""
from __future__ import annotations

import numpy as np

from . import court
from .analyze import BLOCK_NET_U, REACH_PX, VEL_WIN, _change_score, _velocity, player_distances, rename_plays
from .project import PLAYER_IDS, outcome_from_plays
from .timebase import BASE_FPS, frames

# コマ数は 30fps での値。高さはマス
CONTACT_WIN = 6  # 上下の速さを測る、接触の前と後のコマ数
GAP = 1  # 接触のフレームのすぐそばは、触っている最中なので測らない
SHIFT = 3  # 接触のフレームのずれを見込む前後のコマ数
MIN_READ = 0.6  # 測るコマのうち、これだけの割合で高さが読めていなければ測れない
GRAVITY_KICK = 0.05  # 重力だけで、前と後の傾きがこれだけ下がる（実録画のプレーの間の中央値）
KICK = 0.2  # 上下の速さ（1 コマあたりのマス）がこれより大きく変わったら、触った
BLOCK_GAP = 20  # 相手の接触からこのコマ数以内のネット際の接触はブロック
STILL = 1.5  # 見下ろしで、接触の前も後もボールがこれ（30fps の 1 コマあたりの px）より遅ければ、持っている・止まっている


def _slope(heights: np.ndarray, done: np.ndarray | None, a: int, b: int, fps: float) -> float | None:
    """a..b-1 の高さに引いた直線の傾き（30fps の 1 コマあたりのマス）。読めたコマが足りなければ None。"""
    if a < 0 or b > len(heights) or b - a < 2:
        return None
    h = heights[a:b].astype(float)
    if done is not None:
        h = np.where(done[a:b], h, np.nan)
    ok = ~np.isnan(h)
    if ok.sum() < max(2, MIN_READ * (b - a)):
        return None
    t = np.arange(a, b)[ok]
    return float(np.polyfit(t, h[ok], 1)[0]) * fps / BASE_FPS


def touch_kick(heights: np.ndarray, done: np.ndarray | None, f: int, fps: float = BASE_FPS) -> float | None:
    """フレーム f の接触で、ボールの上下の速さがどれだけ急に変わったか（重力の分を除いた大きさ）。
    高さが読めていなければ None。"""
    w, g = frames(CONTACT_WIN, fps), frames(GAP, fps)
    best = None
    for s in range(-frames(SHIFT, fps), frames(SHIFT, fps) + 1):
        c = f + s
        vb = _slope(heights, done, c - g - w, c - g, fps)
        va = _slope(heights, done, c + g + 1, c + g + 1 + w, fps)
        if vb is None or va is None:
            continue
        k = abs(va - vb + GRAVITY_KICK)
        best = k if best is None else max(best, k)
    return best


def top_change(ball: np.ndarray, f: int, fps: float = BASE_FPS) -> tuple[float, bool] | None:
    """見下ろしで、フレーム f の前後のボールの速度の変わり方（analyze._change_score）と、前も後もボールが
    ほとんど動いていない（持っている・止まっている）か。速度が測れなければ None。"""
    w = frames(VEL_WIN, fps)
    if not (w <= f < len(ball) - w):
        return None
    vb, va = _velocity(ball[f - w:f + 1], fps), _velocity(ball[f:f + w + 1], fps)
    if vb is None or va is None:
        return None
    return _change_score(vb, va), bool(np.hypot(*vb) < STILL and np.hypot(*va) < STILL)


def _at_net(p: dict) -> bool:
    try:
        return p.get("kind") == "block" or abs(court.to_court(float(p["x"]), float(p["y"]))[0]) < BLOCK_NET_U
    except (KeyError, TypeError, ValueError):
        return False


def may_repeat(ps: list[dict], k: int, fps: float = BASE_FPS) -> bool:
    """ps[k] と ps[k + 1] が同じ人でもよいか。ブロックのあとは、ブロックした人がもう一度触れる。"""
    if k < 1:
        return False
    before, blk = ps[k - 1], ps[k]
    return (before.get("team") != blk.get("team") and _at_net(blk)
            and int(blk.get("frame", 0)) - int(before.get("frame", 0)) < frames(BLOCK_GAP, fps))


def _seen(ball: np.ndarray, f: int, fps: float) -> int | None:
    """f に一番近い、見下ろしでボールが見えたフレーム（前後 SHIFT コマまで）。"""
    for d in range(frames(SHIFT, fps) + 1):
        for g in (f - d, f + d):
            if 0 <= g < len(ball) and not np.isnan(ball[g, 0]):
                return g
    return None


def _own_dist(p: dict, players, ball, fps: float) -> float:
    """p の人の足元円から、そのときのボールまでの距離（見下ろしの px）。分からなければ 0。"""
    if players is None or ball is None or p.get("player") not in PLAYER_IDS:
        return 0.0
    f = _seen(ball, int(p.get("frame", -1)), fps)
    if f is None:
        return 0.0
    d = float(player_distances(players, ball[f], f, fps)[PLAYER_IDS.index(p["player"])])
    return d if np.isfinite(d) else 0.0


def _teammate(ps: list[dict], k: int, players: np.ndarray, ball: np.ndarray, fps: float) -> tuple[int | None, float]:
    """ps[k] を付け替えられる、そのとき近くにいた同じチームの別の人と、確かさ（距離の差）。"""
    p = ps[k]
    slots = {pid: i for i, pid in enumerate(PLAYER_IDS)}
    own = slots.get(p.get("player"))
    f = _seen(ball, int(p.get("frame", -1)), fps)
    if own is None or f is None:
        return None, np.inf
    ban = {own} | {slots[q["player"]] for q in (ps[k - 1] if k > 0 else None, ps[k + 1] if k + 1 < len(ps) else None)
                   if q and q.get("player") in slots}
    dist = player_distances(players, ball[f], f, fps)
    best, bd = None, 2 * REACH_PX
    for slot, d in enumerate(dist):
        if slot in ban or ("blue" if slot < 4 else "red") != p.get("team"):
            continue
        if d <= bd:
            best, bd = slot, float(d)
    return (best, bd - float(dist[own])) if best is not None else (None, np.inf)


def _fix_one(ps: list[dict], kicks: list[float | None], tops: list[float | None], players, ball,
             fps: float) -> bool:
    """最初に見つかった、同じ人が続いた所を 1 つ直す。直したら True（ps・kicks・tops をその場で書き換える）。"""
    def remove(i: int) -> None:
        del ps[i], kicks[i], tops[i]

    for k in range(len(ps) - 1):
        a, b = ps[k], ps[k + 1]
        if a.get("player") != b.get("player") or may_repeat(ps, k, fps):
            continue
        # 外したり付け替えたりできるのは、人が決めていないプレーだけ。ラリーの最初のサーブは外さない
        can = [not (p.get("by_hand") or (i == 0 and p.get("kind") == "serve")) for i, p in ((k, a), (k + 1, b))]
        ks, ts = (kicks[k], kicks[k + 1]), (tops[k], tops[k + 1])
        # 触っていない: 横で上下の動きが変わっていない。横で読めなければ、見下ろしでボールが止まっている
        no = [(ks[i] < KICK) if ks[i] is not None else (ts[i] is not None and ts[i][1]) for i in (0, 1)]
        drop = [i for i in (0, 1) if no[i] and can[i]]
        if drop:
            for i in sorted(drop, reverse=True):
                remove(k + i)
            return True
        if not any(can):
            continue
        if ks[0] is not None and ks[1] is not None:
            # 横で見ても両方とも触っている。触った人の取り違えなら、近くの別の人に付け替える
            if players is not None and ball is not None:
                alts = [(_teammate(ps, k + i, players, ball, fps) if can[i] else (None, np.inf)) for i in (0, 1)]
                if min(alts[0][1], alts[1][1]) < np.inf:
                    i = 0 if alts[0][1] < alts[1][1] else 1
                    ps[k + i]["player"] = PLAYER_IDS[alts[i][0]]
                    return True
            # 付け替え先が無い。触った確かさ（上下の動きの変わり方を、その人の足元からボールまでの遠さで割り引いた
            # もの）の小さいほうを外す。遠い人に付いた接触は、たいてい前の人の接触の取り残し
            sure = [ks[i] / (1.0 + _own_dist(ps[k + i], players, ball, fps) / REACH_PX) for i in (0, 1)]
            weak = 0 if sure[0] < sure[1] else 1
        else:
            # 横で確かめられない。見下ろしの変わり方が小さいほう（分からなければ前のほう）を外す
            sc = [t[0] if t is not None else 0.0 for t in ts]
            weak = 0 if sc[0] <= sc[1] else 1
        remove(k + (weak if can[weak] else 1 - weak))
        return True
    return False


def resolve(rallies: list[dict], heights: np.ndarray | None, done: np.ndarray | None, fps: float = BASE_FPS,
            players: np.ndarray | None = None, ball: np.ndarray | None = None) -> bool:
    """同じ人が続けて触ったことになっている所を直し、プレーの名前と決まり手を付け直す。直したら True。"""
    if heights is None or done is None:
        return False
    changed = False
    for r in rallies:
        if not r.get("provisional", True):
            continue  # 人が見て確かめたラリーは変えない
        ps = sorted((dict(p) for p in r.get("plays") or []), key=lambda p: p.get("frame", 0))
        kicks = [touch_kick(heights, done, int(p.get("frame", -1)), fps) for p in ps]
        tops = [top_change(ball, int(p.get("frame", -1)), fps) if ball is not None else None for p in ps]
        touched = False
        for _ in range(2 * len(ps)):
            if not _fix_one(ps, kicks, tops, players, ball, fps):
                break
            touched = True
        if not touched:
            continue
        for p in ps:
            p.pop("under_net", None)  # 名前を付け直すので、ネット下の返球の判定はこのあとやり直す
        r["plays"] = rename_plays(ps, fps)
        outcome_from_plays(r)
        changed = True
    return changed
