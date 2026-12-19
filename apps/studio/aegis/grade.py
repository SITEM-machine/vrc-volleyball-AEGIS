"""守備の採点と総評（1 試合を通して、プレイヤーごと）。

守る側の 3 つの場面で、理想位置とのずれを減点する。

- 初期（トスの 0.2 秒前。理想初期位置。初期前衛／初期後衛）
- ブロック（スパイクの瞬間。理想ブロック位置。範囲までのずれ）
- ディグ（スパイクの瞬間。理想ディグ位置）

位置どおり（それぞれの判定の範囲内）なら 0。外れたら、理想位置（ブロックは範囲）までの縦（ネットからの距離）と
横のずれを足し、0.5 マス単位に丸めた値を減点にする。足元円が写っていない場面は数えない。
点数は割合で決める。場面ごとに 100 点満点で採点し（位置どおりなら 100 点、ずれ 1 マスごとに PER_STEP 点引き、
0 点で止める）、その人のすべての場面の平均を点数にする。守る場面の数（防衛回数）が人や試合で違っても、
点数は 0〜100 点に収まり、1 回あたりの出来で比べられる。

総評はルールで作る。良かった点は「位置どおりが多い場面」、改善点は「ずれが大きい場面と、そのずれの向き」
（下がりすぎ・前に出すぎ・クロス側／ストレート側・センター寄り／サイド寄り）と、トスがアンテナまで届かない
（クロスへ寄せる）場面で遅れているか。どれも回数とマス数を添えて、根拠が分かるようにする。

入力は見直し画面が作る、ラリーごとの理想位置の結果（block.ideal_blocks / dig.ideal_digs /
initial.ideal_initials）。ここでは映像やボールを読まない。
"""
from __future__ import annotations

import math
import zlib
from dataclasses import dataclass, field

from . import court, initial
from . import grade_phrases as phrases

SCENES = ("initial", "block", "dig")
SCENE_LABEL = {"initial": "トス前", "block": "ブロック", "dig": "ディグ"}
FULL = 100.0  # 満点。すべて位置どおりならこの点
PER_STEP = 20.0  # ずれ 1 マスあたりに引く点（1 場面ぶん）。5 マスずれたらその場面は 0 点
STEP = 0.5  # 減点の単位（マス）
TREND_MIN = 1.0  # ずれの向きを「〜しがち」と言う、平均のずれ（マス）
GOOD_RATE = 0.6  # 位置どおりがこの割合以上なら良かった点に挙げる
MIN_COUNT = 3  # 良かった点・改善点に挙げるのに要る場面の数
WORST_N = 3  # 大きくずれた場面として挙げる数


def step(x: float) -> float:
    """0.5 マス単位に丸める（0.25 は 0.5 へ。位置の行き来の誤差で 0.2499… になるぶんは足しておく）。"""
    return math.floor(abs(x) / STEP + 0.5 + 1e-3) * STEP


@dataclass
class Event:
    """1 人の 1 場面ぶんの採点。

    depth: ネットからの距離のずれ（正 = 理想より後ろ、負 = 理想より前）。
    lateral: 横のずれ（正 = 内側。ブロック・ディグはクロス側、トス前はセンター寄り。負 = サイド寄り）。
    minus: 減点（0.5 マス単位。位置どおりなら 0）。shifted: トスがアンテナまで届かず、理想位置を内側へずらした場面か。
    """
    pid: str
    scene: str
    role: str
    rally: int  # ラリーの番号（0 から）
    frame: int  # その場面へ飛ぶフレーム
    reached: bool
    depth: float
    lateral: float
    minus: float
    shifted: bool = False


