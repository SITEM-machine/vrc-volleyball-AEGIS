"""試合カードのサムネイル。"""
import cv2
import numpy as np

from aegis.ui.components import match_thumbnail


def test_thumbnail_written_under_japanese_folder(tmp_path):
    """日本語を含む試合フォルダにも書ける（Windows の cv2.imwrite は黙って失敗するため使わない）。"""
    folder = tmp_path / "練習試合"
    folder.mkdir()
    video = tmp_path / "v.avi"
    w = cv2.VideoWriter(str(video), cv2.VideoWriter_fourcc(*"MJPG"), 30, (320, 90))
    for _ in range(3):
        w.write(np.full((90, 320, 3), 128, np.uint8))
    w.release()
    out = match_thumbnail(str(video), 1, folder / "thumb.jpg")
    assert out is not None and out.is_file()
    assert cv2.imdecode(np.fromfile(str(out), np.uint8), cv2.IMREAD_COLOR).shape[1] == 480
