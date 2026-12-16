"""検出結果から、選手とボールの軌跡・ラリー・プレー・結末の提案を作る（二段目）。

見下ろしは正射影なので、ボールは接触と接触のあいだ画面上をほぼ等速直線で動く。
その速度が急に変わったフレームを「触れた」候補とし、近くの足元円の人に結びつける。
近くに誰もいない変化は床（またはネット）とみなし、最初の床をボールの落ち先にする。
ボールのトレイルは最後に触れたチームの色になるので、その色が相手チームの色に変わったら、
速度の変化が小さくても（ワンタッチのブロックなど）そのチームの誰かが触れたとみなす。
"""
from __future__ import annotations

import bisect
import uuid
from datetime import datetime

import numpy as np

from . import court
from .points import Point, SetSpan, extract_points
from .project import PLAYER_IDS, outcome_kind
from .timebase import BASE_FPS, frames, per_frame, to_base
from .tracking import Formation, find_formation, rally_spans, track_players

# コマ数と 1 コマあたりの量は 30fps での値。使うところで timebase で映像の fps に直す
# ボール
BALL_GATE = 90.0  # 1 フレームあたりの最大移動（FHD px）
# トレイルを引いている候補どうしは、これだけ離れていてもつなぐ（強いスパイクは 1 コマに 100 px 以上進む）
TRAIL_GATE = 150.0
# トレイルの最後の位置から探すときも、このコマ数（30fps 換算）ぶんより遠くは見ない
TRAIL_REACH = 2
BALL_FILL = 6
BALL_LOST = 15  # これより長く見えなかったら、つながりを切って探し直す
# トレイルの先端で見つけた候補（detect の 7 列目が 2）は、このコマ数以内の前後のコマにも、届く範囲に
# トレイルの先端の候補があるときだけ使う（1 コマだけの見間違いに飛び移らない）
TRAIL_HEAD_LINK = 3
# 追っている候補が、このコマ数のあいだトレイルの先端に来ていなければ、離れた所のトレイルの先端へ飛び移る。
# トスの頂点などでボールがゆっくり動くとトレイルが消えるので、その短いあいだは今の候補を追い続ける
TRAIL_JUMP_AFTER = 15
# トレイルの先端がこのコマ数以上つながって続いていれば、飛んでいる試合のボールと決めてすぐそちらへ移る
TRAIL_CHAIN_SURE = 6
# トレイルの先端として見つからなくても、まわりにトレイルの片方の色がこれだけ（輪の画素）あり、もう片方の
# TRAIL_RATIO 倍以上ある候補は、トレイルを引いて飛んでいるボールの候補として先端と同じに扱う。トレイルの先端の
# 見つけ方（太い端と赤と白）は人や白線の上で切れやすく、スパイクのあとなど先端が数コマおきにしか見つからない。
# アバターの手や体の候補は、近くをトレイルが通っても 150 に届かないか、両方の色が混ざる
TRAIL_STRONG = 150
# つながったトレイルの候補の最初と最後の間が、1 コマあたりこれ（30fps 換算の FHD px）より遅くしか進んでいなければ、
# 飛んでいるボールではない（ネット際に残る半透明の帯や、トレイルと同じ色の服のアバター）。転がるボールでも 6 ほど
TRAIL_CHAIN_SPEED = 3.0
# まわりのトレイルの色で選んだ候補が、前後 TRAIL_STICK_WIN コマ（30fps 換算）の TRAIL_STICK_FILL 以上で、近くの人から
# 見て同じ所（TRAIL_STICK_PX 以内）にもあれば、その人の服や髪（トレイルと同じ色）。飛んでいるボールは人から見て動く
TRAIL_STICK_WIN = 10
TRAIL_STICK_PX = 12.0
TRAIL_STICK_FILL = 0.3
TRAIL_STICK_REACH = 150.0  # この距離（FHD px）より遠い人とは比べない
# トレイルを引いている候補は、TRAIL_STEP コマ（30fps 換算）前と後のトレイルの候補とほぼ一直線・等間隔に並んで動いて
# いるときだけ使う（moving_rows）。その場に残ったトレイルの帯の上で揺れる候補を外す
TRAIL_STEP = 2
TRAIL_LINE_TOL = 12.0  # FHD px
TRAIL_LINE_SPEED = 6.0  # 1 コマあたり（30fps 換算の FHD px）。人の体の上で揺れる候補はこれより遅い
WEAK_TOL = 20.0  # 赤と白だけの（弱い）候補は、前の動きから予想した位置からこれ（FHD px）以内のときだけ採る
# 止まったままのボール（コートの外に置いた予備のボールなど）は追わない。前後 STATIC_WIN コマのうち
# STATIC_FILL の割合以上のフレームで、同じ所（STATIC_CELL px のマスとそのとなり）に候補があるもの
STATIC_CELL = 6.0
STATIC_WIN = 150  # 5 秒。サーブの前にボールを持って立つ時間より十分長く
STATIC_FILL = 0.9
# 人にくっついたまま動く候補（緑の服・髪・飾りのアバターの一部）も追わない。前後 ATTACH_WIN コマのうち、その人が
# 写っていたフレームの ATTACH_FILL 以上で、足元円の中心から ATTACH_PX 以内に候補があるもの。
# ただしトレイルが見えている候補は、飛んでいる試合のボールなので残す（その人が触れたところ）
ATTACH_PX = 70.0
ATTACH_WIN = 450  # 15 秒。サーブの前にボールを持ってつく時間（長いと 13 秒ほど）より十分長く
ATTACH_FILL = 0.75  # サーブの直前（ボールを持っていた後）でも 0.6 ほどなので、トスは外れない
# 接触
VEL_WIN = 5
CONTACT_ANGLE = 35.0  # 向きの変化（度）
CONTACT_SPEEDUP = 2.0  # 急に速くなる倍率
CONTACT_NMS = 8
REACH_PX = 95.0  # 足元円の中心からボールまで（真上から見て）
SERVE_STEP_IN_U = 15.0  # サーブで打つ瞬間の立ち位置（ネットからのマス）の下限。エンドラインは 18
SERVE_RUN_UP = 15  # 打つ瞬間より、これ（30fps 換算のコマ）前の立ち位置でも見る（助走で踏み込む）
# サーブは、サーバーの手元を離れたボールが SERVE_FLIGHT_WIN コマ（30fps 換算）のあいだ、まっすぐ飛び続けること
# （_serve_flight）で確かめる。見えているコマが SERVE_FLIGHT_SEEN 以上あり、どのコマも最初と最後を結ぶ線から
# SERVE_FLIGHT_TOL（FHD px）以内で、線の向きに後戻りせず、前半にも後半にも 1 コマあたり SERVE_FLIGHT_SPEED（30fps 換算の px）
# 以上進むもの。サーブは空気抵抗で後半ほど遅くなる（打った直後の半分ほど）が、止まりはしない。
# サーブの前にボールを持ってつくあいだはボールが手に隠れて見えないことが多く、追跡が味方のアバターの飾りなどへ飛び移る。
# その飛び移り（補間で一直線になる）はすぐ止まり、飛び続けないので外れる
SERVE_FLIGHT_WIN = 20
SERVE_FLIGHT_SEEN = 0.6
SERVE_FLIGHT_TOL = 30.0
SERVE_FLIGHT_BACK = 30.0  # 線の向きに、これ（FHD px）より戻ったら飛んでいない
SERVE_FLIGHT_SPEED = 6.0
# サーブのあと SERVE_HELD_WIN コマ（30fps 換算）のうちに、ボールが自分のコートの中（ネットから SERVE_OWN_U マスより奥）で
# 味方（サーバーへ戻るのも含む）の足元円の近くに止まっている（1 コマあたり SERVE_HELD_SPEED px より遅い）コマが
# SERVE_HELD 以上あれば、サーブではない（飛び移った先の飾りや、ボールをついている手元）。本当のサーブは味方の上を一瞬で通り過ぎる
SERVE_HELD_WIN = 60
# 打ったあと SERVE_FLIGHT_WIN コマのうち、追ったボールにトレイルの色が読めたコマが SERVE_TRAIL_FILL 以上あること。
# 飛んでいるボールはトレイルを引く。アバターの服や飾り（トレイルは無い）へ飛び移ったものはサーブにしない。
# 実録画のサーブはほとんど 6〜10 割、飛び移りは 0〜1 割
SERVE_TRAIL_FILL = 0.25
# 追跡がアバターの飾りなどに張り付いたまま本当のサーブが打たれると、追跡はトレイルを引いて飛ぶボールへ途中から移る。
# そのように飛び移って来たボールが、サーバーからこれ（FHD px）以内で、サーバーから遠ざかる向きにトレイルを引いて
# 飛んでいれば（飛ぶ向きとサーバーから見た向きの差が SERVE_JOIN_ANGLE 度以内）、その速さでさかのぼってサーバーの所に
# あったコマをサーブとする
SERVE_JOIN_PX = 500.0
SERVE_JOIN_ANGLE = 30.0
SERVE_OWN_U = 3.0
SERVE_HELD_SPEED = 10.0
SERVE_HELD = 5
# 助走でボールを持って運んでいるあいだはゆっくり動く。1 コマにこれ（px、30fps で）以上動いたら手を離れた（打った）とみる
SERVE_HIT_STEP = 18.0
# トレイルの色
TRAIL_MIN = 40  # 片方の色の画素がこれ以上あり、
TRAIL_RATIO = 3.0  # もう片方のこの倍以上なら、そのチームの色とみなす
TRAIL_CONFIRM = 3  # 変わった色が、色の読めたフレームでこれだけ続いたら触れたとみなす
TRAIL_CONFIRM_SPAN = 8  # その数を数えるのは、変わってからこのコマ数のうち
TRAIL_SAME = 4  # トレイルで分かった接触からこのコマ数以内の速度の変化は、同じ接触とみなす
BLOCK_NET_U = 3.5  # ブロックとみなす、ネットからの距離（マス）。ボールか、触れた人の足元円のどちらかで
TEAM_CODE = {1: "blue", 2: "red"}


