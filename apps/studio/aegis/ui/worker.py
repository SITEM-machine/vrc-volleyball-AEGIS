"""解析の待ち行列。1 試合ずつ、別スレッドで検出 → 提案まで進める。"""
from __future__ import annotations

import logging
import threading
import time

import numpy as np

from PySide6.QtCore import QObject, Signal

from .. import ball_height, camera_layout, eta, out_of_reach, repeats, spike_height, under_net
from ..analyze import analyze
from ..detect import run_detection
from ..messages import explain
from ..project import Match

log = logging.getLogger(__name__)

# 録画のあいだ休んでいる試合に出す文。録画を止めると続きから進む
PAUSED_MESSAGE = "録画中は解析を休んでいます（録画を止めると続きから進みます）"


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
        self._paused = False
        self._redo: dict[str, object] = {}  # やり直す試合のフォルダ → 始める直前に呼ぶ片付け（redo）
        self._eta: eta.AnalysisEta | None = None  # いま解析している試合の残り時間の見積もり（ADR 0239）

    @property
    def current(self) -> Match | None:
        return self._current

    def enqueue(self, m: Match, front: bool = False) -> None:
        with self._lock:
            if any(q.folder == m.folder for q in self._queue) or (
                self._current and self._current.folder == m.folder
            ):
                return
            m.set_analysis("pending", message=PAUSED_MESSAGE if self._paused else "")
            if front:
                self._queue.insert(0, m)
            else:
                self._queue.append(m)
        self.changed.emit(str(m.folder))
        self._kick()

    def redo(self, m: Match, prepare) -> None:
        """m を解析し直す。prepare（前の結果を消す片付け）は、m の解析が走っていない時に解析のスレッドで呼ぶ。

        解析中の試合をそのまま消して入れ直すと、走っている解析が消したあとへ前の結果を書き戻し、
        入れ直しも「解析中」として断られて、やり直しが黙って行われない。走っていれば止めて、終わってから
        片付けて先頭へ入れ直す。
        """
        with self._lock:
            self._redo[str(m.folder)] = prepare
            if self._current and self._current.folder == m.folder:
                self._stop.set()
                return
            self._queue = [q for q in self._queue if q.folder != m.folder]
        self.enqueue(m, front=True)

    def stop(self, m: Match) -> None:
        with self._lock:
            for q in list(self._queue):
                if q.folder == m.folder:
                    self._queue.remove(q)
                    q.set_analysis("stopped")
                    self.changed.emit(str(q.folder))
            if self._current and self._current.folder == m.folder:
                self._stop.set()

    def estimate(self) -> eta.Estimate | None:
        """いま解析している試合の全体の進み具合と残り時間。解析していなければ None。"""
        with self._lock:
            e = self._eta if self._current is not None else None
            return e.estimate(time.monotonic()) if e is not None else None

    @property
    def waiting(self) -> int:
        """順番待ちの試合の数（いま解析している試合は数えない）。"""
        with self._lock:
            return len(self._queue)

    @property
    def paused(self) -> bool:
        return self._paused

    def pause(self) -> None:
        """録画のあいだ解析を休む（VRChat と OBS に CPU を空ける）。

        走っている検出は子プロセスごとすぐ終わらせ、その試合は待ち行列の先頭へ戻す。
        終わったチャンクは残るので、resume() で続きから進む。人が止めたのではないので「止めています」にはしない。
        """
        with self._lock:
            if self._paused:
                return
            self._paused = True
            if self._current is not None:
                self._stop.set()
            queued = list(self._queue)
        for q in queued:
            q.set_analysis(message=PAUSED_MESSAGE)
            self.changed.emit(str(q.folder))

    def resume(self) -> None:
        """録画が終わったら、休んでいた解析を続ける。"""
        with self._lock:
            if not self._paused:
                return
            self._paused = False
            queued = list(self._queue)
        for q in queued:
            q.set_analysis(message="")
            self.changed.emit(str(q.folder))
        self._kick()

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
        if self._closing or self._paused:
            return
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while True:
            with self._lock:
                if not self._queue or self._paused:
                    self._current = None
                    return
                m = self._queue.pop(0)
                self._current = m
                self._stop.clear()
                prepare = self._redo.pop(str(m.folder), None)
            try:
                if prepare is not None:
                    prepare()
                self._process(m)
            except InterruptedError:
                if self._closing:  # アプリを閉じるための中断。状態はそのままにして次の起動で続ける
                    log.info("アプリを閉じるため解析を中断: %s", m.folder)
                elif self._paused:  # 録画のあいだ休む。先頭へ戻し、録画が終わったら続きから進む
                    log.info("録画のあいだ解析を休む: %s", m.folder)
                    m.set_analysis("pending", message=PAUSED_MESSAGE)
                    with self._lock:
                        self._queue.insert(0, m)
                else:
                    m.set_analysis("stopped", message="止めました（再開すると続きから進みます）")
            except Exception as e:  # noqa: BLE001
                m.set_analysis("error", message=explain(e))
                log.exception("解析に失敗: %s", m.folder)
            with self._lock:
                self._eta = None
                again = str(m.folder) in self._redo and not self._closing
                if again:  # 走っているあいだに「やり直す」が押された。片付けてから先頭で解析し直す
                    m.set_analysis("pending", message=PAUSED_MESSAGE if self._paused else "")
                    if all(q.folder != m.folder for q in self._queue):
                        self._queue.insert(0, m)
            self.changed.emit(str(m.folder))

    def _process(self, m: Match) -> None:
        # コート四隅・スコア帯などは、その試合を撮ったカメラ配置の値を使う
        with camera_layout.use(m.camera_layout):
            self._process_in_layout(m)

    def _process_in_layout(self, m: Match) -> None:
        est = eta.AnalysisEta(eta.load_ratio())
        with self._lock:
            self._eta = est
        m.set_analysis("detecting", 0.0, "")
        self.changed.emit(str(m.folder))

        last = [0.0]

        def on_progress(p: float) -> None:
            with self._lock:
                est.detect(p, time.monotonic())
            if p - last[0] >= 0.005 or p >= 1.0:
                last[0] = p
                m.set_analysis(progress=p)
                self.changed.emit(str(m.folder))

        def finishing(p: float) -> None:
            with self._lock:
                est.finish(p, time.monotonic())
            self.changed.emit(str(m.folder))

        det = run_detection(
            m.video, m.start_frame, m.end_frame, m.work_dir,
            on_progress=on_progress, should_stop=self._stop.is_set,
        )
        m.set_analysis("analyzing")
        finishing(0.0)
        result = analyze(det, m.tracks_path, m.frame_count, m.fps)
        m.save_rallies(result)
        finishing(eta.FINISH_ANALYZED)
        # スパイクの打点の高さ（横カメラ）。見直しでも足りない分を読むので、ここで止まっても困らない
        tr = m.load_tracks()
        if tr is not None:
            heights = spike_height.measure(m.video, m.start_frame, spike_height.attack_frames(result), tr["ball"],
                                           m.fps, should_stop=self._stop.is_set)
            spike_height.save(m.folder, heights)
            finishing(eta.FINISH_SPIKES)
            # ボールの高さ（作戦ボードで真下へ直す）。ボールの軌跡が変わったので前の分は捨てて読み直す。
            # 途中で止まっても、読み終えたラリーは残し、残りは見直しの画面で読む
            n = len(tr["ball"])
            bh, done = np.full(n, np.nan, np.float32), np.zeros(n, bool)
            ball_height.save(m.folder, bh, done)
            spans = ball_height.rally_spans(result)
            total = sum(max(0, b - a + 1) for a, b in spans) or 1
            measured = [0]

            def keep(span, h):
                bh[span[0]:span[1] + 1] = h
                done[span[0]:span[1] + 1] = True
                ball_height.save(m.folder, bh, done)
                measured[0] += max(0, span[1] - span[0] + 1)  # 長いラリーほど時間がかかるのでフレーム数で数える
                finishing(eta.FINISH_SPIKES + (1.0 - eta.FINISH_SPIKES) * measured[0] / total)

            ball_height.measure(m.video, m.start_frame, spans, tr["ball"], m.fps,
                                should_stop=self._stop.is_set, on_span=keep)
            # 手の届かない高さでの接触（高いボールの頂点など）は外す。ネットより下で触って上へ返したボールは、
            # スパイクではなくレシーブ（止まった分は見直しで直す）
            dropped = out_of_reach.drop(result["rallies"], bh, done, m.fps, tr["players"], tr["ball"])
            # 同じ人は続けて触れない（ブロックのあとを除く）。続いたら、触っていないほうを外すか付け替える
            dropped = repeats.resolve(result["rallies"], bh, done, m.fps, tr["players"], tr["ball"]) or dropped
            if under_net.relabel(result["rallies"], bh, done, m.fps) or dropped:
                m.save_rallies(result)
        if tr is not None and not self._stop.is_set():  # 仕上げを最後まで測れたときだけ合わせる
            ratio = est.measured_ratio(time.monotonic())
            if ratio is not None:
                log.info("解析の仕上げの比: 実測 %.2f（見積もり %.2f）", ratio, est.ratio)
                eta.learn_ratio(ratio)
        m.set_analysis("done", 1.0, f"{len(result['rallies'])} ラリー")
