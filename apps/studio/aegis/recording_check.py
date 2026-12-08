"""テスト録画を確かめる（撮影前の確認、ADR 0200）。

数秒〜数十秒のテスト録画を読み、AEGIS で解析できる形で撮れているかを判定する。
ダメなときは「何を直せばよいか」まで人に見せる文で返す。画面（Qt）には依存しない。

見るのは次のとおり。
- 形式: mp4、解像度（3840×1080 / 7680×2160）、fps（30 / 60）
- 左（見下ろし）: 映像が来ているか、コートが決め打ちの位置（court.py）にあるか、左右が逆でないか
- 右（横）: 映像が来ているか、いまのカメラ配置（camera_layout.CURRENT）で撮れているか、スコア表示が読めるか

判定はいまの標準の配置に対して行う（古い配置の録画は、取り込めても撮影の確認としては直してもらう）。
"""
from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from . import camera_layout, court
from .detect import ffmpeg_exe, probe
from .scoreboard import read_score

SIZES = ((3840, 1080), (7680, 2160))
FPS = (30, 60)
SAMPLES = 5
# コートの中心がこれ以上ずれていたら解析が合わない（マス 1 つ ≈ 34 px の 3 分の 1 強）
MAX_SHIFT_PX = 12.0
# コートの大きさの比（オレンジ部分は白線のぶん少し小さく見える）
SCALE_RANGE = (0.95, 1.03)
BLANK_STD = 6.0

OK, WARN, NG = "ok", "warn", "ng"


@dataclass(frozen=True)
class Finding:
    level: str      # ok / warn / ng
    title: str
    fix: str = ""   # 直し方（ok のときは空）


@dataclass(frozen=True)
class CourtFit:
    found: bool
    dx: float = 0.0
    dy: float = 0.0
    scale: float = 1.0


