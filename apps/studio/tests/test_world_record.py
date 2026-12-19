"""ワールドの試合の記録（JSON）から、最初の立ち位置で選手の名前を決める。"""
import json
from datetime import datetime

import numpy as np
import pytest

from aegis import court, world_record

RECORD = {
    "matches": [
        {"no": 11, "winner": 0, "teams": ["Red Team", "Blue Team"], "sets": [1, 0], "points": [[15, 12]],
         "date": "2026-12-20 00:25", "min": 11,
         "players": [["はっきん", "フユト．", "やまらいん", "佐藤しお330"], ["Leon s cap", "Nasu․", "あめまめ", "まふにゃん"]]},
        {"no": 10, "winner": 0, "teams": ["Red Team", "Blue Team"], "sets": [1, 0], "points": [[15, 10]],
         "date": "2026-12-20 00:13", "min": 9,
         "players": [["はっきん", "Nasu․", "あめまめ", "やまらいん"], ["フユト．", "まふにゃん", "Leon s cap", "佐藤しお330"]]},
        {"no": 8, "winner": 0, "teams": ["Red Team", "Blue Team"], "sets": [1, 0], "points": [[15, 10]],
         "date": "2026-12-19 23:48", "min": 10,
         "players": [["a", "b", "c", "d", "e"], ["f", "g", "h", "i", "j"]]},
    ]
}


def test_parse_maps_team_names_to_colors():
    ms = world_record.parse(json.dumps(RECORD, ensure_ascii=False))
    assert [m.no for m in ms] == [11, 10, 8]
    assert ms[0].teams["red"][0] == "はっきん" and ms[0].teams["blue"][3] == "まふにゃん"
    assert ms[0].points == {"red": 15, "blue": 12}
    assert ms[0].usable and not ms[2].usable


def test_parse_rejects_non_json():
    with pytest.raises(world_record.RecordError):
        world_record.parse("こんにちは")


def test_pick_prefers_same_score_then_nearest_time():
    ms = world_record.parse(json.dumps(RECORD, ensure_ascii=False))
    assert world_record.pick(ms, {"red": 15, "blue": 12}, None) == 0
    # 15-10 は 2 試合ある。撮影の日時に近いほう
    assert world_record.pick(ms, {"red": 15, "blue": 10}, datetime(2026, 12, 19, 23, 37)) == 2
    assert world_record.pick(ms, {"red": 15, "blue": 10}, datetime(2026, 12, 20, 0, 4)) == 1
    assert world_record.pick(ms, {"red": 3, "blue": 2}, None) is None


def test_recorded_at_reads_obs_names():
    assert world_record.recorded_at(r"C:\v\2026-12-20 00-13-05.mp4") == datetime(2026, 12, 20, 0, 13, 5)
    assert world_record.recorded_at("/v/aegis-20261220-001305.mp4") == datetime(2026, 12, 20, 0, 13, 5)
    assert world_record.recorded_at("/v/match.mp4") is None


def _px(u, v):
    return court.to_pixel(u, v)


def _players(spots: dict[int, tuple[float, float]], n=200):
    """slot（blue-1..4 = 0..3, red-1..4 = 4..7）→ マスの位置に、ずっと立っている。"""
    p = np.full((n, 8, 2), np.nan, np.float32)
    for k, (u, v) in spots.items():
        p[:, k] = _px(u, v)
    return p


