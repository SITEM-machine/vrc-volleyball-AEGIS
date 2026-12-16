"""見直した試合を 1 本の動画（mp4）に書き出すための、画面に依らない部分（ADR 0248）。

書き出す動画は、ラリーごとに見直し画面の右側（2 画面の映像・作戦ボード・ラリーの情報）を 1 コマずつ描いたもの。
最後に守備の採点（1 人 1 枚）を付けられる。描くのは画面側（aegis/ui/export.py）、ここはラリーの選び方と
ffmpeg への渡し方だけ。

配布版の ffmpeg は LGPL のビルドなので x264 が無い。PC の GPU の H.264（NVENC・QuickSync・AMF）、
Windows の Media Foundation、OpenH264 の順に試し、どれも使えなければ ffmpeg 内蔵の MPEG-4 Part 2 で書く。
"""
from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

OUT_W, OUT_H = 1920, 1080  # 書き出す動画の大きさ（上半分が 2 画面の映像、下半分が作戦ボードとラリーの情報）
GRADE_SEC = 6.0  # 守備の採点 1 人あたりの長さ（秒）
PAD_SEC = 2.0  # ラリーの開始の前・終了の後に足す余裕（秒）。となりのラリーには入らない
TITLE_SEC = 1.0  # ラリーの頭に出す見出しの長さ（秒）。映像は止めて上に見出しを重ねる


@dataclass(frozen=True)
class Encoder:
    name: str
    args: tuple[str, ...]
    label: str


# 試す順。H.264 は大抵の再生ソフト・SNS でそのまま開ける。最後の mpeg4 は ffmpeg に必ず入っている
ENCODERS = [
    Encoder("h264_nvenc", ("-pix_fmt", "yuv420p", "-preset", "p5", "-rc", "vbr", "-cq", "23", "-b:v", "0"), "NVIDIA の H.264"),
    Encoder("h264_qsv", ("-pix_fmt", "nv12", "-global_quality", "23"), "Intel の H.264"),
    Encoder("h264_amf", ("-pix_fmt", "nv12", "-quality", "balanced", "-rc", "cqp", "-qp_i", "22", "-qp_p", "24"), "AMD の H.264"),
    Encoder("h264_mf", ("-pix_fmt", "nv12", "-b:v", "10M"), "Windows の H.264"),
    Encoder("libopenh264", ("-pix_fmt", "yuv420p", "-b:v", "10M"), "OpenH264"),
    Encoder("mpeg4", ("-pix_fmt", "yuv420p", "-q:v", "3"), "MPEG-4"),
]


def _no_window() -> dict:
    """Windows で ffmpeg の黒い窓を出さない。"""
    if sys.platform == "win32":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def listed_encoders(ffmpeg: str, run=subprocess.run) -> set[str]:
    """ffmpeg -encoders に載っている映像エンコーダの名前。"""
    try:
        out = run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=20, **_no_window()).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    names = set()
    for line in out.splitlines():
        m = re.match(r"\s*V[\w.]{5}\s+(\S+)", line)
        if m:
            names.add(m.group(1))
    return names


def works(ffmpeg: str, enc: Encoder, run=subprocess.run) -> bool:
    """小さな絵を数コマ書いてみて、その PC で本当に使えるか（GPU が無いと載っていても失敗する）。"""
    cmd = [ffmpeg, "-hide_banner", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=c=black:s=320x240:r=30",
           "-frames:v", "5", "-c:v", enc.name, *enc.args, "-f", "null", "-"]
    try:
        return run(cmd, capture_output=True, timeout=30, **_no_window()).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def pick_encoder(ffmpeg: str, run=subprocess.run) -> Encoder:
    listed = listed_encoders(ffmpeg, run)
    for enc in ENCODERS[:-1]:
        if enc.name in listed and works(ffmpeg, enc, run):
            return enc
    return ENCODERS[-1]


def ffmpeg_cmd(ffmpeg: str, out: str | Path, fps: float, enc: Encoder, w: int = OUT_W, h: int = OUT_H) -> list[str]:
    """標準入力から RGB の生のコマ（QImage の RGB888 そのまま）を受け取り、mp4 に書く。"""
    return [ffmpeg, "-hide_banner", "-v", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", f"{fps:g}", "-i", "-",
            "-an", "-c:v", enc.name, *enc.args, "-movflags", "+faststart", str(out)]


def pick_rallies(rallies: list[dict], confirmed_only: bool = True) -> list[int]:
    """書き出すラリーの番号（0 始まり、試合の順）。映像の場面が無いラリー（補った 1 点）は書けないので外す。"""
    out = []
    for i, r in enumerate(rallies):
        if r.get("start") is None or r.get("end") is None:
            continue
        if confirmed_only and r.get("provisional", True):
            continue
        out.append(i)
    return out


def spans(rallies: list[dict], picked: list[int], fps: float, frame_count: int) -> list[tuple[int, int]]:
    """書き出すラリーごとの (最初のコマ, 最後のコマ)。開始の PAD_SEC 前から終了の PAD_SEC 後まで。

    映像の端と、となりのラリー（映像の場面があるもの）の中には入らない。"""
    pad = int(round(PAD_SEC * fps))
    shown = [r for r in rallies if r.get("start") is not None and r.get("end") is not None]
    out = []
    for i in picked:
        r = rallies[i]
        a, b = max(0, r["start"] - pad), min(frame_count - 1, r["end"] + pad)
        for o in shown:
            if o is r:
                continue
            if o["end"] < r["start"]:
                a = max(a, o["end"] + 1)
            elif o["start"] > r["end"]:
                b = min(b, o["start"] - 1)
        out.append((a, b))
    return out


def frame_total(rallies: list[dict], picked: list[int], fps: float, frame_count: int, players_with_grade: int = 0) -> int:
    """書き出すコマの数（進み具合の分母）。"""
    n = sum(b - a + 1 for a, b in spans(rallies, picked, fps, frame_count))
    n += len(picked) * title_frames(fps)
    n += players_with_grade * grade_frames(fps)
    return n


def title_frames(fps: float) -> int:
    return int(round(TITLE_SEC * fps))


def grade_frames(fps: float) -> int:
    return int(round(GRADE_SEC * fps))


def default_name(match_name: str) -> str:
    """保存の初期のファイル名。Windows で使えない文字は _ にする。"""
    base = re.sub(r'[\\/:*?"<>|]+', "_", match_name).strip() or "試合"
    return f"{base}_見直し.mp4"


def current_play(plays: list[dict], f: int) -> int | None:
    """フレーム f でいちばん最近のプレーの番号（見直し画面と同じく、前後 3 コマはその場面とみなす）。"""
    k = None
    for i, p in enumerate(plays):
        if p.get("frame") is not None and p["frame"] <= f + 3:
            k = i
    return k
