import numpy as np

from aegis.analyze import score_after
from aegis.court import mas, mas_label, to_pixel
from aegis.points import extract_points


def _timeline(*segments):
    rows = []
    for (b, r), n in segments:
        rows += [(b, r)] * n
    return np.array(rows, np.int16)


def test_one_point_per_increment():
    s = _timeline(((0, 0), 50), ((1, 0), 50), ((1, 1), 50))
    pts, sets = extract_points(s)
    assert [(p.frame, p.team, p.score) for p in pts] == [(50, "blue", (1, 0)), (100, "red", (1, 1))]
    assert len(sets) == 1


def test_short_flicker_and_unreadable_frames_are_ignored():
    s = _timeline(((0, 0), 50), ((7, 0), 3), ((-1, -1), 20), ((0, 0), 10), ((0, 1), 40))
    pts, _ = extract_points(s)
    assert [(p.team, p.score) for p in pts] == [("red", (0, 1))]


def test_two_point_jump_inserts_provisional_point():
    s = _timeline(((3, 3), 50), ((5, 3), 50))
    pts, _ = extract_points(s)
    assert [(p.score, p.inferred) for p in pts] == [((4, 3), True), ((5, 3), False)]


def test_reset_to_zero_starts_new_set():
    s = _timeline(((14, 12), 50), ((15, 12), 50), ((0, 0), 50), ((0, 1), 50))
    pts, sets = extract_points(s)
    assert [p.set_index for p in pts] == [0, 1]
    assert [x.start for x in sets] == [0, 100]


def test_big_jumps_and_decreases_are_ignored():
    s = _timeline(((3, 3), 50), ((9, 3), 50), ((3, 3), 50), ((2, 3), 50), ((3, 4), 50))
    pts, _ = extract_points(s)
    assert [(p.team, p.score) for p in pts] == [("red", (3, 4))]


def test_long_lasting_jump_resyncs_base():
    # 読めない間に何点も進み、そのあと読めた表示が続いたら、そこから数え直す
    s = _timeline(((0, 1), 300), ((3, 4), 300), ((4, 4), 300), ((4, 5), 300))
    pts, _ = extract_points(s)
    assert [(p.team, p.score) for p in pts] == [("blue", (4, 4)), ("red", (4, 5))]


def test_point_frame_starts_when_only_the_scoring_side_is_readable():
    # 赤が 10→11 に変わってから、青の数字がしばらく読めず、両方そろって読めたのは後。
    # 得点フレームは赤の新しい数字が見え始めたところ（そろうまで待つと次のラリーのワープを前のラリーに入れてしまう）
    s = _timeline(((8, 10), 50), ((-1, 10), 30), ((-1, 11), 40), ((8, 11), 50))
    pts, _ = extract_points(s)
    assert [(p.frame, p.team, p.score) for p in pts] == [(80, "red", (8, 11))]


def test_point_frame_is_not_moved_by_a_short_glimpse():
    s = _timeline(((8, 10), 50), ((-1, 10), 30), ((-1, 11), 5), ((8, 11), 50))
    pts, _ = extract_points(s)
    assert [p.frame for p in pts] == [85]


def test_scores_recompute_per_set():
    rallies = [{"set": 0, "scorer": "blue"}, {"set": 0, "scorer": "red"}, {"set": 1, "scorer": "red"}]
    assert score_after(rallies) == [(1, 0), (1, 1), (0, 1)]


def test_mas_numbers():
    x, y = to_pixel(-0.5, 0.5)
    assert mas(x, y) == ("left", 1, 1)
    x, y = to_pixel(17.5, 17.5)
    assert mas(x, y) == ("right", 18, 18)
    x, y = to_pixel(-19, 5)
    assert mas_label(x, y) == "コート外"
