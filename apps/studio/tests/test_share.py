"""共有ファイル（.aegis）: 解析と確認の状態ごと書き出して、別の AEGIS で同じ状態で開けること。"""
import json
import zipfile

import numpy as np
import pytest

from aegis import project, share
from aegis.project import VIDEO_NAME, CopyCancelled, Match, list_matches


@pytest.fixture
def match(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    monkeypatch.setattr(project, "COPY_CHUNK", 1024)
    monkeypatch.setattr(share, "COPY_CHUNK", 1024)
    monkeypatch.setattr(project, "FREE_SPACE_MARGIN", 0)
    monkeypatch.setattr(share, "FREE_SPACE_MARGIN", 0)
    src = tmp_path / "rec.mp4"
    src.write_bytes(bytes(range(256)) * 40)
    m = Match.create("練習試合", str(src), 10, 99, 30.0, 3840, 1080, camera_layout="center")
    m.player_names["blue-1"] = "しなの"
    m.analysis.status = "done"
    m.analysis.progress = 1.0
    m.save()
    np.savez(m.tracks_path, ball=np.arange(12, dtype=np.float32).reshape(4, 3))
    m.save_rallies({"rallies": [{"start": 0, "end": 50, "provisional": False,
                                 "plays": [{"kind": "serve", "frame": 3, "player": "blue-1", "by_hand": True}]}]})
    m.work_dir.mkdir()
    np.savez(m.work_dir / "detections.npz", a=np.zeros(3))
    return m


def _move_home(tmp_path, monkeypatch, name="friend"):
    """別の人の PC の代わりに、別の AEGIS_HOME へ切り替える。"""
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / name))


def test_round_trip_keeps_analysis_and_review(match, tmp_path, monkeypatch):
    out = tmp_path / "share.aegis"
    share.export_match(match, out)
    _move_home(tmp_path, monkeypatch)
    m = share.import_match(out)
    assert m.name == "練習試合"
    assert m.analysis.status == "done"
    assert (m.start_frame, m.end_frame, m.fps, m.camera_layout) == (10, 99, 30.0, "center")
    assert m.player_names["blue-1"] == "しなの"
    assert m.video == str(m.folder / VIDEO_NAME)
    assert (m.folder / VIDEO_NAME).read_bytes() == (match.folder / VIDEO_NAME).read_bytes()
    r = m.load_rallies()["rallies"][0]
    assert r["provisional"] is False and r["plays"][0]["by_hand"] is True
    np.testing.assert_array_equal(m.load_tracks()["ball"], match.load_tracks()["ball"])
    assert (m.work_dir / "detections.npz").is_file()
    assert [x.folder for x in list_matches()] == [m.folder]


def test_source_path_of_sender_is_not_shared(match, tmp_path, monkeypatch):
    assert match.source_video
    out = tmp_path / "share.aegis"
    share.export_match(match, out)
    with zipfile.ZipFile(out) as zf:
        meta = json.loads(zf.read("match.json"))
        assert meta["source_video"] == "" and meta["video"] == VIDEO_NAME
        assert zf.getinfo(VIDEO_NAME).compress_type == zipfile.ZIP_STORED
    _move_home(tmp_path, monkeypatch)
    assert share.import_match(out).source_video == ""


def test_same_name_gets_numbered(match, tmp_path):
    out = tmp_path / "share.aegis"
    share.export_match(match, out)
    m = share.import_match(out)  # 同じ PC に読み込む
    assert m.folder.name == "練習試合 (2)"
    assert m.name == "練習試合 (2)"
    assert len(list_matches()) == 2


def test_export_needs_finished_analysis(match, tmp_path):
    match.analysis.status = "analyzing"
    assert share.can_export(match)
    with pytest.raises(share.ShareError):
        share.export_match(match, tmp_path / "x.aegis")
    assert not (tmp_path / "x.aegis").exists()


def test_cancelled_export_leaves_no_file(match, tmp_path):
    out = tmp_path / "share.aegis"
    with pytest.raises(CopyCancelled):
        share.export_match(match, out, progress=lambda x: x < 0.5)
    assert list(tmp_path.glob("share.aegis*")) == []


def test_cancelled_import_leaves_no_match(match, tmp_path, monkeypatch):
    out = tmp_path / "share.aegis"
    share.export_match(match, out)
    _move_home(tmp_path, monkeypatch)
    with pytest.raises(CopyCancelled):
        share.import_match(out, progress=lambda x: x < 0.5)
    assert list_matches() == []
    assert list(project.data_root().iterdir()) == []


def test_not_a_share_file(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    bad = tmp_path / "x.aegis"
    bad.write_bytes(b"not a zip")
    with pytest.raises(share.ShareError):
        share.import_match(bad)
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("hello.txt", "hi")
    with pytest.raises(share.ShareError, match="共有ファイルではありません"):
        share.import_match(bad)


def test_newer_format_asks_to_update(match, tmp_path, monkeypatch):
    out = tmp_path / "share.aegis"
    monkeypatch.setattr(share, "FORMAT", 2)
    share.export_match(match, out)
    monkeypatch.setattr(share, "FORMAT", 1)
    with pytest.raises(share.ShareError, match="最新版"):
        share.read_manifest(out)


def test_unknown_fields_from_newer_version_are_dropped(match, tmp_path, monkeypatch):
    out = tmp_path / "share.aegis"
    share.export_match(match, out)
    patched = tmp_path / "patched.aegis"
    with zipfile.ZipFile(out) as zi, zipfile.ZipFile(patched, "w") as zo:
        for i in zi.infolist():
            data = zi.read(i)
            if i.filename == "match.json":
                d = json.loads(data)
                d["future_field"] = 1
                data = json.dumps(d).encode()
            zo.writestr(i, data)
    _move_home(tmp_path, monkeypatch)
    assert share.import_match(patched).analysis.status == "done"
