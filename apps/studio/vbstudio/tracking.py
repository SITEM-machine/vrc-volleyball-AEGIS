"""足元円の検出を、チームごと 4 人のプレイヤーIDに結びつける。

1. フレーム間の近さで短い軌跡（トラックレット）をつなぐ。ワープ（ローテーション）で切れる。
2. 同時に始まったトラックレットの組を、見た目（円の内側の色ヒストグラム）で
   その時点で空いている ID に割り当てる（ハンガリアン法）。ID ごとの見た目は移動平均で更新する。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

GATE_PX = 45.0
GATE_PER_MISS = 8.0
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

    @property
    def feat(self) -> np.ndarray | None:
        if not self.feat_n:
            return None
        return self.feat_sum / self.feat_n


def build_tracklets(circles: np.ndarray, feats: np.ndarray, team: int, n_frames: int) -> list[Tracklet]:
    sel = circles[:, 1] == team
    c = circles[sel]
    fe = feats[sel]
    order = np.argsort(c[:, 0], kind="stable")
    c, fe = c[order], fe[order]
    frames = c[:, 0].astype(int)
    bounds = np.searchsorted(frames, np.arange(n_frames + 1))
    active: list[Tracklet] = []
    done: list[Tracklet] = []
    for f in range(n_frames):
        a, b = bounds[f], bounds[f + 1]
        dets = c[a:b]
        dfe = fe[a:b]
        # 古いトラックを閉じる
        still = []
        for t in active:
            (done if f - t.end > MAX_MISS else still).append(t)
        active = still
        if len(dets) == 0:
            continue
        if active:
            cost = np.full((len(active), len(dets)), 1e6)
            for i, t in enumerate(active):
                lx, ly = t.xy[-1]
                gate = GATE_PX + GATE_PER_MISS * (f - t.end - 1)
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
    return sorted([t for t in done if len(t.frames) >= MIN_TRACKLET], key=lambda t: t.start)


def _hellinger(a: np.ndarray | None, b: np.ndarray | None) -> float:
    if a is None or b is None:
        return 0.5
    return float(np.sqrt(max(0.0, 1.0 - np.sqrt(a * b).sum())))


def assign_ids(tracklets: list[Tracklet], n_ids: int = 4) -> None:
    protos: list[np.ndarray | None] = [None] * n_ids
    holder_end = [-(10**9)] * n_ids  # その ID を持つトラックレットの終わり
    i = 0
    n = len(tracklets)
    while i < n:
        group = [tracklets[i]]
        j = i + 1
        while j < n and tracklets[j].start - tracklets[i].start <= GROUP_WINDOW:
            group.append(tracklets[j])
            j += 1
        free = list(range(n_ids))
        cost = np.zeros((len(group), n_ids))
        for a, t in enumerate(group):
            for k in free:
                c = _hellinger(t.feat, protos[k])
                # まだ別のトラックレットが持っている ID は、ワープで重なる数フレームだけ許す
                overlap = holder_end[k] - t.start
                if overlap > OVERLAP_TOL:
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
            if cost[a, k] >= 10.0 and len(t.frames) < 30:
                continue  # 重なりの短い重複はプレイヤーにしない
            t.pid = int(k)
            assigned.add(a)
            holder_end[k] = max(holder_end[k], t.end)
            f = t.feat
            if f is not None:
                w = min(0.5, len(t.frames) / 300.0)
                protos[k] = f.copy() if protos[k] is None else (1 - w) * protos[k] + w * f
        # 余ったトラックレット（5 人目以上）は ID なし
        i = j


def _groups(tracklets: list[Tracklet]) -> list[list[Tracklet]]:
    out = []
    i, n = 0, len(tracklets)
    while i < n:
        g = [tracklets[i]]
        j = i + 1
        while j < n and tracklets[j].start - tracklets[i].start <= GROUP_WINDOW:
            g.append(tracklets[j])
            j += 1
        out.append(g)
        i = j
    return out


def refine_ids(tracklets: list[Tracklet], n_ids: int = 4, iterations: int = 6) -> None:
    """順に割り当てた結果から ID ごとの見た目を全体平均で作り直し、各組を割り当て直す（ずれの累積を防ぐ）。"""
    groups = _groups(tracklets)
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
                        if o.pid == k and id(o) not in members and o.start < t.end - OVERLAP_TOL and o.end > t.start + OVERLAP_TOL:
                            c += 10.0
                            break
                    cost[a, k] = c
            keep = sorted(range(len(g)), key=lambda a: -len(g[a].frames))[:n_ids]
            ri, ci = linear_sum_assignment(cost[keep])
            new = {keep[a]: int(k) for a, k in zip(ri, ci)}
            for a, t in enumerate(g):
                pid = new.get(a)
                if pid is not None and cost[a, pid] >= 10.0 and len(t.frames) < 30:
                    pid = None
                if pid != t.pid:
                    changed += 1
                    t.pid = pid
        if not changed:
            break


def player_positions(tracklets_by_team: list[list[Tracklet]], n_frames: int) -> np.ndarray:
    """(n_frames, 8, 2)。並びは blue-1..4, red-1..4。無いところは NaN。"""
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
                if f1 - f0 <= FILL_GAP:
                    for f in range(f0 + 1, f1):
                        w = (f - f0) / (f1 - f0)
                        out[f, slot] = (1 - w) * xy[g] + w * xy[g + 1]
    return out


def track_players(
    circles: np.ndarray, feats: np.ndarray, n_frames: int, set_starts: list[int] | None = None
) -> tuple[np.ndarray, list[list[Tracklet]]]:
    """set_starts で区切ったセットごとに ID を割り当てる（セット間で選手が替わってもよい）。"""
    bounds = sorted(set([0] + list(set_starts or []))) + [n_frames]
    by_team = []
    for team in (0, 1):
        tl = build_tracklets(circles, feats, team, n_frames)
        for s0, s1 in zip(bounds[:-1], bounds[1:]):
            part = [t for t in tl if s0 <= t.start < s1]
            assign_ids(part)
            refine_ids(part)
        by_team.append(tl)
    return player_positions(by_team, n_frames), by_team
