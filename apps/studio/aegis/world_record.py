"""VRC Volleyball のワールドが出す試合の記録（JSON）から、選手の表示名を最初の立ち位置で決める。

記録の players はチームごとに 左前・右前・左後・右後 の順（チームがネットを向いたときの左右）で、
試合開始（最初のサーブ）のときの並び。録画の最初のサーブの前に立っていた区画で、どのプレイヤーIDが
どこにいたかを読み、同じ区画の名前を付ける。名前はプレイヤーIDに付くので、その後のローテーションには
解析の ID の流れがそのまま付いていく。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from scipy.optimize import linear_sum_assignment

from . import court
from .project import PLAYER_IDS
from .tracking import QUADRANT_CYCLE, SERVER_LANDING, _zone_center
from .timebase import frames

TEAM_SIZE = 4
ORDER_LABEL = ("左前", "右前", "左後", "右後")
# 記録の並び（左前・右前・左後・右後）→ 区画（QUADRANT_CYCLE の (上下, 左右)、見下ろし画像の向き）。
# 左半面のチームは画像の右を向くので、チームの左は画像の上、前は画像の右（ネット側）。右半面はその逆。
ORDER_QUADRANT = {
    "left": [(0, 1), (1, 1), (0, 0), (1, 0)],
    "right": [(1, 0), (0, 0), (1, 1), (0, 1)],
}
BEFORE_SERVE = 90  # サーブの何フレーム前から立ち位置を見るか（3 秒）
SERVE_MARGIN = 6  # サーブの直前は打つ人が動くので外す（0.2 秒）


class RecordError(ValueError):
    """記録を読めない・使えないときの、利用者に見せる理由。"""


@dataclass(frozen=True)
class WorldMatch:
    no: int | None
    date: str
    minutes: int | None
    teams: dict[str, list[str]]  # "blue" / "red" → 左前・右前・左後・右後 の名前
    points: dict[str, int]  # 最後のセットの得点

    @property
    def when(self) -> datetime | None:
        try:
            return datetime.strptime(self.date, "%Y-%m-%d %H:%M")
        except ValueError:
            return None

    @property
    def usable(self) -> bool:
        return all(len(v) == TEAM_SIZE for v in self.teams.values())

    def title(self) -> str:
        no = f"No.{self.no}　" if self.no is not None else ""
        return f"{no}{self.date}　赤 {self.points['red']} - {self.points['blue']} 青"


def _team_key(name: str, index: int) -> str:
    low = str(name).lower()
    if "red" in low or "赤" in low:
        return "red"
    if "blue" in low or "青" in low:
        return "blue"
    return ("red", "blue")[index]


def parse(text: str) -> list[WorldMatch]:
    """貼り付けた記録の文字列から試合の列（記録の順のまま）。"""
    try:
        d = json.loads(text)
    except json.JSONDecodeError as e:
        raise RecordError("試合の記録（JSON）として読めませんでした。ワールドから写した文字をそのまま貼り付けてください。") from e
    items = d.get("matches") if isinstance(d, dict) else d
    if isinstance(d, dict) and items is None and "players" in d:
        items = [d]
    if not isinstance(items, list):
        raise RecordError("試合の記録に matches が見つかりませんでした。")
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        teams_raw = it.get("teams") or ["Red Team", "Blue Team"]
        players = it.get("players") or []
        if len(players) != 2 or len(teams_raw) != 2:
            continue
        keys = [_team_key(n, i) for i, n in enumerate(teams_raw)]
        if set(keys) != {"red", "blue"}:
            keys = ["red", "blue"]
        pts_all = it.get("points") or []
        pts = pts_all[-1] if pts_all and isinstance(pts_all[-1], list) and len(pts_all[-1]) == 2 else [0, 0]
        out.append(WorldMatch(
            no=it.get("no"), date=str(it.get("date", "")), minutes=it.get("min"),
            teams={keys[i]: [str(n) for n in players[i]] for i in range(2)},
            points={keys[i]: int(pts[i]) for i in range(2)},
        ))
    if not out:
        raise RecordError("試合の記録に選手の並びが見つかりませんでした。")
    return out


_STAMPS = (
    re.compile(r"(\d{4})-(\d{2})-(\d{2})[ _T](\d{2})-(\d{2})-(\d{2})"),
    re.compile(r"(\d{4})(\d{2})(\d{2})[-_](\d{2})(\d{2})(\d{2})"),
)


def recorded_at(path: str) -> datetime | None:
    """録画のファイル名に入っている撮影の日時（OBS の名前の付け方）。無ければ None。"""
    name = Path(path).name
    for pat in _STAMPS:
        m = pat.search(name)
        if m:
            try:
                return datetime(*map(int, m.groups()))
            except ValueError:
                return None
    return None


def pick(matches: list[WorldMatch], score: dict[str, int] | None, when: datetime | None) -> int | None:
    """録画に合う試合の添字。最後のスコアが同じものを優先し、撮影の日時にいちばん近いもの。"""
    if not matches:
        return None

    def gap(m: WorldMatch) -> float:
        if when is None or m.when is None:
            return float("inf")
        # 記録の日時が試合の始まりか終わりか分からないので、終わりとみなしたときの始まりとも比べる
        starts = [m.when] + ([m.when - timedelta(minutes=m.minutes)] if m.minutes else [])
        return min(abs((s - when).total_seconds()) for s in starts)

    same = [i for i, m in enumerate(matches) if score is not None and m.points == score]
    pool = same or (list(range(len(matches))) if when is not None else [])
    if not pool:
        return None
    return min(pool, key=lambda i: (gap(matches[i]), i))


def final_score(rallies: list[dict]) -> dict[str, int] | None:
    """最初のセットの最後のスコア（記録は 1 試合 = この試合の得点）。"""
    rs = [r for r in rallies if r.get("set", 0) == (rallies[0].get("set", 0) if rallies else 0)]
    if not rs:
        return None
    out = {"blue": 0, "red": 0}
    for r in rs:
        if r.get("scorer") in out:
            out[r["scorer"]] += 1
    return out


def _first_serve(rallies: list[dict], fps: float) -> tuple[int, str | None] | None:
    """最初のラリーの、立ち位置を見る基準のフレーム（サーブ、無ければラリーの始まり）とサーブ側。"""
    for r in rallies:
        if r.get("start") is None or r.get("end") is None:
            continue
        serve = next((p for p in r.get("plays", []) if p.get("kind") == "serve"), None)
        if serve is not None:
            team = serve.get("team") or (serve.get("player") or "").split("-")[0] or None
            return int(serve["frame"]), team
        return int(r["start"]) + frames(BEFORE_SERVE, fps), None
    return None


@dataclass(frozen=True)
class TeamStart:
    side: str  # "left" / "right"（作戦ボードの左右）
    quads: dict[str, tuple[int, int]]  # プレイヤーID → 区画（QUADRANT_CYCLE の (上下, 左右)）


def start_quadrants(players: np.ndarray, rallies: list[dict], fps: float) -> dict[str, TeamStart]:
    """チーム → 最初のサーブのときの半面と、プレイヤーIDごとの受け持ちの区画。

    サーブの 3 秒前から直前までの足元円の平均の位置を、4 つの区画の中心（サーバーはサーブの位置）に
    チームごとに一対一で、距離の合計がいちばん小さくなるよう当てる。3 人以上写っていないチームは含めない。
    """
    first = _first_serve(rallies, fps)
    if first is None:
        return {}
    f_serve, serving = first
    f1 = max(0, f_serve - frames(SERVE_MARGIN, fps))
    f0 = max(0, f_serve - frames(BEFORE_SERVE, fps))
    if f1 <= f0:
        f1 = min(len(players), f0 + frames(BEFORE_SERVE, fps))
    out: dict[str, TeamStart] = {}
    for t, team in enumerate(("blue", "red")):
        xy = players[f0:f1, t * TEAM_SIZE:(t + 1) * TEAM_SIZE]
        means: dict[int, tuple[float, float]] = {}
        for k in range(TEAM_SIZE):
            seen = xy[:, k][~np.isnan(xy[:, k, 0])]
            if len(seen):
                uv = np.array([court.to_court(float(x), float(y)) for x, y in seen])
                means[k] = (float(uv[:, 0].mean()), float(uv[:, 1].mean()))
        if len(means) < TEAM_SIZE - 1:
            continue
        left = float(np.median([u for u, _ in means.values()])) < 0
        side = "left" if left else "right"
        server_q = QUADRANT_CYCLE.index(ORDER_QUADRANT[side][3])
        centers = [SERVER_LANDING[side] if serving == team and q == server_q else _zone_center(left, q)
                   for q in range(4)]
        ks = sorted(means)
        cost = np.array([[np.hypot(means[k][0] - c[0], means[k][1] - c[1]) for c in centers] for k in ks])
        ri, ci = linear_sum_assignment(cost)
        got = {ks[a]: QUADRANT_CYCLE[int(b)] for a, b in zip(ri, ci)}
        for k in range(TEAM_SIZE):
            if k not in got:  # 写っていない 1 人は残った区画
                got[k] = next(q for q in QUADRANT_CYCLE if q not in got.values())
        out[team] = TeamStart(side, {f"{team}-{k + 1}": q for k, q in got.items()})
    return out


def names_for(match: WorldMatch, starts: dict[str, TeamStart]) -> dict[str, str]:
    """記録の並びと最初の区画から、プレイヤーID → 表示名。区画が読めないチームは含めない。"""
    if not match.usable:
        raise RecordError(
            "この試合は 1 チーム 5 人以上の記録なので、だれがどこに立っていたか決められません。名前は手で入れてください。")
    out: dict[str, str] = {}
    for team, st in starts.items():
        by_quad = dict(zip(ORDER_QUADRANT[st.side], match.teams[team]))
        for pid, q in st.quads.items():
            out[pid] = by_quad[q]
    return out