# ---------------------------------------------------------------- ボール

def static_balls(balls: np.ndarray, n: int, fps: float = BASE_FPS) -> np.ndarray:
    """検出の各行が、止まったままのボール（長いあいだ同じ所にある候補）かどうか。

    コートの外に予備のボールが置いてあると、見下ろしには試合のボールのほかに動かないボールが写る。
    これを追うと、試合のボールを見失ったときにそちらへ飛び移り、そのまま動かなくなる。
    前後 STATIC_WIN コマ（映像の端では詰める）のうち STATIC_FILL 以上のフレームで、同じ所に候補が
    あるものを止まったボールとする。
    """
    out = np.zeros(len(balls), bool)
    if len(balls) == 0:
        return out
    win = frames(STATIC_WIN, fps)
    need_min = int(STATIC_FILL * min(n, 2 * win + 1))
    fr = balls[:, 0].astype(np.int64)
    cx = np.floor(balls[:, 1] / STATIC_CELL).astype(np.int64)
    cy = np.floor(balls[:, 2] / STATIC_CELL).astype(np.int64)
    cells: dict[tuple[int, int], list[int]] = {}
    for i, key in enumerate(zip(cx.tolist(), cy.tolist())):
        cells.setdefault(key, []).append(i)
    count = {k: len(v) for k, v in cells.items()}
    for (x, y), rows in cells.items():
        near = [(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)]
        if sum(count.get(k, 0) for k in near) < need_min:
            continue  # 動いているボールの通り道は、ここで大半が外れる
        fs = np.unique(np.concatenate([fr[cells[k]] for k in near if k in cells]))
        f = fr[rows]
        lo, hi = np.maximum(0, f - win), np.minimum(n - 1, f + win)
        seen = np.searchsorted(fs, hi, side="right") - np.searchsorted(fs, lo, side="left")
        out[np.asarray(rows)] = seen >= STATIC_FILL * (hi - lo + 1)
    return out


def attached_balls(
    balls: np.ndarray, players: np.ndarray | None, fps: float = BASE_FPS, keep_trail: bool = True
) -> np.ndarray:
    """検出の各行が、人にくっついたまま動く候補（アバターの緑の服・髪・飾りなど）かどうか。

    ボールの色に似た緑のアバターがいると、見下ろしにはその人といっしょに動く候補が試合中ずっと写る。
    緑の候補は赤と白だけの候補より先に採るので、これを追いはじめると試合のボールへ戻れず、
    ラリーのプレーがすべてその人の「触球」になる。
    前後 ATTACH_WIN コマ（その人が写っていたフレーム）のうち ATTACH_FILL 以上で、その人の足元円の中心から
    ATTACH_PX 以内に候補があれば、そのあいだのその人の近くの候補を外す。サーブの前にボールを持ってつくのは
    長くても十数秒なので外れない。トレイルの見える候補（飛んでいる試合のボール）は残す。
    """
    out = np.zeros(len(balls), bool)
    if len(balls) == 0 or players is None or len(players) == 0:
        return out
    n, slots = players.shape[0], players.shape[1]
    fr = balls[:, 0].astype(np.int64)
    ok = (fr >= 0) & (fr < n)
    f = np.clip(fr, 0, n - 1)
    d = np.hypot(players[f, :, 0] - balls[:, 1, None], players[f, :, 1] - balls[:, 2, None])
    near = np.where(np.isnan(d), np.inf, d) <= ATTACH_PX  # (行, 人)
    near &= ok[:, None]
    has = np.zeros((n, slots), bool)
    for s in range(slots):
        has[f[near[:, s]], s] = True
    seen = ~np.isnan(players[:, :, 0])
    win = frames(ATTACH_WIN, fps)
    c_has = np.vstack([np.zeros((1, slots), np.int64), np.cumsum(has, axis=0)])
    c_seen = np.vstack([np.zeros((1, slots), np.int64), np.cumsum(seen, axis=0)])
    # 映像の端では窓を内側へずらす（縮めると、試合のはじめにボールを持って立つ数秒でも割合が大きくなる）
    lo = np.clip(np.arange(n) - win, 0, max(0, n - (2 * win + 1)))
    hi = np.minimum(n, lo + 2 * win + 1)
    n_has = c_has[hi] - c_has[lo]
    n_seen = c_seen[hi] - c_seen[lo]
    carry = (n_seen >= win) & (n_has >= ATTACH_FILL * n_seen)  # (フレーム, 人)
    out = (near & carry[f]).any(axis=1)
    if not keep_trail:
        return out
    if balls.shape[1] >= 6:
        out &= ~((balls[:, 4] >= TRAIL_MIN) | (balls[:, 5] >= TRAIL_MIN))
    if balls.shape[1] >= 7:
        out &= ~(balls[:, 6] > 1.5)
    return out