@dataclass
class PlayerGrade:
    pid: str
    events: list[Event] = field(default_factory=list)

    @property
    def minus(self) -> float:
        """減点の合計（マス）。"""
        return sum(e.minus for e in self.events)

    @property
    def total(self) -> float:
        """点数（0〜100）。場面ごとの点（event_score）の平均を小数 1 桁に丸めた値。場面が無ければ満点。"""
        if not self.events:
            return FULL
        return mean_score(self.events)

    @property
    def count(self) -> int:
        return len(self.events)

    @property
    def reached(self) -> int:
        return sum(1 for e in self.events if e.reached)

    @property
    def average(self) -> float | None:
        """1 回あたりの減点（マス）。場面が無ければ None。"""
        return sum(e.minus for e in self.events) / len(self.events) if self.events else None

    def scene(self, key: str) -> list[Event]:
        return [e for e in self.events if e.scene == key]

    def worst(self, n: int = WORST_N) -> list[Event]:
        """大きくずれた場面（減点の大きい順、同じなら早い順）。"""
        bad = [e for e in self.events if e.minus > 0]
        return sorted(bad, key=lambda e: (-e.minus, e.frame))[:n]


def event_score(e: Event) -> float:
    """1 場面の点（0〜100）。位置どおりなら満点、ずれ 1 マスごとに PER_STEP 点引き、0 点で止める。"""
    return max(0.0, FULL - e.minus * PER_STEP)


def mean_score(evs: list[Event]) -> float:
    """場面ごとの点の平均を、小数 1 桁に四捨五入した値（81.25 → 81.3）。"""
    return math.floor(sum(event_score(e) for e in evs) / len(evs) * 10 + 0.5) / 10


def _event(pid, scene, role, rally, frame, reached, depth, lateral, shifted=False) -> Event:
    minus = 0.0 if reached else max(STEP, step(abs(depth) + abs(lateral)))
    return Event(pid, scene, role, rally, int(frame), bool(reached), depth, lateral, minus, shifted)


def _inward(sideline: float) -> float:
    return 1.0 if sideline == 0.0 else -1.0


def block_event(it: dict, rally: int) -> Event | None:
    """理想ブロック位置 1 件から、ブロック担当の人の採点。範囲までのずれで測る。"""
    pid = it.get("nearest")
    if pid is None or it.get("dist") is None or it.get("actual") is None:
        return None
    u, v = court.to_court(*it["actual"])
    (u0, v0), (u1, v1) = (court.to_court(*xy) for xy in it["zone"])
    (u0, u1), (v0, v1) = sorted((u0, u1)), sorted((v0, v1))
    du = u - min(max(u, u0), u1)
    dv = v - min(max(v, v0), v1)
    side = it["side"]
    return _event(pid, "block", "ブロック", rally, it["frame"], it["reached"],
                  du * -side, dv * _inward(it["sideline"]), bool(it.get("shift")))


def dig_events(it: dict, rally: int) -> list[Event]:
    """理想ディグ位置 1 件から、ディグ担当 3 人の採点。"""
    out = []
    side, inward = it["side"], _inward(it["sideline"])
    for sp in it["spots"]:
        if sp.get("who") is None or sp.get("dist") is None:
            continue
        u, v = court.to_court(*sp["actual"])
        iu, iv = court.to_court(*sp["ideal"])
        out.append(_event(sp["who"], "dig", sp["name"], rally, it["frame"], sp["reached"],
                          (u - iu) * -side, (v - iv) * inward, bool(it.get("shift"))))
    return out


def initial_events(it: dict, rally: int) -> list[Event]:
    """理想初期位置 1 件から、守る側 4 人の採点。横は受け持つ側のサイドラインから見てセンター寄りを正にする。"""
    out = []
    side = it["side"]
    for sp in it["spots"]:
        if sp.get("who") is None or sp.get("dist") is None:
            continue
        u, v = court.to_court(*sp["actual"])
        iu, iv = court.to_court(*sp["ideal"])
        half = sp.get("half", initial._half(iv))
        out.append(_event(sp["who"], "initial", sp["name"], rally, it["judge"], sp["reached"],
                          (u - iu) * -side, (v - iv) * _inward(half)))
    return out


def collect(per_rally: list[tuple[list[dict], list[dict], list[dict]]], player_ids: list[str]) -> dict[str, PlayerGrade]:
    """ラリーごとの (理想初期位置, 理想ブロック位置, 理想ディグ位置) から、プレイヤーごとの採点。
    per_rally の並びがラリーの番号。全員ぶんを返す（場面が無い人は events が空）。"""
    out = {pid: PlayerGrade(pid) for pid in player_ids}
    for i, (inits, blocks, digs) in enumerate(per_rally):
        evs: list[Event] = []
        for it in inits:
            evs += initial_events(it, i)
        for it in blocks:
            e = block_event(it, i)
            if e is not None:
                evs.append(e)
        for it in digs:
            evs += dig_events(it, i)
        for e in evs:
            if e.pid in out:
                out[e.pid].events.append(e)
    return out


