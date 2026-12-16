"""動画の書き出し（ADR 0248）: 見直し画面の右側と同じ並びを 1 コマずつ描き、最後に採点を付けた mp4 ができる。"""
import json
import os
import shutil
import subprocess
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
cv2 = pytest.importorskip("cv2")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def flags(monkeypatch):
    from aegis import settings

    saved: dict[str, bool] = {}
    monkeypatch.setattr(settings, "flag", lambda k, d=False: saved.get(k, d))
    monkeypatch.setattr(settings, "set_flag", lambda k, on: saved.__setitem__(k, bool(on)))
    return saved


N = 40


def _match(tmp_path):
    """2 画面並列（3840×1080 を縮めた 960×270）の短い録画と、ラリー 2 本（片方だけ確認済み）の試合。"""
    from aegis.project import Match

    folder = tmp_path / "m"
    folder.mkdir()
    w = cv2.VideoWriter(str(folder / "video.mp4"), cv2.VideoWriter_fourcc(*"mp4v"), 30.0, (960, 270))
    for i in range(N):
        img = np.zeros((270, 960, 3), np.uint8)
        img[:, :480] = (40, 140, 200)  # 見下ろし
        img[:, 480:] = (90, 90, 90)  # 横
        cv2.putText(img, str(i), (20, 60), cv2.FONT_HERSHEY_SIMPLEX, 1.5, (255, 255, 255), 3)
        w.write(img)
    w.release()
    players = np.full((N, 8, 2), np.nan, np.float32)
    players[:, 0] = (700, 400)
    players[:, 4] = (1200, 600)
    np.savez_compressed(folder / "tracks.npz", players=players, ball=np.tile(np.array([900, 500], np.float32), (N, 1)))
    rallies = [
        {"id": "r1", "set": 0, "start": 2, "end": 11, "scorer": "blue", "outcome": "attack", "outcome_player": "blue-1",
         "provisional": False,
         "plays": [{"kind": "serve", "frame": 3, "player": "blue-1", "x": 700, "y": 400},
                   {"kind": "receive", "frame": 8, "player": "red-1", "x": 1200, "y": 600}]},
        {"id": "r2", "set": 0, "start": 20, "end": 35, "scorer": "red", "outcome": "unknown", "provisional": True,
         "plays": []},
    ]
    (folder / "rallies.json").write_text(json.dumps({"sets": [], "rallies": rallies}), encoding="utf-8")
    m = Match(folder=folder, name="m", video=str(folder / "video.mp4"), start_frame=0, end_frame=N - 1, fps=30.0,
              width=3840, height=1080, camera_layout="centered", player_names={"blue-1": "あお", "red-1": "あか"})
    m.save()
    return Match.load(folder)


def _page(qapp, m):
    from aegis.ui.review import ReviewPage

    page = ReviewPage(QtWidgets.QMainWindow())
    page.resize(1600, 1000)
    page.load(m)
    return page


def test_frame_has_video_board_and_play_flow(qapp, flags, tmp_path):
    from aegis.ui import export

    page = _page(qapp, _match(tmp_path))
    comp = export.FrameComposer(page, {"overlay": True, "block": True, "dig": True, "initial": True, "path": False})
    rgb = np.full((540, 1920, 3), 200, np.uint8)
    before = comp.frame(0, rgb, rally=0)  # 開始の前の余裕のコマも、そのラリーとして描く
    assert comp.info.title == "ラリー 1" and comp.board.caption.startswith("ラリー 1")
    assert before.width() == 1920
    img = comp.frame(8, rgb)
    assert (img.width(), img.height()) == (1920, 1080)
    assert comp.info.title == "ラリー 1" and comp.info.score == (0, 0)
    assert comp.info.plays == [("サーブ", "あお", "blue"), ("レシーブ", "あか", "red")]
    assert comp.info.now == 1
    assert "青チームの得点" in comp.info.outcome
    assert comp.board.caption.startswith("ラリー 1")
    assert set(comp.board.players) == {"blue-1", "red-1"}
    comp.close()
    page.close_reader()


def test_grade_page_is_still(qapp, flags, tmp_path):
    from PySide6.QtWidgets import QPushButton

    from aegis.ui import export
    from aegis.ui.grade import GradeDialog

    m = _match(tmp_path)
    page = _page(qapp, m)
    grades = page.grades({0})
    img = export.grade_image(m, grades, "blue-1")
    assert (img.width(), img.height()) == (1920, 1080)
    d = GradeDialog(m, grades, first="blue-1", still=True)
    assert not [b for b in d.findChildren(QPushButton) if b.text() == "閉じる"]
    page.close_reader()


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg が無い")
def test_export_writes_confirmed_rallies_and_grades(qapp, flags, tmp_path, monkeypatch):
    from aegis import export_video as ev
    from aegis.ui import export

    monkeypatch.setattr(ev, "GRADE_SEC", 0.2)
    monkeypatch.setattr(export, "ffmpeg_exe", lambda: "ffmpeg")
    page = _page(qapp, _match(tmp_path))
    picked = ev.pick_rallies(page.data["rallies"], True)
    assert picked == [0]
    out = tmp_path / "out.mp4"
    job = export.ExportJob(page, picked, {"overlay": True}, True, str(out))
    res = {}
    job.finished = lambda p, e: res.update(path=p, error=e)
    job.start()
    t = time.time()
    while not res and time.time() - t < 120:
        qapp.processEvents()
        time.sleep(0.005)
    assert res == {"path": str(out), "error": None}
    n = subprocess.run(["ffprobe", "-v", "error", "-count_packets", "-show_entries", "stream=nb_read_packets,width,height",
                        "-of", "csv=p=0", str(out)], capture_output=True, text=True).stdout.strip()
    # 確認済みのラリー 1 本（2〜11 コマ目。前後の余裕は映像の頭と次のラリーの手前まで = 0〜19 コマ目）
    # + 見出し 1 秒（30 コマ）+ 採点 8 人 × 6 コマ
    assert n == f"1920,1080,{20 + 30 + 8 * 6}"
    page.close_reader()
