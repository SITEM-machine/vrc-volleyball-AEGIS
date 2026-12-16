"""同じ人が続けて触ったことになっているプレーを、見下ろしと横の高さで確かめて直す（ADR 0246）。"""
import numpy as np

from aegis import court, repeats

N = 400


def _heights(points: list[tuple[int, float]]) -> np.ndarray:
    """(フレーム, 高さ) を線でつないだ高さ。折れた所で上下の速さが急に変わる（触った）。"""
    fs, hs = zip(*points)
    h = np.full(N, np.nan)
    h[fs[0]:fs[-1] + 1] = np.interp(np.arange(fs[0], fs[-1] + 1), fs, hs)
    return h


def _xy(u: float, v: float = 9.0) -> tuple[float, float]:
    return court.to_pixel(u, v)


def _play(f: int, kind: str, player: str, u: float, v: float = 9.0, **kw) -> dict:
    x, y = _xy(u, v)
    return {"frame": f, "kind": kind, "player": player, "team": player.split("-")[0], "x": x, "y": y, **kw}


def _rally(plays: list[dict], **kw) -> dict:
    return {"plays": plays, "provisional": True, "scorer": "blue", "outcome": "unknown", "outcome_player": None, **kw}


def _scene():
    """赤のサーブ → blue-1 のレシーブ（100）→ 何か（200）。ボールは見下ろしでずっと動いている。"""
    ball = np.array([[300.0 + 3 * f, 500.0] for f in range(N)])
    players = np.full((N, 8, 2), np.nan)
    players[:, 4] = _xy(17)
    return players, ball


def test_kick_is_large_only_where_the_ball_is_hit():
    h = _heights([(0, 6.0), (100, 1.0), (130, 9.0), (300, 0.5)])
    done = np.ones(N, bool)
    assert repeats.touch_kick(h, done, 100) > repeats.KICK  # 落ちてきたのを上げた
    assert repeats.touch_kick(h, done, 200) < repeats.KICK  # 飛んでいる途中
    assert repeats.touch_kick(h, done, 100, 60.0) is not None
    assert repeats.touch_kick(h, np.zeros(N, bool), 100) is None  # 読めていない


def test_second_touch_without_a_kick_is_dropped():
    # blue-1 がレシーブ（100 で上げた）。200 はボールが blue-1 のそばを落ちていっただけ
    players, ball = _scene()
    players[:, 0] = ball  # blue-1 はずっとボールのそば
    h = _heights([(0, 6.0), (100, 1.0), (160, 8.0), (300, 0.5)])
    r = _rally([_play(10, "serve", "red-1", 17), _play(100, "receive", "blue-1", -8), _play(200, "toss", "blue-1", -6)])
    assert repeats.resolve([r], h, np.ones(N, bool), players=players, ball=ball) is True
    assert [(p["frame"], p["player"]) for p in r["plays"]] == [(10, "red-1"), (100, "blue-1")]


def test_two_real_touches_go_to_the_teammate_beside_the_ball():
    # 200 でもボールは上げられている。そのとき blue-1 と重なって blue-2 がいた
    players, ball = _scene()
    players[:, 0] = ball
    players[150:, 1] = ball[150:] + [20.0, 0.0]
    h = _heights([(0, 6.0), (100, 1.0), (150, 7.0), (200, 2.0), (260, 7.0), (300, 0.5)])
    r = _rally([_play(10, "serve", "red-1", 17), _play(100, "receive", "blue-1", -8), _play(200, "toss", "blue-1", -6)])
    assert repeats.resolve([r], h, np.ones(N, bool), players=players, ball=ball) is True
    assert [p["player"] for p in r["plays"]] == ["red-1", "blue-1", "blue-2"]


def test_without_a_teammate_the_touch_far_from_its_player_is_dropped():
    # 両方とも上げているが、ほかに誰もいない。100 の blue-1 はボールから遠い（前の人の取り残し）
    players, ball = _scene()
    players[:, 0] = ball + [180.0, 0.0]
    players[180:, 0] = ball[180:]
    h = _heights([(0, 6.0), (100, 1.0), (150, 7.0), (200, 2.0), (260, 7.0), (300, 0.5)])
    r = _rally([_play(10, "serve", "red-1", 17), _play(100, "receive", "blue-1", -8), _play(200, "toss", "blue-1", -6)])
    assert repeats.resolve([r], h, np.ones(N, bool), players=players, ball=ball) is True
    assert [p["frame"] for p in r["plays"]] == [10, 200]


def test_blocker_may_touch_again_after_the_block():
    players, ball = _scene()
    h = _heights([(0, 6.0), (100, 8.0), (110, 5.0), (200, 1.0), (300, 0.5)])
    r = _rally([_play(10, "serve", "blue-1", -17), _play(100, "attack", "red-2", 2), _play(110, "block", "blue-3", -0.5),
                _play(200, "dig", "blue-3", -6)])
    assert repeats.resolve([r], h, np.ones(N, bool), players=players, ball=ball) is False


def test_unread_height_uses_the_still_ball_from_above():
    # 高さが読めない。200 の前後でボールは見下ろしでほとんど動いていない（持っている）
    players, ball = _scene()
    ball[170:] = ball[170]
    r = _rally([_play(10, "serve", "red-1", 17), _play(100, "receive", "blue-1", -8), _play(200, "toss", "blue-1", -6)])
    h = np.full(N, np.nan)
    assert repeats.resolve([r], h, np.zeros(N, bool), players=players, ball=ball) is True
    assert [p["frame"] for p in r["plays"]] == [10, 100]


def test_hand_made_plays_serve_and_checked_rallies_stay():
    players, ball = _scene()
    h = _heights([(0, 6.0), (100, 1.0), (160, 8.0), (300, 0.5)])
    done = np.ones(N, bool)
    by_hand = _rally([_play(10, "serve", "red-1", 17), _play(100, "receive", "blue-1", -8),
                      _play(200, "toss", "blue-1", -6, by_hand=True)])
    checked = _rally([_play(10, "serve", "red-1", 17), _play(100, "receive", "blue-1", -8),
                      _play(200, "toss", "blue-1", -6)], provisional=False)
    # サーバーがサーブのあとに触ったことになっていても、サーブは外さない
    serve = _rally([_play(150, "serve", "blue-1", -17), _play(200, "touch", "blue-1", -15)])
    assert repeats.resolve([checked], h, done, players=players, ball=ball) is False
    repeats.resolve([by_hand, serve], h, done, players=players, ball=ball)
    assert [p["frame"] for p in by_hand["plays"]] == [10, 200]
    assert [p["frame"] for p in serve["plays"]] == [150]
