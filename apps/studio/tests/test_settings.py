"""アプリ設定は試合フォルダの外に持つ（ADR 0080・0081）。ffmpeg は同梱物を先に探す。"""
import json
import sys

import pytest

from aegis import detect, project, settings
from aegis.project import Match


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    monkeypatch.setattr(project, "FREE_SPACE_MARGIN", 0)
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x" * 100)
    return src


def _create(src, name="試合"):
    return Match.create(name, str(src), 0, 99, 30.0, 3840, 1080)


def test_last_opened_lives_in_settings_not_match_folder(home):
    m = _create(home)
    m.mark_opened()
    assert m.last_opened is not None
    assert "last_opened" not in json.loads(m.json_path.read_text(encoding="utf-8"))
    assert settings.settings_path().parent == project.data_root().parent


def test_removing_settings_keeps_match_but_forgets_last_opened(home):
    m = _create(home)
    m.mark_opened()
    settings.settings_path().unlink()  # アンインストールで設定だけ消えた
    assert [x.name for x in project.list_matches()] == ["試合"]
    assert Match.load(m.folder).last_opened is None


def test_rename_and_delete_follow_settings(home):
    m = _create(home)
    m.mark_opened()
    when = m.last_opened
    m.rename("新しい名前")
    assert m.last_opened == when
    assert settings.last_opened("試合") is None
    m.delete()
    assert settings.last_opened("新しい名前") is None


def test_old_last_opened_in_match_json_moves_to_settings(home):
    m = _create(home)
    d = json.loads(m.json_path.read_text(encoding="utf-8"))
    d["last_opened"] = "2026-01-02T03:04:05"
    m.json_path.write_text(json.dumps(d), encoding="utf-8")
    loaded = Match.load(m.folder)
    assert loaded.last_opened == "2026-01-02T03:04:05"
    loaded.save()
    assert "last_opened" not in json.loads(m.json_path.read_text(encoding="utf-8"))


def test_broken_settings_file_starts_fresh(home):
    settings.settings_path().parent.mkdir(parents=True, exist_ok=True)
    settings.settings_path().write_text("{壊れた", encoding="utf-8")
    assert settings.last_opened("x") is None
    settings.record_opened("x", "2026-01-01T00:00:00")
    assert settings.last_opened("x") == "2026-01-01T00:00:00"


def test_ffmpeg_prefers_env_then_bundle_then_path(tmp_path, monkeypatch):
    monkeypatch.delenv("AEGIS_FFMPEG", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert detect.ffmpeg_exe() == "ffmpeg"

    (tmp_path / "ffmpeg").mkdir()
    (tmp_path / "ffmpeg" / "ffmpeg.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    assert detect.ffmpeg_exe() == str(tmp_path / "ffmpeg" / "ffmpeg.exe")
    assert detect.ffprobe_exe() == "ffprobe"  # 同梱が無ければ PATH

    monkeypatch.setenv("AEGIS_FFMPEG", "C:/x/ffmpeg.exe")
    assert detect.ffmpeg_exe() == "C:/x/ffmpeg.exe"


def test_flag_is_remembered(home):
    assert settings.flag("ball_path") is False
    assert settings.flag("ball_path", True) is True
    settings.set_flag("ball_path", True)
    assert settings.flag("ball_path") is True
    settings.set_flag("ball_path", False)
    assert settings.flag("ball_path", True) is False
