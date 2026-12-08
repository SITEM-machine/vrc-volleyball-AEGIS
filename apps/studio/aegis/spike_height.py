"""スパイクの打点の高さと、高打点スパイク（アンテナより上で触ったスパイク）の判定。

見下ろしは正射影なので、ボールの床の上の位置 (u, v) は分かるが高さは分からない。そこで横カメラ
（side_camera）で、(u, v) の真上の線を横画像に写し、その線の近くでボールを探して、写った行から高さを読む。

横画像のボールは小さく暗い（赤・緑・白の縞）。客席やスコアの赤い数字と取り違えないよう、
スパイクの前後の横画像の中央値を背景にして、背景と違う所だけを見る。そのうえで、赤と緑が
となり合う小さな塊をボールとする。

打点の高さは、スパイクのフレームでのボールの高さ。打つ前のボールはトスでなめらかに動くので、
スパイクまでの数コマで見えたボールを一直線にならべ、スパイクのフレームでの値を読む。
人の服やスコアの数字を取り違えた塊は、その線から外れるので使わない。
"""
from __future__ import annotations

import json
from pathlib import Path

import cv2
import numpy as np

from . import court, side_camera
from .timebase import BASE_FPS, frames


def __getattr__(name: str):
    if name == "ANTENNA_TOP":  # アンテナの先の高さ（マス）。カメラ配置ごとに横画像から読んだ値
        return side_camera.antenna_top()
    raise AttributeError(name)


VERSION = 1  # 求め方を変えたら上げる（保存した高さを読み直す）

# コマ数は 30fps での値。使うところで timebase で映像の fps に直す
BG_BEFORE = 24  # 背景（中央値）に使う、スパイクより前のコマ数
BG_AFTER = 5  # 同じく後
LOOK_BEFORE = 8  # 打点を求めるのに見る、スパイクより前のコマ数
MIN_SEEN = 3  # そのうちボールが見えて一直線に並ぶ必要があるコマ数
LINE_TOL = 0.3  # 一直線とみなす高さのずれ（マス）
MAX_SLOPE = 0.6  # トスの 1 コマあたりの高さの変化の上限（マス、30fps）
SEARCH_U = 1.5  # 横画像でボールを探す幅（見下ろしの位置からの縦軸のずれ、マス）
SEARCH_H = (3.5, 11.0)  # 探す高さの範囲（マス）。スパイクはネット（約 5 マス）を越えるので、人の胴より低い所は見ない
FG_DIFF = 45  # 背景との色の差（BGR の差の和）がこれより大きい所だけを見る
BLOB_MAX = 30  # ボールの塊の大きさの上限（FHD の横画像 px）


