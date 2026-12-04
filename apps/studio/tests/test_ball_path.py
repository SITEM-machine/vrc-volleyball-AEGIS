import numpy as np

from aegis.analyze import ball_path, play_segment

RALLY = {
    "start": 100, "end": 300,
    "plays": [
        {"frame": 120, "kind": "serve"},
        {"frame": 160, "kind": "receive"},
        {"frame": 200, "kind": "toss"},
        {"frame": 230, "kind": "attack"},
    ],
}


def test_segment_between_plays():
    s = play_segment(RALLY, 210)
    assert s[:2] == (200, 230)
    assert s[2]["kind"] == "toss" and s[3]["kind"] == "attack"


def test_segment_on_contact_frame_starts_there():
    s = play_segment(RALLY, 230)
    assert s[:2] == (230, 300)  # スパイクから得点（ラリーの終わり）まで
    assert s[2]["kind"] == "attack" and s[3] is None


def test_no_segment_before_first_play_or_outside_rally():
    assert play_segment(RALLY, 110) is None
    assert play_segment(RALLY, 301) is None
    assert play_segment({"start": None, "end": None, "plays": []}, 5) is None


def test_unsorted_plays_and_plays_outside_rally_are_handled():
    r = {"start": 0, "end": 50, "plays": [{"frame": 30, "kind": "toss"}, {"frame": 10, "kind": "receive"}, {"frame": 80, "kind": "attack"}]}
    assert play_segment(r, 20)[:2] == (10, 30)
    assert play_segment(r, 40)[:2] == (30, 50)


def test_ball_path_splits_on_missing_frames():
    ball = np.array([[0, 0], [1, 1], [np.nan, np.nan], [3, 3], [4, 4]], np.float32)
    assert ball_path(ball, 0, 4) == [[(0.0, 0.0), (1.0, 1.0)], [(3.0, 3.0), (4.0, 4.0)]]
    assert ball_path(ball, 3, 99) == [[(3.0, 3.0), (4.0, 4.0)]]