def _court_mask(ov_bgr: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(ov_bgr, cv2.COLOR_BGR2HSV)
    return cv2.inRange(hsv, (5, 120, 120), (25, 255, 255)) > 0


def fit_court(ov_bgr: np.ndarray) -> CourtFit:
    """FHD の見下ろし画像で、オレンジのコート面が決め打ちの位置からどれだけずれているか。"""
    m = _court_mask(ov_bgr)
    cols = np.where(m.mean(axis=0) > 0.5)[0]
    rows = np.where(m.mean(axis=1) > 0.5)[0]
    if len(cols) < 200 or len(rows) < 100:
        return CourtFit(False)
    x0, x1, y0, y1 = cols[0], cols[-1], rows[0], rows[-1]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    ex, ey = (court.LEFT_X + court.RIGHT_X) / 2, (court.TOP_Y + court.BOTTOM_Y) / 2
    scale = ((x1 - x0) / (court.RIGHT_X - court.LEFT_X) + (y1 - y0) / (court.BOTTOM_Y - court.TOP_Y)) / 2
    return CourtFit(True, float(cx - ex), float(cy - ey), float(scale))


def _halves(frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """2 画面並列の 1 コマを、FHD の (左, 右) に分ける。"""
    h, w = frame.shape[:2]
    left, right = frame[:, : w // 2], frame[:, w // 2:]
    if (left.shape[1], left.shape[0]) != (1920, 1080):
        left = cv2.resize(left, (1920, 1080), interpolation=cv2.INTER_AREA)
        right = cv2.resize(right, (1920, 1080), interpolation=cv2.INTER_AREA)
    return left, right


def check_frames(frames: list[np.ndarray]) -> list[Finding]:
    """取り出したコマ（2 画面並列、BGR）から中身を判定する。"""
    with camera_layout.use(camera_layout.CURRENT):
        return _check_frames(frames)


def _check_frames(frames: list[np.ndarray]) -> list[Finding]:
    pairs = [_halves(f) for f in frames]
    out: list[Finding] = []

    left_blank = all(float(l.std()) < BLANK_STD for l, _ in pairs)
    right_blank = all(float(r.std()) < BLANK_STD for _, r in pairs)
    if left_blank and right_blank:
        return [Finding(
            NG, "左右とも映像が映っていません",
            "OBS に VRChat の映像が届いていません。Spout2 プラグインが入っているか、"
            "VRChat で VRCSender1 と VRCSender2 を送っているかを確かめてください。")]

    left_fits = [fit_court(l) for l, _ in pairs]
    right_fits = [fit_court(r) for _, r in pairs]
    found = [f for f in left_fits if f.found]
    swapped = False
    if left_blank:
        out.append(Finding(
            NG, "左（見下ろし）の映像が映っていません",
            "VRChat で VRCSender1（見下ろし）を送っているかを確かめてください。"))
    elif not found and sum(f.found for f in right_fits) > len(pairs) // 2:
        swapped = True
        out.append(Finding(
            NG, "左右が逆です（見下ろしが右に入っています）",
            "VRChat 側で、見下ろしを VRCSender1、横を VRCSender2 として送り直してください。"))
    elif len(found) <= len(pairs) // 2:
        out.append(Finding(
            NG, "左（見下ろし）にコートが見えません",
            "見下ろしのカメラがコート全体を真上から映しているかを確かめてください。"))
    else:
        dx = float(np.median([f.dx for f in found]))
        dy = float(np.median([f.dy for f in found]))
        sc = float(np.median([f.scale for f in found]))
        if abs(dx) > MAX_SHIFT_PX or abs(dy) > MAX_SHIFT_PX or not (SCALE_RANGE[0] <= sc <= SCALE_RANGE[1]):
            out.append(Finding(
                NG, f"コートの位置がずれています（横 {dx:+.0f}・縦 {dy:+.0f} px、大きさ {sc * 100:.0f}%）",
                "OBS の映像ソースの位置や大きさが変わっています。「撮影の準備」で「設定をやり直す」を押し、"
                "VRChat の見下ろしカメラも既定の位置に戻してください。"))
        else:
            out.append(Finding(OK, "左（見下ろし）: コートが正しい位置に映っています"))

    if swapped:
        pass  # 横の判定は、左右を直してからでないと意味がない
    elif right_blank:
        out.append(Finding(
            NG, "右（横）の映像が映っていません",
            "VRChat で VRCSender2（横）を送っているかを確かめてください。"))
    else:
        seen = camera_layout.detect([r for _, r in pairs])
        if seen is not None and seen is not camera_layout.CURRENT:
            out.append(Finding(
                NG, f"右（横）: カメラが{seen.label}の位置です",
                "VRChat のカメラが古い位置のままです。「試合を録画する」で「録画できる状態にする」を押し直すと、"
                "AEGIS が新しい位置のカメラを読み込ませます（手で読み込んでいるときは、「撮影の準備」の 4 で"
                "カメラ位置を入れ直してから、VRChat でインポートし直してください）。"))
            return out  # スコア帯の位置も配置で違うので、読めるかは直してから見る
        sx, sy, sw, sh = camera_layout.CURRENT.scoreboard_crop
        reads = [read_score(r[sy: sy + sh, sx: sx + sw]) for _, r in pairs]
        if any(b is not None and r is not None for b, r in reads):
            out.append(Finding(OK, "右（横）: スコア表示が読めます"))
        else:
            out.append(Finding(
                WARN, "右（横）: スコア表示が読めません",
                "横のカメラにコート奥のスコアボードが映っているかを確かめてください。"
                "スコアが読めないと、得点とラリーの区切りが取れません。"))
    return out


def check_format(width: int, height: int, fps: float, path: Path | None = None) -> list[Finding]:
    out = []
    if path is not None and path.suffix.lower() != ".mp4":
        out.append(Finding(NG, f"mp4 ではありません（{path.suffix}）",
                           "「撮影の準備」で「設定をやり直す」を押すと、mp4 で録画されます。"))
    if (width, height) in SIZES:
        out.append(Finding(OK, f"解像度: {width}×{height}"))
    else:
        out.append(Finding(NG, f"解像度が {width}×{height} です（3840×1080 が必要）",
                           "OBS を AEGIS 用プロファイルで開いているかを確かめてください。"
                           "「撮影の準備」で「設定をやり直す」を押すと直ります。"))
    near = min(FPS, key=lambda f: abs(f - fps))
    if abs(near - fps) < 0.5:
        out.append(Finding(OK, f"fps: {near}"))
    else:
        out.append(Finding(NG, f"fps が {fps:.1f} です（30 か 60 が必要）",
                           "「撮影の準備」で「設定をやり直す」を押すと 60fps になります。"))
    return out


def _grab(path: Path, t: float, width: int, height: int) -> np.ndarray | None:
    w, h = (3840, 1080) if width >= 3840 else (width, height)
    cmd = [ffmpeg_exe(), "-v", "error", "-nostdin", "-ss", f"{t:.3f}", "-i", str(path),
           "-frames:v", "1", "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    buf = subprocess.run(cmd, capture_output=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    if len(buf) != w * h * 3:
        return None
    return np.frombuffer(buf, np.uint8).reshape(h, w, 3)


def layout_of(path: str | Path, start: int, end: int, fps: float, samples: int = SAMPLES) -> camera_layout.Layout:
    """録画の start〜end フレームが、どのカメラ配置で撮られたか。見分けられなければ、いまの標準とみなす。

    取り込みのときに試合へ書く（古い配置の録画を、あとから取り込んでも正しく解析できるように。ADR 0218）。
    """
    path = Path(path)
    try:
        info = probe(path)
    except Exception:  # noqa: BLE001
        return camera_layout.CURRENT
    span = max(0, end - start)
    times = [(start + span * (i + 1) / (samples + 1)) / fps for i in range(samples)]
    sides = []
    for t in times:
        f = _grab(path, t, info.width, info.height)
        if f is not None:
            sides.append(_halves(f)[1])
    return camera_layout.detect(sides) or camera_layout.CURRENT


def check(path: str | Path) -> list[Finding]:
    """録画ファイルを判定する。読めないときも Finding で返す。"""
    path = Path(path)
    try:
        info = probe(path)
    except Exception:  # noqa: BLE001 ffprobe の失敗はまとめて「読めない」
        return [Finding(NG, "この録画は読めませんでした",
                        "録画が終わる前のファイル（OBS で録画停止を押していない）か、壊れている可能性があります。")]
    out = check_format(info.width, info.height, info.fps, path)
    if (info.width, info.height) not in SIZES and info.width < 2 * info.height:
        return out  # 2 画面並列ではないので中身は見ない
    dur = info.frames / info.fps if info.fps else 0
    times = [dur * (i + 1) / (SAMPLES + 1) for i in range(SAMPLES)] if dur > 0 else [0.0]
    frames = [f for f in (_grab(path, t, info.width, info.height) for t in times) if f is not None]
    if not frames:
        out.append(Finding(NG, "映像のコマを取り出せませんでした", "録画が壊れている可能性があります。撮り直してください。"))
        return out
    return out + check_frames(frames)


def passed(findings: list[Finding]) -> bool:
    return all(f.level != NG for f in findings)