def side_half(img: np.ndarray) -> np.ndarray:
    """2 画面並列の 1 コマから、横（右半分）を FHD の横画像にして返す。"""
    h, w = img.shape[:2]
    side = img[:, w // 2:]
    if side.shape[1] != side_camera.SIDE_W or side.shape[0] != side_camera.SIDE_H:
        side = cv2.resize(side, (side_camera.SIDE_W, side_camera.SIDE_H), interpolation=cv2.INTER_AREA)
    return side


def find_balls(side: np.ndarray, background: np.ndarray, u: float, v: float) -> list[tuple[float, float]]:
    """横画像で、(u, v) の真上の線の近くに写ったボールらしい塊の中心 (x, y) の列。"""
    xa, _ = side_camera.to_side(u - SEARCH_U, v, 0.0)
    xb, _ = side_camera.to_side(u + SEARCH_U, v, 0.0)
    _, yt = side_camera.to_side(u, v, SEARCH_H[1])
    _, yb = side_camera.to_side(u, v, SEARCH_H[0])
    x0, x1 = int(max(0, min(xa, xb))), int(min(side.shape[1], max(xa, xb)))
    y0, y1 = int(max(0, yt)), int(min(side.shape[0], yb))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return []
    roi = side[y0:y1, x0:x1]
    fg = np.abs(roi.astype(np.int16) - background[y0:y1, x0:x1].astype(np.int16)).sum(axis=2) > FG_DIFF
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    h, s, val = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    red = ((h <= 10) | (h >= 168)) & (s >= 80) & (val >= 60) & fg
    green = (h >= 40) & (h <= 95) & (s >= 40) & (val >= 35) & fg
    k = np.ones((5, 5), np.uint8)
    both = cv2.dilate(red.astype(np.uint8), k) & cv2.dilate(green.astype(np.uint8), k)
    n, _lab, st, cen = cv2.connectedComponentsWithStats(both)
    out = []
    for i in range(1, n):
        if st[i, 4] < 4 or st[i, 2] > BLOB_MAX or st[i, 3] > BLOB_MAX:
            continue
        out.append((float(cen[i][0]) + x0, float(cen[i][1]) + y0))
    return out


def _uv(ball: np.ndarray, g: int) -> tuple[float, float] | None:
    if not (0 <= g < len(ball)) or np.isnan(ball[g]).any():
        return None
    return court.to_court(float(ball[g][0]), float(ball[g][1]))


def contact_height(sides: dict[int, np.ndarray], ball: np.ndarray, f: int, fps: float = BASE_FPS) -> float | None:
    """スパイクのフレーム f の打点の高さ（マス）。sides はフレーム → FHD の横画像（f の前後を含む）。

    背景は、渡された横画像の中央値。打つ前のボール（トス）は、横画像でもなめらかに動くので、
    f までの LOOK_BEFORE コマに見えたボールらしい塊から、高さが時間に対してほぼ一直線に並ぶ組を選び
    （人の服やスコアの数字を取り違えた塊を外す）、その線の f での値を打点とする。
    そろった塊が MIN_SEEN に満たなければ、分からない（None）とする。
    """
    if not sides:
        return None
    keys = sorted(sides)
    background = np.median(np.stack([sides[k] for k in keys[::2]]), axis=0).astype(np.uint8)
    pts: list[tuple[int, float]] = []
    for g in range(f - frames(LOOK_BEFORE, fps), f + 1):
        uv = _uv(ball, g)
        if uv is None or g not in sides:
            continue
        for _x, y in find_balls(sides[g], background, *uv):
            pts.append((g, side_camera.height_at(uv[0], uv[1], y)))
    return fit_contact(pts, f, fps)


def fit_contact(pts: list[tuple[int, float]], f: int, fps: float = BASE_FPS) -> float | None:
    """(フレーム, 高さ) の塊から、一直線に並ぶ一番多い組を選び、その線の f での高さ。"""
    best = None
    tol = LINE_TOL
    for i, (ga, ha) in enumerate(pts):
        for gb, hb in pts[i:]:
            slope = 0.0 if gb == ga else (hb - ha) / (gb - ga)
            if abs(slope) * fps / BASE_FPS > MAX_SLOPE:
                continue
            ins = [(g, h) for g, h in pts if abs(ha + slope * (g - ga) - h) <= tol * (1 + abs(g - ga) / 4)]
            frames_seen = {g for g, _ in ins}
            if len(frames_seen) < MIN_SEEN:
                continue
            # 同じフレームに 2 つ入ったら、線に近い方だけを数える
            per = {}
            for g, h in ins:
                r = abs(ha + slope * (g - ga) - h)
                if g not in per or r < per[g][1]:
                    per[g] = (h, r)
            err = sum(r for _h, r in per.values())
            key = (len(per), -err)
            if best is None or key > best[0]:
                best = (key, per)
    if best is None:
        return None
    per = best[1]
    gs = np.array(sorted(per), float)
    hs = np.array([per[int(g)][0] for g in gs])
    if len(set(gs)) >= 2:
        b, a = np.polyfit(gs, hs, 1)
    else:
        b, a = 0.0, float(hs[0])
    # 線から外して延ばしすぎない: 最後に見えたフレームから f まで
    return float(a + b * f)


def is_high(height: float | None) -> bool | None:
    """高打点スパイク（ボールの中心がアンテナの先より上）か。高さが分からなければ None。"""
    if height is None:
        return None
    return height > side_camera.antenna_top()


def window(f: int, fps: float = BASE_FPS) -> tuple[int, int]:
    """スパイクのフレーム f の高さを読むのに要るフレームの範囲（両端を含む）。"""
    return f - frames(BG_BEFORE, fps), f + frames(BG_AFTER, fps)


def measure(video: str | Path, start_frame: int, frame_list: list[int], ball: np.ndarray,
            fps: float = BASE_FPS, should_stop=None) -> dict[int, float | None]:
    """試合のフレーム番号（試合開始 = 0）のスパイクごとの打点の高さ。映像は 2 画面並列の元映像。"""
    out: dict[int, float | None] = {}
    if not frame_list:
        return out
    cap = cv2.VideoCapture(str(video))
    try:
        for f in sorted(set(frame_list)):
            if should_stop and should_stop():
                break
            a, b = window(f, fps)
            a = max(0, a)
            cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame + a)
            sides = {}
            for g in range(a, b + 1):
                ok, img = cap.read()
                if not ok:
                    break
                sides[g] = side_half(img)
            out[f] = contact_height(sides, ball, f, fps)
    finally:
        cap.release()
    return out


def attack_frames(data: dict | None) -> list[int]:
    """提案（rallies.json の中身）にあるスパイクのフレーム。"""
    if not data:
        return []
    return sorted({int(p["frame"]) for r in data.get("rallies", []) for p in r.get("plays", [])
                   if p.get("kind") == "attack" and p.get("frame") is not None})


# ---------------------------------------------------------------- 試合フォルダに残す

FILE_NAME = "spike_heights.json"


def load(folder: Path) -> dict[int, float | None]:
    """残してある打点の高さ（フレーム → マス）。求め方の版が違えば空。"""
    p = Path(folder) / FILE_NAME
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if d.get("version") != VERSION:
        return {}
    return {int(k): (None if v is None else float(v)) for k, v in d.get("heights", {}).items()}


def save(folder: Path, heights: dict[int, float | None]) -> None:
    p = Path(folder) / FILE_NAME
    tmp = p.with_suffix(".tmp")
    body = {"version": VERSION, "heights": {str(k): (None if v is None else round(v, 3)) for k, v in sorted(heights.items())}}
    tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


# ---------------------------------------------------------------- 見せ方

def label(height: float | None) -> str:
    """打点の高さの判定を、人に見せる言葉にする（高さの数字は出さない。ADR 0015）。"""
    high = is_high(height)
    if high is None:
        return "打点の高さは不明（横カメラでボールが隠れた）"
    return "高打点スパイク（アンテナより上）" if high else "打点はアンテナより下"


def block_note(height: float | None, reached: bool | None) -> str:
    """理想ブロック位置と並べて読む一言。位置どおりでも抜けやすい球だったかを添える。"""
    high = is_high(height)
    if high is None:
        return ""
    if high:
        return "位置どおりでも上を抜けやすい" if reached else "抜けやすいうえ位置もずれ"
    return "手が届く高さ（位置どおりなら防げた）" if reached is False else ""
