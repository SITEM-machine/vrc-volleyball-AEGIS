"""スコア表示の読みの列から、得点とセットの区切りを作る。

- 読みは毎フレーム (blue, red)。読めないフレームは -1。
- 同じ表示が MIN_STABLE フレーム続いたものだけを「見えた表示」として採用する。
- 片方が 1 増えたら得点。2 増えたら、見落とした 1 点を仮に補う。
- 両方 0 に戻ったら新しいセット。
- 両方増えたときは起点だけ進めて得点にはしない。
- 減った・大きく飛んだ表示は無視する。ただし RESYNC フレーム以上続いたら本当の表示とみなし、
  起点だけそこへ進める（読み違いで起点が止まり、そのセットの残りの得点を全部落とさないため）。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .timebase import BASE_FPS, frames

# コマ数は 30fps での値。使うところで timebase で映像の fps に直す
MIN_STABLE = 12  # 0.4 秒
MAX_UNREAD = 45  # 1.5 秒。これより長く読めなければ区間を切る
RESYNC = 180  # 6 秒。減った・大きく飛んだ表示がこれだけ続いたら、起点をそこへ合わせ直す


@dataclass
class Point:
    frame: int  # 得点フレーム（新しい表示が最初に見えたフレーム）
    team: str  # "blue" | "red"
    score: tuple[int, int]  # 得点直後の (blue, red)
    set_index: int
    inferred: bool = False  # 2 増えた変化から補った 1 点（フレーム不確か）


@dataclass
class SetSpan:
    index: int
    start: int  # 0:0 が最初に安定して見えたフレーム（最初のセットは 0）
    end: int


def stable_reads(scores: np.ndarray, fps: float = BASE_FPS) -> list[tuple[int, int, int, int]]:
    """(開始フレーム, 終了フレーム, blue, red) の安定区間。"""
    min_stable = frames(MIN_STABLE, fps)
    max_unread = frames(MAX_UNREAD, fps)
    out = []
    n = len(scores)
    i = 0
    while i < n:
        b, r = int(scores[i, 0]), int(scores[i, 1])
        if b < 0 or r < 0:
            i += 1
            continue
        j = i
        # 読めないフレームは区間を切らずに飛ばす（短い遮蔽）
        last = i
        k = i + 1
        while k < n:
            bb, rr = int(scores[k, 0]), int(scores[k, 1])
            if bb < 0 or rr < 0:
                if k - last > max_unread:
                    break
                k += 1
                continue
            if (bb, rr) != (b, r):
                break
            last = k
            k += 1
        j = last
        count = int(((scores[i : j + 1, 0] == b) & (scores[i : j + 1, 1] == r)).sum())
        if count >= min_stable:
            if out and (out[-1][2], out[-1][3]) == (b, r):
                out[-1] = (out[-1][0], j, b, r)
            else:
                out.append((i, j, b, r))
        i = j + 1
    return out


def _earliest_change(scores: np.ndarray, start: int, prev_end: int, side: int, new: tuple[int, int],
                     fps: float = BASE_FPS) -> int:
    """得点した側の数字だけが先に読めて、相手の数字が読めないあいだに変わっていたら、その最初のフレーム。

    両方の数字がそろって読めるまで得点フレームを遅らせると、次のラリーのワープまで前のラリーに入ってしまう。
    得点した側が新しい数字で MIN_STABLE フレーム以上見えていて、そのあいだ相手の数字が読めないか同じなら、
    そこまで戻す。
    """
    other = 1 - side
    f = start - 1
    first = start
    seen = 0
    while f > prev_end:
        v, o = int(scores[f, side]), int(scores[f, other])
        if v == new[side] and o in (-1, new[other]):
            first = f
            seen += 1
        elif v != -1 or o not in (-1, new[other]):
            break
        f -= 1
    return first if seen >= frames(MIN_STABLE, fps) else start


def extract_points(scores: np.ndarray, fps: float = BASE_FPS) -> tuple[list[Point], list[SetSpan]]:
    reads = stable_reads(scores, fps)
    resync = frames(RESYNC, fps)
    points: list[Point] = []
    sets: list[SetSpan] = []
    if not reads:
        return points, [SetSpan(0, 0, len(scores) - 1)]
    set_index = 0
    set_start = 0
    base = (reads[0][2], reads[0][3])
    for (_s, prev_end, _b, _r), (start, end, b, r) in zip(reads, reads[1:]):
        if (b, r) == (0, 0) and base != (0, 0):
            sets.append(SetSpan(set_index, set_start, start - 1))
            set_index += 1
            set_start = start
            base = (0, 0)
            continue
        db, dr = b - base[0], r - base[1]
        if db < 0 or dr < 0 or db > 2 or dr > 2:
            if end - start + 1 >= resync:
                base = (b, r)  # 長く続いたので本当の表示。得点にはせず起点だけ合わせ直す
            continue  # 減った・大きく飛んだ表示は無視
        if db > 0 and dr > 0:
            base = (b, r)  # 両方増えたら得点にせず起点だけ進める
            continue
        if db == 0 and dr == 0:
            continue
        team = "blue" if db > 0 else "red"
        inc = db or dr
        start = _earliest_change(scores, start, prev_end, 0 if team == "blue" else 1, (b, r), fps)
        if inc == 2:
            mid = (base[0] + (1 if team == "blue" else 0), base[1] + (1 if team == "red" else 0))
            points.append(Point(start, team, mid, set_index, inferred=True))
        points.append(Point(start, team, (b, r), set_index))
        base = (b, r)
    sets.append(SetSpan(set_index, set_start, len(scores) - 1))
    return points, sets