def trail_heads(
    balls: np.ndarray, fps: float = BASE_FPS, trail_rows: np.ndarray | None = None, need_speed: bool = False
) -> np.ndarray:
    """検出の各行（フレーム順）が、トレイルの先端のボールの続きの何コマめまでつながっているか（0 = 先端ではない）。

    トレイルの先端の候補を、TRAIL_HEAD_LINK コマ以内の次の先端（届く範囲で一番近いもの）とつなぎ、
    つながった先端の数を返す。飛んでいるボールは何十コマも続き、アバターの髪や服を見間違えた先端は数コマで切れる。
    """
    out = np.zeros(len(balls), np.int64)
    if len(balls) == 0 or balls.shape[1] < 7:
        return out
    idx = np.nonzero(trailing(balls) if trail_rows is None else trail_rows)[0]
    if len(idx) == 0:
        return out
    fr = balls[idx, 0].astype(np.int64)
    xy = balls[idx, 1:3]
    link = frames(TRAIL_HEAD_LINK, fps)
    gate = per_frame(TRAIL_GATE, fps)
    parent = list(range(len(idx)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for a in range(len(idx)):
        for dt in range(1, link + 1):
            lo = np.searchsorted(fr, fr[a] + dt, side="left")
            hi = np.searchsorted(fr, fr[a] + dt, side="right")
            if lo == hi:
                continue
            d = np.hypot(xy[lo:hi, 0] - xy[a, 0], xy[lo:hi, 1] - xy[a, 1])
            k = int(np.argmin(d))
            if d[k] <= gate * dt:
                parent[root(a)] = root(lo + k)
                break
    roots = np.array([root(i) for i in range(len(idx))])
    _u, inv, counts = np.unique(roots, return_inverse=True, return_counts=True)
    # ゆっくりしか動かないつながり（最初と最後の候補の間の距離で見る）は、飛んでいるボールではない
    first = np.full(len(_u), -1)
    last = np.full(len(_u), -1)
    for i in range(len(idx)):  # idx はフレーム順なので、最初に出た行が最初、最後に出た行が最後
        g = inv[i]
        if first[g] < 0:
            first[g] = i
        last[g] = i
    span = fr[last] - fr[first]
    dist = np.hypot(xy[last, 0] - xy[first, 0], xy[last, 1] - xy[first, 1])
    moved = dist >= per_frame(TRAIL_CHAIN_SPEED, fps) * span
    out[idx] = np.where(moved[inv] | (not need_speed), counts[inv], 0)
    return out


def stuck_to_player(balls: np.ndarray, rows: np.ndarray, players: np.ndarray | None, fps: float = BASE_FPS) -> np.ndarray:
    """rows の行のうち、近くの人から見て同じ所に、前後のコマにも候補があるもの（その人の服や髪）。"""
    out = np.zeros(len(balls), bool)
    if players is None or len(players) == 0 or not rows.any():
        return out
    n = players.shape[0]
    fr = balls[:, 0].astype(np.int64)
    order = np.argsort(fr, kind="stable")
    sfr = fr[order]
    win = frames(TRAIL_STICK_WIN, fps)
    for i in np.nonzero(rows)[0]:
        f = int(fr[i])
        if not 0 <= f < n:
            continue
        d = np.hypot(players[f, :, 0] - balls[i, 1], players[f, :, 1] - balls[i, 2])
        if np.all(np.isnan(d)) or np.nanmin(d) > TRAIL_STICK_REACH:
            continue
        s = int(np.nanargmin(d))
        ox, oy = balls[i, 1] - players[f, s, 0], balls[i, 2] - players[f, s, 1]
        seen = hit = 0
        for g in range(max(0, f - win), min(n, f + win + 1)):
            if g == f or np.isnan(players[g, s, 0]):
                continue
            seen += 1
            lo, hi = np.searchsorted(sfr, g, "left"), np.searchsorted(sfr, g, "right")
            if lo == hi:
                continue
            c = balls[order[lo:hi]]
            if (np.hypot(c[:, 1] - players[g, s, 0] - ox, c[:, 2] - players[g, s, 1] - oy) <= TRAIL_STICK_PX).any():
                hit += 1
        out[i] = seen > 0 and hit >= TRAIL_STICK_FILL * seen
    return out


def moving_rows(balls: np.ndarray, rows: np.ndarray, fps: float = BASE_FPS) -> np.ndarray:
    """rows の行のうち、まっすぐ動いているもの。

    TRAIL_STEP コマ以内の前と後の rows の候補に、この行をはさんでほぼ一直線・等速（ずれ TRAIL_LINE_TOL 以内）に並び、
    1 コマあたり TRAIL_LINE_SPEED 以上動いている組があるものだけを残す。その場に残ったトレイルの帯の上で揺れる候補は、
    前後の候補と一直線に並ばない。
    """
    out = np.zeros(len(balls), bool)
    idx = np.nonzero(rows)[0]
    if len(idx) == 0:
        return out
    fr = balls[idx, 0].astype(np.int64)
    order = np.argsort(fr, kind="stable")
    idx, fr = idx[order], fr[order]
    xy = balls[idx, 1:3].astype(np.float64)
    k = frames(TRAIL_STEP, fps)
    speed = per_frame(TRAIL_LINE_SPEED, fps)
    for j in range(len(idx)):
        a0, a1 = np.searchsorted(fr, fr[j] - k, "left"), np.searchsorted(fr, fr[j], "left")
        b0, b1 = np.searchsorted(fr, fr[j], "right"), np.searchsorted(fr, fr[j] + k, "right")
        if a0 == a1 or b0 == b1:
            continue
        t1 = (fr[j] - fr[a0:a1]).astype(np.float64)[:, None]
        t2 = (fr[b0:b1] - fr[j]).astype(np.float64)[None, :]
        px, py = xy[a0:a1, 0][:, None], xy[a0:a1, 1][:, None]
        nx, ny = xy[b0:b1, 0][None, :], xy[b0:b1, 1][None, :]
        w = t1 / (t1 + t2)
        bend = np.hypot(px + (nx - px) * w - xy[j, 0], py + (ny - py) * w - xy[j, 1])
        v = np.hypot(nx - px, ny - py) / (t1 + t2)
        out[idx[j]] = bool(((bend <= TRAIL_LINE_TOL) & (v >= speed)).any())
    return out


def trailing(balls: np.ndarray) -> np.ndarray:
    """検出の各行が、トレイルを引いている候補か（トレイルの先端に見つけたか、まわりにトレイルの片方の色が多い）。"""
    if len(balls) == 0 or balls.shape[1] < 7:
        return np.zeros(len(balls), bool)
    tb, tr = balls[:, 4], balls[:, 5]
    strong = ((tb >= TRAIL_STRONG) & (tb >= TRAIL_RATIO * tr)) | ((tr >= TRAIL_STRONG) & (tr >= TRAIL_RATIO * tb))
    return (balls[:, 6] > 1.5) | strong


def track_ball(balls: np.ndarray, n: int, fps: float = BASE_FPS, players: np.ndarray | None = None) -> np.ndarray:
    out = np.full((n, 2), np.nan, np.float32)
    if len(balls) == 0:
        return out
    keep = ~static_balls(balls, n, fps) & ~attached_balls(balls, players, fps)
    # トレイルの色が多くても、人にくっついて動く候補はトレイルと同じ色の服や髪（トレイルの先端に見つけたものは除く）
    rows = trailing(balls)
    if rows.any():
        by_color = rows & (balls[:, 6] <= 1.5)
        rows &= ~(attached_balls(balls, players, fps, keep_trail=False) & by_color)
        rows &= ~stuck_to_player(balls, rows & by_color, players, fps)
        rows = (rows & ~by_color) | moving_rows(balls, rows & by_color, fps)
    balls, rows = balls[keep], rows[keep]
    if len(balls) == 0:
        return out
    order = np.argsort(balls[:, 0], kind="stable")
    b, rows = balls[order], rows[order]
    # 7 列目は見つけ方（detect.BALL_COLS）。無い古い検出は緑でしか見つけていないので、すべて確か
    strong = b[:, 6] > 0.5 if b.shape[1] >= 7 else np.ones(len(b), bool)
    # トレイルの先端に見つけた候補は、飛んでいる試合のボール。色の似たアバターより先に採る
    # トレイルの先端に見つけた候補は 2 コマ以上つながれば使う（1 コマだけの先端は見間違えとみなす）。まわりのトレイルの
    # 色で選んだ候補は、トレイルの色の服などの見間違いが数コマ続くことがあるので、長くつながったときだけ使う
    # 長さ（chain）は、動いているつながりだけ数える。その場に残ったトレイルの帯の上でも先端は見つかるが、ほとんど動かない
    chain = trail_heads(b, fps, rows, need_speed=True)
    heads = trail_heads(b, fps, b[:, 6] > 1.5) if b.shape[1] >= 7 else chain
    sure_n = frames(TRAIL_CHAIN_SURE, fps)
    trail = (heads >= 2) | (chain >= sure_n)
    # 長くつながっていても、今まっすぐ動いていない候補（ボールが去ったあとに残った帯）へは飛び移らない
    moving = moving_rows(b, rows, fps)
    sure_trail = (chain >= sure_n) & moving
    fr = b[:, 0].astype(int)
    bounds = np.searchsorted(fr, np.arange(n + 1))
    last = None
    last_f = -100
    last_trail_f = -10**9  # 追っている候補がトレイルの先端だった最後のコマ
    last_chain = 0  # そのときの先端のつながりの長さ
    trail_xy = (0.0, 0.0)  # そのときの位置
    vel = (0.0, 0.0)  # 1 コマあたりの動き（前の 2 つの採った点から）
    lost = frames(BALL_LOST, fps)
    jump_after = frames(TRAIL_JUMP_AFTER, fps)
    gate = per_frame(BALL_GATE, fps)
    trail_gate = per_frame(TRAIL_GATE, fps)
    trail_reach = frames(TRAIL_REACH, fps)
    fill = frames(BALL_FILL, fps)
    for f in range(n):
        c = b[bounds[f] : bounds[f + 1]]
        if len(c) == 0:
            continue
        tr = trail[bounds[f] : bounds[f + 1]]
        st = sure_trail[bounds[f] : bounds[f + 1]]
        cn = chain[bounds[f] : bounds[f + 1]]
        # 少し前まで長いトレイルを追っていたなら、それより短いトレイルへは移らない（ボールが人の陰に入った数コマに、
        # ネット際に残った帯などへ飛ばない）
        if f - last_trail_f <= jump_after:
            st = st & (cn > last_chain)
        tracking = last is not None and f - last_f <= lost
        if tracking:
            d = np.hypot(c[:, 1] - last[0], c[:, 2] - last[1])
            near = d <= gate * (f - last_f)
            # トレイルのボールは、少し前までトレイルを追っていたならそのトレイルの最後の位置から探す（スパイクの直後など、
            # トレイルの無い候補（打った人の手など）を数コマ採っていても、飛んでいったボールへ戻れるように）
            if f - last_trail_f <= jump_after:
                d_tr = np.hypot(c[:, 1] - trail_xy[0], c[:, 2] - trail_xy[1])
                near_tr = tr & (d_tr <= trail_gate * min(f - last_trail_f, trail_reach))
            else:
                d_tr = d
                near_tr = tr & (d <= trail_gate * (f - last_f))
        # トレイルを引いているボールを、色の候補より先に採る。順に:
        # 1. 届く範囲にある、動いているトレイルの候補（長く続いているものを先に）
        # 2. 届かない所でも、長く続いて今まっすぐ動いているトレイルの候補（そちらへ飛び移る）
        # 3. 届く範囲にある、そのほかのトレイルの候補（ボールの頂点などで遅いとき。打った所に残る帯より後）
        # 4. 追っている候補がしばらくトレイルに来ていない（アバターの体などに移っている）か見失っていれば、どこかのトレイルの候補
        mv = moving[bounds[f] : bounds[f + 1]]
        if tracking and (near_tr & (st | mv)).any():
            pool = near_tr & st if (near_tr & st).any() else near_tr & mv
            k = int(np.argmin(np.where(pool, d_tr, np.inf)))
            pick, jumped, on_trail = c[k], False, True
        elif st.any() and not (tracking and near_tr.any() and f - last_trail_f <= 1):
            k = int(np.argmin(np.where(st, d, np.inf))) if tracking else int(np.argmax(np.where(st, c[:, 3], -1)))
            pick, jumped, on_trail = c[k], True, True
        elif tracking and near_tr.any():
            k = int(np.argmin(np.where(near_tr, d_tr, np.inf)))
            pick, jumped, on_trail = c[k], False, True
        elif tr.any() and (not tracking or f - last_trail_f > jump_after):
            pool = tr
            if tracking:
                k = int(np.argmin(np.where(pool, d, np.inf)))
            else:
                k = int(np.argmax(np.where(pool, c[:, 3], -1)))
            pick, jumped, on_trail = c[k], True, True
        elif tracking:
            on_trail = False
            if not near.any():
                continue
            # 届く範囲に緑で見つけた（確かな）候補があれば、赤と白だけの候補より先に採る
            # 赤と白だけの候補は服の取り違えが多いので、前の動きのとおりの所にあるときだけ採る
            sure = near & strong[bounds[f] : bounds[f + 1]]
            if sure.any():
                pool = sure
            else:
                dt = f - last_f
                px, py = last[0] + vel[0] * dt, last[1] + vel[1] * dt
                pool = near & (np.hypot(c[:, 1] - px, c[:, 2] - py) <= WEAK_TOL)
                if not pool.any():
                    continue
            k = int(np.argmin(np.where(pool, d, np.inf)))
            pick = c[k]
            jumped = False
        else:
            # 見失ったあとの探し直しは、緑で見つけた候補からだけ（服や髪の取り違えから始めない）
            s = strong[bounds[f] : bounds[f + 1]]
            if not s.any():
                continue
            pick = c[int(np.argmax(np.where(s, c[:, 3], -1)))]
            jumped, on_trail = True, False
        out[f] = pick[1:3]
        if on_trail:
            last_trail_f = f
            last_chain = int(cn[k]) if moving[bounds[f] + k] else 0
            trail_xy = (pick[1], pick[2])
        elif jumped:
            last_trail_f = -10**9
        if not jumped:
            vel = ((pick[1] - last[0]) / (f - last_f), (pick[2] - last[1]) / (f - last_f))
        else:
            vel = (0.0, 0.0)
        last = (pick[1], pick[2])
        last_f = f
    # 短い欠けを補間
    valid = ~np.isnan(out[:, 0])
    idx = np.nonzero(valid)[0]
    for a, bb in zip(idx[:-1], idx[1:]):
        if 1 < bb - a <= fill:
            for f in range(a + 1, bb):
                w = (f - a) / (bb - a)
                out[f] = (1 - w) * out[a] + w * out[bb]
    return out


def ball_trail(balls: np.ndarray, ball: np.ndarray) -> np.ndarray:
    """フレームごとの、追ったボールのトレイルの色。0 = 読めない、1 = 青、2 = 赤。

    追ったボールと同じ位置の検出の行から読む。補間したフレームとトレイルの列の無い古い検出は 0。
    """
    out = np.zeros(len(ball), np.int8)
    if len(balls) == 0 or balls.shape[1] < 6:
        return out
    for row in balls:
        f = int(row[0])
        if not (0 <= f < len(ball)) or np.isnan(ball[f, 0]):
            continue
        if abs(row[1] - ball[f, 0]) > 0.5 or abs(row[2] - ball[f, 1]) > 0.5:
            continue
        tb, tr = float(row[4]), float(row[5])
        if tb >= TRAIL_MIN and tb >= TRAIL_RATIO * tr:
            out[f] = 1
        elif tr >= TRAIL_MIN and tr >= TRAIL_RATIO * tb:
            out[f] = 2
    return out


def trail_touches(trail: np.ndarray | None, f0: int, f1: int, fps: float = BASE_FPS) -> list[tuple[int, str]]:
    """f0..f1 の中で、トレイルの色が相手チームの色に変わったところ。(触れたフレーム, 触れたチーム)。

    触れたフレームは、前の色が最後に見えたフレーム（そのときのボールの位置が触れた位置）。
    変わった色がすぐ戻るものは読み違いとして数えない。前の色が最後に見えてから長く色が読めなかったときは、
    いつ触れたか分からないので数えない（速度の変化に任せる）。
    """
    if trail is None:
        return []
    span = frames(TRAIL_CONFIRM_SPAN, fps)
    need = frames(TRAIL_CONFIRM, fps)
    f1 = min(f1, len(trail) - 1)
    cur, last_cur = 0, None
    out: list[tuple[int, str]] = []
    for f in range(max(0, f0), f1 + 1):
        t = int(trail[f])
        if t == 0:
            continue
        if cur == 0:
            cur, last_cur = t, f
        elif t == cur:
            last_cur = f
        else:
            ahead = trail[f : min(f1 + 1, f + span)]
            if int((ahead == t).sum()) >= need and int((ahead == cur).sum()) <= 1:
                if f - last_cur <= span:
                    out.append((int(last_cur), TEAM_CODE[t]))
                cur, last_cur = t, f
    return out


def _velocity(seg: np.ndarray, fps: float = BASE_FPS) -> np.ndarray | None:
    """seg の中のボールの速度。30fps の 1 フレームあたりの px で返す。"""
    ok = ~np.isnan(seg[:, 0])
    if ok.sum() < 3:
        return None
    t = np.nonzero(ok)[0].astype(np.float32)
    xy = seg[ok]
    A = np.vstack([t, np.ones_like(t)]).T
    vx = np.linalg.lstsq(A, xy[:, 0], rcond=None)[0][0]
    vy = np.linalg.lstsq(A, xy[:, 1], rcond=None)[0][0]
    return np.array([to_base(vx, fps), to_base(vy, fps)])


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


def _trail_team_after(trail: np.ndarray | None, f: int, fps: float = BASE_FPS) -> str | None:
    """f のすぐあと（1〜TRAIL_CONFIRM_SPAN コマ）のトレイルの色のチーム。色が読めない・混ざるときは None。"""
    if trail is None:
        return None
    ahead = trail[f + 1 : f + 1 + frames(TRAIL_CONFIRM_SPAN, fps)]
    nb, nr = int((ahead == 1).sum()), int((ahead == 2).sum())
    need = frames(TRAIL_CONFIRM, fps)
    if nb >= need and nr == 0:
        return "blue"
    if nr >= need and nb == 0:
        return "red"
    return None


def contact_candidates(
    ball: np.ndarray, f0: int, f1: int, fps: float = BASE_FPS, splits: list[int] | tuple[int, ...] = ()
) -> list[tuple[int, float]]:
    """f0..f1 の中で、ボールの動きが接触らしく変わるフレームと、その強さ。

    splits は、ほかのやり方（トレイルの色）で接触と分かっているフレーム。速度を測る窓はそこをまたがず、
    近い候補どうしもそこをまたいでは打ち消し合わない（スパイクの直後のブロックで、スパイクが消えないように）。
    splits そのものと、そのすぐそばの候補は返さない。
    """
    win = frames(VEL_WIN, fps)
    nms = frames(CONTACT_NMS, fps)
    same = frames(TRAIL_SAME, fps)
    cuts = sorted(splits)
    scores = []
    for f in range(max(f0, win), min(f1, len(ball) - win)):
        if np.isnan(ball[f, 0]):
            continue
        i = bisect.bisect_left(cuts, f)
        if (i < len(cuts) and cuts[i] - f <= same) or (i > 0 and f - cuts[i - 1] <= same):
            continue
        lo = max(f - win, cuts[i - 1] + 1) if i > 0 else f - win
        hi = min(f + win, cuts[i]) if i < len(cuts) else f + win
        vb = _velocity(ball[lo : f + 1], fps)
        va = _velocity(ball[f : hi + 1], fps)
        if vb is None or va is None:
            continue
        sc = _change_score(vb, va)
        if sc >= 1.0:
            scores.append((f, sc, i))
    picked: list[tuple[int, float, int]] = []
    for f, sc, seg in sorted(scores, key=lambda s: -s[1]):
        if all(abs(f - g) > nms or seg != gs for g, _, gs in picked):
            picked.append((f, sc, seg))
    return sorted((f, sc) for f, sc, _ in picked)


def nearest_player(
    players: np.ndarray, ball_xy: np.ndarray, f: int, team: str | None = None, fps: float = BASE_FPS
) -> tuple[int | None, float]:
    """f の前後 2 フレーム（30fps で）で、ボールに一番近い人のスロットと距離。team があればそのチームの中から。"""
    off = 0 if team in (None, "blue") else 4
    width = 8 if team is None else 4
    best, bd = None, 1e9
    near = frames(2, fps)
    for k in range(-near, near + 1):
        g = f + k
        if not (0 <= g < len(players)):
            continue
        pl = players[g, off : off + width]
        d = np.hypot(pl[:, 0] - ball_xy[0], pl[:, 1] - ball_xy[1])
        if np.all(np.isnan(d)):
            continue
        j = int(np.nanargmin(d))
        if d[j] < bd:
            best, bd = off + j, float(d[j])
    return best, bd


def player_distances(players: np.ndarray, ball_xy: np.ndarray, f: int, fps: float = BASE_FPS) -> np.ndarray:
    """f の前後 2 フレーム（30fps で）で、8 人それぞれの足元円からボールまでの最短距離。写っていない人は inf。"""
    near = frames(2, fps)
    pl = players[max(0, f - near) : min(len(players), f + near + 1)]
    if len(pl) == 0:
        return np.full(players.shape[1], np.inf)
    d = np.hypot(pl[..., 0] - ball_xy[0], pl[..., 1] - ball_xy[1])
    return np.where(np.isnan(d), np.inf, d).min(axis=0)


def _net_player(players: np.ndarray, ball_xy: np.ndarray, f: int, team: str, reach: float) -> int | None:
    """f で、team のうち足元円がネットから BLOCK_NET_U マス以内に立ち、ボールまで reach 以内の一番近い人。"""
    off = 0 if team == "blue" else 4
    best, bd = None, reach
    for slot in range(off, off + 4):
        x, y = players[f, slot]
        if np.isnan(x) or abs(court.to_court(float(x), float(y))[0]) >= BLOCK_NET_U:
            continue
        d = float(np.hypot(x - ball_xy[0], y - ball_xy[1]))
        if d <= bd:
            best, bd = slot, d
    return best


# ---------------------------------------------------------------- ラリー

def _team(slot: int) -> str:
    return "blue" if slot < 4 else "red"


def _side_of_team(players: np.ndarray, f0: int, f1: int, team: str) -> str | None:
    sl = slice(0, 4) if team == "blue" else slice(4, 8)
    xs = players[f0:f1, sl, 0]
    if np.all(np.isnan(xs)):
        return None
    return "left" if np.nanmedian(xs) < court.NET_X else "right"


def _landing(ball: np.ndarray, after: int, end: int, fps: float = BASE_FPS) -> tuple[float, float] | None:
    """最後の触球のあと、ボールが落ちた（止まった・消えた）位置。得点表示の変化より前を見る。"""
    gap = frames(3, fps)
    seg = ball[after + gap : end + 1]
    idx = np.nonzero(~np.isnan(seg[:, 0]))[0]
    if len(idx) < 3:
        return None
    for k in range(2, len(idx)):
        a, b = idx[k - 2], idx[k]
        if b - a <= gap:
            sp = to_base(float(np.hypot(*(seg[b] - seg[a]))) / (b - a), fps)
            if sp < 1.0:
                return float(seg[a, 0]), float(seg[a, 1])
    # 止まらないまま得点になったら、得点 0.5 秒前の位置
    j = np.searchsorted(idx, max(0, len(seg) - frames(16, fps)))
    k = idx[j if j < len(idx) else -1]
    return float(seg[k, 0]), float(seg[k, 1])


def _departs_to_net(ball: np.ndarray, f: int, x: float, y: float, u: float, fps: float = BASE_FPS) -> bool:
    """f のあと、ボールが (x, y) の人から大きく離れ、ネットへ近づいていくか。"""
    ahead = ball[f + frames(5, fps) : min(f + frames(30, fps), len(ball))]
    ahead = ahead[~np.isnan(ahead[:, 0])]
    if len(ahead) < frames(5, fps):
        return False
    dist = np.hypot(ahead[:, 0] - x, ahead[:, 1] - y)
    au = np.abs((ahead[:, 0] - court.NET_X) / court.MAS_X)
    return bool(dist.max() > 250 and au.min() < abs(u) - 6)


def _reach(players: np.ndarray, ball_xy: np.ndarray, f: int, slot: int, fps: float = BASE_FPS) -> float:
    """f の前後 2 フレーム（30fps で）で、slot の人の足元円からボールまでの最短距離。"""
    best = np.inf
    near = frames(2, fps)
    for g in range(max(0, f - near), min(len(players), f + near + 1)):
        x, y = players[g, slot]
        if not np.isnan(x):
            best = min(best, float(np.hypot(x - ball_xy[0], y - ball_xy[1])))
    return best


def server_waiting_since(players: np.ndarray, server: int, frame: int, lo: int) -> int:
    """frame からさかのぼり、サーバーがエンドラインの後ろ（升の外）に立ち続けていた最初のフレーム。

    サーブ時配置がいちばん長く続いたのがサーブの後のこともあるので、サーブはここから探す。
    足元円が写っていないフレームは続いているとみなす。
    """
    f = frame
    while f - 1 >= lo:
        x, y = players[f - 1, server]
        if not np.isnan(x):
            u, _v = court.to_court(float(x), float(y))
            if abs(u) < 17.0:
                break
        f -= 1
    return f


def _serve_flight(ball: np.ndarray, f: int, fps: float = BASE_FPS) -> bool:
    """f のすぐあと、ボールがまっすぐ飛び続けるか（SERVE_FLIGHT_* を参照）。"""
    win = frames(SERVE_FLIGHT_WIN, fps)
    seg = ball[f + 1 : f + 1 + win]
    if len(seg) < win:
        return False
    ok = ~np.isnan(seg[:, 0])
    if ok.sum() < max(3, SERVE_FLIGHT_SEEN * win):
        return False
    t = np.nonzero(ok)[0]
    xy = seg[ok].astype(np.float64)
    # ネットまで届いたら（ネットにかかったサーブはそこで止まる）、そこまでで見る
    u = (xy[:, 0] - court.NET_X) / court.MAS_X
    u0 = (float(ball[f, 0]) - court.NET_X) / court.MAS_X
    at_net = np.nonzero(u * np.sign(u0) <= SERVE_OWN_U)[0]
    if len(at_net):
        t, xy = t[: at_net[0] + 1], xy[: at_net[0] + 1]
        if len(t) < 3:
            return False
    span = xy[-1] - xy[0]
    length = float(np.hypot(*span))
    if length < 1.0:
        return False
    along = (xy - xy[0]) @ span / length
    across = np.abs((xy - xy[0]) @ np.array([-span[1], span[0]]) / length)
    if across.max() > SERVE_FLIGHT_TOL or (np.diff(along) < -SERVE_FLIGHT_BACK).any():
        return False
    # 前半も後半も進み続けている（前半だけなら飛び移り、後半だけならまだ手元にある）。ネットまで届いたなら前半だけ
    speed = per_frame(SERVE_FLIGHT_SPEED, fps)
    halves = (t < win // 2,) if len(at_net) else (t < win // 2, t >= win // 2)
    for half in halves:
        if half.sum() < 2:
            return False
        a, th = along[half], t[half]
        if float(a[-1] - a[0]) < speed * float(th[-1] - th[0]):
            return False
    return True


def _held_after_serve(players: np.ndarray, ball: np.ndarray, f: int, server: int, own_u: float, fps: float = BASE_FPS) -> bool:
    """f でサーバーを離れたボールが、ネットへ届く前に、自分のコートで味方（サーバーへ戻るのも含む）の近くに止まっているか。

    ボールがサーバーから REACH_PX の 2 倍より離れてから数える（打った直後はまだサーバーの近くにある）。
    """
    off = 0 if server < 4 else 4
    step = frames(1, fps)
    slow = per_frame(SERVE_HELD_SPEED, fps) * step
    held = 0
    left = False
    for g in range(f + step, min(len(ball), f + frames(SERVE_HELD_WIN, fps))):
        if np.isnan(ball[g, 0]):
            continue
        if not left:
            sx, sy = players[g, server]
            left = bool(np.isnan(sx) or np.hypot(ball[g, 0] - sx, ball[g, 1] - sy) > 2 * REACH_PX)
            continue
        if np.isnan(ball[g - step, 0]) or np.hypot(*(ball[g] - ball[g - step])) >= slow:
            continue
        u, _v = court.to_court(float(ball[g, 0]), float(ball[g, 1]))
        if u * np.sign(own_u) <= SERVE_OWN_U:
            break  # ネットまで届いた（ネットにかかって手前に落ちるのは、サーブのミス）
        d = np.hypot(players[g, off : off + 4, 0] - ball[g, 0], players[g, off : off + 4, 1] - ball[g, 1])
        if (np.where(np.isnan(d), np.inf, d) <= REACH_PX).any():
            held += 1
    return held >= frames(SERVE_HELD, fps)


def _joined_flight_start(ball: np.ndarray, f: int, x: float, y: float, fps: float = BASE_FPS) -> int | None:
    """f から飛んでいくボールが (x, y) のサーバーから遠ざかる向きなら、その速さでさかのぼってサーバーの所にいたコマ。

    ボールは空気で遅くなるので、速さは飛び移ってすぐの短い区間で測る。さかのぼるのは SERVE_RUN_UP コマまで。
    """
    seg = ball[f : f + max(3, frames(SERVE_FLIGHT_WIN, fps) // 4)]
    ok = ~np.isnan(seg[:, 0])
    if ok.sum() < 3:
        return None
    t = np.nonzero(ok)[0].astype(np.float64)
    A = np.vstack([t, np.ones_like(t)]).T
    coef, *_ = np.linalg.lstsq(A, seg[ok].astype(np.float64), rcond=None)
    v = coef[0]
    w = ball[f].astype(np.float64) - (x, y)
    sv, sw = float(np.hypot(*v)), float(np.hypot(*w))
    if sv < per_frame(SERVE_FLIGHT_SPEED, fps) or sw < 1.0:
        return None
    if float(np.dot(v, w)) / (sv * sw) < np.cos(np.radians(SERVE_JOIN_ANGLE)):
        return None
    return f - min(int(round(sw / sv)), frames(SERVE_RUN_UP, fps))


def find_serve(
    players: np.ndarray,
    ball: np.ndarray,
    f0: int,
    f1: int,
    server: int | None = None,
    team: str | None = None,
    fps: float = BASE_FPS,
    trail: np.ndarray | None = None,
) -> int | None:
    """サーブ: サーバーの手元から、ボールがネットへ向かってまっすぐ飛んでいきはじめるフレーム。

    サーブ前にボールをつく・持つ動きでも速度は変わり、ボールが手に隠れたあいだ追跡がほかの所へ飛び移ることもあるので、
    手元を離れたあと、まっすぐ飛び続けて（_serve_flight）ネットへ近づいていく（_departs_to_net）ことを確かめる。
    server（サーブ時配置で分かったサーバーのスロット）があれば、その人の手元からのものだけを見る。
    打つ瞬間にエンドラインの内側へ踏み込むことがあるので、そのときは立ち位置を問わない。
    無ければ、コート外（エンドラインの後ろ）にいる一番近い人（team があればそのチームの人）から
    離れていくものを探す。
    trail（フレームごとの追ったボールのトレイルの色）が読める試合では、まず打ったあとトレイルを引いているものを探す
    （アバターの飾りへ飛び移った追跡はトレイルを引かない）。追跡が飾りに張り付いたままサーブが打たれ、途中から
    飛ぶボールへ移って来たときは、その飛び方からさかのぼって打ったコマを求める（_joined_flight_start）。
    """
    need_trail = trail is not None and bool(trail.any())
    win = frames(SERVE_FLIGHT_WIN, fps)
    # トレイルを引いているものを先に探し、見つからなければ（ネットに掛かったサーブなどトレイルが読めないこともある）
    # トレイルを問わずに探し直す
    for use_trail in (True, False) if need_trail else (False,):
        for f in range(f0, min(f1, len(ball))):
            if np.isnan(ball[f, 0]):
                continue
            # 飛び移って来たコマ（前のコマで見えていないか、遠くにいた）なら、トレイルを引いていれば少し離れていてもよい。
            # サーバーが分かっているときだけ（分からないと、近くの別の人を拾う）
            joined = use_trail and server is not None and (
                f == 0 or np.isnan(ball[f - 1, 0]) or float(np.hypot(*(ball[f] - ball[f - 1]))) > per_frame(BALL_GATE, fps)
            )
            reach = SERVE_JOIN_PX if joined else REACH_PX
            if server is not None:
                if np.isnan(players[f, server, 0]) or _reach(players, ball[f], f, server, fps) > reach:
                    continue
                slot = server
            else:
                slot, d = nearest_player(players, ball[f], f, team, fps)
                if slot is None or d > reach:
                    continue
            x, y = players[f, slot]
            if np.isnan(x):
                continue
            u, _v = court.to_court(x, y)
            # 打つ瞬間に踏み込むので、チームが分かっていれば少し内側まで許す。助走の前（SERVE_RUN_UP コマ前）に立っていた所でもよい
            if server is None:
                px, py = players[max(f0, f - frames(SERVE_RUN_UP, fps)), slot]
                stood = abs(court.to_court(px, py)[0]) if not np.isnan(px) else 0.0
                if max(abs(u), stood) < (SERVE_STEP_IN_U if team is not None else 17.0):
                    continue
            if use_trail and np.count_nonzero(trail[f + 1 : f + 1 + win]) < SERVE_TRAIL_FILL * win:
                continue
            if joined and _reach(players, ball[f], f, slot, fps) > REACH_PX:
                if _serve_flight(ball, f, fps) and _departs_to_net(ball, f, float(x), float(y), u, fps):
                    back = _joined_flight_start(ball, f, float(x), float(y), fps)
                    if back is not None:
                        return max(f0, back)
                continue
            if (
                _serve_flight(ball, f, fps)
                and _departs_to_net(ball, f, float(x), float(y), u, fps)
                and not _held_after_serve(players, ball, f, slot, u, fps)
            ):
                # 飛びはじめを見つけたのは打つ少し前のこともある（トスで手元にある数コマ）。手元にあった最後のコマに寄せる
                hit = f
                for g in range(f + 1, min(len(ball), f + frames(SERVE_RUN_UP, fps))):
                    if not np.isnan(ball[g, 0]) and _reach(players, ball[g], g, slot, fps) <= REACH_PX / 2:
                        hit = g
                # 飾りの位置によっては、持って運ぶボールが手元から REACH_PX / 2 より離れて見える。
                # 急に速くなる直前のコマが打ったコマ
                for g in range(f, min(len(ball) - 1, f + frames(SERVE_RUN_UP, fps))):
                    if np.isnan(ball[g, 0]) or np.isnan(ball[g + 1, 0]):
                        continue
                    if float(np.hypot(*(ball[g + 1] - ball[g]))) >= per_frame(SERVE_HIT_STEP, fps):
                        hit = max(hit, g)
                        break
                return hit
    return None


def _possession_kinds(n: int, crossed: bool, first: str = "receive") -> list[str]:
    """同じチームが続けて触った n 回の呼び名。crossed はその後ボールが相手へ渡ったか。
    first は 1 回目の呼び名（サーブを受けたらレシーブ、スパイクを受けたらディグ）。"""
    if n == 1:
        return [first]
    kinds = [first] + ["touch"] * (n - 1)
    kinds[-1] = "attack"
    if n >= 3:
        kinds[-2] = "toss"
    elif not crossed:
        kinds[-1] = "toss"
    return kinds


def _foot_u(players: np.ndarray, f: int, slot: int) -> float | None:
    """f での slot の人の足元円の u（ネットからのマス）。写っていなければ None。"""
    x, y = players[f, slot]
    return None if np.isnan(x) else court.to_court(float(x), float(y))[0]


def separate_repeats(
    players: np.ndarray, ball: np.ndarray, contacts: list[tuple], hints: list[dict], fps: float = BASE_FPS
) -> list[tuple]:
    """同じ人が続けて触ったことになっている 2 つの接触のうち、確かでないほうを近くにいた別の人に付け替える。

    同じ人は続けて触れない（ブロックのあとを除く）。2 人の足元円が重なるところで触れると、
    少しでも近いほうの人に寄ってしまうので、そうなった接触を直す。
    contacts は (フレーム, スロット|None, x, y) をフレーム順に並べたもの。hints はそれぞれの
    team（触れたと分かっているチーム、無ければ None）・reach（人に結びつける距離の上限）・
    fixed（サーブなど、付け替えないもの）。
    確かさは、付け替えられる別の人が、結びついた人よりどれだけ遠かったか（距離の差）で測る。
    差の小さいほうを、その別の人に付け替える。どちらにも付け替え先が無ければそのまま残す。
    """
    out = list(contacts)
    idx = [i for i, c in enumerate(out) if c[1] is not None]
    block_gap = frames(20, fps)

    def alternative(k: int) -> tuple[int | None, float]:
        """idx[k] の接触を付け替えられる人と、確かさ（距離の差）。付け替え先が無ければ (None, inf)。"""
        i = idx[k]
        h = hints[i]
        if h.get("fixed"):
            return None, np.inf
        f, own = out[i][0], out[i][1]
        dist = player_distances(players, ball[f], f, fps)
        ban = {own}  # 前後と同じ人にしたら、また続けて触ったことになる
        if k > 0:
            ban.add(out[idx[k - 1]][1])
        if k + 1 < len(idx):
            ban.add(out[idx[k + 1]][1])
        best, bd = None, float(h["reach"])
        for slot, d in enumerate(dist):
            if slot in ban or (h.get("team") and _team(slot) != h["team"]):
                continue
            if d <= bd:
                best, bd = slot, float(d)
        if best is None:
            return None, np.inf
        return best, bd - float(dist[own])

    for k in range(1, len(idx)):
        prev, cur = out[idx[k - 1]], out[idx[k]]
        if prev[1] != cur[1]:
            continue
        # ブロックのあとは、ブロックした人がもう一度触れる
        if k >= 2:
            before = out[idx[k - 2]]
            fu = _foot_u(players, prev[0], prev[1])
            at_net = abs(court.to_court(prev[2], prev[3])[0]) < BLOCK_NET_U or (fu is not None and abs(fu) < BLOCK_NET_U)
            if _team(before[1]) != _team(prev[1]) and prev[0] - before[0] < block_gap and at_net:
                continue
        (sp, mp), (sc, mc) = alternative(k - 1), alternative(k)
        if mp == np.inf and mc == np.inf:
            continue
        j, slot = (idx[k - 1], sp) if mp < mc else (idx[k], sc)
        out[j] = (out[j][0], slot, *out[j][2:])
    return out


def label_plays(contacts: list[tuple], fps: float = BASE_FPS) -> list[dict]:
    """人に結びついた接触の列に、サーブ/レシーブ/ディグ/トス/スパイク/ブロックの名前を付ける。

    相手のサーブを受けた 1 回目はレシーブ、相手のスパイク（ブロックに当たったものも）を受けた 1 回目はディグ。

    接触は (フレーム, スロット, ボールの x, ボールの y)。5 つ目に触れた人の足元円の u（ネットからのマス）が
    あれば、ブロックかどうかをボールの位置だけでなくその人の立ち位置でも見る（手はネットの向こうまで届く）。
    """
    merged = _merge_holds(contacts, lambda c: c[0], lambda c: c[1], fps)
    if not merged:
        return []
    plays = [{"frame": int(c[0]), "kind": "touch", "player": PLAYER_IDS[c[1]], "team": _team(c[1]), "x": c[2], "y": c[3]}
             for c in merged]
    at_net = []
    for c in merged:
        fu = c[4] if len(c) > 4 else None
        at_net.append(abs(court.to_court(c[2], c[3])[0]) < BLOCK_NET_U or (fu is not None and abs(fu) < BLOCK_NET_U))
    _name_plays(plays, at_net, fps)
    return plays


def _merge_holds(items: list, frame_of, who_of, fps: float = BASE_FPS) -> list:
    """同じ人が続けて触ったことにはならない（ボールを持つ・つく動き）。続いたものは最後の 1 回だけ残す。"""
    hold = frames(45, fps)
    merged: list = []
    for c in items:
        if merged and who_of(merged[-1]) == who_of(c) and frame_of(c) - frame_of(merged[-1]) < hold:
            merged[-1] = c
        else:
            merged.append(c)
    return merged


def _name_plays(plays: list[dict], at_net: list[bool], fps: float = BASE_FPS) -> None:
    """時刻順のプレーの列に、サーブ/レシーブ/ディグ/トス/スパイク/ブロックの名前を付ける（その場で書き換える）。

    at_net[i] は、i 番目の接触がネット際（ボールか触れた人の立ち位置がネットから BLOCK_NET_U マス以内）か。
    人が種類を決めたプレー（by_hand）の種類は変えない。
    """
    if not plays:
        return
    block_gap = frames(20, fps)

    def put(p: dict, kind: str) -> None:
        if not p.get("by_hand"):
            p["kind"] = kind

    put(plays[0], "serve")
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
            if (
                first["team"] != prev["team"]
                and prev["kind"] in ("attack", "serve")
                and at_net[g[0]]
                and first["frame"] - prev["frame"] < block_gap
                and prev["kind"] != "serve"
            ):
                put(first, "block")
                g = g[1:]
            crossed = gi + 1 < len(groups)
            # 直前がスパイクかブロックなら、受けるのはディグ。サーブやチャンスボールはレシーブ
            came = plays[g[0] - 1]["kind"] if g else None
            first_kind = "dig" if came in ("attack", "block") else "receive"
            for i, k in zip(g, _possession_kinds(len(g), crossed, first_kind)):
                put(plays[i], k)
        else:
            for i in g:
                put(plays[i], "touch")
        prev_last = groups[gi][-1]


def rename_plays(plays: list[dict], fps: float = BASE_FPS) -> list[dict]:
    """保存したプレーの列から、いくつかのプレーを外したあとに、名前を付け直した新しい列を返す。

    ブロックかどうかの立ち位置は残っていないので、前にブロックと付けたものと、ボールがネット際のものを
    ネット際とみなす。続けて同じ人になったところは、label_plays と同じく最後の 1 回だけ残す
    （人が決めたプレーは残す）。
    """
    ps = sorted((dict(p) for p in plays), key=lambda p: p.get("frame", 0))
    keep = []
    for p in ps:
        if (keep and keep[-1].get("player") == p.get("player") and not keep[-1].get("by_hand")
                and p.get("frame", 0) - keep[-1].get("frame", 0) < frames(45, fps)):
            keep[-1] = p
        else:
            keep.append(p)
    at_net = [p.get("kind") == "block" or abs(court.to_court(float(p["x"]), float(p["y"]))[0]) < BLOCK_NET_U
              for p in keep]
    _name_plays(keep, at_net, fps)
    return keep


def is_serve_miss(plays: list[dict], scorer: str | None) -> bool:
    """サーブ側が失点し、相手が一度もボールに触れていない（サーブが相手へ渡らなかった）か。"""
    if not plays or not scorer or plays[0]["kind"] != "serve":
        return False
    serving = plays[0]["team"]
    return scorer != serving and all(p["team"] == serving for p in plays)


def from_serving_team(contacts: list[tuple], serving: str) -> list[tuple]:
    """サーブが見つからなかったラリーの接触の列を、サーブ側のチームのサーブから始まるように切る。

    最初の接触をサーブにすると、前のラリーのあとでボールを渡し合った動き（レシーブ側の人のことも多い）や、
    サーブの前にボールをつく動きがサーブになる。サーブ側の最初の接触より前は捨て、そこから続くサーブ側の
    接触のうち最後（相手へ渡る直前）をサーブにする。サーブ側の接触が無ければそのまま返す。
    """
    i = next((k for k, c in enumerate(contacts) if _team(c[1]) == serving), None)
    if i is None:
        return contacts
    while i + 1 < len(contacts) and _team(contacts[i + 1][1]) == serving:
        i += 1
    return contacts[i:]


def classify_rally(
    players: np.ndarray,
    ball: np.ndarray,
    start: int,
    end: int,
    scorer: str | None,
    serve: int | None = None,
    server: int | None = None,
    fps: float = BASE_FPS,
    trail: np.ndarray | None = None,
    serving: str | None = None,
) -> tuple[list[dict], str, str | None]:
    """プレーの列と、結末（種類・選手）を返す。serve より前の動きはプレーにしない。

    serve と server があれば、serve のフレームの接触をサーバーのサーブにする。
    serve が無く serving（サーブ側のチーム）が分かっていれば、サーブ側の接触から始める（from_serving_team）。
    trail（フレームごとのトレイルの色）があれば、色が相手チームの色に変わったところも、
    そのチームの一番近い人の接触にする。
    """
    team_side = {
        t: _side_of_team(players, start, end, t) for t in ("blue", "red")
    }
    def after_serve(f: int) -> bool:
        if serve is not None and f < serve:
            return False
        return not (serve is not None and server is not None and f <= serve + frames(CONTACT_NMS, fps))

    touches = [(f, t) for f, t in trail_touches(trail, start, end, fps) if after_serve(f)]
    contacts = []  # (frame, slot|None, x, y)
    hints = []  # contacts と同じ並び。separate_repeats に渡す
    if serve is not None and server is not None:
        sx, sy = float(ball[serve, 0]), float(ball[serve, 1])
        if (np.isnan(sx) or _reach(players, ball[serve], serve, server, fps) > REACH_PX) and not np.isnan(
            players[serve, server, 0]
        ):
            # 追跡が飾りなどに張り付いていた間に打たれたサーブ（さかのぼって見つけたもの）は、サーバーの所で打ったことにする
            sx, sy = float(players[serve, server, 0]), float(players[serve, server, 1])
        contacts.append((serve, server, sx, sy))
        hints.append({"fixed": True})
    for f, _dv in contact_candidates(ball, start, end, fps, [f for f, _t in touches]):
        if not after_serve(f):
            continue
        slot, d = nearest_player(players, ball[f], f, fps=fps)
        after = _trail_team_after(trail, f, fps)
        if slot is not None and after is not None and _team(slot) != after:
            # 触れたあともトレイルが相手の色のままなら、その人は触れていない。トレイルの色のチームから選ぶ
            slot, d = nearest_player(players, ball[f], f, after, fps)
        bx, by = float(ball[f, 0]), float(ball[f, 1])
        contacts.append((f, slot if (slot is not None and d <= REACH_PX) else None, bx, by))
        hints.append({"team": after, "reach": REACH_PX})
    block_gap = frames(20, fps)
    for f, team in touches:
        # 色が変わったのは確かなので、手がネット越しに伸びる分だけ遠くまで見る
        slot, d = nearest_player(players, ball[f], f, team, fps)
        if slot is not None and d > 2 * REACH_PX:
            slot = None
        # 相手が触った直後なら、ネット際に立つ人（ブロッカー）を先に選ぶ。ボールはブロッカーの手を
        # 越えたところで色が変わって見えるので、後ろの人のほうが近いことがある
        rival = [c for c in contacts if c[1] is not None and _team(c[1]) != team and 0 < f - c[0] < block_gap]
        if rival:
            at_net = _net_player(players, ball[f], f, team, 2 * REACH_PX)
            if at_net is not None:
                slot = at_net
        contacts.append((f, slot, float(ball[f, 0]), float(ball[f, 1])))
        hints.append({"team": team, "reach": 2 * REACH_PX})
    order = sorted(range(len(contacts)), key=lambda i: contacts[i][0])
    contacts = separate_repeats(players, ball, [contacts[i] for i in order], [hints[i] for i in order], fps)
    contacts = [(*c, _foot_u(players, c[0], c[1]) if c[1] is not None else None) for c in contacts]

    known = [c for c in contacts if c[1] is not None]
    if serve is None and serving is not None:
        known = from_serving_team(known, serving)
    plays = label_plays(known, fps)

    if is_serve_miss(plays, scorer):
        # ネットを越えずに失点したサーブ。そのあと味方が触っても、ラリーはサーブミスで終わり
        return plays[:1], "miss", plays[0]["player"]

    landing = _landing(ball, plays[-1]["frame"] if plays else start, end, fps)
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
            # レシーブで返したボールで点が入ったら、相手のミスでも決まり手はレシーブ
            outcome = outcome_kind(sp["kind"])
            who = sp["player"]
        elif loser_plays:
            outcome, who = "miss", loser_plays[-1]["player"]
    return plays, outcome, who


def build_rallies(
    points: list[Point],
    sets: list[SetSpan],
    players: np.ndarray,
    ball: np.ndarray,
    formations: dict[int, Formation] | None = None,
    fps: float = BASE_FPS,
    trail: np.ndarray | None = None,
) -> list[dict]:
    """formations（得点フレーム → そのラリーのサーブ時配置）があれば、ワープ完了より後で、
    そのサーバーのサーブを探す。"""
    formations = formations or {}
    after_point = frames(30, fps)  # 得点のあと、次のサーブを探しはじめるまで
    before_serve = frames(45, fps)  # サーブの前に、ラリーのはじまりとして含める長さ
    no_serve = frames(120, fps)  # サーブが見つからないとき、得点からラリーのはじまりまで
    rallies = []
    prev_end_by_set: dict[int, int] = {}
    prev_scorer_by_set: dict[int, str] = {}  # サーブ側 = 直前のラリーで得点したチーム
    for p in points:
        set_start = sets[p.set_index].start
        prev = prev_end_by_set.get(p.set_index, set_start)
        if p.inferred:
            rallies.append({
                "id": uuid.uuid4().hex[:10], "set": p.set_index, "start": None, "end": None,
                "scorer": p.team, "outcome": "unknown", "outcome_player": None,
                "plays": [], "provisional": True, "inferred": True,
            })
            prev_scorer_by_set[p.set_index] = p.team
            continue
        end = p.frame
        search0 = prev + after_point
        form = formations.get(end)
        server = None
        serving = prev_scorer_by_set.get(p.set_index)
        if form is not None:
            server = form.server
            search0 = server_waiting_since(players, server, form.frame, search0)
        serve = find_serve(players, ball, search0, end, server, serving, fps, trail)
        if serve is not None and server is None:
            # 試合の最初のラリーはサーブ側も分からないので、サーブを見つけた人（一番近い人）をサーバーにする
            server, _d = nearest_player(players, ball[serve], serve, serving, fps)
        if serve is not None:
            start = max(prev + after_point, serve - before_serve)
        elif form is not None:
            start = search0
        else:
            start = prev + no_serve - before_serve
        start = min(max(start, prev + after_point), end - 1)
        if form is not None:
            serving = "blue" if form.serving == 0 else "red"
        plays, outcome, who = classify_rally(players, ball, start, end, p.team, serve, server, fps, trail, serving)
        rallies.append({
            "id": uuid.uuid4().hex[:10], "set": p.set_index, "start": int(start), "end": int(end),
            "scorer": p.team, "outcome": outcome, "outcome_player": who,
            "plays": plays, "provisional": True, "inferred": False,
        })
        prev_end_by_set[p.set_index] = end
        prev_scorer_by_set[p.set_index] = p.team
    return rallies


def analyze(detections_path, tracks_out, n_frames: int | None = None, fps: float = BASE_FPS) -> dict:
    """fps は映像の毎秒コマ数。しきい値の時間をこれに合わせる。"""
    d = np.load(detections_path)
    scores = d["scores"]
    n = n_frames or len(scores)
    points, sets = extract_points(scores, fps)
    spans = rally_spans(points, sets)
    players, _ = track_players(d["circles"], d["feats"], n, [s.start for s in sets], spans, fps)
    ball = track_ball(d["balls"], n, fps, players)
    np.savez_compressed(tracks_out, players=players, ball=ball)
    formations = {sp.end: f for sp in spans if (f := find_formation(players, sp, fps)) is not None}
    trail = ball_trail(d["balls"], ball)
    rallies = build_rallies(points, sets, players, ball, formations, fps, trail)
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


# ---------------------------------------------------------------- プレーごとのボール軌道（見直し用）

def play_segment(rally: dict, f: int) -> tuple[int, int, dict, dict | None] | None:
    """フレーム f が入っている「プレーから次のプレーまで」の区間。

    (始まりのフレーム, 終わりのフレーム, 始まりのプレー, 次のプレー) を返す。
    最後のプレーのあとはラリーの終わり（得点）までで、次のプレーは None。
    映像の場面がないラリー、ラリーの外、最初のプレーより前は None。
    """
    start, end = rally.get("start"), rally.get("end")
    if start is None or end is None or not (start <= f <= end):
        return None
    plays = sorted((p for p in rally.get("plays", []) if start <= p["frame"] <= end), key=lambda p: p["frame"])
    k = None
    for i, p in enumerate(plays):
        if p["frame"] <= f:
            k = i
    if k is None:
        return None
    nxt = plays[k + 1] if k + 1 < len(plays) else None
    return plays[k]["frame"], (nxt["frame"] if nxt else end), plays[k], nxt


def ball_path(ball: np.ndarray, f0: int, f1: int) -> list[list[tuple[float, float]]]:
    """f0〜f1（両端を含む）のボールの点。見えないフレームで線を切り、ひと続きごとに返す。"""
    out: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    for g in range(max(0, f0), min(len(ball) - 1, f1) + 1):
        xy = ball[g]
        if np.isnan(xy).any():
            if cur:
                out.append(cur)
            cur = []
            continue
        cur.append((float(xy[0]), float(xy[1])))
    if cur:
        out.append(cur)
    return out
