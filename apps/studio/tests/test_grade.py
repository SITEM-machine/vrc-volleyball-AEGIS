import numpy as np
import pytest

from aegis import block, court, dig, grade, initial
from aegis import grade_phrases as phrases
from aegis.grade import Event, PlayerGrade, collect, review, step, worst_text
from aegis.project import PLAYER_IDS


def px(u, v):
    return court.to_pixel(u, v)


def players_at(pos: dict, n=200):
    players = np.full((n, 8, 2), np.nan, np.float32)
    for pid, p in pos.items():
        players[:, PLAYER_IDS.index(pid)] = px(*p)
    return players


def toss_rally():
    tx, ty = px(-4.0, 4.5)
    ax, ay = px(-1.0, 0.0)  # サイドライン上で打つ（トスがアンテナまで届いた。内側へずらさない）
    rx, ry = px(-8.0, 9.0)
    return {"start": 50, "end": 150, "plays": [
        {"frame": 60, "kind": "receive", "player": "blue-3", "team": "blue", "x": rx, "y": ry},
        {"frame": 80, "kind": "toss", "player": "blue-2", "team": "blue", "x": tx, "y": ty},
        {"frame": 100, "kind": "attack", "player": "blue-1", "team": "blue", "x": ax, "y": ay}]}


def items(rally, players):
    h = np.zeros(200)  # 打点の高さ 0（見えた位置をそのまま床の位置にする）
    return (initial.ideal_initials(rally, players, PLAYER_IDS, heights=h),
            block.ideal_blocks(rally, players, None, PLAYER_IDS, heights=h),
            dig.ideal_digs(rally, players, PLAYER_IDS, heights=h))


# ---------------------------------------------------------------- 減点

def test_step_rounds_to_half_mas():
    assert step(0.0) == 0.0
    assert step(0.2) == 0.0
    assert step(0.26) == 0.5
    assert step(1.24) == 1.0
    assert step(1.25) == 0.5 * 3
    assert step(2.4999) == 2.5  # ピクセルとマスの行き来の誤差


def test_rally_scores_each_defender_in_each_scene():
    # 打たれる直前（判定 74）までは位置どおり、スパイク（100）では red-3 だけ 2 マス下がりすぎ
    pos = {"red-1": (1.0, 2.5), "red-2": (3.0, 9.0), "red-3": (9.0, 9.0), "red-4": (5.5, 0.5),
           "blue-1": (-2.0, 2.0), "blue-2": (-4.0, 4.5)}
    players = players_at(pos)
    before = {"red-1": (2.5, 2.25), "red-2": (2.5, 11.25), "red-3": (7.5, 11.25), "red-4": (7.5, 2.25)}
    for pid, p in before.items():
        players[:75, PLAYER_IDS.index(pid)] = px(*p)
    g = collect([items(toss_rally(), players)], PLAYER_IDS)
    assert {pid for pid, pg in g.items() if pg.events} == {"red-1", "red-2", "red-3", "red-4"}
    assert [e.scene for e in g["red-1"].events] == ["initial", "block"]
    assert all(e.reached for e in g["red-1"].events) and g["red-1"].total == 100
    r3 = {e.scene: e for e in g["red-3"].events}
    assert r3["initial"].reached and r3["initial"].frame == 74
    d = r3["dig"]
    assert d.role == "対角後衛" and d.frame == 100 and not d.reached
    assert d.depth == pytest.approx(2.0, abs=1e-3)  # 後ろ
    assert d.minus == 2.0
    assert g["red-3"].total == 80.0 and g["red-3"].minus == 2.0  # (100 + 60) / 2
    # red-4（ストレート）は (5.5, 0.5) が理想どおり → 0
    assert g["red-4"].total == 100
    # 攻める側は採点しない
    assert g["blue-1"].events == []


def test_block_measured_to_range_and_lateral_toward_cross():
    # 攻める側は左（-1）、スパイカー側サイドラインは上（0）。範囲は横 1〜3.5、ネットから 0〜2
    it = {"nearest": "red-1", "dist": 3.0, "reached": False, "side": -1, "sideline": 0.0, "frame": 100,
          "actual": px(3.0, 6.0), "zone": (px(0.0, 1.0), px(2.0, 3.5)), "shift": 0.0}
    e = grade.block_event(it, 0)
    assert e.depth == pytest.approx(1.0, abs=1e-3)  # ネットから 3（範囲の奥は 2）
    assert e.lateral == pytest.approx(2.5, abs=1e-3)  # クロス側へ 2.5
    assert e.minus == 3.5
    assert worst_text(e) == "ブロック −3.5・ネットから遠い、クロス寄り"


def test_unseen_players_are_not_scored():
    it = {"nearest": None, "dist": None}
    assert grade.block_event(it, 0) is None
    g = collect([items(toss_rally(), None)], PLAYER_IDS)
    assert all(not pg.events for pg in g.values())


# ---------------------------------------------------------------- 総評

def ev(scene, reached, depth=0.0, lateral=0.0, role="対角後衛", rally=0, shifted=False):
    return grade._event("red-3", scene, role, rally, 100 + rally, reached, depth, lateral, shifted)


def forms(options, **fmt):
    return {o.format(**fmt) for o in options}


