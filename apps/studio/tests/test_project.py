"""試合フォルダ: 取り込み時の録画コピーと、フォルダごと動かしても録画を見つけられること。"""
import json

import pytest

from aegis import project
from aegis.project import VIDEO_NAME, CopyCancelled, Match, list_matches


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x" * (3 * 1024 + 5))
    monkeypatch.setattr(project, "COPY_CHUNK", 1024)
    monkeypatch.setattr(project, "FREE_SPACE_MARGIN", 0)
    return src


def _create(src, **kw):
    return Match.create("試合", str(src), 0, 99, 30.0, 3840, 1080, **kw)


def test_create_copies_video_into_match_folder(home):
    m = _create(home)
    copied = m.folder / VIDEO_NAME
    assert copied.read_bytes() == home.read_bytes()
    assert m.video == str(copied)
    assert json.loads(m.json_path.read_text(encoding="utf-8"))["video"] == VIDEO_NAME


def test_match_opens_after_original_is_removed(home):
    m = _create(home)
    home.unlink()
    assert Match.load(m.folder).video == str(m.folder / VIDEO_NAME)


def test_rename_keeps_video_inside_folder(home):
    m = _create(home)
    m.rename("別の名前")
    loaded = Match.load(m.folder)
    assert m.folder.name == "別の名前"
    assert loaded.video == str(m.folder / VIDEO_NAME)
    assert (m.folder / VIDEO_NAME).exists()


def test_cancelled_copy_leaves_no_match(home):
    with pytest.raises(CopyCancelled):
        _create(home, progress=lambda x: x < 0.5)
    assert list_matches() == []
    assert list(project.data_root().iterdir()) == []


def test_not_enough_space_is_rejected(home, monkeypatch):
    monkeypatch.setattr(project, "FREE_SPACE_MARGIN", 10**18)
    with pytest.raises(OSError, match="空き容量"):
        _create(home)
    assert list(project.data_root().iterdir()) == []


def test_old_match_with_absolute_path_still_loads(home):
    m = _create(home)
    d = json.loads(m.json_path.read_text(encoding="utf-8"))
    d["video"] = str(home)
    m.json_path.write_text(json.dumps(d), encoding="utf-8")
    assert Match.load(m.folder).video == str(home)


def test_move_play_keeps_scenes_in_time_order():
    """プレーの流れの並べ替え: 場面（時刻と位置）は時刻の順のまま、種類とだれがだけが動く。"""
    from aegis.project import move_play

    plays = [
        {"frame": 10, "kind": "serve", "player": "blue-1", "team": "blue", "x": 1.0, "y": 2.0},
        {"frame": 40, "kind": "toss", "player": "red-2", "team": "red", "x": 3.0, "y": 4.0},
        {"frame": 70, "kind": "receive", "player": "red-1", "team": "red", "x": 5.0, "y": 6.0, "under_net": True},
    ]
    out = move_play(plays, 2, 1)
    assert [(p["frame"], p["x"], p["y"]) for p in out] == [(10, 1.0, 2.0), (40, 3.0, 4.0), (70, 5.0, 6.0)]
    assert [(p["kind"], p["player"]) for p in out] == [("serve", "blue-1"), ("receive", "red-1"), ("toss", "red-2")]
    assert "by_hand" not in out[0] and out[1]["by_hand"] and out[2]["by_hand"]
    assert out[1]["under_net"] is True
    assert plays[1]["kind"] == "toss"  # 元の並びは変えない

    assert [p["kind"] for p in move_play(plays, 0, 2)] == ["toss", "receive", "serve"]
    assert move_play(plays, 1, 1) == plays


def test_create_remembers_original_video(home):
    m = _create(home)
    assert Match.load(m.folder).source_video == str(home)


def test_video_files_lists_copy_and_original(home):
    m = _create(home)
    files = Match.load(m.folder).video_files()
    assert [(f.kind, f.path, f.exists) for f in files] == [
        ("copy", m.folder / VIDEO_NAME, True),
        ("source", home, True),
    ]
    home.unlink()
    assert [f.exists for f in Match.load(m.folder).video_files()] == [True, False]


def test_video_files_of_old_match_without_original(home):
    m = _create(home)
    d = json.loads(m.json_path.read_text(encoding="utf-8"))
    d.pop("source_video")
    m.json_path.write_text(json.dumps(d), encoding="utf-8")
    files = Match.load(m.folder).video_files()
    assert [(f.kind, f.path) for f in files] == [("copy", m.folder / VIDEO_NAME)]
