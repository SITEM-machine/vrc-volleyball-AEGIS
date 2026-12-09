"""撮影（OBS の録画と VRChat のカメラをアプリから一括で操作する、ADR 0206）。

① 撮影の準備をまとめて行う → ② 録画開始・録画停止を何度でも → ③ 撮影を終える。
OBS・VRChat への操作は時間がかかるので、1 本の裏のスレッドで順に走らせる。
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QScrollArea, QVBoxLayout, QWidget

from .. import capture, obs
from . import icons, motion, theme
from .components import Card, PageHeader, button, card_row, label, page_root, restyle, step_title
from .setup import GREEN, VRC_PLUS_NOTE

log = logging.getLogger(__name__)

# 結果の印。文字の ✓ ✗ はフォントで形が変わるので、アイコンの画像にする
_MARK = {capture.OK: ("check", GREEN), capture.WARN: ("circle-alert", theme.WARN), capture.NG: ("x", theme.RED)}


# 状態を OBS に聞く間隔（秒）。録画中の経過時間は手元の時計で 1 秒ごとに進め、OBS には時々だけ聞いて合わせる
POLL_RECORDING_S = 5
POLL_IDLE_S = 3
# 録画を始めた・止めた直後の OBS は、まだ前の状態（止まっている・録画中）を返すことがある。
# この秒数のあいだは、操作の結果と食い違う返事を受け取らない（解析を休む・続けるが行ったり来たりしないように）
SETTLE_S = 8


def report_html(report: capture.Report) -> str:
    rows = []
    for level, text in report.lines:
        name, color = _MARK[level]
        rows.append(f'<p style="margin:4px 0;">{icons.img_tag(name, color)}　{text}</p>')
    return "".join(rows)


def fmt_duration(ms: int) -> str:
    s = ms // 1000
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


class _Bridge(QObject):
    """裏のスレッドの結果を画面のスレッドへ渡す。"""
    done = Signal(object, object, object)  # (名前, 結果, 例外)


class CapturePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.session = capture.Session()
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture")
        self._bridge = _Bridge()
        self._bridge.done.connect(self._finished)
        self._busy: str | None = None
        self._status = capture.Status(False, False, False)
        self._status_at = time.monotonic()  # _status を受け取った時刻（録画の経過時間を手元で進める基準）
        self._expect: tuple[bool, float] | None = None  # 録画を始めた・止めた直後の (録画中か, 待つ期限)
        self._saved: list[Path] = []
        self._camera_ok: bool | None = None  # 最後に確かめた VRChat のカメラの返事（capture.Report.camera_ok）
        self._ticks = 0
        self._shown: dict[str, object] = {}  # 画面に出した値（変わったときだけ描き直す）

        root = page_root(self)
        # 録画のあいだはほかの画面へ移れないようにする（ほかの画面の処理を走らせず、VRChat と OBS を軽く保つ）
        self.b_setup_head = button("撮影の準備", "ghost", lambda: win.show_setup("capture"))
        header = PageHeader("試合を録画する", "OBS の録画と VRChat のカメラを、ここからまとめて操作します。",
                            back=("ホームへ", win.show_home), actions=[self.b_setup_head])
        self.b_home = header.back
        root.addWidget(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        inner = QWidget()
        lay = QVBoxLayout(inner)
        lay.setSpacing(theme.GAP)
        lay.setContentsMargins(0, 0, 0, 0)

        # 撮影の準備がまだのとき（初めての人）は、まずそちらへ案内する
        self.need_setup = Card()
        nl = card_row(self.need_setup)
        nc = QVBoxLayout()
        nc.setSpacing(2)
        nc.addWidget(label("先に、撮影の準備が要ります（最初の 1 回だけ）", "h2"))
        self.need_setup_text = label("", "sub", wrap=True)
        nc.addWidget(self.need_setup_text)
        nl.addLayout(nc, 1)
        self.b_setup = button("撮影の準備をする", "primary", lambda: win.show_setup("capture"))
        nl.addWidget(self.b_setup, 0, Qt.AlignmentFlag.AlignVCenter)
        self.need_setup.set_selected(True)  # オレンジの枠で目立たせる
        lay.addWidget(self.need_setup)

        # 撮影のたびに VRChat の中で確かめること（OSC には無い操作）。ふだんドリーを使う人は設定を
        # 変えていることがあるので、最初の 1 回だけにせず毎回の確かめとして並べる
        before = Card()
        bl = card_row(before, vertical=True)
        bl.setSpacing(4)
        bl.addWidget(label("撮影のたびに VRChat で確かめること", "h2"))
        dot = icons.img_tag("circle-check-big", theme.SUB, 14)
        note = label(
            "&nbsp;&nbsp;&nbsp;&nbsp;".join(f"{dot}&nbsp;{t}" for t in (
                "VRC Volleyball のワールドで<b>カメラを開く</b>", "設定で <b>OSC</b> が有効",
                "ドリーの<b>ストリーミング</b>が<b>複数</b>", "カメラの<b>アンカー</b>が<b>ワールド</b>"))
            + "<br>カメラを開く操作と上の設定はアプリからできないため、VRChat の中で行います。" + VRC_PLUS_NOTE,
            "sub", wrap=True)
        note.setTextFormat(Qt.TextFormat.RichText)
        bl.addWidget(note)
        lay.addWidget(before)

        # ① 準備
        self.prep = Card()
        pl = card_row(self.prep)
        pc = QVBoxLayout()
        pc.setSpacing(4)
        prow, self.prep_badge, _t = step_title(1, "準備")
        pc.addLayout(prow)
        self.prep_text = label("OBS を AEGIS の設定で開き、VRChat のカメラを Spout で流して、2 視点のパスを再生します。",
                               "sub", wrap=True)
        self.prep_text.setTextFormat(Qt.TextFormat.RichText)
        pc.addWidget(self.prep_text)
        pl.addLayout(pc, 1)
        self.b_prep = button("録画できる状態にする", "primary", lambda: self._prepare(False))
        pl.addWidget(self.b_prep, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.prep)

        # ② 録画
        self.rec = Card()
        rl = card_row(self.rec)
        rc = QVBoxLayout()
        rc.setSpacing(4)
        rrow, self.rec_badge, _t = step_title(2, "録画")
        rc.addLayout(rrow)
        self.rec_state = label("", wrap=True)
        self.rec_saved = label("", "sub", wrap=True)
        rc.addWidget(self.rec_state)
        rc.addWidget(self.rec_saved)
        self.rec_lock = label("録画のあいだは AEGIS を軽くするため、解析を休み、ほかの画面へは移れません。",
                              "sub", wrap=True)
        self.rec_lock.setVisible(False)
        rc.addWidget(self.rec_lock)
        # VRChat のカメラから返事が無いとき（開いていないなど）。録画を始める前に確認も出す
        self.rec_cam = label(f"{icons.img_tag('circle-alert', theme.WARN)}&nbsp;VRChat のカメラから返事がありません。"
                             "カメラを開いてから ① をもう一度押してください", wrap=True)
        self.rec_cam.setTextFormat(Qt.TextFormat.RichText)
        self.rec_cam.setStyleSheet(f"color: {theme.WARN}; font-weight: 700;")
        self.rec_cam.setVisible(False)
        rc.addWidget(self.rec_cam)
        self.rec_note = label("", wrap=True)
        self.rec_note.setStyleSheet(f"color: {theme.WARN};")
        self.rec_note.setVisible(False)
        rc.addWidget(self.rec_note)
        rl.addLayout(rc, 1)
        self.b_import = button("この録画を解析する", None, self._import_last)
        self.b_rec = button("録画をはじめる", "primary", self._toggle_record)
        self.b_rec.setMinimumWidth(150)
        rl.addWidget(self.b_import, 0, Qt.AlignmentFlag.AlignVCenter)
        rl.addWidget(self.b_rec, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.rec)

        # ③ 終える
        self.end = Card()
        el = card_row(self.end)
        ec = QVBoxLayout()
        ec.setSpacing(4)
        erow, self.end_badge, _t = step_title(3, "撮影を終える")
        ec.addLayout(erow)
        self.end_text = label("録画を止め、VRChat のドリーとカメラを閉じ、OBS を終了します。", "sub", wrap=True)
        self.end_text.setTextFormat(Qt.TextFormat.RichText)
        ec.addWidget(self.end_text)
        el.addLayout(ec, 1)
        self.b_end = button("OBS とカメラを閉じる", None, self._finish)
        el.addWidget(self.b_end, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.end)

        lay.addStretch()
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._render()

    # ------------------------------------------------------------------ 裏で走らせる
    def _run(self, name: str, fn, *args) -> None:
        if self._busy:
            return
        self._busy = name
        self._render()

        def job():
            try:
                result, err = fn(*args), None
            except Exception as e:  # noqa: BLE001  画面に出してから続ける
                result, err = None, e
            self._bridge.done.emit(name, result, err)

        self._pool.submit(job)

    def _finished(self, name: str, result, err) -> None:
        if name != "poll":
            self._busy = None
        if isinstance(err, capture.ObsNeedsRestart) and name == "prepare":
            if QMessageBox.question(self, "試合を録画する", f"{err}\n\nOBS を閉じて開き直しますか？") == QMessageBox.StandardButton.Yes:
                self._prepare(True)
            self._render()
            return
        if isinstance(err, capture.ObsNotReady) and name == "prepare":
            # 初回は Windows の許可の確認でつながらないことがある。許可してもらってから続きを行う
            log.warning("OBS につながりません（許可待ちの可能性）: %s", err)
            self.prep_text.setText(f'<p style="color:#D99A00;"><b>!</b>　{capture.FIREWALL_HINT}</p>')
            if QMessageBox.question(self, "試合を録画する", f"{err}\n\n今すぐもう一度つなぎますか？") == QMessageBox.StandardButton.Yes:
                self._prepare(False)
            self._render()
            return
        if err is not None:
            if name == "poll":
                log.warning("撮影の状態を読めません: %s", err)
            else:
                log.warning("撮影の操作（%s）に失敗: %s", name, err)
                QMessageBox.warning(self, "試合を録画する", str(err) if isinstance(err, capture.CaptureError) else
                                    f"うまくいきませんでした。\n{err}")
        elif name == "poll":
            if not self._settling(result):
                self._set_status(result)
        elif name == "prepare":
            log.info("撮影の準備: %s", result.lines)
            self._camera_ok = result.camera_ok
            self.prep_text.setText(report_html(result))
            self._poll()
        elif name in ("start", "stop"):
            if name == "start":
                log.info("録画をはじめる: %s", result.lines)
                if result.camera_ok is not None:
                    self._camera_ok = result.camera_ok
                warns = [t for level, t in result.lines if level != capture.OK]
                self.rec_note.setText("　".join(f"! {t}" for t in warns))
                self.rec_note.setVisible(bool(warns))
            if name == "stop" and result is not None:
                self._saved.append(result)
                log.info("録画を保存: %s", result)
            self._set_status(capture.Status(True, True, name == "start"))
            self._expect = (name == "start", time.monotonic() + SETTLE_S)
            self._poll()
        elif name == "finish":
            report, saved = result
            if saved is not None:
                self._saved.append(saved)
            log.info("撮影を終える: %s", report.lines)
            self.end_text.setText(report_html(report))
            self._set_status(capture.Status(False, False, False))
        self._render()

    # ------------------------------------------------------------------ 操作
    def _prepare(self, restart: bool) -> None:
        self._run("prepare", self.session.prepare, restart)

    def _toggle_record(self) -> None:
        if self._status.recording:
            self._run("stop", self.session.stop)
        else:
            if self._camera_ok is False and QMessageBox.question(
                    self, "試合を録画する",
                    "VRChat のカメラから返事がありません（カメラが開いていない、OSC が無効など）。\n"
                    "このまま録画すると、カメラの映像が入らないことがあります。\n\nこのまま録画しますか？",
            ) != QMessageBox.StandardButton.Yes:
                return
            self._run("start", self.session.start)

    def _finish(self) -> None:
        if self._status.recording and QMessageBox.question(
                self, "試合を録画する", "録画中です。録画を止めてから終えますか？") != QMessageBox.StandardButton.Yes:
            return
        self._run("finish", self.session.finish)

    def _import_last(self) -> None:
        if self._saved and self._saved[-1].is_file():
            self.win.show_import()
            self.win.import_page._load(str(self._saved[-1]))

    def _settling(self, st: capture.Status) -> bool:
        """録画を始めた・止めた直後で、OBS の返事がまだ追いついていないなら True（その返事は使わない）。"""
        if self._expect is None:
            return False
        recording, until = self._expect
        if st.recording == recording or not st.connected or time.monotonic() >= until:
            self._expect = None
            return False
        return True

    @property
    def recording(self) -> bool:
        """OBS で録画しているところか（最後に聞いた状態）。更新で AEGIS を閉じてよいかの判断に使う。"""
        return self._status.recording

    def _set_status(self, st: capture.Status) -> None:
        self._status = st
        self._status_at = time.monotonic()

    def _tick(self) -> None:
        """1 秒ごと。録画中は経過時間だけ手元で進め、OBS には数秒に 1 回だけ聞く。"""
        self._ticks += 1
        every = POLL_RECORDING_S if self._status.recording else POLL_IDLE_S
        if self._ticks % every == 0:
            self._poll()
        elif self._status.recording:
            self._render()

    def _poll(self) -> None:
        if self._busy is None:
            # 状態の読み取りは操作と同じスレッドに積む（同時に OBS へ話しかけない）
            self._pool.submit(lambda: self._bridge.done.emit("poll", *self._safe_status()))

    def _safe_status(self):
        try:
            return self.session.status(), None
        except Exception as e:  # noqa: BLE001
            return None, e

    # ------------------------------------------------------------------ 表示
    def _set(self, key: str, value, apply) -> None:
        """前に出した値と違うときだけ画面へ出す（毎秒の描き直しやスタイルの当て直しを避ける）。"""
        if self._shown.get(key, ...) != value:
            self._shown[key] = value
            apply(value)

    def _render(self) -> None:
        st, busy = self._status, self._busy
        # 録画のあいだ（始める・止めるの途中も）は、解析を休み、ほかの画面へ移れないようにする
        locked = st.recording or busy in ("start", "stop")
        motion.suspend(locked)  # 録画のあいだは画面の演出も止める（VRChat と OBS に力を回す）
        queue = getattr(self.win, "queue", None)
        if queue is not None:
            if locked:
                queue.pause()
            else:
                queue.resume()
        tip = "録画中はほかの画面へ移れません（AEGIS を軽くして、VRChat と OBS に力を回すため）。録画を止めると移れます"
        for b in (self.b_home, self.b_setup_head, self.b_setup):
            self._set(f"lock{id(b)}", locked, lambda v, b=b: (b.setEnabled(not v), b.setToolTip(tip if v else "")))
        self._set("lock_note", locked, self.rec_lock.setVisible)
        self._set("cam_note", self._camera_ok is False and not st.recording, self.rec_cam.setVisible)
        doing = {"prepare": "準備しています…（OBS が開くまで少し待ちます。初めてのときは、Windows の"
                             "「ネットワークへのアクセスを許可」の確認が出たら「許可」を押してください。"
                             "最後に数秒のテスト撮影をして、映りを確かめます）",
                 "start": "VRChat のドリーを再生してから、録画を始めています…",
                 "stop": "録画を止めています…", "finish": "撮影を終えています…"}
        self._set("prep", busy is None and not st.recording, self.b_prep.setEnabled)
        self._set("end", busy is None and (st.obs_running or bool(self._saved)), self.b_end.setEnabled)
        self._set("rec", busy is None and st.connected, self.b_rec.setEnabled)
        self._set("rec_text", "録画を止めて保存" if st.recording else "録画をはじめる", self.b_rec.setText)

        def kind(v):
            self.b_rec.setProperty("kind", v)
            self.b_rec.style().unpolish(self.b_rec)
            self.b_rec.style().polish(self.b_rec)
        self._set("rec_kind", "danger" if st.recording else "primary", kind)
        if busy:
            text, style = doing.get(busy, ""), f"color: {theme.SUB}; font-weight: 700;"
        elif st.recording:
            ms = st.duration_ms + int((time.monotonic() - self._status_at) * 1000)
            text = f"{icons.img_tag('circle', theme.RED, 14)}&nbsp;録画中　{fmt_duration(ms)}"
            style = f"color: {theme.RED}; font-weight: 700; font-size: 20px; font-family: '{theme.NUM_FONT}', '{theme.FONT_JA}';"
        elif st.connected:
            text = "止まっています（何度でも撮り直せます）"
            style = f"color: {theme.TEXT}; font-weight: 700;"
        elif st.obs_running:
            text, style = "OBS につながっていません。① を押してください", f"color: {theme.SUB}; font-weight: 700;"
        else:
            text, style = "OBS が開いていません。① で開きます", f"color: {theme.SUB}; font-weight: 700;"
        # いまやる手順のカードを目立たせ、済んだ手順には ✓、まだ押せない手順は灰色の番号にする
        if not st.connected:
            stage = "prep"
        elif st.recording or busy in ("start", "stop"):
            stage = "live"
        else:
            stage = "rec"
        self._set("stage", stage, self._show_stage)
        self._set("state_text", text, self.rec_state.setText)
        self._set("state_style", style, self.rec_state.setStyleSheet)
        if self._saved:
            names = "、".join(p.name for p in self._saved[-3:])
            self._set("saved", f"この撮影で {len(self._saved)} 本保存しました（最新: {names}）", self.rec_saved.setText)
        self._set("saved_vis", bool(self._saved), self.rec_saved.setVisible)
        self._set("import_vis", bool(self._saved) and not st.recording and busy is None, self.b_import.setVisible)

    def _show_stage(self, stage: str) -> None:
        self.prep_badge.set_state("todo" if stage == "prep" else "done")
        self.rec_badge.set_state({"prep": "blocked", "live": "live"}.get(stage, "todo"))
        self.end_badge.set_state("blocked" if stage == "prep" and not self._saved else "todo")
        for card, on in ((self.prep, stage == "prep"), (self.rec, stage == "rec")):
            card.set_selected(on)
        self.rec.setProperty("live", "true" if stage == "live" else "false")
        restyle(self.rec)

    def refresh_setup(self) -> None:
        """撮影の準備が済んでいなければ、いちばん上にその案内を出す。"""
        if self._status.recording:  # 録画できているなら準備は済んでいる。VRChat から戻るたびに調べ直さない
            return
        left = obs.readiness().remaining
        self.need_setup_text.setText(
            f"OBS Studio と AEGIS 用の設定が要ります（あと {left} 手順）。")
        self.need_setup.setVisible(left > 0)

    def showEvent(self, e):
        self.refresh_setup()
        self._poll()
        self._timer.start()
        super().showEvent(e)

    def hideEvent(self, e):
        self._timer.stop()
        super().hideEvent(e)

    def shutdown(self) -> None:
        self._timer.stop()
        self._pool.shutdown(wait=False, cancel_futures=True)