def test_review_points_out_good_scene_and_dig_too_deep():
    g = PlayerGrade("red-3")
    g.events += [ev("initial", True, rally=i) for i in range(4)]
    g.events += [ev("dig", False, depth=2.0, rally=i) for i in range(3)] + [ev("dig", True, rally=5)]
    rv = review(g)
    assert rv["good"][0] in forms(phrases.GOOD_SCENE, scene="トス前", n=4, k=4, rate=100)
    trend = forms(phrases.IMPROVE_TREND, scene="ディグ", words="下がりすぎ", n=4, cnt=3, avg="2")
    tips = set(phrases.TIPS[("dig", "depth", 1)])
    assert any(rv["improve"][0] == t + tip for t in trend for tip in tips)
    assert len(rv["worst"]) == 3 and rv["worst"][0].minus == 2.0
    assert g.total == 85.0 and g.minus == 6.0 and g.count == 8 and g.reached == 5
    assert g.average == pytest.approx(0.75)


def test_review_initial_lateral_and_shift_delay():
    g = PlayerGrade("red-3")
    g.events += [ev("initial", False, lateral=-2.0, role="初期後衛", rally=i) for i in range(3)]
    g.events += [ev("dig", False, lateral=-3.0, shifted=True, rally=i) for i in range(2)]
    g.events += [ev("dig", True, rally=i) for i in range(3, 6)]
    rv = review(g)
    trend = forms(phrases.IMPROVE_TREND, scene="トス前", words="サイドに開きすぎ", n=3, cnt=3, avg="2")
    assert any(t.startswith(x) for t in rv["improve"] for x in trend)
    shift = forms(phrases.IMPROVE_SHIFT, sh="3", pl="0")
    assert any(t in shift for t in rv["improve"])


def test_phrases_have_about_ten_variants_each():
    lists = [phrases.GOOD_SCENE, phrases.GOOD_ROLE, phrases.GOOD_SHIFT, phrases.GOOD_STABLE, phrases.GOOD_NONE,
             phrases.IMPROVE_TREND, phrases.IMPROVE_SHIFT, phrases.IMPROVE_WORST, phrases.IMPROVE_NONE,
             *phrases.TIPS.values()]
    for opts in lists:
        assert len(opts) >= 10 and len(set(opts)) == len(opts)
    assert len(phrases.TIPS) == 12


def test_same_evaluation_gets_different_wording():
    """同じ評価でも、人や試合が違えば言い回しが変わる。同じ試合の同じ人なら同じ文。"""
    def grade_of(pid):
        g = PlayerGrade(pid)
        g.events += [grade._event(pid, "dig", "対角後衛", i, 100 + i, i == 0, 2.0, 0.0) for i in range(4)]
        g.events += [grade._event(pid, "initial", "初期後衛", i, 50 + i, True, 0, 0) for i in range(4)]
        return g
    texts = {tuple(review(grade_of(pid), seed=m)["improve"] + review(grade_of(pid), seed=m)["good"])
             for pid in PLAYER_IDS for m in ("試合A", "試合B", "試合C")}
    assert len(texts) >= 8
    assert review(grade_of("red-1"), seed="試合A") == review(grade_of("red-1"), seed="試合A")


def test_review_without_good_or_bad_says_so():
    g = PlayerGrade("red-3")
    g.events += [ev("dig", True, rally=0)]
    rv = review(g)
    assert rv["good"][0] in phrases.GOOD_NONE and rv["improve"][0] in phrases.IMPROVE_NONE


def test_review_empty():
    rv = review(PlayerGrade("blue-1"))
    assert rv["empty"] and rv["good"] == [] and rv["improve"] == []


def test_score_is_mean_of_scene_scores():
    g = PlayerGrade("red-3")
    assert g.total == 100
    g.events += [ev("dig", False, depth=3.0, rally=i) for i in range(40)]
    assert g.minus == 120.0 and g.total == 40.0  # 1 場面 100 − 3 × 20
    # 5 マス以上ずれた場面は 0 点で止まり、マイナスにはならない
    h = PlayerGrade("red-4")
    h.events += [ev("dig", False, depth=8.0, rally=0), ev("dig", True, rally=1)]
    assert grade.event_score(h.events[0]) == 0 and h.total == 50.0


def test_score_does_not_depend_on_number_of_scenes():
    """守る場面の数が違っても、1 回あたりの出来が同じなら同じ点。多く守ったほうが不利にならない。"""
    few, many = PlayerGrade("red-1"), PlayerGrade("red-2")
    few.events += [ev("dig", False, depth=1.0, rally=0), ev("dig", True, rally=1)]
    many.events += [ev("dig", False, depth=1.0, rally=i) for i in range(20)] + \
                   [ev("dig", True, rally=i) for i in range(20, 40)]
    assert few.total == many.total == 90.0
    # 1 回あたりのずれが小さい人のほうが、場面が多くても点が高い
    a, b = PlayerGrade("red-3"), PlayerGrade("red-4")
    a.events += [ev("dig", False, depth=1.0, rally=i) for i in range(5)] + [ev("dig", True, rally=i) for i in range(5, 10)]
    b.events += [ev("dig", False, depth=1.0, rally=i) for i in range(12)] + [ev("dig", True, rally=i) for i in range(12, 40)]
    assert a.minus < b.minus and a.total == 90.0 and b.total == 94.0
