"""1 フレームずつの検出（位置取りの一段目）。

見下ろし（左半分）から青/赤の足元円とボール、横（右半分）のスコア帯から得点を読む。
座標はすべて FHD 見下ろし画像（1920×1080）のピクセル。
"""
from __future__ import annotations

import os
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from .paths import bundle_dir
from . import camera_layout
from .scoreboard import SB_SIZE, read_score

OV_W, OV_H = 1920, 1080  # 見下ろしの処理解像度
SB_W, SB_H = SB_SIZE
FRAME_W = OV_W + SB_W
FRAME_H = OV_H
FEAT_DIM = 56
MAX_PER_TEAM = 6
RING_THRESHOLD = 0.35
# 並列のチャンク（フレーム数）。小さいほど最後に 1 つだけ残って待つ時間が短い
CHUNK_FRAMES = 600  # 仕事の分け方だけなので fps によらない（30fps で 20 秒、60fps で 10 秒）

# 右下の「VRC Volleyball」ロゴは検出から外す（FHD 見下ろし座標）
_LOGO = (1400, 960, 1920, 1080)

TEAMS = ("blue", "red")
# ボールの検出 1 行: フレーム, x, y, 面積, 青のトレイル画素数, 赤のトレイル画素数,
# 見つけ方（2 = トレイルの先端にあった / 1 = 緑で見つけた / 0 = 赤と白だけで見つけた）
BALL_COLS = 7
# 1 フレームで残すボールの候補の数（大きい順）。コートの外に置いたままの予備のボールや、緑の服・飾りの
# アバター（1 人で 5〜6 個の候補になる）がいても、試合のボールが押し出されないよう多めに残す
# （止まっているボール・人にくっついて動く候補は追跡の側で外す）
BALL_MAX = 10


def _tool(name: str, env: str) -> str:
    """ffmpeg / ffprobe の場所。環境変数 → 配布版の同梱物 → PATH の順に探す。"""
    if os.environ.get(env):
        return os.environ[env]
    bundle = bundle_dir()
    if bundle is not None:
        for p in (bundle / "ffmpeg" / f"{name}.exe", bundle / f"{name}.exe"):
            if p.is_file():
                return str(p)
    return name


def ffmpeg_exe() -> str:
    return _tool("ffmpeg", "AEGIS_FFMPEG")


def ffprobe_exe() -> str:
    return _tool("ffprobe", "AEGIS_FFPROBE")


@dataclass
class VideoInfo:
    width: int
    height: int
    fps: float
    frames: int


def probe(path: str | Path) -> VideoInfo:
    out = subprocess.run(
        [
            ffprobe_exe(), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration",
            "-of", "default=nw=1", str(path),
        ],
        capture_output=True, text=True, check=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).stdout
    kv = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
    num, den = kv["r_frame_rate"].split("/")
    fps = float(num) / float(den)
    frames = int(kv["nb_frames"]) if kv.get("nb_frames", "N/A").isdigit() else int(
        float(kv["duration"]) * fps
    )
    return VideoInfo(int(kv["width"]), int(kv["height"]), fps, frames)


def _filter(info: VideoInfo, crop: tuple[int, int, int, int] | None = None) -> str:
    hw = info.width // 2
    k = hw / 1920
    sx, sy, sw, sh = crop or camera_layout.current().scoreboard_crop
    return (
        f"[0:v]split=2[a][b];"
        f"[a]crop={hw}:{info.height}:0:0,scale={OV_W}:{OV_H}[o];"
        f"[b]crop={int(sw * k)}:{int(sh * k)}:{hw + int(sx * k)}:{int(sy * k)},"
        f"scale={SB_W}:{SB_H},pad={SB_W}:{OV_H}:0:0[s];"
        f"[o][s]hstack=inputs=2"
    )


def read_frames(path: str | Path, info: VideoInfo, start: int, count: int,
                crop: tuple[int, int, int, int] | None = None):
    """start フレームから count 枚、(見下ろし, スコア帯) を順に返す。crop は横画像のスコア帯（既定は今の配置）。"""
    cmd = [
        ffmpeg_exe(), "-v", "error", "-nostdin",
        "-threads", "2", "-ss", f"{start / info.fps:.6f}", "-i", str(path),
        "-frames:v", str(count), "-filter_complex", _filter(info, crop),
        "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]
    proc = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, bufsize=FRAME_W * FRAME_H * 3,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0),
    )
    size = FRAME_W * FRAME_H * 3
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            img = np.frombuffer(buf, np.uint8).reshape(FRAME_H, FRAME_W, 3)
            yield img[:, :OV_W], img[:SB_H, OV_W:]
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------- 足元円