# ---------------------------------------------------------------- 総評

def _fmt(x: float) -> str:
    """マス数の表示。0.5 単位で、整数なら小数を付けない。"""
    x = step(x) if x >= 0 else -step(x)
    return f"{x:.0f}" if float(x).is_integer() else f"{x:.1f}"


def _avg(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _depth_words(scene: str, d: float) -> str:
    if scene == "block":
        return "ネットから離れすぎ" if d > 0 else "ネットを越えて前に出すぎ"
    return "下がりすぎ" if d > 0 else "前に出すぎ"


def _lateral_words(scene: str, lat: float) -> str:
    if scene == "initial":
        return "センターに寄りすぎ" if lat > 0 else "サイドに開きすぎ"
    return "クロス側に寄りすぎ" if lat > 0 else "ストレート側（サイド寄り）に寄りすぎ"


def _tip(scene: str, axis: str, sign: float, seed: str = "") -> str:
    """ずれの向きごとの、直し方の一言（言い回しは grade_phrases.TIPS から選ぶ）。"""
    key = (scene, axis, 1 if sign > 0 else -1)
    return pick(phrases.TIPS[key], seed, "tip", *key)


def pick(options: list[str], seed: str, *key, **fmt) -> str:
    """言い回しを 1 つ選んで数字を入れる。seed（試合と人）と key（ルールと中身）が同じなら同じ文になる。"""
    h = zlib.crc32("|".join(map(str, (seed, *key))).encode("utf-8"))
    return options[h % len(options)].format(**fmt)


def _trend(evs: list[Event]) -> tuple[str, float, int] | None:
    """位置どおりでなかった場面の、いちばん目立つずれの向き。(軸, 平均のずれ（符号つき）, その向きの回数)。"""
    off = [e for e in evs if not e.reached]
    if not off:
        return None
    best = None
    for axis in ("depth", "lateral"):
        vals = [getattr(e, axis) for e in off]
        m = _avg(vals)
        if abs(m) < TREND_MIN:
            continue
        n = sum(1 for x in vals if x * m > 0 and abs(x) >= STEP)
        if best is None or abs(m) > abs(best[1]):
            best = (axis, m, n)
    return best


def review(g: PlayerGrade, label=lambda e: f"ラリー {e.rally + 1}", seed: str = "") -> dict:
    """1 人ぶんの総評。good: 良かった点の文, improve: 改善点の文, worst: 大きくずれた場面（Event）, empty: 場面が無いか。

    文の言い回しはルールごとに約 10 通り（grade_phrases）。seed（試合の名前など）と人とルールの中身で選ぶので、
    同じ評価でも人や試合が違えば別の文になり、同じ試合の同じ人なら開き直しても同じ文になる。"""
    if not g.events:
        return {"good": [], "improve": [], "worst": [], "empty": True}
    seed = f"{seed}|{g.pid}"
    good: list[str] = []
    improve: list[tuple[float, str]] = []  # (重さ, 文)
    stats = {}
    for sc in SCENES:
        evs = g.scene(sc)
        if evs:
            stats[sc] = (len(evs), sum(1 for e in evs if e.reached), _avg([e.minus for e in evs]))

    # 良かった点: 位置どおりが多い場面
    for sc, (n, k, _a) in sorted(stats.items(), key=lambda kv: -kv[1][1] / kv[1][0]):
        if n >= MIN_COUNT and k / n >= GOOD_RATE:
            good.append(pick(phrases.GOOD_SCENE, seed, "good_scene", sc, n, k,
                             scene=SCENE_LABEL[sc], n=n, k=k, rate=round(k / n * 100)))
    # 良かった点: 役ごとに見て、位置どおりが続いた役
    roles: dict[tuple[str, str], list[Event]] = {}
    for e in g.events:
        roles.setdefault((e.scene, e.role), []).append(e)
    for (sc, role), evs in roles.items():
        n, k = len(evs), sum(1 for e in evs if e.reached)
        if sc == "dig" and n >= MIN_COUNT and k / n >= 0.75 and stats["dig"][1] / stats["dig"][0] < GOOD_RATE:
            good.append(pick(phrases.GOOD_ROLE, seed, "good_role", role, n, k, role=role, n=n, k=k))
    # 良かった点: トスがアンテナまで届かない場面のクロス寄せ
    sh = [e for e in g.events if e.shifted]
    k_sh = sum(1 for e in sh if e.reached)
    if len(sh) >= MIN_COUNT and k_sh / len(sh) >= GOOD_RATE:
        good.append(pick(phrases.GOOD_SHIFT, seed, "good_shift", len(sh), k_sh, n=len(sh), k=k_sh))
    if not good and len(stats) > 1:
        sc = min(stats, key=lambda s: stats[s][2])
        n, k, a = stats[sc]
        if a < max(v[2] for v in stats.values()):
            good.append(pick(phrases.GOOD_STABLE, seed, "good_stable", sc, n, scene=SCENE_LABEL[sc], avg=_fmt(a)))
    if not good:
        good.append(pick(phrases.GOOD_NONE, seed, "good_none", g.count))

    # 改善点: 場面ごとの、目立つずれの向き
    for sc, (n, k, a) in stats.items():
        if n - k < 2 and not (n - k >= 1 and n < MIN_COUNT):
            continue
        tr = _trend(g.scene(sc))
        if tr is None:
            continue
        axis, m, cnt = tr
        words = _depth_words(sc, m) if axis == "depth" else _lateral_words(sc, m)
        text = pick(phrases.IMPROVE_TREND, seed, "improve_trend", sc, axis, n, cnt,
                    scene=SCENE_LABEL[sc], words=words, n=n, cnt=cnt, avg=_fmt(abs(m)))
        improve.append((a * (n - k), text + _tip(sc, axis, m, seed)))
    # 改善点: クロスへ寄せる場面で遅れている
    plain = [e for e in g.events if not e.shifted and e.scene != "initial"]
    if len(sh) >= 2 and plain:
        a_sh, a_pl = _avg([e.minus for e in sh]), _avg([e.minus for e in plain])
        if a_sh - a_pl >= 1.0:
            improve.append((a_sh * len(sh), pick(phrases.IMPROVE_SHIFT, seed, "improve_shift", len(sh),
                                                 sh=_fmt(a_sh), pl=_fmt(a_pl))))
    # 改善点: 傾向が無いとき、大きく外れた 1 回
    if not improve:
        w = g.worst(1)
        if w and w[0].minus >= 2:
            e = w[0]
            improve.append((e.minus, pick(phrases.IMPROVE_WORST, seed, "improve_worst", e.frame,
                                          where=label(e), scene=SCENE_LABEL[e.scene], role=e.role, minus=_fmt(e.minus))))
    improve.sort(key=lambda t: -t[0])
    out = [t for _w, t in improve[:3]] or [pick(phrases.IMPROVE_NONE, seed, "improve_none", g.count)]
    return {"good": good[:3], "improve": out, "worst": g.worst(), "empty": False}


def worst_text(e: Event) -> str:
    """大きくずれた場面の 1 行。「ディグ（対角後衛）−2.5・後ろ、クロス寄り」。"""
    parts = []
    if abs(e.depth) >= STEP:
        if e.scene == "block":
            parts.append("ネットから遠い" if e.depth > 0 else "前に出すぎ")
        else:
            parts.append("後ろ" if e.depth > 0 else "前")
    if abs(e.lateral) >= STEP:
        if e.scene == "initial":
            parts.append("センター寄り" if e.lateral > 0 else "サイド寄り")
        else:
            parts.append("クロス寄り" if e.lateral > 0 else "ストレート寄り")
    role = "" if e.scene == "block" else f"（{e.role}）"
    return f"{SCENE_LABEL[e.scene]}{role} −{_fmt(e.minus)}" + (f"・{'、'.join(parts)}" if parts else "")
