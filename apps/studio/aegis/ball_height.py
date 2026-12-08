"""ボールの高さと、その真下の床の位置（作戦ボードに置く位置）。

見下ろしカメラは透視の映像で、真上の 1 点（カメラの位置）から見ている（ADR 0219）。床より高いボールは、
カメラから見た光線を床まで延ばした所に重なって写るので、見下ろしの床の写像（court.to_court）で読むと、
本当の真下よりカメラの真下から外へずれた位置になる。高さ h のボールは、カメラの高さを H として
(H - h) / H の割合でカメラの真下へ寄せた所が本当の真下である（中央合わせで 3 m の高さなら約 17%）。

高さは横カメラ（side_camera）で読む。見下ろしで見えた点を通る光線は空間の 1 本の線で、横画像では
1 本の線分に写る。その線分の近くに写ったボールを探し、線分のどこに当たるかで高さを決める（2 台で見た
三角測量）。横画像のボールの見分け方は打点の高さ（spike_height）と同じで、ラリーの横画像の中央値を
背景にして、背景と違う所で赤と緑がとなり合う小さな塊をボールとする。

座標は court の内部座標 (u, v)（マス、1 マス = 0.5 m）と床からの高さ h（マス）。
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from . import camera_layout, court, side_camera
from .timebase import BASE_FPS, frames, per_frame

VERSION = 1  # 求め方を変えたら上げる（残した高さを読み直す）

# 探す高さの範囲（マス）。ボールの中心は床に転がっていても半径ぶん（約 0.4 マス）上にある
H_MIN, H_MAX = 0.0, 24.0
H_STEP = 0.05
LINE_TOL = 9.0  # 横画像で、光線の線分からボールの中心までの許すずれ（px）
FG_DIFF = 45  # 背景との色の差（BGR の差の和）がこれより大きい所だけを見る
BLOB_MAX = 30  # ボールの塊の大きさの上限（FHD の横画像 px）
BG_SAMPLES = 25  # 背景（中央値）に使う横画像の枚数
# コマ数は 30fps での値
OUTLIER = 0.8  # 前か後ろの動きから予想した高さと、これ（マス）より離れた高さは読み違いとして捨てる
SIDE_WIN = 6  # その予想に使う、片側のコマ数
# 候補の選び方（_path）。コストの単位は「候補のあるフレームを 1 つ飛ばす」
V_MAX = 1.0  # 1 コマ（30fps）でボールの高さが変わりうる上限（マス）。スパイクの直後でも約 0.8
JUMP = 4.0  # それを超えて飛ぶ 1 マスあたりのコスト
SKIP = 1.0
DIST_W = 0.3  # 線分からのずれ（LINE_TOL を 1 として）のコスト
JUMP_WIN = 30  # この長さ（30fps のコマ数）までの欠けは、前の高さとのつながりを見る
RESTART = 3.0
FILL_GAP = 12  # これ以下のコマ数の欠けは、前後の高さで線形に埋める
HOLD = 4  # 読めた区間の端から、これだけのコマ数は端の高さをそのまま使う


# ---------------------------------------------------------------- 幾何

def camera(lay: camera_layout.Layout | None = None) -> tuple[float, float, float]:
    """見下ろしカメラの位置 (u, v, h)（マス）。"""
    lay = lay or camera_layout.current()
    return lay.overhead_camera


def ground(u: float, v: float, h: float, lay: camera_layout.Layout | None = None) -> tuple[float, float]:
    """見下ろしで床の (u, v) に写ったボールが高さ h にあるときの、本当の真下の (u, v)。"""
    cu, cv, ch = camera(lay)
    s = (ch - h) / ch
    return cu + (u - cu) * s, cv + (v - cv) * s


def ray_points(u: float, v: float, hs: np.ndarray, lay: camera_layout.Layout | None = None) -> np.ndarray:
    """見下ろしで床の (u, v) に写った光線の上で、高さ hs の点 (u, v, h) の列。"""
    cu, cv, ch = camera(lay)
    s = (ch - hs) / ch
    return np.column_stack([cu + (u - cu) * s, cv + (v - cv) * s, hs])


def ray_on_side(u: float, v: float, hs: np.ndarray) -> np.ndarray:
    """その光線の高さ hs の点が写る横画像のピクセル (x, y) の列。"""
    pts = ray_points(u, v, hs)
    p = side_camera.P
    homo = np.column_stack([pts, np.ones(len(pts))]) @ p.T
    return homo[:, :2] / homo[:, 2:3]


_HS = np.arange(H_MIN, H_MAX + 1e-9, H_STEP)


# ---------------------------------------------------------------- 横画像でボールを探す

def _blobs(roi: np.ndarray, bg: np.ndarray) -> list[tuple[float, float]]:
    fg = np.abs(roi.astype(np.int16) - bg.astype(np.int16)).sum(axis=2) > FG_DIFF
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    h, s, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    red = ((h <= 10) | (h >= 168)) & (s >= 80) & (val >= 60) & fg
    green = (h >= 40) & (h <= 95) & (s >= 40) & (val >= 35) & fg
    if not red.any() or not green.any():
        return []
    k = np.ones((5, 5), np.uint8)
    both = cv2.dilate(red.astype(np.uint8), k) & cv2.dilate(green.astype(np.uint8), k)
    n, _lab, st, cen = cv2.connectedComponentsWithStats(both)
    out = []
    for i in range(1, n):
        if st[i, 4] < 4 or st[i, 2] > BLOB_MAX or st[i, 3] > BLOB_MAX:
            continue
        out.append((float(cen[i][0]), float(cen[i][1])))
    return out


def height_candidates(side: np.ndarray, background: np.ndarray, u: float, v: float) -> list[tuple[float, float]]:
    """見下ろしで床の (u, v) に写ったボールの、横画像から読んだ高さの候補。(高さ, 線分からのずれ px)。"""
    line = ray_on_side(u, v, _HS)
    ok = (line[:, 0] > -50) & (line[:, 0] < side.shape[1] + 50) & (line[:, 1] > -50) & (line[:, 1] < side.shape[0] + 50)
    if not ok.any():
        return []
    seg = line[ok]
    hs = _HS[ok]
    pad = int(LINE_TOL) + 4
    x0 = int(max(0, np.floor(seg[:, 0].min()) - pad))
    x1 = int(min(side.shape[1], np.ceil(seg[:, 0].max()) + pad + 1))
    y0 = int(max(0, np.floor(seg[:, 1].min()) - pad))
    y1 = int(min(side.shape[0], np.ceil(seg[:, 1].max()) + pad + 1))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return []
    out = []
    for bx, by in _blobs(side[y0:y1, x0:x1], background[y0:y1, x0:x1]):
        bx, by = bx + x0, by + y0
        d = np.hypot(seg[:, 0] - bx, seg[:, 1] - by)
        k = int(np.argmin(d))
        if d[k] <= LINE_TOL:
            out.append((float(hs[k]), float(d[k])))
    return out


def _side_fit(t: np.ndarray, h: np.ndarray, at: float) -> float | None:
    """片側の窓の点 (t, h) に、外れた点を外しながら曲線を当て、at での値を返す。点が足りなければ None。"""
    while len(t) >= 3:
        deg = 2 if len(t) >= 5 else 1
        c = np.polyfit(t, h, deg)
        r = np.abs(np.polyval(c, t) - h)
        k = int(np.argmax(r))
        if r[k] <= OUTLIER / 2 or len(t) <= 3:
            return float(np.polyval(c, at))
        t, h = np.delete(t, k), np.delete(h, k)
    return None


def _consistent(h: np.ndarray, fps: float) -> np.ndarray:
    """各フレームの高さが、前か後ろの数コマの動きとつながるか。

    ボールは触れるまでのあいだ放物線で動くので、前の窓と後ろの窓のそれぞれに曲線を当てて、そのフレームの
    高さを予想する。触れた瞬間をまたぐ窓は外れるが、反対側の窓は合う。どちらの予想とも OUTLIER より
    離れたものは、人の服や靴を取り違えた読み違いとみなす。どちらの窓にも点が足りないものも、確かめようが
    ないので捨てる。
    """
    n = len(h)
    w = frames(SIDE_WIN, fps)
    ok = np.zeros(n, bool)
    good = ~np.isnan(h)
    t_all = np.arange(n, dtype=float)
    for i in np.nonzero(good)[0]:
        for lo, hi in ((max(0, i - w), i), (i + 1, min(n, i + 1 + w))):
            m = good[lo:hi]
            if m.sum() < 3:
                continue
            pred = _side_fit(t_all[lo:hi][m], h[lo:hi][m], float(i))
            if pred is not None and abs(pred - h[i]) <= OUTLIER:
                ok[i] = True
                break
    return ok


def _fill(h: np.ndarray, gap: int) -> np.ndarray:
    """gap コマ以下の欠けを、前後の高さで線形に埋める。"""
    h = h.copy()
    idx = np.nonzero(~np.isnan(h))[0]
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= gap + 1:
            h[a + 1:b] = np.interp(np.arange(a + 1, b), [a, b], [h[a], h[b]])
    return h


def _hold(h: np.ndarray, hold: int) -> np.ndarray:
    """読めた区間の端から hold コマだけ、端の高さをそのまま延ばす（見えなくなった直後・見え始める直前）。"""
    h = h.copy()
    n = len(h)
    idx = np.nonzero(~np.isnan(h))[0]
    if not len(idx):
        return h
    for r in np.split(idx, np.nonzero(np.diff(idx) > 1)[0] + 1):
        a, b = int(r[0]), int(r[-1])
        lo = max(0, a - hold)
        h[lo:a] = np.where(np.isnan(h[lo:a]), h[a], h[lo:a])
        hi = min(n, b + 1 + hold)
        h[b + 1:hi] = np.where(np.isnan(h[b + 1:hi]), h[b], h[b + 1:hi])
    return h


def _path(cands: list[list[tuple[float, float]]], fps: float) -> np.ndarray:
    """フレームごとの候補から、ボールの高さとして一番もっともらしい一続きの選び方（動的計画法）。

    ボールの高さはコマからコマへ飛ばないので、1 コマで V_MAX より大きく変わる選び方は高くつく。候補の
    あるフレームを飛ばすのも少し高くつく（人の服や靴を取り違えた候補だけを飛ばし、ボールは拾う）。
    候補が無いフレーム（ボールが人に隠れた）は飛ばしてもかからない。JUMP_WIN より長く飛ばしたあとは、
    前とつながりを問わずに選び直す（RESTART）。選ばなかったフレームは NaN。
    """
    n = len(cands)
    out = np.full(n, np.nan)
    has = np.array([bool(c) for c in cands])
    if not has.any():
        return out
    cnt = np.concatenate([[0], np.cumsum(has)])  # cnt[t] = t より前の、候補のあるフレームの数
    win = frames(JUMP_WIN, fps)
    vmax = per_frame(V_MAX, fps)
    cost: list[np.ndarray] = [np.zeros(0)] * n
    back: list[list[tuple[int, int] | None]] = [[] for _ in range(n)]
    far_best, far_node = 0.0, None  # win より前のノードの (コスト - SKIP × その後ろの候補フレーム数) の最小
    far_ptr = 0
    for t in range(n):
        while far_ptr < t - win:
            i = far_ptr
            for j in range(len(cands[i])):
                v = cost[i][j] - SKIP * cnt[i + 1]
                if far_node is None or v < far_best:
                    far_best, far_node = v, (i, j)
            far_ptr += 1
        if not has[t]:
            continue
        hs = np.array([c[0] for c in cands[t]])
        ds = np.array([c[1] for c in cands[t]])
        own = DIST_W * ds / LINE_TOL
        # はじめから（または長い欠けのあとから）選び直す
        if far_node is None:
            best = np.full(len(hs), SKIP * cnt[t])
            bk: list[tuple[int, int] | None] = [None] * len(hs)
        else:
            best = np.full(len(hs), far_best + SKIP * cnt[t] + RESTART)
            bk = [far_node] * len(hs)
        for i in range(max(0, t - win), t):
            if not has[i]:
                continue
            ph = np.array([c[0] for c in cands[i]])
            skip = SKIP * (cnt[t] - cnt[i + 1])
            jump = np.maximum(0.0, np.abs(hs[None, :] - ph[:, None]) - vmax * (t - i)) * JUMP
            tot = cost[i][:, None] + skip + jump  # (前の候補, いまの候補)
            k = np.argmin(tot, axis=0)
            v = tot[k, np.arange(len(hs))]
            better = v < best
            for j in np.nonzero(better)[0]:
                best[j] = v[j]
                bk[j] = (i, int(k[j]))
        cost[t] = best + own
        back[t] = bk
    # 終わり: 最後に選んだノードの後ろの候補フレームを飛ばした分を足す
    end, end_v = None, None
    for t in range(n):
        for j in range(len(cands[t])):
            v = cost[t][j] + SKIP * (cnt[n] - cnt[t + 1])
            if end_v is None or v < end_v:
                end, end_v = (t, j), v
    node = end
    while node is not None:
        t, j = node
        out[t] = cands[t][j][0]
        node = back[t][j]
    return out


def choose(cands: list[list[tuple[float, float]]], fps: float = BASE_FPS) -> np.ndarray:
    """フレームごとの高さの候補 (高さ, 線分からのずれ px) から、ボールの高さを選ぶ（読めなければ NaN）。

    一続きとして一番もっともらしい選び方をして（_path）、前後の動きとつながらない高さを捨て、
    短い欠けを埋め、読めた区間の端を少しだけ延ばす。
    """
    h = _path(cands, fps)
    h[~_consistent(h, fps)] = np.nan
    return _hold(_fill(h, frames(FILL_GAP, fps)), frames(HOLD, fps))


def measure_frames(frames_iter, background: np.ndarray, ball: np.ndarray, f0: int, f1: int,
                   fps: float = BASE_FPS) -> np.ndarray:
    """f0〜f1 の各フレームのボールの高さ（マス、読めなければ NaN）。

    frames_iter は (フレーム, FHD の横画像) を順に返す。background はその区間の横画像の中央値。
    """
    cands: list[list[tuple[float, float]]] = [[] for _ in range(f1 - f0 + 1)]
    for g, side in frames_iter:
        if not (f0 <= g <= f1) or not (0 <= g < len(ball)) or np.isnan(ball[g]).any():
            continue
        u, v = court.to_court(float(ball[g][0]), float(ball[g][1]))
        cands[g - f0] = height_candidates(side, background, u, v)
    return choose(cands, fps)


def measure(video: str | Path, start_frame: int, spans: list[tuple[int, int]], ball: np.ndarray,
            fps: float = BASE_FPS, should_stop=None, on_span=None) -> dict[tuple[int, int], np.ndarray]:
    """区間（試合のフレーム番号、両端を含む）ごとのボールの高さ。映像は 2 画面並列の元映像。

    区間ごとに、まず等間隔に BG_SAMPLES 枚を読んで背景（中央値）を作り、次に頭から順に読んで高さを探す。
    横画像を全部は持たないので、長いラリーでもメモリを食わない。on_span(区間, 高さ) は区間が終わるたびに呼ぶ。
    """
    from .spike_height import side_half

    out: dict[tuple[int, int], np.ndarray] = {}
    cap = cv2.VideoCapture(str(video))
    try:
        for f0, f1 in spans:
            if should_stop and should_stop():
                break
            f0 = max(0, f0)
            if f1 < f0:
                continue
            picks = sorted({int(round(x)) for x in np.linspace(f0, f1, min(BG_SAMPLES, f1 - f0 + 1))})
            bgs = []
            for g in picks:
                cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame + g)
                ok, img = cap.read()
                if ok:
                    bgs.append(side_half(img))
            if not bgs:
                continue
            background = np.median(np.stack(bgs), axis=0).astype(np.uint8)
            del bgs
            cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame + f0)

            def it():
                for g in range(f0, f1 + 1):
                    if should_stop and should_stop():
                        return
                    ok, img = cap.read()
                    if not ok:
                        return
                    yield g, side_half(img)

            h = measure_frames(it(), background, ball, f0, f1, fps)
            if should_stop and should_stop():
                break
            out[(f0, f1)] = h
            if on_span:
                on_span((f0, f1), h)
    finally:
        cap.release()
    return out


def rally_spans(data: dict | None) -> list[tuple[int, int]]:
    """提案（rallies.json の中身）にある、映像の場面があるラリーの (開始, 終了)。"""
    if not data:
        return []
    return [(int(r["start"]), int(r["end"])) for r in data.get("rallies", [])
            if r.get("start") is not None and r.get("end") is not None]


# ---------------------------------------------------------------- 作戦ボードの位置

def to_board(x: float, y: float, h: float) -> tuple[float, float]:
    """見下ろしで (x, y)（FHD px）に見えた高さ h（マス）のボールの、真下の床が写る見下ろしの px。"""
    u, v = court.to_court(x, y)
    gu, gv = ground(u, v, h)
    return court.to_pixel(gu, gv)


def board_track(ball: np.ndarray, heights: np.ndarray | None) -> np.ndarray:
    """見下ろしのボール（FHD px）を、高さが分かるフレームだけ真下の位置（見下ろしの床の px）に直す。

    高さが分からないフレームは、見下ろしで見えたままの位置を返す。
    """
    out = ball.astype(np.float32).copy()
    if heights is None:
        return out
    n = min(len(ball), len(heights))
    for f in range(n):
        h = heights[f]
        if np.isnan(h) or np.isnan(ball[f]).any():
            continue
        out[f] = to_board(float(ball[f][0]), float(ball[f][1]), float(h))
    return out


# ---------------------------------------------------------------- 試合フォルダに残す

FILE_NAME = "ball_heights.npz"


def load(folder: Path, n: int) -> tuple[np.ndarray, np.ndarray]:
    """(高さ, 読んだか)。高さはマス（NaN = 分からない）、読んだかはフレームごとの真偽。版が違えば読んでいない扱い。"""
    p = Path(folder) / FILE_NAME
    h = np.full(n, np.nan, np.float32)
    done = np.zeros(n, bool)
    try:
        d = np.load(p)
        if int(d["version"]) != VERSION:
            return h, done
        m = min(n, len(d["heights"]))
        h[:m] = d["heights"][:m]
        done[:m] = d["done"][:m]
    except (OSError, KeyError, ValueError):
        pass
    return h, done


def save(folder: Path, heights: np.ndarray, done: np.ndarray) -> None:
    p = Path(folder) / FILE_NAME
    tmp = p.with_name(p.stem + ".tmp.npz")
    np.savez_compressed(tmp, version=np.int64(VERSION), heights=heights.astype(np.float32), done=done.astype(bool))
    tmp.replace(p)