def _ring_kernels(r: float = 15.5, w: float = 3.0):
    n = int(r + w + 3)
    yy, xx = np.mgrid[-n : n + 1, -n : n + 1]
    d = np.hypot(xx, yy)
    ring = (np.abs(d - r) <= w).astype(np.float32)
    ring /= ring.sum()
    inner = (d < r - w - 3).astype(np.float32)
    inner /= inner.sum()
    return ring, inner


_RING, _INNER = _ring_kernels()
_KERNEL = _RING - 0.5 * _INNER
_FFT_H = cv2.getOptimalDFTSize(OV_H // 2 + _KERNEL.shape[0])
_FFT_W = cv2.getOptimalDFTSize(OV_W // 2 + _KERNEL.shape[1])


def _kernel_spectrum() -> np.ndarray:
    k = np.zeros((_FFT_H, _FFT_W), np.float32)
    kh, kw = _KERNEL.shape
    k[:kh, :kw] = _KERNEL
    # 中心を原点へ回す（相関 = 対称カーネルなので畳み込みと同じ）
    k = np.roll(k, (-(kh // 2), -(kw // 2)), axis=(0, 1))
    return cv2.dft(k, flags=cv2.DFT_COMPLEX_OUTPUT)


_KSPEC = _kernel_spectrum()


def _ring_scores(m0: np.ndarray, m1: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """2 チームのマスクを実部・虚部に詰めて 1 回の複素 DFT で相関をとる。

    カーネルは実数なので、結果の実部・虚部がそれぞれのマスクの相関になる（2 回の実 DFT と同じ値）。
    """
    h, w = m0.shape
    pad = np.zeros((_FFT_H, _FFT_W, 2), np.float32)
    pad[:h, :w, 0] = m0
    pad[:h, :w, 1] = m1
    spec = cv2.dft(pad, flags=cv2.DFT_COMPLEX_OUTPUT)
    out = cv2.idft(
        cv2.mulSpectrums(spec, _KSPEC, 0), flags=cv2.DFT_COMPLEX_OUTPUT | cv2.DFT_SCALE
    )
    return out[:h, :w, 0].copy(), out[:h, :w, 1].copy()


def _ring_peaks(score: np.ndarray) -> list[tuple[float, float, float]]:
    """相関の山を強い順に拾う（score は書き換える）。"""
    out = []
    for _ in range(MAX_PER_TEAM):
        _, v, _, (x, y) = cv2.minMaxLoc(score)
        if v < RING_THRESHOLD:
            break
        # サブピクセル: 近傍の重心
        h, w = score.shape
        y0, y1, x0, x1 = max(0, y - 2), min(h, y + 3), max(0, x - 2), min(w, x + 3)
        win = np.clip(score[y0:y1, x0:x1], 0, None)
        yy, xx = np.mgrid[y0:y1, x0:x1]
        s = win.sum() or 1.0
        out.append(((xx * win).sum() / s * 2, (yy * win).sum() / s * 2, float(v)))
        cv2.circle(score, (x, y), 20, -1.0, -1)
    return out


_COURT_BGR = np.array([48, 150, 234], np.float32)
_CYAN_HUE = (85, 100)


def _zone_hist(hs: np.ndarray) -> np.ndarray:
    out = np.zeros(28, np.float32)
    if len(hs) == 0:
        return out
    colored = (hs[:, 1] >= 60) & (hs[:, 2] >= 60)
    c = hs[colored]
    idx = (c[:, 0] // 15).clip(0, 11) * 2 + (c[:, 1] >= 150)
    out[:24] = np.bincount(idx, minlength=24)[:24]
    g = hs[~colored]
    out[24:] = np.bincount((g[:, 2] // 64).clip(0, 3), minlength=4)[:4]
    return out / max(1.0, out.sum())


def _appearance(bgr: np.ndarray, x: float, y: float) -> np.ndarray:
    """円のまわりのアバターの色ヒストグラム（中心部と外側の 2 帯）。コートと床の色は除く。

    真上から見るので、向きが変わっても中心からの距離ごとの色は変わりにくい。
    """
    r = 26
    xi, yi = int(round(x)), int(round(y))
    y0, y1, x0, x1 = max(0, yi - r), min(OV_H, yi + r), max(0, xi - r), min(OV_W, xi + r)
    patch = bgr[y0:y1, x0:x1]
    feat = np.zeros(FEAT_DIM, np.float32)
    if patch.size == 0:
        return feat
    h = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(np.int16)
    c = patch.reshape(-1, 3).astype(np.float32)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.hypot(xx - x, yy - y).reshape(-1)
    not_court = np.linalg.norm(c - _COURT_BGR, axis=1) > 45
    not_floor = ~((h[:, 0] >= _CYAN_HUE[0]) & (h[:, 0] <= _CYAN_HUE[1]) & (h[:, 1] > 80))
    ok = not_court & not_floor
    if (ok & (d <= r)).sum() < 10:
        return feat
    feat[:28] = _zone_hist(h[ok & (d <= 12)])
    feat[28:] = _zone_hist(h[ok & (d > 12) & (d <= r)])
    return feat / max(1e-6, feat.sum())


# ---------------------------------------------------------------- ボール

# ボールは赤・白・緑の 3 色。真上から見ると、回り方によって緑の面がほとんど見えないコマも多いので、
# 緑の塊のほかに、赤と白がとなり合う小さな丸い塊もボールの候補にする（HSV は OpenCV の値）。
#   緑: ボールの緑は色相 38〜74。影に入ると暗く（明度 〜125）青みに寄る（色相 〜85）。
#       水色〜青緑の髪や服（色相 76〜90・明度 135〜）は入れず、その色が混じってボールの赤の無い塊は候補にしない
#   赤: ボールの赤は色相 176〜8 の赤（明度 〜235）。えんじ色の服（色相 168〜175）、赤チームの足元円と
#       トレイル（色相 4〜15・明度 245〜）、コート（色相 16）は入らない
BALL_GREEN = ((35, 90, 50), (75, 255, 255))
BALL_GREEN_DARK = ((35, 90, 50), (86, 255, 130))
HAIR_CYAN = ((76, 40, 136), (95, 255, 255))
HAIR_MAX = 4  # 塊にこれより多く水色の画素があり、ボールの赤が少なければ、髪や服とみなす
BALL_RED = (((176, 110, 60), (179, 255, 235)), ((0, 110, 60), (8, 255, 235)))
BALL_WHITE = ((0, 0, 190), (179, 60, 255))
BALL_GREEN_MIN = 1  # ボールの緑がこれだけあれば候補（影のボールは緑が数画素しか残らない）
BALL_RED_MIN = 20  # 緑が無くても、ボールの赤がこれだけあり、
BALL_RW_MIN = 40  # 赤と白のとなり合う画素がこれだけあり、
BALL_SIZE = (9, 26)  # 赤・白・緑のひと続きの塊が、ボールの大きさ（px の幅・高さ）の丸に収まれば候補
BALL_FILL = 0.45  # その塊が外接する四角を埋める割合の下限（丸ならおよそ 0.78、模様のすき間で 0.5 前後。細い棒や線は低い）
BALL_ASPECT = 1.6
_K3 = np.ones((3, 3), np.uint8)
_K5 = np.ones((5, 5), np.uint8)
_K7 = np.ones((7, 7), np.uint8)


def _ball_candidates(hsv: np.ndarray, small: np.ndarray | None = None,
                     limit: bool = True) -> list[tuple[float, float, float, float]]:
    """ボールの候補 (x, y, 面積, 緑で見つけたか)。緑の無い、赤と白だけの候補は弱い候補として 0 を付ける。

    small は半分の大きさの HSV（足元円で使うもの）。赤と白は画面のあちこちにあるので、まず半分の大きさで
    赤と白がとなり合う所を探し、緑のある所と合わせて、その近くだけを元の大きさで調べる（全面を調べると遅い）。
    """
    if small is None:
        small = cv2.resize(hsv, (hsv.shape[1] // 2, hsv.shape[0] // 2), interpolation=cv2.INTER_NEAREST)
    lx0, ly0, lx1, ly1 = _LOGO
    windows = []
    green = cv2.inRange(hsv, *BALL_GREEN) | cv2.inRange(hsv, *BALL_GREEN_DARK)
    green[ly0:ly1, lx0:lx1] = 0
    bx, by, bw, bh = cv2.boundingRect(green)
    if bw:
        n, _lab, st, _cen = cv2.connectedComponentsWithStats(cv2.dilate(green[by:by + bh, bx:bx + bw], _K7))
        windows += [(bx + st[i, 0], by + st[i, 1], st[i, 2], st[i, 3]) for i in range(1, n)]
    red = cv2.inRange(small, *BALL_RED[0]) | cv2.inRange(small, *BALL_RED[1])
    white = cv2.inRange(small, *BALL_WHITE)
    rw = cv2.dilate(red, _K3) & cv2.dilate(white, _K3)
    rw[ly0 // 2:, lx0 // 2:] = 0
    bx, by, bw, bh = cv2.boundingRect(rw)
    if bw:
        n, _lab, st, _cen = cv2.connectedComponentsWithStats(cv2.dilate(rw[by:by + bh, bx:bx + bw], _K3))
        windows += [(2 * (bx + st[i, 0]), 2 * (by + st[i, 1]), 2 * st[i, 2], 2 * st[i, 3])
                    for i in range(1, n) if st[i, 2] <= 30 and st[i, 3] <= 30]
    cands: list[tuple[float, float, float, float]] = []
    pad = 12
    for x, y, w, h in windows:
        if w > 60 or h > 60:
            continue
        x0, y0 = max(0, x - pad), max(0, y - pad)
        x1, y1 = min(hsv.shape[1], x + w + pad), min(hsv.shape[0], y + h + pad)
        for c in _window_candidates(hsv[y0:y1, x0:x1], x0, y0):
            if all(abs(c[0] - o[0]) > 4 or abs(c[1] - o[1]) > 4 for o in cands):
                cands.append(c)
    cands.sort(key=lambda c: -c[2])
    return cands[:BALL_MAX] if limit else cands


def _window_candidates(hsv: np.ndarray, ox: int, oy: int) -> list[tuple[float, float, float, float]]:
    """画面の一部（左上が (ox, oy)）で、ボールの候補を探す。"""
    green = cv2.inRange(hsv, *BALL_GREEN) | cv2.inRange(hsv, *BALL_GREEN_DARK)
    red = cv2.inRange(hsv, *BALL_RED[0]) | cv2.inRange(hsv, *BALL_RED[1])
    white = cv2.inRange(hsv, *BALL_WHITE)
    cyan = cv2.inRange(hsv, *HAIR_CYAN)
    lx0, ly0, lx1, ly1 = _LOGO
    for m in (green, red, white):
        m[max(0, ly0 - oy):max(0, ly1 - oy), max(0, lx0 - ox):max(0, lx1 - ox)] = 0
    red_white = cv2.dilate(red, _K5) & cv2.dilate(white, _K5)
    seed = green | red_white
    roi = cv2.dilate(seed | red & cv2.dilate(seed, _K7), _K7)
    roi[roi > 0] = 1
    n, lab, st, cen = cv2.connectedComponentsWithStats(roi)
    cands = []
    for i in range(1, n):
        area = st[i, 4]
        w, h = st[i, 2], st[i, 3]
        if area < 60 or w > 60 or h > 60:
            continue
        sx, sy = st[i, 0], st[i, 1]
        comp = lab[sy:sy + h, sx:sx + w] == i

        def count(m: np.ndarray) -> int:
            return int(np.count_nonzero(m[sy:sy + h, sx:sx + w][comp]))

        r = count(red)
        if count(cyan) > HAIR_MAX and r < BALL_RED_MIN:
            continue
        by_green = count(green) >= BALL_GREEN_MIN
        by_red = (not by_green and r >= BALL_RED_MIN and count(red_white) >= BALL_RW_MIN
                  and _round_ball((red | white | green)[sy:sy + h, sx:sx + w], comp))
        if not (by_green or by_red):
            continue
        cands.append((float(cen[i, 0]) + ox, float(cen[i, 1]) + oy, float(area), 1.0 if by_green else 0.0))
    return cands


def _round_ball(colored: np.ndarray, comp: np.ndarray) -> bool:
    """赤と白で見つけた塊が、ボールらしい丸か。

    赤・白・緑の画素（膨らませる前）のひと続きのうち、この塊で一番大きいものが、ボールの大きさで丸く詰まって
    いればボール。白い服のアバターや白線とつながると大きすぎ、赤い棒や線は細くて四角を埋めないので外れる。
    """
    m = cv2.morphologyEx(((colored > 0) & comp).astype(np.uint8), cv2.MORPH_CLOSE, _K3)  # 模様のすき間を埋める
    n, _lab, st, _cen = cv2.connectedComponentsWithStats(m, connectivity=8)
    if n <= 1:
        return False
    k = 1 + int(np.argmax(st[1:, 4]))
    w, h, a = int(st[k, 2]), int(st[k, 3]), int(st[k, 4])
    lo, hi = BALL_SIZE
    if not (lo <= w <= hi and lo <= h <= hi) or max(w, h) > BALL_ASPECT * min(w, h):
        return False
    return a >= BALL_FILL * w * h


# ボールのトレイルは、最後に触れたチームの色で半透明に描かれる。触れるとトレイル全体がその色に変わる。
# 半透明なので、下がコート（橙）か床（水色）かで見え方が違う。HSV（OpenCV）での範囲:
#   青: コート上は紫（色相 128〜165・彩度 50〜150）、床上は明るい水色（色相 100〜120・彩度 90〜155・明度 235〜）
#   赤: コート上は赤みの強い橙（色相 〜13・彩度 165〜・明度 238〜。コートは色相 16・明度 〜235）、
#       床上は灰色がかった薄紫（色相 105〜145・彩度 12〜60・明度 190〜232。床は色相 93・彩度 168）
TRAIL_R = (10, 44)  # ボールの中心から数える輪（px）
TRAIL_CIRCLE_CLEAR = 42  # 足元円の中心からこの距離の内側は数えない（円そのものとアバター）


def _trail_counts(hsv: np.ndarray, x: float, y: float, circles: list[tuple[float, float]]) -> tuple[int, int]:
    """ボールのまわりの輪で、青のトレイルらしい画素と赤のトレイルらしい画素の数。"""
    r0, r1 = TRAIL_R
    xi, yi = int(round(x)), int(round(y))
    y0, y1 = max(0, yi - r1), min(hsv.shape[0], yi + r1 + 1)
    x0, x1 = max(0, xi - r1), min(hsv.shape[1], xi + r1 + 1)
    p = hsv[y0:y1, x0:x1].astype(np.int16)
    if p.size == 0:
        return 0, 0
    yy, xx = np.mgrid[y0:y1, x0:x1]
    d = np.hypot(xx - x, yy - y)
    ok = (d >= r0) & (d <= r1)
    for cx, cy in circles:
        if abs(cx - x) < r1 + TRAIL_CIRCLE_CLEAR and abs(cy - y) < r1 + TRAIL_CIRCLE_CLEAR:
            ok &= np.hypot(xx - cx, yy - cy) > TRAIL_CIRCLE_CLEAR
    h, s, v = p[..., 0], p[..., 1], p[..., 2]
    blue = ((h >= 128) & (h <= 165) & (s >= 50) & (s <= 150) & (v >= 170)) | (
        (h >= 100) & (h <= 120) & (s >= 90) & (s <= 155) & (v >= 235)
    )
    red = (((h <= 13) | (h >= 172)) & (s >= 165) & (v >= 238)) | (
        (h >= 105) & (h <= 145) & (s >= 12) & (s <= 60) & (v >= 190) & (v <= 232)
    )
    return int((blue & ok).sum()), int((red & ok).sum())


# ---------------------------------------------------------------- 1 フレーム

# トレイルの先端（ボール）。トレイルはボールの後ろに伸びる細長い帯で、ボールの側が太く、尾の側ほど細い。
# 色だけでは、ボールに似た色のアバターの体（緑の服・赤と白の服など）を候補にしてしまい、そちらを追うことがある。
# 飛んでいるボールにはかならずトレイルが付くので、トレイルの太い端にボールの色があれば、それを確かなボールとする。
# トレイルの色の範囲は _trail_counts と同じ。半分の大きさで探す（px は半分の大きさ）。
TRAIL_PIECE_MIN = 15  # ひと続きの画素がこれより少ない切れ端は見ない
TRAIL_LEN_MIN = 20  # 帯の長さ（全体の 40 px）
TRAIL_ELONG = 4.0  # 長さ方向の広がりが、幅方向のこの倍以上（足元円やアバターの塊は 1〜2）
TRAIL_GAP = (120, 8)  # 先端の先、この距離（長さ方向, 横方向）に同じ色の帯が続いていれば、途中で切れただけ
TRAIL_CIRCLE_CLEAR_HALF = 27  # 足元円（帯と同じ色の輪）とそのぼかしは、中心からこの内側（全体の 54 px）を見ない
TRAIL_BALL_R = 20  # 先端のまわりで、ボールの色を探す半径（全体の px）
TRAIL_BALL_STEP = 6  # 先端からボールの中心までの目安（半分の大きさの px）
TRAIL_BALL_RED = 8  # ボールの赤がこれだけあり、
TRAIL_BALL_WHITE = (25, 300)  # 白がこの範囲（白線やアバターの白い服が入ると多すぎる）
TRAIL_MATCH_PX = 20  # 色で見つけた候補がこれ以内にあれば、それをトレイルの先端のボールとする


def _trail_masks(hs: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """（半分の大きさの HSV から）青のトレイルらしい画素と、赤のトレイルらしい画素（0 / 255）。"""
    blue = cv2.inRange(hs, (128, 50, 170), (165, 150, 255)) | cv2.inRange(hs, (100, 90, 235), (120, 155, 255))
    red = (cv2.inRange(hs, (0, 165, 238), (13, 255, 255)) | cv2.inRange(hs, (172, 165, 238), (179, 255, 255))
           | cv2.inRange(hs, (105, 12, 190), (145, 60, 232)))
    return blue, red


def _trail_heads(hs: np.ndarray, circles: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """トレイルの太い端の少し先（ボールがあるはずの所）を、全体の px で返す。"""
    H, W = hs.shape[:2]
    keep = np.full((H, W), 255, np.uint8)
    for cx, cy in circles:
        cv2.circle(keep, (int(round(cx / 2)), int(round(cy / 2))), TRAIL_CIRCLE_CLEAR_HALF, 0, -1)
    lx0, ly0, lx1, ly1 = (v // 2 for v in _LOGO)
    keep[ly0:ly1, lx0:lx1] = 0
    out = []
    blue, red = _trail_masks(hs)
    m = cv2.bitwise_or(blue, red, mask=keep)  # 2 色まとめて 1 回で数える（チームの色は使わない）
    n, lab, st, _cen = cv2.connectedComponentsWithStats(m, connectivity=8)
    pieces = []
    for i in range(1, n):
        if st[i, 4] < TRAIL_PIECE_MIN or max(st[i, 2], st[i, 3]) < TRAIL_LEN_MIN * 0.7:
            continue
        x0, y0, w, h = st[i, :4]
        ys, xs = np.nonzero(lab[y0:y0 + h, x0:x0 + w] == i)
        p = np.c_[xs + x0, ys + y0].astype(np.float32)
        mu = p.mean(0)
        ev, evec = np.linalg.eigh(np.cov((p - mu).T))
        if ev[1] < TRAIL_ELONG ** 2 * max(float(ev[0]), 0.25):
            continue
        d = evec[:, 1]
        t = (p - mu) @ d
        lo, hi = float(t.min()), float(t.max())
        if hi - lo < TRAIL_LEN_MIN:
            continue
        q = 0.25 * (hi - lo)
        if (t >= hi - q).sum() < (t <= lo + q).sum():  # 太い方を先端に
            d, t, lo, hi = -d, -t, -hi, -lo
        side = np.array([-d[1], d[0]])
        head = mu + d * hi + side * float(((p[t >= hi - 0.25 * (hi - lo)] - mu) @ side).mean())
        pieces.append((head, d, mu))
    for k, (head, d, _mu) in enumerate(pieces):
        side = np.array([-d[1], d[0]])
        cont = any(
            0 < (mu2 - head) @ d < TRAIL_GAP[0] and abs((mu2 - head) @ side) < TRAIL_GAP[1]
            for j, (_h2, _d2, mu2) in enumerate(pieces) if j != k
        )
        if not cont:
            b = head + d * TRAIL_BALL_STEP
            out.append((float(b[0]) * 2, float(b[1]) * 2))
    return out


def _ball_at_head(hsv: np.ndarray, x: float, y: float) -> tuple[float, float, float] | None:
    """トレイルの先端のまわりにボールの色（赤と白）があれば、その色の重心と画素数。"""
    r = TRAIL_BALL_R
    xi, yi = int(round(x)), int(round(y))
    y0, y1 = max(0, yi - r), min(hsv.shape[0], yi + r + 1)
    x0, x1 = max(0, xi - r), min(hsv.shape[1], xi + r + 1)
    p = hsv[y0:y1, x0:x1]
    if p.size == 0:
        return None
    yy, xx = np.mgrid[y0:y1, x0:x1]
    disk = np.hypot(xx - x, yy - y) <= r
    red = (cv2.inRange(p, *BALL_RED[0]) | cv2.inRange(p, *BALL_RED[1])) > 0
    white = cv2.inRange(p, (0, 0, 190), (179, 60, 255)) > 0
    green = (cv2.inRange(p, *BALL_GREEN) | cv2.inRange(p, *BALL_GREEN_DARK)) > 0
    nr, nw = int((red & disk).sum()), int((white & disk).sum())
    if nr < TRAIL_BALL_RED or not (TRAIL_BALL_WHITE[0] <= nw <= TRAIL_BALL_WHITE[1]):
        return None
    m = (red | white | green) & disk
    return float(xx[m].mean()), float(yy[m].mean()), float(m.sum())


def _with_trail_heads(cands: list[tuple[float, float, float, float]], hsv: np.ndarray, hs: np.ndarray,
                      circles: list[tuple[float, float]]) -> list[tuple[float, float, float, float]]:
    """色で見つけた候補に、トレイルの先端のボールを足す。トレイルの先端の候補は 4 つめを 2 にして先頭に置く。"""
    heads = []
    for hx, hy in _trail_heads(hs, circles):
        b = _ball_at_head(hsv, hx, hy)
        if b is None:
            continue
        bx, by, area = b
        near = [i for i, c in enumerate(cands) if abs(c[0] - bx) <= TRAIL_MATCH_PX and abs(c[1] - by) <= TRAIL_MATCH_PX]
        if near:
            i = min(near, key=lambda i: (cands[i][0] - bx) ** 2 + (cands[i][1] - by) ** 2)
            c = cands.pop(i)
            heads.append((c[0], c[1], c[2], 2.0))
        else:
            heads.append((bx, by, area, 2.0))
    return (heads + cands)[:BALL_MAX]


def detect_frame(ov: np.ndarray, sb: np.ndarray):
    small = cv2.resize(ov, (OV_W // 2, OV_H // 2), interpolation=cv2.INTER_AREA)
    hs = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    masks = {
        "blue": cv2.inRange(hs, (105, 35, 150), (160, 255, 255)),
        "red": cv2.inRange(hs, (0, 50, 170), (8, 255, 255))
        | cv2.inRange(hs, (165, 50, 170), (179, 255, 255)),
    }
    lx0, ly0, lx1, ly1 = (v // 2 for v in _LOGO)
    hsv = cv2.cvtColor(ov, cv2.COLOR_BGR2HSV)
    ms = []
    for team in TEAMS:
        m = masks[team].astype(np.float32) * (1.0 / 255.0)
        m[ly0:ly1, lx0:lx1] = 0
        ms.append(m)
    circles = []
    for ti, score in enumerate(_ring_scores(*ms)):
        for x, y, s in _ring_peaks(score):
            circles.append((ti, x, y, s, _appearance(ov, x, y)))
    centers = [(x, y) for _ti, x, y, _s, _f in circles]
    cands = _with_trail_heads(_ball_candidates(hsv, hs, limit=False), hsv, hs, centers)
    balls = [(x, y, a, *_trail_counts(hsv, x, y, centers), k) for x, y, a, k in cands]
    score = read_score(sb)
    return circles, balls, score


# ---------------------------------------------------------------- 一括

def _lower_priority() -> None:
    """検出の子プロセスの優先度を下げる（VRChat や画面の操作に CPU を先に回す）。

    空いている CPU は今までどおり使うので、ほかに何も動いていなければ解析の速さは変わらない。
    子の ffmpeg も BELOW_NORMAL で起動する。
    """
    try:
        if sys.platform == "win32":
            import ctypes

            BELOW_NORMAL = 0x4000
            k32 = ctypes.windll.kernel32
            k32.SetPriorityClass(k32.GetCurrentProcess(), BELOW_NORMAL)
        else:
            os.nice(5)
    except (OSError, AttributeError):
        pass


def _detect_chunk(args):
    path, info_t, start, count, out_path, crop = args
    cv2.setNumThreads(1)
    info = VideoInfo(*info_t)
    circ_rows, feats, ball_rows = [], [], []
    scores = np.full((count, 2), -1, np.int16)
    done = 0
    for i, (ov, sb) in enumerate(read_frames(path, info, start, count, tuple(crop))):
        f = start + i
        circles, balls, score = detect_frame(ov, sb)
        for ti, x, y, s, feat in circles:
            circ_rows.append((f, ti, x, y, s))
            feats.append(feat)
        for x, y, a, tb, tr, k in balls:
            ball_rows.append((f, x, y, a, tb, tr, k))
        scores[i] = [-1 if v is None else v for v in score]
        done = i + 1
        if done % 30 == 0:
            _progress_write(out_path, done)
    # 途中で止める（録画のあいだ休む・アプリを閉じる）と子プロセスごと終わらせるので、書きかけを完成品と
    # 見なさないよう、別名に書いてから置き換える
    tmp_path = out_path + ".tmp.npz"
    np.savez_compressed(
        tmp_path,
        circles=np.array(circ_rows, np.float32).reshape(-1, 5),
        feats=np.array(feats, np.float32).reshape(-1, FEAT_DIM),
        balls=np.array(ball_rows, np.float32).reshape(-1, BALL_COLS),
        scores=scores[:done],
        start=np.int64(start),
        count=np.int64(done),
    )
    os.replace(tmp_path, out_path)
    _progress_write(out_path, done, final=True)
    return out_path


def _progress_write(out_path: str, done: int, final: bool = False) -> None:
    p = Path(out_path + ".progress")
    p.write_text(f"{done}{' done' if final else ''}")


def run_detection(
    video: str | Path,
    start: int,
    end: int,
    out_dir: Path,
    workers: int | None = None,
    on_progress: Callable[[float], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> Path:
    """start〜end（含む）を並列に検出して out_dir/detections.npz にまとめる。

    スコア帯は、呼んだスレッドで使っている配置（camera_layout.use）の位置から切り抜く。

    途中で止めても、終わったチャンクは out_dir/chunks に残り、再実行で飛ばす。
    """
    info = probe(video)
    out_dir.mkdir(parents=True, exist_ok=True)
    chunk_dir = out_dir / "chunks"
    chunk_dir.mkdir(exist_ok=True)
    total = end - start + 1
    chunk = CHUNK_FRAMES
    crop = camera_layout.current().scoreboard_crop  # 子プロセスにはスレッドの配置が伝わらないので渡す
    jobs = []
    for s in range(start, end + 1, chunk):
        n = min(chunk, end + 1 - s)
        out = str(chunk_dir / f"c{s:08d}_{n}.npz")
        jobs.append((str(video), (info.width, info.height, info.fps, info.frames), s, n, out, crop))
    pending = [j for j in jobs if not Path(j[4]).exists()]
    workers = workers or max(1, min(8, (os.cpu_count() or 4) // 2))

    def progress():
        done = 0
        for j in jobs:
            if Path(j[4]).exists():
                done += j[3]
            else:
                p = Path(j[4] + ".progress")
                if p.exists():
                    try:
                        done += int(p.read_text().split()[0])
                    except (ValueError, IndexError):
                        pass
        return done / total

    if pending:
        with ProcessPoolExecutor(max_workers=workers, initializer=_lower_priority) as ex:
            futs = [ex.submit(_detect_chunk, j) for j in pending]
            import time

            while not all(f.done() for f in futs):
                if on_progress:
                    on_progress(progress())
                if should_stop and should_stop():
                    _kill_workers(ex)
                    raise InterruptedError("検出を止めました")
                time.sleep(0.5)
            for f in futs:
                f.result()
    if on_progress:
        on_progress(1.0)
    return merge_chunks([Path(j[4]) for j in jobs], out_dir / "detections.npz", start, total)


def _kill_workers(ex: ProcessPoolExecutor) -> None:
    """走っている子プロセスを終わらせる。

    cancel では走り出したチャンクは止まらず、終わるまで（1 チャンクで数十秒）CPU を使い続ける。
    録画のあいだ解析を休むときは、すぐに CPU を空けたいので子プロセスごと終わらせる。
    書きかけのチャンクは残らない（_detect_chunk は別名に書いてから置き換える）ので、再開で頭から読み直す。
    子の ffmpeg は、読み手が居なくなると書けなくなって終わる。

    待っているチャンクの取り消しはプール自身（cancel_futures）に任せ、こちらで f.cancel() しない。
    取り消し済みの Future が残ったまま子が消えると、Python 3.10 のプール管理スレッドが
    そこへ BrokenProcessPool を書き込もうとして InvalidStateError で落ちる（録画開始時の「思わぬ問題」）。
    shutdown は _processes を空にするので、子プロセスは先に控えておく。
    """
    procs = list((getattr(ex, "_processes", None) or {}).values())
    ex.shutdown(wait=False, cancel_futures=True)
    for proc in procs:
        try:
            proc.terminate()
        except (OSError, AttributeError):
            pass


def _pad_ball_rows(b: np.ndarray) -> np.ndarray:
    """列の少ない古いチャンクの列をそろえる。トレイルの列が無い（4 列）ものはトレイル 0、
    緑で見つけたかの列が無い（6 列まで）ものは 1（前は緑でしか見つけていなかった）で埋める。"""
    if b.shape[1] >= BALL_COLS:
        return b
    if b.shape[1] < 6:
        b = np.hstack([b, np.zeros((len(b), 6 - b.shape[1]), b.dtype)])
    return np.hstack([b, np.ones((len(b), BALL_COLS - b.shape[1]), b.dtype)])


def merge_chunks(paths: list[Path], out: Path, start: int, total: int) -> Path:
    circles, feats, balls = [], [], []
    scores = np.full((total, 2), -1, np.int16)
    for p in paths:
        d = np.load(p)
        circles.append(d["circles"])
        feats.append(d["feats"])
        balls.append(_pad_ball_rows(d["balls"]))
        s = int(d["start"]) - start
        scores[s : s + int(d["count"])] = d["scores"]
    c = np.concatenate(circles)
    f = np.concatenate(feats)
    b = np.concatenate(balls)
    # フレームは試合開始=0 に直す
    c[:, 0] -= start
    b[:, 0] -= start
    np.savez_compressed(out, circles=c, feats=f, balls=b, scores=scores, start=np.int64(start))
    return out


if __name__ == "__main__":
    v = sys.argv[1]
    s, e = int(sys.argv[2]), int(sys.argv[3])
    out = Path(sys.argv[4])
    import time

    t = time.time()
    run_detection(v, s, e, out, on_progress=lambda p: print(f"\r{p * 100:5.1f}%", end="", flush=True))
    print(f"\n{time.time() - t:.1f}s")
