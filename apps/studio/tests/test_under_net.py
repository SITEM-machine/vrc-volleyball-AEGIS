"""ネットより下で触って上へ返したボールは、スパイクではなくレシーブにする。"""
import numpy as np
import pytest

from aegis import camera_layout, under_net


def _track(points: list[tuple[int, float]], n: int = 200) -> np.ndarray:
    """(フレーム, 高さ) を線でつないだ、フレームごとのボールの高さ。"""
    h = np.full(n, np.nan)
    fs, hs = zip(*points)
    h[fs[0]:fs[-1] + 1] = np.interp(np.arange(fs[0], fs[-1] + 1), fs, hs)
    return h


@pytest.mark.parametrize("layout", list(camera_layout.LAYOUTS.values()), ids=lambda lay: lay.id)
def test_net_top_is_about_net_height(layout):
    # ネットの上端は約 2.43 m（約 4.9 マス）。新旧どちらの配置でもそろう
    with camera_layout.use(layout):
        assert 4.6 < under_net.net_top() < 5.3


def test_low_bump_over_the_net_is_not_a_spike():
    # トスが落ちてきて、胸の高さ（1.8 マス）で触り、ネットを越える高さまで上へ返した
    h = _track([(70, 7.0), (100, 1.8), (125, 7.5)])
    assert under_net.is_under_net(h, 100) is True


def test_contact_frame_a_little_off_still_reads_the_low_touch():
    h = _track([(70, 7.0), (100, 1.8), (125, 7.5)])
    assert under_net.is_under_net(h, 102) is True
    assert under_net.is_under_net(h, 98) is True


def test_spike_above_the_net_stays():
    # アンテナくらいの高さで打ち下ろした
    h = _track([(80, 6.5), (100, 6.0), (110, 0.2), (115, 1.2)])
    assert under_net.is_under_net(h, 100) is False


def test_spike_read_late_stays():
    # 接触のフレームが打った後ろへずれて、低く読めた。ボールは下がり続け、床で跳ねてもネットまで上がらない
    h = _track([(90, 6.0), (95, 5.8), (100, 4.0), (106, 0.3), (115, 2.0)])
    assert under_net.is_under_net(h, 100) is False


def test_jump_at_net_top_stays():
    # ネットの上端くらい（4.7 マス）で跳んで触ったボールは、読みの誤差があるので直さない
    h = _track([(85, 6.0), (100, 4.7), (115, 8.0)])
    assert under_net.is_under_net(h, 100) is False


def test_low_touch_that_falls_stays():
    # ネットより下で触ったが、上へ返らずに落ちた（相手へ返していない）
    h = _track([(85, 4.0), (100, 1.5), (106, 1.8), (120, 0.2)])
    assert under_net.is_under_net(h, 100) is False


def test_unknown_height_decides_nothing():
    h = np.full(200, np.nan)
    assert under_net.is_under_net(h, 100) is None


def test_window_scales_with_fps():
    # 60fps の映像でも、同じ時間の動きを同じに見る
    h = _track([(140, 7.0), (200, 1.8), (250, 7.5)], n=400)
    assert under_net.is_under_net(h, 204, fps=60.0) is True


def _rally(attack: dict | None = None) -> dict:
    plays = [
        {"frame": 10, "kind": "serve", "player": "blue-1", "team": "blue"},
        {"frame": 40, "kind": "receive", "player": "red-1", "team": "red"},
        {"frame": 70, "kind": "toss", "player": "red-2", "team": "red"},
        {"frame": 100, "kind": "attack", "player": "red-3", "team": "red", **(attack or {})},
        {"frame": 150, "kind": "dig", "player": "blue-2", "team": "blue"},
        {"frame": 170, "kind": "toss", "player": "blue-3", "team": "blue"},
    ]
    return {"id": "r", "plays": plays}


def _bump():
    h = _track([(70, 7.0), (100, 1.8), (125, 7.5), (150, 2.0)])
    return h, ~np.isnan(h)


def test_relabel_turns_the_return_into_receive_and_the_next_into_receive():
    h, done = _bump()
    r = _rally()
    assert under_net.relabel([r], h, done) is True
    kinds = [p["kind"] for p in r["plays"]]
    assert kinds == ["serve", "receive", "toss", "receive", "receive", "toss"]
    assert r["plays"][3]["under_net"] is True
    # 2 回目は直さない
    assert under_net.relabel([r], h, done) is False


def test_relabel_keeps_what_a_person_chose():
    h, done = _bump()
    r = _rally({"by_hand": True})
    assert under_net.relabel([r], h, done) is False
    assert r["plays"][3]["kind"] == "attack"


def test_relabel_waits_until_the_height_is_read():
    h, done = _bump()
    done[:] = False
    r = _rally()
    assert under_net.relabel([r], h, done) is False
    assert under_net.relabel([r], None, None) is False
    assert r["plays"][3]["kind"] == "attack"


def test_relabel_keeps_a_block_after_the_return():
    h, done = _bump()
    r = _rally()
    r["plays"][4]["kind"] = "block"
    under_net.relabel([r], h, done)
    assert [p["kind"] for p in r["plays"]][3:5] == ["receive", "block"]


def test_ideal_positions_skip_the_return():
    # 理想ブロック・理想ディグ・理想初期位置はスパイク（とその前のトス）にだけ出す。ネット下の返球には出さない
    from aegis import block, dig, initial
    from aegis.project import PLAYER_IDS

    h, done = _bump()
    r = _rally()
    r["start"], r["end"] = 0, 199
    for p in r["plays"]:
        p["x"], p["y"] = 500.0, 500.0
    players = np.full((200, 8, 2), 500.0)
    ball = np.full((200, 2), 500.0)

    def shown():
        return (len(dig.ideal_digs(r, players, PLAYER_IDS)), len(block.ideal_blocks(r, players, ball, PLAYER_IDS)),
                len(initial.ideal_initials(r, players, PLAYER_IDS)))

    assert all(shown())
    under_net.relabel([r], h, done)
    assert shown() == (0, 0, 0)


def test_point_won_by_the_return_is_a_receive_point():
    # 返球で点が入ったら、相手のミスでも決まり手はレシーブ
    h, done = _bump()
    r = _rally()
    r["plays"] = r["plays"][:5]
    r.update(scorer="red", outcome="attack", outcome_player="red-3")
    under_net.relabel([r], h, done)
    assert (r["outcome"], r["outcome_player"]) == ("receive", "red-3")


def test_point_won_by_a_later_spike_keeps_its_outcome():
    h, done = _bump()
    r = _rally()
    r["plays"].append({"frame": 190, "kind": "attack", "player": "red-1", "team": "red"})
    r.update(scorer="red", outcome="attack", outcome_player="red-1")
    under_net.relabel([r], h, done)
    assert r["outcome"] == "attack"


def test_outcome_labels_include_receive():
    from aegis.project import OUTCOME_KINDS, OUTCOME_LABEL

    assert "receive" in OUTCOME_KINDS and OUTCOME_LABEL["receive"] == "レシーブ"
