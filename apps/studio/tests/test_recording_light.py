"""録画のあいだは AEGIS の処理を減らす: 解析を休み、ほかの画面へ移れず、OBS には時々だけ聞く。"""
import os
import threading
import time
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import capture, detect, obs  # noqa: E402
from aegis.project import Match  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def match(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "app"))
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x")
    return Match.create("試合", str(src), 0, 99, 30.0, 3840, 1080)


def _wait(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while not cond():
        if time.monotonic() > end:
            raise AssertionError("待ちきれませんでした")
        time.sleep(0.01)


def test_pause_stops_detection_and_resume_continues(match, monkeypatch):
    """録画を始めたら検出を止めて先頭へ戻し、録画を止めたら続きから進める。人が止めた扱いにはしない。"""
    from aegis.ui import worker

    runs = []
    finished = threading.Event()

    def fake_detection(*a, should_stop, **kw):
        runs.append("run")
        if len(runs) == 1:  # 1 回目は録画で止められるまで走り続ける
            while not should_stop():
                time.sleep(0.01)
            raise InterruptedError
        return "det"

    def fake_process_rest(m):
        finished.set()

    monkeypatch.setattr(worker, "run_detection", fake_detection)
    monkeypatch.setattr(worker, "analyze", lambda *a: {"rallies": []})
    monkeypatch.setattr(Match, "load_tracks", lambda self: None)
    monkeypatch.setattr(Match, "save_rallies", lambda self, r: finished.set())

    q = worker.AnalysisQueue()
    q.enqueue(match)
    _wait(lambda: runs)
    q.pause()
    _wait(lambda: q.current is None)
    st = Match.load(match.folder).analysis
    assert st.status == "pending" and st.message == worker.PAUSED_MESSAGE
    time.sleep(0.05)
    assert runs == ["run"]  # 休んでいるあいだは始めない

    q.resume()
    assert finished.wait(5)
    _wait(lambda: Match.load(match.folder).analysis.status == "done")
    assert runs == ["run", "run"]


def test_enqueue_while_paused_waits(match, monkeypatch):
    from aegis.ui import worker

    runs = []
    monkeypatch.setattr(worker, "run_detection", lambda *a, **kw: runs.append(1))
    q = worker.AnalysisQueue()
    q.pause()
    q.enqueue(match)
    time.sleep(0.05)
    assert runs == [] and Match.load(match.folder).analysis.message == worker.PAUSED_MESSAGE


def _busy_chunk(args):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        pass


def test_stopping_detection_kills_running_chunks(tmp_path, monkeypatch):
    """止めたら、走り出したチャンクの終わりを待たずに子プロセスごと終わらせる（すぐ CPU を空ける）。"""
    import multiprocessing

    monkeypatch.setattr(detect, "probe", lambda v: detect.VideoInfo(3840, 1080, 30.0, 100))
    monkeypatch.setattr(detect, "_detect_chunk", _busy_chunk)
    stop = threading.Event()
    threading.Timer(0.8, stop.set).start()
    with pytest.raises(InterruptedError):
        detect.run_detection("v.mp4", 0, 99, tmp_path, workers=2, should_stop=stop.is_set)
    time.sleep(0.5)
    assert not [c for c in multiprocessing.active_children() if c.is_alive()]


def test_chunk_is_written_under_another_name_first(tmp_path, monkeypatch):
    """書きかけのチャンクを、再開のときに読み終えたものと見なさない。"""
    import numpy as np

    seen = []
    real = np.savez_compressed

    def spy(path, **kw):
        seen.append(str(path))
        real(path, **kw)
    monkeypatch.setattr(detect.np, "savez_compressed", spy)
    monkeypatch.setattr(detect, "read_frames", lambda *a: iter([]))
    out = str(tmp_path / "c00000000_10.npz")
    detect._detect_chunk(("v.mp4", (3840, 1080, 30.0, 10), 0, 10, out, (920, 508, 200, 32)))
    assert seen and seen[0] != out and os.path.exists(out) and not os.path.exists(seen[0])


def test_status_does_not_list_processes_while_connected(monkeypatch):
    """つながっているあいだは tasklist を起動しない（録画中に毎回プロセスを立てない）。"""
    calls = []
    monkeypatch.setattr(obs, "is_running", lambda: calls.append(1) or True)
    s = capture.Session(client=SimpleNamespace(send=lambda *a: None))
    s._ws = SimpleNamespace(request=lambda kind, data=None: {"outputActive": True, "outputDuration": 1000},
                            close=lambda: None)
    st = s.status()
    assert st.recording and st.connected and calls == []


def test_status_checks_process_only_when_not_connected(monkeypatch):
    monkeypatch.setattr(obs, "is_running", lambda: True)
    monkeypatch.setattr(obs, "websocket", lambda cfg=None: obs.Websocket(True, 4455, None))

    def refuse(*a, **kw):
        raise capture.obs_ws.WsError("つながりません")
    monkeypatch.setattr(capture.obs_ws, "Obs", refuse)
    st = capture.Session(client=SimpleNamespace(send=lambda *a: None)).status()
    assert st.obs_running and not st.connected


def test_status_does_not_try_to_connect_when_obs_is_closed(monkeypatch):
    """Windows では閉じたポートへの接続が断られるまで約 2 秒かかるので、OBS が閉じていれば接続しない。"""
    tried = []
    monkeypatch.setattr(obs, "is_running", lambda: False)
    monkeypatch.setattr(capture.obs_ws, "Obs", lambda *a, **kw: tried.append(1))
    st = capture.Session(client=SimpleNamespace(send=lambda *a: None)).status()
    assert not st.obs_running and tried == []


def _capture_page(monkeypatch):
    from aegis.ui.capture import CapturePage

    monkeypatch.setattr(obs, "readiness", lambda cfg=None: SimpleNamespace(remaining=0))
    q = SimpleNamespace(paused=False)
    q.pause = lambda: setattr(q, "paused", True)
    q.resume = lambda: setattr(q, "paused", False)
    win = SimpleNamespace(queue=q, show_home=lambda: None, show_setup=lambda back: None)
    page = CapturePage(win)
    return page, q


def test_recording_locks_other_screens_and_pauses_analysis(qapp, monkeypatch):
    page, q = _capture_page(monkeypatch)
    page._set_status(capture.Status(True, True, False))
    page._render()
    assert page.b_home.isEnabled() and page.b_setup_head.isEnabled() and not q.paused

    page._busy = "start"
    page._render()
    assert not page.b_home.isEnabled() and q.paused  # 始める途中から休む

    page._busy = None
    page._set_status(capture.Status(True, True, True, 61_000))
    page._render()
    assert not page.b_home.isEnabled() and not page.b_setup_head.isEnabled() and q.paused
    assert "01:01" in page.rec_state.text()

    page._set_status(capture.Status(True, True, False))
    page._render()
    assert page.b_home.isEnabled() and not q.paused
    page.shutdown()


def test_recording_asks_obs_only_every_few_seconds(qapp, monkeypatch):
    page, _q = _capture_page(monkeypatch)
    polls = []
    monkeypatch.setattr(page, "_poll", lambda: polls.append(1))
    page._set_status(capture.Status(True, True, True, 0))
    for _ in range(10):
        page._tick()
    assert len(polls) == 10 // 5
    page.shutdown()


def test_asks_before_recording_when_camera_is_silent(qapp, monkeypatch):
    """VRChat のカメラから返事が無いときは、② に注意を出し、録画を始める前に確かめる。"""
    page, _q = _capture_page(monkeypatch)
    ran = []
    monkeypatch.setattr(page, "_run", lambda name, fn, *a: ran.append(name))
    page._set_status(capture.Status(True, True, False))
    asked = []
    No, Yes = QtWidgets.QMessageBox.StandardButton.No, QtWidgets.QMessageBox.StandardButton.Yes
    answer = [No]
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: (asked.append(1), answer[0])[1])

    page._camera_ok = True  # 返事があった: 聞かずに始める
    page._toggle_record()
    assert ran == ["start"] and asked == []

    page._camera_ok = False
    page._render()
    assert not page.rec_cam.isHidden()
    page._toggle_record()  # 「いいえ」: 始めない
    assert ran == ["start"] and asked == [1]
    answer[0] = Yes
    page._toggle_record()  # 「はい」: そのまま録画する
    assert ran == ["start", "start"]

    page._camera_ok = None  # 確かめられない（ポート 9001 が使われている）ときは今までどおり
    page._render()
    assert page.rec_cam.isHidden()
    page._toggle_record()
    assert ran == ["start", "start", "start"] and asked == [1, 1]
    page.shutdown()


