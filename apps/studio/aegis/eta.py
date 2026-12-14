"""解析の進み具合と残り時間の見積もり（ADR 0239）。

解析は 2 段に分かれる。
- 読み取り（detect）: 映像から選手とボールを読む。進み具合は読んだフレームの割合。
- 仕上げ（finish）: ラリーをまとめ、スパイクの打点とボールの高さを横カメラで測る。実測では読み取りの 6 割ほどの時間がかかる
  （2026-12-10〜11 の 4 試合で、読み取り約 7 分に対し仕上げ約 4〜4.5 分）。

読み取りだけで 100% にすると、そのあと数分 100% のまま止まって見えるので、2 段を合わせた全体の割合と残り時間を出す。
仕上げにかかる時間は「仕上げの秒数 ÷ 読み取り全体の秒数」の比で見積もり、試合を解析するたびに実測で少しずつ合わせる
（%LOCALAPPDATA%/AEGIS/analysis_eta.json）。
"""
from __future__ import annotations

import json
import logging
import math
from collections import deque
from dataclasses import dataclass

from .paths import app_home

log = logging.getLogger(__name__)

DEFAULT_FINISH_RATIO = 0.6
RATIO_RANGE = (0.1, 3.0)
WINDOW = 120.0  # 速さはこの秒数のあいだの進みで測る（PC の混み具合の変化に追いつくため、最初からの平均にしない）
MIN_SPAN = 15.0  # これより短い観測では速さを出さない（始めの数秒は子プロセスの立ち上がりで遅く、見積もりが大きく外れる）

DETECT, FINISH = "detect", "finish"

# 仕上げの中の段ごとの割合（ラリーまとめ → スパイクの打点 → ボールの高さ）。実測で約 5 秒・30 秒・4 分
FINISH_ANALYZED = 0.02
FINISH_SPIKES = 0.12


@dataclass(frozen=True)
class Estimate:
    stage: str  # detect | finish
    fraction: float  # 解析全体の進み 0〜1
    remaining: float | None  # 残りの秒数。まだ測れていなければ None


class _Rate:
    """(時刻, 割合) の並びから、ここ WINDOW 秒の進む速さ（割合／秒）を出す。"""

    def __init__(self):
        self.samples: deque[tuple[float, float]] = deque()
        self.first: tuple[float, float] | None = None
        self.last: tuple[float, float] | None = None

    def feed(self, t: float, p: float) -> None:
        if self.first is None:
            self.first = (t, p)
        self.last = (t, p)
        self.samples.append((t, p))
        # 窓より古いものは捨てる。ただし窓の端をまたぐ 1 つは残し、窓いっぱいの幅で測れるようにする
        while len(self.samples) >= 2 and self.samples[1][0] <= t - WINDOW:
            self.samples.popleft()

    def rate(self) -> float | None:
        if len(self.samples) < 2:
            return None
        (t0, p0), (t1, p1) = self.samples[0], self.samples[-1]
        if t1 - t0 < MIN_SPAN or p1 <= p0:
            return None
        return (p1 - p0) / (t1 - t0)

    def overall(self) -> float | None:
        """測り始めからの平均の速さ。"""
        if self.first is None or self.last is None:
            return None
        (t0, p0), (t1, p1) = self.first, self.last
        if t1 - t0 < MIN_SPAN or p1 <= p0:
            return None
        return (p1 - p0) / (t1 - t0)


class AnalysisEta:
    """1 試合の 1 回の解析ぶんの見積もり。読み取りの途中から続けた（録画中に休んだ・アプリを閉じた）場合も、
    この回に進んだぶんの速さで見積もる。"""

    def __init__(self, finish_ratio: float = DEFAULT_FINISH_RATIO):
        self.ratio = finish_ratio
        self.stage = DETECT
        self.detect_p = 0.0
        self.finish_p = 0.0
        self._detect = _Rate()
        self._finish = _Rate()
        self._finish_start: float | None = None
        self._detect_speed: float | None = None  # 読み取りを終えたときの、この回の平均の速さ

    @property
    def detect_weight(self) -> float:
        """全体のうち読み取りが占める割合。"""
        return 1.0 / (1.0 + self.ratio)

    def detect(self, p: float, now: float) -> None:
        self.stage = DETECT
        self.detect_p = max(0.0, min(1.0, p))
        self._detect.feed(now, self.detect_p)

    def finish(self, p: float, now: float) -> None:
        if self.stage != FINISH:
            self.stage = FINISH
            self.detect_p = 1.0
            self._detect_speed = self._detect.overall()
            self._finish_start = now
        self.finish_p = max(self.finish_p, max(0.0, min(1.0, p)))
        self._finish.feed(now, self.finish_p)

    def fraction(self) -> float:
        w = self.detect_weight
        return w * self.detect_p + (1.0 - w) * (self.finish_p if self.stage == FINISH else 0.0)

    def estimate(self, now: float) -> Estimate:
        return Estimate(self.stage, self.fraction(), self._remaining(now))

    def _remaining(self, now: float) -> float | None:
        if self.stage == DETECT:
            r = self._detect.rate()
            if r is None:
                return None
            # 仕上げは「読み取り全体にかかる時間 × 比」
            return (1.0 - self.detect_p) / r + self.ratio / r
        r = self._finish.rate()
        if r is not None:
            return (1.0 - self.finish_p) / r
        if self._detect_speed is None or self._finish_start is None:
            return None  # 読み取りを測っていない（前の回で読み取りを終えていた）。仕上げを測れるまで待つ
        total = self.ratio / self._detect_speed
        return max(total * (1.0 - self.finish_p), total - (now - self._finish_start), 0.0)

    def measured_ratio(self, now: float) -> float | None:
        """仕上げまで終えたときの実測の比。読み取りと仕上げを同じ回で測れたときだけ。"""
        if self._detect_speed is None or self._finish_start is None:
            return None
        secs = now - self._finish_start
        if secs <= 0:
            return None
        return secs * self._detect_speed


# ---------------------------------------------------------------- 比の保存

def _path():
    return app_home() / "analysis_eta.json"


def load_ratio() -> float:
    try:
        v = float(json.loads(_path().read_text(encoding="utf-8"))["finish_ratio"])
    except (OSError, ValueError, KeyError, TypeError):
        return DEFAULT_FINISH_RATIO
    if not math.isfinite(v):
        return DEFAULT_FINISH_RATIO
    return min(RATIO_RANGE[1], max(RATIO_RANGE[0], v))


def learn_ratio(measured: float) -> float:
    """実測の比を、これまでの比と半々で混ぜて保存する（1 回だけ外れた試合に引っぱられすぎないように）。"""
    if not math.isfinite(measured) or measured <= 0:
        return load_ratio()
    v = min(RATIO_RANGE[1], max(RATIO_RANGE[0], 0.5 * load_ratio() + 0.5 * measured))
    p = _path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps({"finish_ratio": round(v, 4)}), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        log.warning("解析の残り時間の比を保存できませんでした: %s", p, exc_info=True)
    return v


# ---------------------------------------------------------------- 文

def remaining_text(secs: float | None) -> str:
    """残り時間の文。分単位で切り上げる（「残り 約 0 分」にしない）。"""
    if secs is None:
        return "残り時間を計っています"
    if secs < 60:
        return "まもなく終わります"
    mins = math.ceil(secs / 60)
    if mins < 60:
        return f"残り 約 {mins} 分"
    h, m = divmod(mins, 60)
    return f"残り 約 {h} 時間" + (f" {m} 分" if m else "")
