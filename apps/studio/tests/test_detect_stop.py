"""解析を止めたときに、プール管理のスレッドで例外を出さない（録画開始の「思わぬ問題」の元）。"""
import threading
import time

import pytest

from aegis import detect


def _busy_chunk(args):
    end = time.monotonic() + 30
    while time.monotonic() < end:
        pass


def test_stopping_detection_with_waiting_chunks_raises_nothing_in_background(tmp_path, monkeypatch):
    """待っているチャンクがあるときに止めても、InvalidStateError を出さない。

    取り消したチャンクが残ったまま子プロセスを終わらせると、Python 3.10 のプールは
    取り消し済みの Future に失敗を書き込もうとして、録画開始時に「思わぬ問題」が出ていた。
    """
    monkeypatch.setattr(detect, "probe", lambda v: detect.VideoInfo(3840, 1080, 30.0, 6000))
    monkeypatch.setattr(detect, "_detect_chunk", _busy_chunk)
    errors = []
    monkeypatch.setattr(threading, "excepthook", lambda a: errors.append(a.exc_value))
    for _ in range(3):
        stop = threading.Event()
        threading.Timer(0.8, stop.set).start()
        with pytest.raises(InterruptedError):
            detect.run_detection("v.mp4", 0, 5999, tmp_path, workers=2, should_stop=stop.is_set)
    time.sleep(0.5)
    assert errors == []