def test_late_obs_status_right_after_start_or_stop_does_not_flip_the_lock(qapp, monkeypatch):
    """録画を始めた・止めた直後に OBS がまだ前の状態を返しても、解析の休みと再開を行ったり来たりしない。"""
    import aegis.ui.capture as ui_capture

    page, q = _capture_page(monkeypatch)
    monkeypatch.setattr(page, "_poll", lambda: None)
    now = [1000.0]
    monkeypatch.setattr(ui_capture.time, "monotonic", lambda: now[0])
    flips = []
    q.pause = lambda: (flips.append("pause"), setattr(q, "paused", True)) if not q.paused else None
    q.resume = lambda: (flips.append("resume"), setattr(q, "paused", False)) if q.paused else None

    page._busy = "start"
    page._render()
    page._finished("start", capture.Report(), None)
    page._finished("poll", capture.Status(True, True, False), None)  # まだ録画が始まっていない返事
    assert q.paused and not page.b_home.isEnabled()
    page._finished("poll", capture.Status(True, True, True, 2000), None)
    assert q.paused and flips == ["pause"]

    page._busy = "stop"
    page._render()
    page._finished("stop", None, None)
    assert not q.paused
    page._finished("poll", capture.Status(True, True, True, 30_000), None)  # まだ録画中と返す
    assert not q.paused and page.b_home.isEnabled()
    assert flips == ["pause", "resume"]

    now[0] += ui_capture.SETTLE_S + 1  # 待っても録画中と返すなら、OBS の言うことに従う（OBS 側で録画を始めた）
    page._finished("poll", capture.Status(True, True, True, 40_000), None)
    assert q.paused and flips == ["pause", "resume", "pause"]
    page.shutdown()


