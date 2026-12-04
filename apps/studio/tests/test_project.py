"""試合フォルダ: 取り込み時の録画コピーと、フォルダごと動かしても録画を見つけられること。"""
import json

import pytest

from vbstudio import project
from vbstudio.project import VIDEO_NAME, CopyCancelled, Match, list_matches


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("VBSTUDIO_HOME", str(tmp_path / "app"))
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
