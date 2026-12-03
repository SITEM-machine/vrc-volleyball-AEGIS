"""元映像のフレームを別スレッドで読み、縮小した QImage を渡す。"""
from __future__ import annotations

import threading
import time

import cv2
import numpy as np
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

DISPLAY_W = 1920  # 2 画面並列（3840 幅）を半分にして表示


class VideoReader(QObject):
    """seek(frame) / play(from, until) を受け付け、frameReady(frame, QImage) を出す。"""

    frameReady = Signal(int, QImage)
    playbackStopped = Signal(int)

    def __init__(self, path: str, fps: float):
        super().__init__()
        self._path = path
        self._fps = fps
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self._seek_to: int | None = None
        self._playing = False
        self._play_until = 0
        self._speed = 1.0
        self._quit = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    # ---------------------------------------------------------------- 操作
    def seek(self, frame: int) -> None:
        with self._cond:
            self._playing = False
            self._seek_to = max(0, frame)
            self._cond.notify()

    def play(self, start: int, until: int, speed: float = 1.0) -> None:
        with self._cond:
            self._seek_to = max(0, start)
            self._play_until = until
            self._speed = speed
            self._playing = True
            self._cond.notify()

    def pause(self) -> None:
        with self._cond:
            self._playing = False

    @property
    def playing(self) -> bool:
        return self._playing

    def close(self) -> None:
        with self._cond:
            self._quit = True
            self._cond.notify()
        self._thread.join(timeout=2)

    # ---------------------------------------------------------------- 読み
    def _emit(self, idx: int, img: np.ndarray) -> None:
        h, w = img.shape[:2]
        dh = int(h * DISPLAY_W / w)
        small = cv2.resize(img, (DISPLAY_W, dh), interpolation=cv2.INTER_AREA)
        rgb = cv2.cvtColor(small, cv2.COLOR_BGR2RGB)
        qimg = QImage(rgb.data, DISPLAY_W, dh, DISPLAY_W * 3, QImage.Format.Format_RGB888).copy()
        self.frameReady.emit(idx, qimg)

    def _run(self) -> None:
        cap = cv2.VideoCapture(self._path)
        pos = 0  # 次に read() で出るフレーム
        next_t = 0.0
        while True:
            with self._cond:
                while not self._quit and self._seek_to is None and not self._playing:
                    self._cond.wait()
                if self._quit:
                    break
                target = self._seek_to
                self._seek_to = None
                playing = self._playing
                until = self._play_until
                speed = self._speed
            if target is not None:
                if target < pos or target > pos + 45:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, target)
                    pos = target
                while pos < target:
                    cap.grab()
                    pos += 1
                ok, img = cap.read()
                if not ok:
                    continue
                self._emit(pos, img)
                pos += 1
                next_t = time.perf_counter() + 1.0 / (self._fps * speed)
                continue
            if playing:
                if pos > until:
                    with self._cond:
                        self._playing = False
                    self.playbackStopped.emit(pos - 1)
                    continue
                now = time.perf_counter()
                if now < next_t:
                    time.sleep(min(0.01, next_t - now))
                    continue
                ok, img = cap.read()
                if not ok:
                    with self._cond:
                        self._playing = False
                    self.playbackStopped.emit(pos - 1)
                    continue
                self._emit(pos, img)
                pos += 1
                next_t = max(next_t + 1.0 / (self._fps * speed), time.perf_counter() - 0.2)
        cap.release()

