"""手の届かない高さにあるボールへの接触は、プレーの流れから外す。"""
import numpy as np
import pytest

from aegis import camera_layout, court, out_of_reach


def _track(points: list[tuple[int, float]], n: int = 400) -> np.ndarray:
    """(フレーム, 高さ) を線でつないだ、フレームごとのボールの高さ。"""
    h = np.full(n, np.nan)
    fs, hs = zip(*points)
    h[fs[0]:fs[-1] + 1] = np.interp(np.arange(fs[0], fs[-1] + 1), fs, hs)
    return h


def _xy(u: float) -> tuple[float, float]:
    """ネットから u マスの、コートの中ほどの見下ろしの位置。"""
    return court.to_pixel(u, 9.0)


def _play(f: int, kind: str, player: str, u: float, **kw) -> dict:
    x, y = _xy(u)
    return {"frame": f, "kind": kind, "player": player, "team": player.split("-")[0], "x": x, "y": y, **kw}


@pytest.mark.parametrize("layout", list(camera_layout.LAYOUTS.values()), ids=lambda lay: lay.id)
def test_reach_is_above_any_spike(layout):
    # 高く跳んだサーブやスパイクでも 8 マスほど。届く上限はそれより上、高いレシーブの頂点（12 マス以上）より下
    with camera_layout.use(layout):
        assert 8.0 < out_of_reach.max_reach() < 10.0


def test_apex_of_high_receive_is_out_of_reach():
    # レシーブが 14 マスまで上がり、頂点のあたりで触ったことになっていた（23-34-45 のラリー 1）
    h = _track([(0, 1.5), (60, 14.0), (100, 14.3), (160, 2.0)])
    assert out_of_reach.is_out_of_reach(h, None, 90) is True


def test_contact_read_late_on_the_way_up_stays():
    # 低い所で触り、ボールが上がっていく途中に接触のフレームがずれた。前後にボールが手の届く高さを通っている
    h = _track([(0, 1.2), (10, 2.6), (40, 13.8)])
    assert out_of_reach.is_out_of_reach(h, None, 22) is False


def test_spike_stays():
    h = _track([(0, 9.0), (30, 6.5), (40, 0.3)])
    assert out_of_reach.is_out_of_reach(h, None, 30) is False


def test_unknown_height_decides_nothing():
    h = np.full(200, np.nan)
    assert out_of_reach.is_out_of_reach(h, None, 100) is None
    h = _track([(0, 14.0), (199, 14.0)], 200)
    assert out_of_reach.is_out_of_reach(h, np.zeros(200, bool), 100) is None


def _rally(plays: list[dict], **kw) -> dict:
    return {"scorer": "blue", "outcome": "serve", "outcome_player": "blue-3", "provisional": True, "plays": plays, **kw}


def test_drop_renames_the_rest():
    # サーブ → レシーブ → （頂点で）トス → （頂点で）スパイク。高い所の 2 つを外すと、レシーブだけ残る
    h = _track([(0, 6.5), (60, 1.5), (150, 14.3), (230, 13.0), (300, 2.0)])
    r = _rally([
        _play(10, "serve", "blue-3", -15.0),
        _play(60, "receive", "red-4", 6.0),
        _play(150, "toss", "red-2", 4.0),
        _play(175, "attack", "red-4", 4.0),
    ])
    done = np.ones(len(h), bool)
    assert out_of_reach.drop([r], h, done) is True
    assert [(p["kind"], p["player"]) for p in r["plays"]] == [("serve", "blue-3"), ("receive", "red-4")]
    assert (r["outcome"], r["outcome_player"]) == ("serve", "blue-3")
    # 2 度目は何も変えない
    assert out_of_reach.drop([r], h, done) is False


def test_drop_makes_the_next_touch_the_toss():
    # レシーブ → 頂点の誤った接触 → 本当のトス → スパイク。誤った接触を外すと、トスとスパイクの名前がそろう
    h = _track([(0, 6.5), (60, 1.5), (120, 14.0), (200, 4.0), (260, 6.0), (275, 0.5)])
    r = _rally([
        _play(10, "serve", "blue-3", -15.0),
        _play(60, "receive", "red-4", 6.0),
        _play(120, "touch", "red-2", 4.0),
        _play(205, "toss", "red-1", 2.0),
        _play(260, "attack", "red-3", 2.0),
    ], scorer="red", outcome="attack", outcome_player="red-3")
    assert out_of_reach.drop([r], h, np.ones(len(h), bool)) is True
    assert [p["kind"] for p in r["plays"]] == ["serve", "receive", "toss", "attack"]
    assert (r["outcome"], r["outcome_player"]) == ("attack", "red-3")


def test_hand_made_plays_and_checked_rallies_stay():
    h = _track([(0, 6.5), (60, 1.5), (150, 14.3), (300, 2.0)])
    done = np.ones(len(h), bool)
    by_hand = _rally([_play(10, "serve", "blue-3", -15.0), _play(150, "toss", "red-2", 4.0, by_hand=True)])
    checked = _rally([_play(10, "serve", "blue-3", -15.0), _play(150, "toss", "red-2", 4.0)], provisional=False)
    assert out_of_reach.drop([by_hand, checked], h, done) is False
    assert len(by_hand["plays"]) == 2 and len(checked["plays"]) == 2


def test_high_contact_after_a_low_touch_moves_to_the_low_point():
    # 低い所（3.5 マス）で触って上げたボールを、上がりきった近くで接触と読んだ。外さずに低い所へ移し、そこの人にする
    h = _track([(0, 6.5), (60, 3.6), (90, 15.0), (110, 15.5), (200, 2.0)])
    ball = np.full((400, 2), np.nan)
    players = np.full((400, 8, 2), np.nan)
    ball[60] = _xy(6.0)
    players[:, 6] = _xy(6.0)  # red-3 は低い所の真下
    players[:, 7] = _xy(2.0)  # red-4 は上がりきった所の下
    r = _rally([_play(5, "serve", "blue-3", -15.0), _play(100, "receive", "red-4", 2.0)])
    assert out_of_reach.drop([r], h, np.ones(len(h), bool), players=players, ball=ball) is True
    p = r["plays"][1]
    assert (p["frame"], p["kind"], p["player"]) == (60, "receive", "red-3")


def test_previous_contact_is_not_taken_as_the_low_point():
    # レシーブで上げた頂点の誤った接触。低い所は前のレシーブそのものなので、移さずに外す
    h = _track([(0, 6.5), (60, 1.5), (150, 14.3), (300, 2.0)])
    assert out_of_reach.touched_low(h, None, 140, 60) is None
