"""足元円の検出を、チームごと 4 人のプレイヤーIDに結びつける。

1. フレーム間の近さで短い軌跡（トラックレット）をつなぐ。ワープ（ローテーション）で切れる。
2. 同時に始まったトラックレットの組を、見た目（円の内側の色ヒストグラム）で
   その時点で空いている ID に割り当てる（ハンガリアン法）。ID ごとの見た目は移動平均で更新する。
3. ラリーごとのサーブ時配置で、ローテーションの規則に合うよう ID を付け直す（follow_rotation）。
   見た目だけではワープのたびに同じチームの人が入れ替わることがあるため。
   得点の流れ（だれがサーブし、だれが取ったか）から各ラリーで回ったかを決め、見た目は使わない。
   見た目を使うのは、得点の読み落としで流れが切れたところの継ぎ方と、サーブ時配置が読めないラリーだけ。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import permutations

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import court
from .timebase import BASE_FPS, frames, per_frame

# コマ数と 1 コマあたりの量は 30fps での値。使うところで timebase で映像の fps に直す
GATE_PX = 45.0  # 検出の揺れを含む余裕なので fps によらない
GATE_PER_MISS = 8.0  # 見えなかった 1 コマごとに広げる
MAX_MISS = 12
MIN_TRACKLET = 8
GROUP_WINDOW = 20  # このフレーム数以内に始まったトラックレットは同時に割り当てる
FILL_GAP = 8
OVERLAP_TOL = 15


@dataclass
class Tracklet:
    team: int
    frames: list[int] = field(default_factory=list)
    xy: list[tuple[float, float]] = field(default_factory=list)
    feat_sum: np.ndarray | None = None
    feat_n: int = 0
    pid: int | None = None
    feat_rows: list[np.ndarray | None] = field(default_factory=list)

    @property
    def start(self) -> int:
        return self.frames[0]

    @property
    def end(self) -> int:
        return self.frames[-1]

    def add(self, f: int, x: float, y: float, feat: np.ndarray) -> None:
        self.frames.append(f)
        self.xy.append((x, y))
        if feat.sum() > 0:
            self.feat_sum = feat.copy() if self.feat_sum is None else self.feat_sum + feat
            self.feat_n += 1
            self.feat_rows.append(feat)
        else:
            self.feat_rows.append(None)

    def split(self, f: int) -> "Tracklet | None":
        """f 以降を別のトラックレットに切り出して返す（ID はそのまま）。f をまたがないなら None。"""
        k = int(np.searchsorted(self.frames, f))
        if k == 0 or k >= len(self.frames):
            return None
        tail = Tracklet(self.team, pid=self.pid)
        head = Tracklet(self.team, pid=self.pid)
        for t, sl in ((head, slice(0, k)), (tail, slice(k, None))):
            t.frames = self.frames[sl]
            t.xy = self.xy[sl]
            t.feat_rows = self.feat_rows[sl]
            rows = [r for r in t.feat_rows if r is not None]
            t.feat_n = len(rows)
            t.feat_sum = np.sum(rows, axis=0) if rows else None
        self.frames, self.xy, self.feat_rows = head.frames, head.xy, head.feat_rows
        self.feat_sum, self.feat_n = head.feat_sum, head.feat_n
        return tail

    @property
    def feat(self) -> np.ndarray | None:
        if not self.feat_n:
            return None
        return self.feat_sum / self.feat_n


def build_tracklets(
    circles: np.ndarray, feats: np.ndarray, team: int, n_frames: int, fps: float = BASE_FPS
) -> list[Tracklet]:
    max_miss = frames(MAX_MISS, fps)
    per_miss = per_frame(GATE_PER_MISS, fps)
    sel = circles[:, 1] == team
    c = circles[sel]
    fe = feats[sel]
    order = np.argsort(c[:, 0], kind="stable")
    c, fe = c[order], fe[order]
    det_frames = c[:, 0].astype(int)
    bounds = np.searchsorted(det_frames, np.arange(n_frames + 1))
    active: list[Tracklet] = []
    done: list[Tracklet] = []
    for f in range(n_frames):
        a, b = bounds[f], bounds[f + 1]
        dets = c[a:b]
        dfe = fe[a:b]
        # 古いトラックを閉じる
        still = []
        for t in active:
            (done if f - t.end > max_miss else still).append(t)
        active = still
        if len(dets) == 0:
            continue
        if active:
            cost = np.full((len(active), len(dets)), 1e6)
            for i, t in enumerate(active):
                lx, ly = t.xy[-1]
                gate = GATE_PX + per_miss * (f - t.end - 1)
                d = np.hypot(dets[:, 2] - lx, dets[:, 3] - ly)
                cost[i] = np.where(d <= gate, d, 1e6)
            ri, ci = linear_sum_assignment(cost)
            used = set()
            for i, j in zip(ri, ci):
                if cost[i, j] < 1e6:
                    active[i].add(f, float(dets[j, 2]), float(dets[j, 3]), dfe[j])
                    used.add(j)
            new = [j for j in range(len(dets)) if j not in used]
        else:
            new = list(range(len(dets)))
        for j in new:
            t = Tracklet(team)
            t.add(f, float(dets[j, 2]), float(dets[j, 3]), dfe[j])
            active.append(t)
    done.extend(active)
    return sorted([t for t in done if len(t.frames) >= frames(MIN_TRACKLET, fps)], key=lambda t: t.start)


def _hellinger(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None:
        return 0.5
    return float(np.sqrt(max(0.0, 1.0 - np.sqrt(a * b).sum())))


def assign_ids(tracklets: list[Tracklet], n_ids: int = 4, fps: float = BASE_FPS) -> None:
    window = frames(GROUP_WINDOW, fps)
    tol = frames(OVERLAP_TOL, fps)
    short = frames(30, fps)
    full = frames(300, fps)
    protos: list[np.ndarray | None] = [None] * n_ids
    holder_end = [-(10**9)] * n_ids  # その ID を持つトラックレットの終わり
    i = 0
    n = len(tracklets)
    while i < n:
        group = [tracklets[i]]
        j = i + 1
        while j < n and tracklets[j].start - tracklets[i].start <= window:
            group.append(tracklets[j])
            j += 1
        free = list(range(n_ids))
        cost = np.zeros((len(group), n_ids))
        for a, t in enumerate(group):
            for k in free:
                c = _hellinger(t.feat, protos[k])
                # まだ別のトラックレットが持っている ID は、ワープで重なる数フレームだけ許す
                overlap = holder_end[k] - t.start
                if overlap > tol:
                    c += 10.0 + overlap / 1000.0
                cost[a, k] = c
        # 長いトラックレットを優先して 4 つまで割り当てる
        if len(group) > n_ids:
            keep = sorted(range(len(group)), key=lambda a: -len(group[a].frames))[:n_ids]
        else:
            keep = list(range(len(group)))
        ri, ci = linear_sum_assignment(cost[keep])
        assigned = set()
        for a0, k in zip(ri, ci):
            a = keep[a0]
            t = group[a]
            if cost[a, k] >= 10.0 and len(t.frames) < short:
                continue  # 重なりの短い重複はプレイヤーにしない
            t.pid = int(k)
            assigned.add(a)
            holder_end[k] = max(holder_end[k], t.end)
            f = t.feat
            if f is not None:
                w = min(0.5, len(t.frames) / full)
                protos[k] = f.copy() if protos[k] is None else (1 - w) * protos[k] + w * f
        # 余ったトラックレット（5 人目以上）は ID なし
        i = j


def _groups(tracklets: list[Tracklet], fps: float = BASE_FPS) -> list[list[Tracklet]]:
    window = frames(GROUP_WINDOW, fps)
    out = []
    i, n = 0, len(tracklets)
    while i < n:
        g = [tracklets[i]]
        j = i + 1
        while j < n and tracklets[j].start - tracklets[i].start <= window:
            g.append(tracklets[j])
            j += 1
        out.append(g)
        i = j
    return out


def refine_ids(tracklets: list[Tracklet], n_ids: int = 4, iterations: int = 6, fps: float = BASE_FPS) -> None:
    """順に割り当てた結果から ID ごとの見た目を全体平均で作り直し、各組を割り当て直す（ずれの累積を防ぐ）。"""
    groups = _groups(tracklets, fps)
    tol = frames(OVERLAP_TOL, fps)
    short = frames(30, fps)
    for _ in range(iterations):
        protos = []
        for k in range(n_ids):
            fs = [(t.feat, len(t.frames)) for t in tracklets if t.pid == k and t.feat is not None]
            if not fs:
                protos.append(None)
                continue
            w = np.array([n for _, n in fs], np.float32)
            protos.append((np.stack([f for f, _ in fs]) * w[:, None]).sum(0) / w.sum())
        changed = 0
        for g in groups:
            members = set(id(t) for t in g)
            cost = np.zeros((len(g), n_ids))
            for a, t in enumerate(g):
                for k in range(n_ids):
                    c = _hellinger(t.feat, protos[k])
                    # 組の外で同じ ID を持つトラックレットと重なるなら避ける
                    for o in tracklets:
                        if o.pid == k and id(o) not in members and o.start < t.end - tol and o.end > t.start + tol:
                            c += 10.0
                            break
                    cost[a, k] = c
            keep = sorted(range(len(g)), key=lambda a: -len(g[a].frames))[:n_ids]
            ri, ci = linear_sum_assignment(cost[keep])
            new = {keep[a]: int(k) for a, k in zip(ri, ci)}
            for a, t in enumerate(g):
                pid = new.get(a)
                if pid is not None and cost[a, pid] >= 10.0 and len(t.frames) < short:
                    pid = None
                if pid != t.pid:
                    changed += 1
                    t.pid = pid
        if not changed:
            break


def player_positions(tracklets_by_team: list[list[Tracklet]], n_frames: int, fps: float = BASE_FPS) -> np.ndarray:
    """(n_frames, 8, 2)。並びは blue-1..4, red-1..4。無いところは NaN。"""
    fill = frames(FILL_GAP, fps)
    out = np.full((n_frames, 8, 2), np.nan, np.float32)
    for team, tracklets in enumerate(tracklets_by_team):
        for t in tracklets:
            if t.pid is None:
                continue
            slot = team * 4 + t.pid
            fr = np.array(t.frames)
            xy = np.array(t.xy, np.float32)
            out[fr, slot] = xy
            # 短い欠けは補間
            gaps = np.nonzero(np.diff(fr) > 1)[0]
            for g in gaps:
                f0, f1 = fr[g], fr[g + 1]
                if f1 - f0 <= fill:
                    for f in range(f0 + 1, f1):
                        w = (f - f0) / (f1 - f0)
                        out[f, slot] = (1 - w) * xy[g] + w * xy[g + 1]
    return out


# ---------------------------------------------------------------- ローテーション

FORMATION_HOLD = 20  # サーブ時配置がこのフレーム数続いたらワープ完了とみなす
# 片面の 4 区画を見下ろし画像の向きで時計回りに並べた (上下, 左右)。0=上 1=下、0=画像の左 1=右
QUADRANT_CYCLE = [(0, 0), (0, 1), (1, 1), (1, 0)]
# サーバーが受け持つ区画（チームから見て後衛の右）。左半面は画像の左下、右半面は右上
SERVER_QUADRANT = {"left": QUADRANT_CYCLE.index((1, 0)), "right": QUADRANT_CYCLE.index((0, 1))}


@dataclass
class RallySpan:
    """得点から得点までの 1 ラリー分。serving と scorer は 0=blue 1=red、分からなければ None。"""

    start: int  # 直前の得点フレームの次
    end: int  # このラリーの得点フレーム
    serving: int | None
    follows: bool  # 直前のラリーから得点の流れが切れずに続いているか（同じセットで、読み落とした得点が無い）
    scorer: int | None = None  # このラリーで得点した側
    between: tuple[int, ...] = ()  # 直前のラリーとのあいだに補った得点（映像の無いラリー）の得点側。順に
    same_set: bool | None = None  # 直前のラリーと同じセットか。None は follows と同じ
    gap: bool = False  # 読み落とした得点がこの区間にある（映像に何本ものラリーが入っている）

    @property
    def merged(self) -> bool:
        """映像の区間に、このラリーのほかにも（補った・読み落とした）ラリーが入っているか。"""
        return self.gap or bool(self.between)

    @property
    def in_same_set(self) -> bool:
        return self.follows if self.same_set is None else self.same_set


def _team_formation(xy: np.ndarray, serving: bool) -> tuple[dict[int, int], int | None] | None:
    """1 チーム 4 人の位置から、(ID → 受け持ちの区画（QUADRANT_CYCLE の添字）, サーバーの ID)。
    サーブ時配置でなければ None。

    レシーブ側は 4 人とも別々の区画にいる。サーブ側は 3 人が別々の区画にいて、
    サーバーはちょうど 1 人、エンドラインの後ろにいてチームから見て後衛の右（SERVER_QUADRANT）を受け持つ。
    サイドラインからはみ出しただけの人はサーバーにしない（ラリー終わりの立ち位置と取り違えるため）。
    足元円が写っていない人が 1 人までなら、その人は残った区画を受け持つとする。
    """
    present = [k for k in range(len(xy)) if not np.isnan(xy[k, 0])]
    if len(present) < len(xy) - 1:
        return None
    uv = {k: court.to_court(float(xy[k, 0]), float(xy[k, 1])) for k in present}
    left = float(np.median([u for u, _ in uv.values()])) < 0
    homes: dict[int, int] = {}
    server = None
    for k, (u, v) in uv.items():
        if (u < 0) == left and abs(u) < 18 and 0 <= v < 18:
            col = 0 if u < (-9 if left else 9) else 1
            homes[k] = QUADRANT_CYCLE.index((0 if v < 9 else 1, col))
        elif serving and server is None and (u < 0) == left and abs(u) >= 18 and -2 <= v < 20:
            server = k
        else:
            return None
    if serving:
        if server is None:
            return None
        homes[server] = SERVER_QUADRANT["left" if left else "right"]
    if len(set(homes.values())) != len(homes):
        return None
    for k in range(len(xy)):
        if k not in homes:
            homes[k] = ({0, 1, 2, 3} - set(homes.values())).pop()
    return homes, server


@dataclass
class Formation:
    """ラリーのワープ完了時のサーブ時配置。"""

    frame: int  # ワープ完了（サーブ側がこの並びになった最初のフレーム）
    serving: int  # 0=blue 1=red
    homes: list[dict[int, int] | None]  # チームごとの ID → 区画。レシーブ側が読めなければ None
    server: int  # サーバーのスロット（blue-1..4, red-1..4 の 0..7）


def _longest_run(keys: list) -> tuple[int, int, object] | None:
    """同じ値（None 以外）が続くいちばん長い区間の (開始, 長さ, 値)。"""
    best = None
    i = 0
    while i < len(keys):
        if keys[i] is None:
            i += 1
            continue
        j = i
        while j + 1 < len(keys) and keys[j + 1] == keys[i]:
            j += 1
        if best is None or j - i + 1 > best[1]:
            best = (i, j - i + 1, keys[i])
        i = j + 1
    return best


WARP_JUMP_MAS = 3.0  # 足元円が直前の位置からこれより大きく飛んだらワープとみなす
WARP_PLAYERS = 3  # WARP_WINDOW フレームのうちにこれだけの人が飛んだらワープ
WARP_WINDOW = 10


def find_warp(players: np.ndarray, span: RallySpan, fps: float = BASE_FPS) -> int | None:
    """得点のあとのワープ（何人もの足元円が同時に大きく飛ぶ）の最初のフレーム。見つからなければ None。"""
    lost = frames(15, fps)
    window = frames(WARP_WINDOW, fps)
    last: list[tuple[int, float, float] | None] = [None] * players.shape[1]
    recent: list[int] = []
    for f in range(span.start, span.end):
        for k in range(players.shape[1]):
            x, y = players[f, k]
            if np.isnan(x):
                continue
            prev = last[k]
            if prev is not None and f - prev[0] <= lost:
                if np.hypot(x - prev[1], y - prev[2]) / court.MAS_X > WARP_JUMP_MAS:
                    recent.append(f)
            last[k] = (f, float(x), float(y))
        recent = [g for g in recent if f - g < window]
        if len(recent) >= WARP_PLAYERS:
            return recent[0]
    return None


def _most_common(items: list):
    vals, counts = [], []
    for it in items:
        if it in vals:
            counts[vals.index(it)] += 1
        else:
            vals.append(it)
            counts.append(1)
    return vals[int(np.argmax(counts))]


# ワープの着地点（マス）。片面の 4 区画の中ほどと、サーバーの位置。ワープ先は毎回同じ
LANDING_U = (5.0, 12.0)  # ネットからの距離
LANDING_V = (5.0, 13.0)  # 上端からの距離
SERVER_LANDING = {"left": (-19.0, 13.0), "right": (19.0, 5.0)}
LANDING_TOL_MAS = 2.0
LANDING_WINDOW = 30  # ワープからこのフレーム数のうちに着地した並びを探す
LANDING_HOLD = 4  # 着地点にこのフレーム数そろっていれば採る


def _landed(xy: np.ndarray) -> bool:
    """写っている人が全員、ワープの着地点のどれかの近くにいるか。"""
    uv = [court.to_court(float(x), float(y)) for x, y in xy if not np.isnan(x)]
    if not uv:
        return False
    left = float(np.median([u for u, _ in uv])) < 0
    sign = -1.0 if left else 1.0
    spots = [(sign * su, sv) for su in LANDING_U for sv in LANDING_V]
    spots.append(SERVER_LANDING["left" if left else "right"])
    return all(min(np.hypot(u - a, v - b) for a, b in spots) <= LANDING_TOL_MAS for u, v in uv)


def _team_keys(players: np.ndarray, frames: range, team: int, serving: bool, landed: bool) -> list:
    """フレームごとの、そのチームのサーブ時配置の並び（区画, サーバー）。配置でなければ None。"""
    keys = []
    for f in frames:
        xy = players[f, team * 4 : team * 4 + 4]
        got = _team_formation(xy, serving)
        if got is None or (landed and not _landed(xy)):
            keys.append(None)
        else:
            keys.append((tuple(sorted(got[0].items())), got[1]))
    return keys


def _landing_formation(players: np.ndarray, span: RallySpan, warp: int, fps: float = BASE_FPS) -> Formation | None:
    """ワープ直後、全員が着地点にそろった並び。着地のあと区画の外へ歩いて出ても、この並びは崩れない。"""
    window = frames(LANDING_WINDOW, fps)
    hold = frames(LANDING_HOLD, fps)
    near = range(warp, min(warp + window, span.end))
    best = None
    for sv in [span.serving] if span.serving is not None else [0, 1]:
        run = _longest_run(_team_keys(players, near, sv, True, True))
        if run is not None and run[1] >= hold and (best is None or run[1] > best[1][1]):
            best = (sv, run)
    if best is None:
        return None
    sv, (i0, _length, (serve_homes, server)) = best
    rv = 1 - sv
    run = _longest_run(_team_keys(players, near, rv, False, True))
    if run is None or run[1] < hold:
        # 着地点で読めなければ、サーブを待つあいだのいちばん長く続いた並び
        run = _longest_run(_team_keys(players, range(warp, min(warp + 3 * window, span.end)), rv, False, False))
        if run is not None and run[1] < frames(FORMATION_HOLD, fps) // 2:
            run = None
    homes: list[dict[int, int] | None] = [None, None]
    homes[sv] = dict(serve_homes)
    homes[rv] = dict(run[2][0]) if run is not None else None
    return Formation(warp + i0, sv, homes, sv * 4 + server)


def find_formation(players: np.ndarray, span: RallySpan, fps: float = BASE_FPS) -> Formation | None:
    """ラリーのサーブ時配置。

    ワープが見つかれば、ワープ直後に全員が着地点にそろった並びを使う（_landing_formation）。
    着地の直後に区画の境目をまたいで歩き、サーブ待ちのあいだ区画がそろわない人がいても読めるため。

    着地で読めないとき（ワープが見つからないセットの最初など）は、ワープより後で、サーブ側が
    サーブ時配置のまま同じサーバーで FORMATION_HOLD 以上続いたうち、いちばん長いものを使う
    （ワープ前のラリー終わりの立ち位置や、サーブ後の動きと取り違えないため）。
    区画の境目に立つ人は区画が入れ替わって見えるので、区画はそのあいだで最も多かった並びにする。
    レシーブ側はワープ後すぐ動き出すことがあるので、サーブ側の並びの時間帯で、いちばん長く続いた並びを読む。
    """
    hold = frames(FORMATION_HOLD, fps)
    warp = find_warp(players, span, fps)
    if warp is not None:
        landed = _landing_formation(players, span, warp, fps)
        if landed is not None:
            return landed
    f0 = span.start if warp is None else warp
    best = None
    for sv in [span.serving] if span.serving is not None else [0, 1]:
        got = [_team_formation(players[f, sv * 4 : sv * 4 + 4], True) for f in range(f0, span.end)]
        run = _longest_run([None if g is None else g[1] for g in got])
        if run is not None and run[1] >= hold and (best is None or run[1] > best[1][1]):
            best = (sv, run, got)
    if best is None:
        return None
    sv, (i0, length, server), got = best
    serve_homes = _most_common([tuple(sorted(g[0].items())) for g in got[i0 : i0 + length]])
    rv = 1 - sv
    keys = []
    for f in range(f0 + max(0, i0 - hold), f0 + i0 + length):
        g = _team_formation(players[f, rv * 4 : rv * 4 + 4], False)
        keys.append(None if g is None else tuple(sorted(g[0].items())))
    run = _longest_run(keys)
    recv_homes = dict(run[2]) if run is not None and run[1] >= hold // 2 else None
    homes: list[dict[int, int] | None] = [None, None]
    homes[sv] = dict(serve_homes)
    homes[rv] = recv_homes
    return Formation(f0 + i0, sv, homes, sv * 4 + server)


ROTATE_STEP = 1  # サーブ権を取ったチームが回る向き（QUADRANT_CYCLE で +1 = 見下ろしで時計回り）。VRChat では毎回同じ


def side_outs(prev_serving: int | None, scorers: list[int]) -> list[int | None]:
    """前のラリーのサーブ側と、そこから順に入った得点の得点側から、チームごとに回った回数。

    レシーブ側が得点したらサーブ権が移り、そのチームが一つ回る。サーブ側が得点したら、どちらも回らない。
    最初のサーブ側が分からないと、最初の得点側が回ったかが分からないので、そのチームは None。
    """
    out: list[int | None] = [0, 0]
    cur = prev_serving
    for w in scorers:
        if cur is None:
            out[w] = None
        elif w != cur and out[w] is not None:
            out[w] += 1
        cur = w
    return out


def _rotate(ref: dict[int, int], steps: int) -> dict[int, int]:
    return {j: (q + steps * ROTATE_STEP) % 4 for j, q in ref.items()}


def _rotations_before(spans: list[RallySpan], servings: list[int | None], i: int, team: int) -> int | None:
    """ラリー i-1 からラリー i までに、そのチームが回った回数。分からなければ None。"""
    span = spans[i]
    if not span.follows:
        return None
    won = spans[i - 1].scorer
    if won is None and not span.between:
        won = span.serving  # 前のラリーの得点側が次のサーブ側
    return None if won is None else side_outs(servings[i - 1], [won, *span.between])[team]


def _chain(
    spans: list[RallySpan],
    formations: list["Formation | None"],
    servings: list[int | None],
    team: int,
    feats: list[dict[int, np.ndarray | None]],
    protos: list[np.ndarray | None] | None,
) -> tuple[list[dict[int, int] | None], list[dict[int, int] | None]]:
    """ラリーごとの、見た目の ID → 正しい ID（サーブ時配置が読めないラリーは None）と、
    規則から予想した正しい ID → 区画（分からなければ None）。

    正しい ID は、得点の流れからローテーションの規則で決めた「サーブ時に受け持つ区画」で付ける。
    前のラリーの区画から、サーブ権を取ったチームだけ一つ回し、ワープ完了時の区画と突き合わせる。
    得点の読み落としで流れが切れたら、回った回数が分からないので 4 通りの回り方から、
    セットが替わったら（並びが変わり得るので）24 通りの並びから、見た目がいちばん近いものを選ぶ。
    protos が無い 1 回目は、最初のラリーの見た目の ID を起点にし、それまでの見た目で選ぶ。
    """
    running: list[np.ndarray | None] = [None] * 4 if protos is None else list(protos)
    out: list[dict[int, int] | None] = []
    preds: list[dict[int, int] | None] = []
    ref: dict[int, int] | None = None  # 正しい ID → 区画（いまのラリーで予想される並び）
    unknown: str | None = "any"  # ref との関係が分からない度合い。None / "cyclic"（回った数だけ不明） / "any"
    for i, span in enumerate(spans):
        if i > 0:
            if not span.follows:
                unknown = "cyclic" if span.in_same_set and ref is not None and unknown != "any" else "any"
            else:
                rot = _rotations_before(spans, servings, i, team)
                if rot is None:
                    if unknown is None:
                        unknown = "cyclic"
                elif ref is not None:
                    ref = _rotate(ref, rot)
        found = formations[i]
        homes = None if found is None else found.homes[team]
        if homes is None or span.merged:
            # 補った得点や読み落とした得点のラリーも映像に含むと、読めた配置がどのラリーのものか分からない
            out.append(None)
            preds.append(dict(ref) if ref is not None and unknown is None and not span.merged else None)
            continue
        if ref is None or unknown == "any":
            if protos is None and not any(p is not None for p in running):
                cands = [{k: q for k, q in homes.items()}]  # 見た目の ID を起点にする
            else:
                cands = [{perm[k]: q for k, q in homes.items()} for perm in permutations(range(4))]
        elif unknown == "cyclic":
            cands = [_rotate(ref, c) for c in range(4)]
        else:
            cands = [ref]
        best = None
        for target in cands:
            by_home = {q: j for j, q in target.items()}
            m = {k: by_home[q] for k, q in homes.items()}
            cost = sum(_hellinger(feats[i][k], running[j]) for k, j in m.items())
            if best is None or cost < best[0] - 1e-9:
                best = (cost, m, target)
        _, mapping, target = best
        out.append(mapping)
        preds.append(dict(target))
        ref, unknown = dict(target), None
        if protos is None:
            for k, j in mapping.items():
                f = feats[i][k]
                if f is not None:
                    running[j] = f if running[j] is None else 0.7 * running[j] + 0.3 * f
    # 流れの最初のほうで配置が読めなかったラリーは、後ろのラリーから規則を逆にたどって予想する
    for i in range(len(spans) - 2, -1, -1):
        if preds[i] is None and preds[i + 1] is not None and not spans[i].merged:
            rot = _rotations_before(spans, servings, i + 1, team)
            if rot is not None:
                preds[i] = _rotate(preds[i + 1], -rot)
    return out, preds


def _protos(maps: list[dict[int, int] | None], feats: list[dict[int, np.ndarray | None]],
            weights: list[dict[int, int]]) -> list[np.ndarray | None]:
    """正しい ID ごとの見た目を、配置で ID を決めたラリー全体の重み付き平均で作る。"""
    acc: list[list[tuple[np.ndarray, int]]] = [[] for _ in range(4)]
    for m, fs, ws in zip(maps, feats, weights):
        if m is None:
            continue
        for k, j in m.items():
            if fs[k] is not None:
                acc[j].append((fs[k], ws[k]))
    out: list[np.ndarray | None] = []
    for rows in acc:
        if not rows:
            out.append(None)
            continue
        w = np.array([n for _, n in rows], np.float32)
        out.append((np.stack([f for f, _ in rows]) * w[:, None]).sum(0) / w.sum())
    return out


def follow_rotation(
    by_team: list[list[Tracklet]], spans: list[RallySpan], n_frames: int, fps: float = BASE_FPS
) -> None:
    """ローテーションの規則に合うよう、ラリーごとに ID を並べ替える（by_team をその場で書き換える）。

    チームはサーブ権を取ったときだけ一つ回り（向きは毎回同じ）、それ以外は前のラリーと同じ区画に同じ人が戻る
    （得点したサーブ側も、失点したレシーブ側も回らない）。回ったかは得点の流れ（スコアの読み）だけで決め、
    ワープ完了時の区画から、予想した区画にいる人の ID を付ける（_chain）。見た目（色）では決めない。
    補った得点（映像の無いラリー）も得点側が分かっているので、その分も回す。
    サーブ時配置が読めないラリーは、配置で ID を決めたラリー全体から作った見た目に近い ID を付ける。
    """
    for team, tracklets in enumerate(by_team):
        for span in spans:
            for t in list(tracklets):
                tail = t.split(span.start)
                if tail is not None:
                    tracklets.append(tail)
        tracklets.sort(key=lambda t: t.start)
    players = player_positions(by_team, n_frames, fps)
    formations = [find_formation(players, span, fps) for span in spans]
    servings = [f.serving if f is not None else span.serving for span, f in zip(spans, formations)]

    for team, tracklets in enumerate(by_team):
        members = [[t for t in tracklets if span.start <= t.start <= span.end and t.pid is not None] for span in spans]
        feats = [{k: _mean_feat([t for t in mem if t.pid == k]) for k in range(4)} for mem in members]
        weights = [{k: sum(len(t.frames) for t in mem if t.pid == k) for k in range(4)} for mem in members]
        maps, preds = _chain(spans, formations, servings, team, feats, None)
        protos = _protos(maps, feats, weights)
        if any(p is not None for p in protos):
            maps, preds = _chain(spans, formations, servings, team, feats, protos)
            protos = _protos(maps, feats, weights)
        # ID の番号そのものは、配置で決めた最初のラリーの見た目の番号に合わせる（これまでの解析と同じ起点）
        first = next((m for m in maps if m is not None), None)
        relabel = {j: k for k, j in first.items()} if first is not None else {k: k for k in range(4)}
        for i, mapping in enumerate(maps):
            if mapping is None and preds[i] is not None:
                mapping = _map_by_position(players, spans[i], formations[i], servings[i], team, preds[i], fps)
            if mapping is None and any(p is not None for p in protos):
                cost = np.array([[_hellinger(feats[i][k], protos[j]) for j in range(4)] for k in range(4)])
                ri, ci = linear_sum_assignment(cost)
                mapping = {int(k): int(j) for k, j in zip(ri, ci)}
            if mapping is None:
                continue
            for t in members[i]:
                t.pid = relabel[mapping[t.pid]]


WARP_MAX_DELAY = 180  # 得点からワープまで（実録画ではいつも 3.5 秒ほど）。これより遅いワープは次のラリーのもの
POSITION_WINDOW = 300  # 区画と突き合わせる位置を見るフレーム数（10 秒。サーブを待つあいだを含める）
POSITION_MARGIN_MAS = 2.0  # 位置で決めるときの、次に良い並びとの距離の合計の差（マス）


def _zone_center(team_left: bool, q: int) -> tuple[float, float]:
    row, col = QUADRANT_CYCLE[q]
    v = 4.5 if row == 0 else 13.5
    u = (13.5 if col == 0 else 4.5) if team_left else (4.5 if col == 0 else 13.5)
    return (-u if team_left else u), v


def _map_by_position(
    players: np.ndarray, span: RallySpan, found: "Formation | None", serving: int | None, team: int,
    pred: dict[int, int], fps: float = BASE_FPS,
) -> dict[int, int] | None:
    """サーブ時配置が読めないラリーで、予想した区画（pred: 正しい ID → 区画）にいちばん近い人を当てる。

    相手チームの配置が読めたフレーム（無ければワープ直後）から 10 秒のあいだ、
    区画の中心（サーバーはサーブ位置）との平均の距離が合計でいちばん小さい並びを選ぶ。
    次に良い並びと大差がなければ、位置では決めない（None）。
    """
    if found is not None:
        f0 = found.frame
    else:
        warp = find_warp(players, span, fps)
        if warp is None or warp - span.start > frames(WARP_MAX_DELAY, fps):
            return None  # 得点から遅すぎるワープは、次のラリーのもの（得点フレームの読み遅れ）
        f0 = warp + frames(LANDING_WINDOW, fps) // 2
    f1 = min(f0 + frames(POSITION_WINDOW, fps), span.end)
    if f1 <= f0:
        return None
    xy = players[f0:f1, team * 4 : team * 4 + 4]
    tracks: dict[int, np.ndarray] = {}
    for k in range(4):
        seen = xy[:, k][~np.isnan(xy[:, k, 0])]
        if len(seen):
            tracks[k] = np.array([court.to_court(float(x), float(y)) for x, y in seen])
    if len(tracks) < 3:
        return None
    left = float(np.median([t[:, 0].mean() for t in tracks.values()])) < 0
    side = "left" if left else "right"
    centers = {}
    for j, q in pred.items():
        if serving == team and q == SERVER_QUADRANT[side]:
            centers[j] = SERVER_LANDING[side]
        else:
            centers[j] = _zone_center(left, q)
    # 人ごと・区画ごとの、そのあいだの平均の距離（立ち位置を少しずつ動いても、区画の外へ出ていても比べられる）
    dist = {(k, j): float(np.hypot(t[:, 0] - centers[j][0], t[:, 1] - centers[j][1]).mean())
            for k, t in tracks.items() for j in centers}
    ranked = sorted((sum(dist[k, perm[k]] for k in tracks), perm) for perm in permutations(range(4)))
    if ranked[1][0] - ranked[0][0] < POSITION_MARGIN_MAS:
        return None
    return {k: j for k, j in enumerate(ranked[0][1])}


def _mean_feat(tracklets: list[Tracklet]) -> np.ndarray | None:
    n = sum(t.feat_n for t in tracklets)
    if not n:
        return None
    return sum(t.feat_sum for t in tracklets if t.feat_sum is not None) / n


def rally_spans(points: list, sets: list) -> list[RallySpan]:
    """points（points.Point の列）からラリーの区間とサーブ側を作る。補った得点のラリーは映像が無いので含めず、
    次のラリーの between に得点側だけ残す。

    得点直後のスコアが、直前の得点（補ったものも）から得点側に 1 足したものでなければ、そのあいだに
    読み落とした得点があるので、得点の流れは切れている（follows=False、サーブ側も分からない）。
    """
    spans = []
    prev = None  # 直前の得点（補ったものも）
    last_set = None  # 直前のラリー（映像のあるもの）のセット
    between: list[int] = []
    gap = False
    for p in points:
        team = 0 if p.team == "blue" else 1
        same_set = prev is not None and prev.set_index == p.set_index
        base = tuple(prev.score) if same_set else (0, 0)
        if tuple(p.score) != (base[0] + (team == 0), base[1] + (team == 1)):
            gap = True
        if p.inferred:
            between.append(team)
            prev = p
            continue
        start = (prev.frame + 1) if same_set else sets[p.set_index].start
        serving = (0 if prev.team == "blue" else 1) if same_set and not gap else None
        after = last_set == p.set_index
        spans.append(RallySpan(start, p.frame, serving, after and not gap, team, tuple(between), after, gap))
        prev, last_set = p, p.set_index
        between, gap = [], False
    return spans


def track_players(
    circles: np.ndarray,
    feats: np.ndarray,
    n_frames: int,
    set_starts: list[int] | None = None,
    spans: list[RallySpan] | None = None,
    fps: float = BASE_FPS,
) -> tuple[np.ndarray, list[list[Tracklet]]]:
    """set_starts で区切ったセットごとに ID を割り当てる（セット間で選手が替わってもよい）。

    spans（ラリーの区間）があれば、ローテーションの規則で ID を付け直す。
    """
    bounds = sorted(set([0] + list(set_starts or []))) + [n_frames]
    by_team = []
    for team in (0, 1):
        tl = build_tracklets(circles, feats, team, n_frames, fps)
        for s0, s1 in zip(bounds[:-1], bounds[1:]):
            part = [t for t in tl if s0 <= t.start < s1]
            assign_ids(part, fps=fps)
            refine_ids(part, fps=fps)
        by_team.append(tl)
    if spans:
        follow_rotation(by_team, spans, n_frames, fps)
    return player_positions(by_team, n_frames, fps), by_team
