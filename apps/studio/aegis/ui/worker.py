"""解析の待ち行列。1 試合ずつ、別スレッドで検出 → 提案まで進める。"""
from __future__ import annotations

import logging
import threading

from PySide6.QtCore import QObject, Signal

from .. import spike_height
from ..analyze import analyze
from ..detect import run_detection
from ..messages import explain
from ..project import Match

log = logging.getLogger(__name__)


class AnalysisQueue(QObject):
    changed = Signal(str)  # 試合フォルダのパス

    def __init__(self):
        super().__init__()
        self._queue: list[Match] = []
        self._current: Match | None = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._closing = False

    @property
    def current(self) -> Match | None:
        return self._current

    def enqueue(self, m: Match, front: bool = False) -> None:
        with self._lock:
            if any(q.folder == m.folder for q in self._queue) or (
                self._current and self._current.folder == m.folder
            ):
                return
            m.set_analysis("pending", message="")
            if front:
                self._queue.insert(0, m)
            else:
                self._queue.append(m)
        self.changed.emit(str(m.folder))
        self._kick()

    def stop(self, m: Match) -> None:
        with self._lock:
            for q in list(self._queue):
                if q.folder == m.folder:
                    self._queue.remove(q)
                    q.set_analysis("stopped")
                    self.changed.emit(str(q.folder))
            if self._current and self._current.folder == m.folder:
                self._stop.set()

    def shutdown(self, timeout: float = 120.0) -> bool:
        """アプリを閉じる前に解析を止め、検出の子プロセスまで終わるのを待つ（更新で入れ替えるため）。

        人が止めたのではないので状態は書き換えず、次に起動したとき続きから進む（ADR 0097）。
        """
        with self._lock:
            self._closing = True
            self._queue.clear()
            self._stop.set()
        t = self._thread
        if t and t.is_alive():
            t.join(timeout)
            return not t.is_alive()
        return True

    def _kick(self) -> None:
        if self._closing:
            return
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue:
                    self._current = None
                    return
                m = self._queue.pop(0)
                self._current = m
                self._stop.clear()
            try:
                self._process(m)
            except InterruptedError:
                if self._closing:  # アプリを閉じるための中断。状態はそのままにして次の起動で続ける
                    log.info("アプリを閉じるため解析を中断: %s", m.folder)
                else:
                    m.set_analysis("stopped", message="止めました（再開すると続きから進みます）")
            except Exception as e:  # noqa: BLE001
                m.set_analysis("error", message=explain(e))
                log.exception("解析に失敗: %s", m.folder)
            self.changed.emit(str(m.folder))

    def _process(self, m: Match) -> None:
        m.set_analysis("detecting", 0.0, "")
        self.changed.emit(str(m.folder))

        last = [0.0]

        def on_progress(p: float) -> None:
            if p - last[0] >= 0.005 or p >= 1.0:
                last[0] = p
                m.set_analysis(progress=p)
                self.changed.emit(str(m.folder))

        det = run_detection(
            m.video, m.start_frame, m.end_frame, m.work_dir,
            on_progress=on_progress, should_stop=self._stop.is_set,
        )
        m.set_analysis("analyzing")
        self.changed.emit(str(m.folder))
        result = analyze(det, m.tracks_path, m.frame_count, m.fps)
        m.save_rallies(result)
        # スパイクの打点の高さ（横カメラ）。見直しでも足りない分を読むので、ここで止まっても困らない
        tr = m.load_tracks()
        if tr is not None:
            heights = spike_height.measure(m.video, m.start_frame, spike_height.attack_frames(result), tr["ball"],
                                           m.fps, should_stop=self._stop.is_set)
            spike_height.save(m.folder, heights)
        m.set_analysis("done", 1.0, f"{len(result['rallies'])} ラリー")