def test_redo_while_analyzing_waits_for_the_run_then_starts_again(match, monkeypatch):
    """解析中に「最初から解析し直す」を押したら、走っている解析を止め、片付けてから先頭で解析し直す。

    片付け（前の結果を消す）は走っている解析が終わってから行い、やり直しが断られて黙って消えない。
    """
    from aegis.ui import worker

    runs, events = [], []
    second_done = threading.Event()

    def fake_detection(*a, should_stop, **kw):
        runs.append("run")
        if len(runs) == 1:
            while not should_stop():
                time.sleep(0.01)
            events.append("first stopped")
            raise InterruptedError
        return "det"

    monkeypatch.setattr(worker, "run_detection", fake_detection)
    monkeypatch.setattr(worker, "analyze", lambda *a: {"rallies": []})
    monkeypatch.setattr(Match, "load_tracks", lambda self: None)
    monkeypatch.setattr(Match, "save_rallies", lambda self, r: second_done.set())

    q = worker.AnalysisQueue()
    q.enqueue(match)
    _wait(lambda: runs)
    q.redo(match, lambda: events.append("prepare"))
    assert second_done.wait(5)
    _wait(lambda: Match.load(match.folder).analysis.status == "done")
    assert runs == ["run", "run"]
    assert events == ["first stopped", "prepare"]


def test_redo_of_a_waiting_match_prepares_and_runs_it(match, monkeypatch):
    from aegis.ui import worker

    events = []
    monkeypatch.setattr(worker, "run_detection", lambda *a, **kw: events.append("run") or "det")
    monkeypatch.setattr(worker, "analyze", lambda *a: {"rallies": []})
    monkeypatch.setattr(Match, "load_tracks", lambda self: None)
    monkeypatch.setattr(Match, "save_rallies", lambda self, r: None)
    q = worker.AnalysisQueue()
    q.redo(match, lambda: events.append("prepare"))
    _wait(lambda: Match.load(match.folder).analysis.status == "done")
    assert events == ["prepare", "run"]