def test_names_follow_start_positions():
    # 青は左半面（画像の右がネット）。青から見て左は画像の上、前はネット側
    # 赤は右半面でサーブ側。サーバー（右後）はエンドラインの外、画像の上（SERVER_LANDING）
    spots = {
        0: (-13.5, 13.5),  # blue-1: 左後ろ（画像の左）・下 → 青の右後
        1: (-4.5, 4.5),  # blue-2: ネット側・上 → 青の左前
        2: (-13.5, 4.5),  # blue-3: 後ろ・上 → 青の左後
        3: (-4.5, 13.5),  # blue-4: ネット側・下 → 青の右前
        4: (19.0, 5.0),  # red-1: サーバー → 赤の右後
        5: (4.5, 13.5),  # red-2: ネット側・下 → 赤の左前
        6: (13.5, 13.5),  # red-3: 後ろ・下 → 赤の左後
        7: (4.5, 4.5),  # red-4: ネット側・上 → 赤の右前
    }
    players = _players(spots)
    rallies = [{"start": 10, "end": 190, "set": 0, "scorer": "red",
                "plays": [{"frame": 150, "kind": "serve", "player": "red-1", "team": "red"}]}]
    starts = world_record.start_quadrants(players, rallies, 30.0)
    assert starts["blue"].side == "left" and starts["red"].side == "right"
    m = world_record.parse(json.dumps(RECORD, ensure_ascii=False))[0]
    names = world_record.names_for(m, starts)
    assert names["blue-2"] == "Leon s cap"  # 左前
    assert names["blue-4"] == "Nasu․"  # 右前
    assert names["blue-3"] == "あめまめ"  # 左後
    assert names["blue-1"] == "まふにゃん"  # 右後
    assert names["red-2"] == "はっきん"  # 左前
    assert names["red-4"] == "フユト．"  # 右前
    assert names["red-3"] == "やまらいん"  # 左後
    assert names["red-1"] == "佐藤しお330"  # 右後（最初のサーバー）


def test_five_player_record_is_refused():
    m = world_record.parse(json.dumps(RECORD, ensure_ascii=False))[2]
    with pytest.raises(world_record.RecordError):
        world_record.names_for(m, {})


def test_team_not_seen_is_left_out():
    players = _players({0: (-13.5, 13.5), 1: (-4.5, 4.5), 2: (-13.5, 4.5), 3: (-4.5, 13.5)})
    rallies = [{"start": 10, "end": 190, "set": 0, "scorer": "blue", "plays": []}]
    starts = world_record.start_quadrants(players, rallies, 30.0)
    assert set(starts) == {"blue"}


def test_dialog_fills_names(tmp_path):
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from aegis.project import Match
    from aegis.ui.review import PlayersDialog
    from aegis.ui.world_record import WorldRecordDialog

    m = Match(folder=tmp_path, name="t", video=str(tmp_path / "video.mp4"), start_frame=0, end_frame=199,
              fps=30.0, width=3840, height=1080, source_video=r"C:\v\2026-12-20 00-14-00.mp4")
    players = _players({0: (-13.5, 13.5), 1: (-4.5, 4.5), 2: (-13.5, 4.5), 3: (-4.5, 13.5),
                        4: (19.0, 5.0), 5: (4.5, 13.5), 6: (13.5, 13.5), 7: (4.5, 4.5)})
    # 録画は 15-12 で赤の勝ち → No.11
    rallies = [{"start": 10, "end": 190, "set": 0, "scorer": "red",
                "plays": [{"frame": 150, "kind": "serve", "player": "red-1", "team": "red"}]}]
    rallies += [{"set": 0, "scorer": "red", "inferred": True}] * 14 + [{"set": 0, "scorer": "blue", "inferred": True}] * 12
    d = WorldRecordDialog(m, players, rallies)
    d.text.setPlainText(json.dumps(RECORD, ensure_ascii=False))
    app.processEvents()
    assert d.pick.currentIndex() == 0 and d.ok.isEnabled()
    assert d.names["red-1"] == "佐藤しお330"
    pd = PlayersDialog(m, None, rallies)
    pd.edits["blue-1"].setText("はっきん")  # 前に手で付けた名前と重なったら、そちらは空ける
    pd.fill(d.names)
    v = pd.values()
    assert v["red-2"] == "はっきん" and v["blue-1"] == "まふにゃん"
    d.text.setPlainText("x")
    app.processEvents()
    assert not d.ok.isEnabled()
