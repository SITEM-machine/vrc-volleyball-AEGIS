"""VRChat のカメラドリーに読み込ませるパス（ADR 0202）。"""
import json

import pytest

from aegis import vrchat


def test_bundled_path_has_overhead_and_side():
    points = vrchat.load_paths(vrchat.source_dir() / vrchat.PATH_FILE)
    paths = {p["PathIndex"] for p in points}
    assert paths == {0, 1}
    assert all(p["IsLocal"] is False for p in points)  # ワールド基準
    top = [p for p in points if p["PathIndex"] == 0]
    assert all(p["Rotation"]["X"] > 80 for p in top)    # パス 1（VRCSender1）は真上から見下ろす


def test_install_into_camera_paths(tmp_path):
    docs = tmp_path / "Documents"
    assert not vrchat.is_installed(docs)
    dest = vrchat.install(documents=docs)
    assert dest == docs / "VRChat" / "CameraPaths" / vrchat.PATH_FILE
    assert vrchat.is_installed(docs)
    assert dest.read_bytes() == (vrchat.source_dir() / vrchat.PATH_FILE).read_bytes()
    vrchat.install(documents=docs)  # 入れ直しても上書きするだけ


def test_broken_source_is_reported(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    (src / vrchat.PATH_FILE).write_text(json.dumps([{"PathIndex": 0}]), encoding="utf-8")
    with pytest.raises(vrchat.VrchatError):
        vrchat.install(src, tmp_path / "Documents")
