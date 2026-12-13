"""チュートリアルで流す絵を、本物の画面から撮る（aegis/assets/tutorial/ に書き出す）。

使い方（リポジトリのどこからでも。絵はアプリの実際の見え方に揃えるため、Windows で撮る）:
    python docs/tutorial/build_tutorial_shots.py <2 画面並列の録画 mp4> [--home <解析済みの AEGIS_HOME>] [--only=home,inquiry]

- 録画は、取り込み画面・見直し画面・「録画の見え方」の絵に使う（リポジトリの tests/sample_videos のもの等）。
- --home を付けないときは、録画を作業用の場所に取り込んで解析まで済ませてから撮る（数分かかる）。
  付けたときは、その場所の試合を写して使う（元は書き換えない）。
画面は画面外（offscreen）で開くので、ウィンドウは出ない。OBS・VRChat の状態は撮影用に差し替える。
押す場所の枠は、画面の部品の位置から targets.json に書き出す。画面を変えたら撮り直すこと。
--only を付けると、その画面の絵だけを撮り直し、ほかの絵と枠はそのまま残す
（選べるもの: home, setup, capture, import, inquiry, review。recording は review と一緒に撮る）。
"""
from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO = HERE.parents[1] / "apps" / "studio"
OUT = STUDIO / "aegis" / "assets" / "tutorial"
W, H = 1440, 900          # 撮るときの画面の大きさ（論理ピクセル）
SCALE = "1.25"            # 寄ったときも文字が読めるよう、少し細かく撮る
CLIP_FRAMES = 32          # 動画のように流す絵のコマ数（aegis.tutorial.CLIP_FPS で流す）
SECTIONS = ("home", "setup", "capture", "import", "inquiry", "review")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description="チュートリアルの絵を本物の画面から撮る")
    ap.add_argument("video", type=Path, help="2 画面並列の録画 mp4")
    ap.add_argument("--home", type=Path, help="解析済みの AEGIS_HOME（無ければ録画を取り込んで解析する）")
    ap.add_argument("--only", default="", help="この画面の絵だけ撮り直す（カンマ区切り: " + ", ".join(SECTIONS) + "）")
    a = ap.parse_args()
    only = [o for o in a.only.split(",") if o]
    if any(o not in SECTIONS for o in only):
        ap.error("--only に選べるのは " + ", ".join(SECTIONS))
    video = a.video.resolve()
    work = Path(tempfile.mkdtemp(prefix="aegis-shots-"))
    os.environ["AEGIS_HOME"] = str(work / "home")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    if sys.platform == "win32":  # offscreen は Windows のフォントの場所を知らない
        os.environ.setdefault("QT_QPA_FONTDIR", str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"))
    os.environ["QT_SCALE_FACTOR"] = SCALE
    sys.path.insert(0, str(STUDIO))
    if a.home:
        shutil.copytree(a.home.resolve() / "matches", work / "home" / "matches")
    elif not only or {"home", "review"} & set(only):  # 解析済みの試合が要る絵だけ、解析してから撮る
        analyze_into_home(video)
    rec_dir = work / "Videos"
    rec_dir.mkdir()
    rec = rec_dir / "2026-12-07 21-04-12.mp4"
    try:
        rec.symlink_to(video)
    except OSError:  # Windows はふつう symlink を作れない
        shutil.copy2(video, rec)
    if only:
        OUT.mkdir(parents=True, exist_ok=True)
    else:
        if OUT.exists():
            shutil.rmtree(OUT)
        OUT.mkdir(parents=True)
    try:
        Shooter(rec).run(only or SECTIONS)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def analyze_into_home(video: Path) -> None:
    """録画を丸ごと 1 試合として取り込み、位置取りと提案まで済ませる（AEGIS_HOME の中へ）。"""
    import multiprocessing

    from aegis import camera_layout, recording_check
    from aegis.analyze import analyze
    from aegis.detect import probe, run_detection
    from aegis.project import Match

    multiprocessing.set_start_method("spawn", force=True)  # Linux の fork だと OpenCV の検出が止まることがある
    info = probe(video)
    # 取り込みと同じく、どのカメラ配置で撮った録画かを見分けて試合に書き、その配置で解析する
    # （見分けないと今の配置の値で読み、古い配置の録画ではラリーが 1 つも取れない）
    lay = recording_check.layout_of(str(video), 0, info.frames - 1, info.fps)
    m = Match.create("2026-10-11 練習試合", str(video), 0, info.frames - 1, info.fps, info.width, info.height,
                     camera_layout=lay.id)
    print(f"解析しています（数分かかります。カメラ配置: {lay.id}）…", flush=True)
    with camera_layout.use(m.camera_layout):
        det = run_detection(m.video, m.start_frame, m.end_frame, m.work_dir)
        res = analyze(det, m.tracks_path, m.frame_count, m.fps)
    m.save_rallies(res)
    m.set_analysis("done", 1.0, f"{len(res['rallies'])} ラリー")


def load_windows_fonts() -> None:
    """offscreen で開いたとき、Yu Gothic UI・Meiryo UI などのフォント集（.ttc）を読み込む。

    offscreen は QT_QPA_FONTDIR の .ttf しか拾わず、日本語のフォントがすべて豆腐（□）になるため。
    """
    if sys.platform != "win32" or os.environ.get("QT_QPA_PLATFORM") != "offscreen":
        return
    from PySide6.QtGui import QFontDatabase

    for ttc in sorted(Path(os.environ["QT_QPA_FONTDIR"]).glob("*.ttc")):
        QFontDatabase.addApplicationFont(str(ttc))
    if "Yu Gothic UI" not in QFontDatabase.families():
        raise SystemExit("Yu Gothic UI を読み込めなかった（絵の文字が Windows の見え方にならない）")


class Shooter:
    def __init__(self, rec: Path):
        from PySide6.QtWidgets import QApplication

        from aegis import obs, settings
        from aegis.ui import theme

        self.rec = rec
        self.app = QApplication(sys.argv)
        load_windows_fonts()
        theme.apply(self.app)
        settings.set_flag("tutorial_seen", True)
        self.targets: dict[str, dict[str, list[float]]] = {}
        # OBS は入っているが、ほかはまだ（初めて使う人のよくある状態）
        self.ready = obs.Readiness(exe=Path("C:/Program Files/obs-studio/bin/64bit/obs64.exe"), spout=False,
                                   installed=False, record_dir=None, encoder=None)
        obs.readiness = lambda cfg=None: self.ready
        obs.latest_recording = lambda d=None: rec
        obs.record_dir = lambda cfg=None: rec.parent

    # ------------------------------------------------------------------ 道具
    def wait(self, ms: int = 300, until=None, timeout: float = 20.0) -> None:
        end = time.monotonic() + (timeout if until else ms / 1000)
        while time.monotonic() < end:
            self.app.processEvents()
            if until and until():
                break
            time.sleep(0.02)
        for _ in range(5):
            self.app.processEvents()

    def rect(self, w) -> list[float]:
        from PySide6.QtCore import QPoint

        p = w.mapTo(self.win, QPoint(0, 0))
        ww, wh = self.win.width(), self.win.height()
        return [round(p.x() / ww, 4), round(p.y() / wh, 4), round(w.width() / ww, 4), round(w.height() / wh, 4)]

    def shot(self, name: str, **targets) -> None:
        self.wait(250)
        pm = self.win.grab()
        if name.endswith(".jpg"):
            pm.save(str(OUT / name), "JPG", 86)
        else:
            pm.save(str(OUT / name), "PNG")
        if targets:
            self.targets[name] = {k: self.rect(v) for k, v in targets.items()}
        print("shot", name)

    # ------------------------------------------------------------------ 撮る
    def run(self, sections=SECTIONS) -> None:
        from aegis.ui.app import MainWindow

        tj = OUT / "targets.json"
        if set(sections) != set(SECTIONS) and tj.exists():
            self.targets = json.loads(tj.read_text(encoding="utf-8"))
        self.win = MainWindow()
        self.win.resize(W, H)
        self.win.show()
        self.wait(500)
        steps = {"home": [self.home], "setup": [self.setup], "capture": [self.capture],
                 "import": [self.import_pages], "inquiry": [self.inquiry], "review": [self.review, self.recording]}
        for name in SECTIONS:
            if name in sections:
                for step in steps[name]:
                    step()
        (OUT / "targets.json").write_text(json.dumps(self.targets, ensure_ascii=False, indent=1), encoding="utf-8")
        self.win.queue.shutdown()
        self.win.close()

    def home(self) -> None:
        from aegis.project import list_matches

        win = self.win
        win.show_home()
        thumbs = [m.folder / "thumb.jpg" for m in list_matches()]
        self.wait(until=lambda: all(t.exists() for t in thumbs), timeout=60)
        win.show_home()
        h = win.home
        card = next(iter(h.cards.values()))
        self.shot("home_matches.png", match_card=card, capture_button=h.capture_button,
                  inquiry_button=h.inquiry_button, import_button=h.import_button, tutorial_button=h.tutorial_button,
                  update_button=h.update_button)
        # 解析中の見え方
        m = card.m
        m.set_analysis("detecting", 0.42, "")
        win.show_home()
        card = next(iter(win.home.cards.values()))
        self.shot("home_analyzing.png", analyzing_card=card)
        m.set_analysis("done", 1.0, "")
        win.show_home()

    def setup(self) -> None:
        win = self.win
        win.show_setup("capture")  # チュートリアルでは「試合を録画する」から来た流れで見せる
        s = win.setup_page
        self.shot("setup.png", setup_obs=s.s_obs, setup_spout=s.s_spout, setup_profile=s.s_profile,
                  setup_folder=s.s_folder, setup_back=s.b_back)

    def capture(self) -> None:
        """撮影の画面。録画サーバーに頼む撮り方（初めの選択、ADR 0233）と、この PC で録画する撮り方。"""
        self.capture_remote()
        self.capture_local()

    def capture_remote(self) -> None:
        from aegis import capture
        from aegis.remote import relay, session
        from aegis.ui import syslog

        win = self.win
        c = win.capture_page
        c._poll = lambda: None   # 中継・OBS には話しかけない

        class FakeRelay:  # 中継の代わり（いつも空いていると答える）
            def __init__(self, *a, **k):
                pass

            def status(self):
                return relay.ServerStatus(relay.IDLE, None)

        relay.UserClient = FakeRelay
        session.save_account("shot-code-0000", "Volley_Taro")
        win.show_capture()
        c._choose_mode("remote")
        c._set_status(capture.Status(False, False, False))
        c._render()
        c._server_status(relay.ServerStatus(relay.IDLE, None), None)
        self.shot("capture_remote.png", capture_where=c.where, capture_account=c.b_account,
                  capture_invite=c.invite, capture_friend=c.b_friend, capture_remote_prep=c.b_prep)
        # 準備の途中: 録画アカウントがログインして、招待を待っている
        lines = [(capture.OK, "録画アカウントの VRChat を起動しています（ログインが済むまで、招待は少し待ってください）"),
                 (capture.OK, f"録画アカウントがログインしました。Volley_Taro さんからの{relay.INVITE_WAITING}")]
        c._busy = "prepare"
        c._remote_lines = lines
        c.prep_log.begin("録画サーバーに撮影の準備を頼みます")
        c._show_log(True)
        c.prep_log._t0 -= 12  # 頼んでから少したったところ（経過時間が 00:00 ばかりにならないように）
        c.prep_log.set_lines(lines)
        c._render()
        self.wait(2500)  # 1 行ずつ打ち出し終えるまで
        self.shot("capture_remote_wait.png", capture_wait=c.prep_log)
        # 準備完了
        lines += [(capture.OK, "VRChat を起動して、招待されたインスタンスへ入っています"),
                  (capture.OK, "OBS を開いて、カメラの Spout とドリーを動かし、テスト撮影をしています"),
                  (capture.OK, "録画の準備ができました")]
        c._busy = None
        c.prep_log._t0 -= 70
        c.prep_log.end(syslog.READY, "準備完了。② で録画を始められます", lines)
        c._set_status(capture.Status(True, True, False))
        c._render()
        self.wait(2500)
        self.shot("capture_remote_ready.png", capture_ready=c.prep_log, capture_rec=c.rec)
        c._set_status(capture.Status(True, True, True, 83000))
        c._render()
        from PySide6.QtWidgets import QScrollArea

        bar = c.findChild(QScrollArea).verticalScrollBar()
        self.wait(200)
        bar.setValue(bar.maximum())  # ② と ③ が見えるところまで巻く（準備のログが残っているため）
        self.shot("capture_remote_recording.png", capture_rec=c.rec)
        # 止めた録画が届いているところ
        c.remote.saved = [self.rec]
        c.remote.receiving = lambda: session.Receiving(1, self.rec.name, 312 * 1024 ** 2, 486 * 1024 ** 2)
        c._set_status(capture.Status(True, True, False))
        c._render()
        self.wait(200)
        bar.setValue(bar.maximum())
        self.shot("capture_remote_saved.png", capture_receive=win.status, capture_end=c.end)
        bar.setValue(0)
        c.remote.saved = []
        c._set_status(capture.Status(False, False, False))
        c._show_log(False)

    def capture_local(self) -> None:
        from aegis import capture
        from aegis.remote import relay
        from aegis.ui.capture import report_html

        win = self.win
        c = win.capture_page
        c._poll = lambda: None   # OBS には話しかけない
        win.show_capture()
        c._choose_mode("local")
        c._set_status(capture.Status(False, False, False))
        c._render()
        self.wait(500)  # 選び直したときに聞いた空き具合の返事を待ってから、使用中の見え方にする
        c._server_status(relay.ServerStatus(relay.BUSY, None), None)  # 録画サーバーが使用中で、この PC で撮るとき
        # 準備がまだのときに出る案内。撮ったあとは、準備が済んだ人の見え方にする
        c.refresh_setup()
        self.shot("capture_need_setup.png", capture_where=c.where, capture_setup=c.need_setup,
                  capture_setup_button=c.b_setup)
        not_ready = self.ready
        self.ready = dataclasses.replace(self.ready, spout=True, installed=True, record_dir=self.rec.parent,
                                         encoder="obs_x264")
        c.refresh_setup()
        self.shot("capture_idle.png", capture_before=c.before, capture_prep=c.b_prep)
        rep = capture.Report()
        rep.add(capture.OK, "OBS を AEGIS の設定で開きました")
        rep.add(capture.OK, "VRChat のカメラをストリームにし、Spout を ON にして、2 視点のパスで再生しました")
        c.prep_text.setText(report_html(rep))
        c._set_status(capture.Status(True, True, True, 83000))
        c._render()
        self.shot("capture_recording.png", capture_rec=c.rec)
        c._saved = [self.rec]
        c._set_status(capture.Status(True, True, False))
        c._render()
        self.shot("capture_saved.png", capture_import=c.b_import, capture_end=c.end)
        self.ready = not_ready

    def import_pages(self) -> None:
        from PySide6.QtWidgets import QPushButton

        win = self.win
        win.show_import()
        p = win.import_page
        p.latest_label.setText(f"{self.rec.name}　・　12/07 21:04 に録画　・　0.4 GB　（C:\\Users\\あなた\\Videos\\AEGIS）")
        latest_btn = next(b for b in p.latest_card.findChildren(QPushButton) if b.text() == "この録画を選ぶ")
        self.shot("import_pick.png", import_latest=latest_btn)
        p._load(str(self.rec))
        p.reader.seek(1800)
        self.wait(until=lambda: p.cur == 1800, timeout=30)
        p.start, p.end = 240, p.info.frames - 90
        p._update_bounds()
        p.name_edit.setText("12/07 練習試合")
        self.shot("import_bounds.png", import_bounds=p.start_btn.parentWidget(),
                  import_name=p.name_edit.parentWidget())
        p._close_reader()

    def inquiry(self) -> None:
        win = self.win
        win.show_inquiry()
        q = win.inquiry_page
        q.title.setText("見直し画面で、ラリーの一覧が空のまま出てこない")
        q.body.setPlainText("取り込みと解析は最後まで進みましたが、試合を開くとラリーの一覧が空のままです。\n"
                            "AEGIS を開き直しても同じでした。")
        q.attach_log.setChecked(True)
        self.shot("inquiry.png", inquiry_form=q.send_btn.parentWidget())

    def review(self) -> None:
        from PySide6.QtCore import QRect, Qt

        from aegis.project import list_matches

        win = self.win
        m = list_matches()[0]
        win.open_match(m)
        r = win.review_page
        rallies = r.data["rallies"]
        # 映える場面: 一覧の最初の画面に収まるラリーのうち、プレーが多いもの
        i = max(range(min(8, len(rallies))), key=lambda k: (len(rallies[k].get("plays", [])), -k))
        r._select(i)
        # 一覧はいちばん上から見せる（途中まで巻くと、上の行が半分で切れる）
        self.wait(200)
        r.list_scroll.verticalScrollBar().setValue(0)
        rally = rallies[i]
        s0 = int(rally.get("start") or 0)
        self.wait(until=lambda: r.cur == s0, timeout=30)
        first = s0 + int(m.fps * 1.5)
        r.reader.seek(m.start_frame + first)
        self.wait(until=lambda: r.cur == first, timeout=30)
        self.shot("review.png", review_list=r.list_scroll.parentWidget(), review_video=r.view,
                  review_board=r.board, review_detail=r.detail, review_done=r.done_btn)
        # 再生のようす: 映像と作戦ボードを含む範囲を、少しずつ進めながら撮る
        clip = OUT / "clip_review"
        clip.mkdir(exist_ok=True)
        tl = r.view.mapTo(win, r.view.rect().topLeft())
        area = QRect(tl.x(), tl.y(), r.view.width(), r.board.mapTo(win, r.board.rect().bottomLeft()).y() - tl.y())
        step = max(1, int(round(m.fps / 8)))
        from aegis.ui.components import set_playing

        set_playing(r.play_btn, True)  # 再生しているように見せる（停止のアイコン）
        for k in range(CLIP_FRAMES):
            f = first + k * step
            r.reader.seek(m.start_frame + f)
            self.wait(until=lambda f=f: r.cur == f, timeout=30)
            pm = win.grab(area).scaledToWidth(int(area.width() * 0.7 * float(SCALE)),
                                              Qt.TransformationMode.SmoothTransformation)
            pm.save(str(clip / f"{k:03d}.jpg"), "JPG", 76)
        print("clip clip_review")
        r.close_reader()
        win.show_home()
        self.review_start = m.start_frame + first
        self.fps = m.fps

    def recording(self) -> None:
        """2 画面並列の録画そのもの（OBS に映る形）。"""
        from aegis.detect import ffmpeg_exe

        t0 = self.review_start / self.fps
        clip = OUT / "clip_recording"
        clip.mkdir(exist_ok=True)
        subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", f"{t0:.3f}", "-i", str(self.rec), "-frames:v", str(CLIP_FRAMES),
                        "-vf", "fps=8,scale=1280:-2", "-q:v", "5", str(clip / "%03d.jpg")], check=True)
        print("clip clip_recording")


if __name__ == "__main__":
    main()
