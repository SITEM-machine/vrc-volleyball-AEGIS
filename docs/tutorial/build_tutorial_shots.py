"""チュートリアルで流す絵を、本物の画面から撮る（aegis/assets/tutorial/ に書き出す）。

使い方（リポジトリのどこからでも）:
    python docs/tutorial/build_tutorial_shots.py <解析済みの AEGIS_HOME> <2 画面並列の録画 mp4> [--only=home,inquiry]

- 1 つ目の引数は、試合を 1 つ以上取り込んで解析まで済ませたデータの場所（AEGIS_HOME と同じ形）。
  中身は書き換えないよう、作業用の写しを作って使う。
- 2 つ目の引数は、取り込み画面と「録画の見え方」の絵に使う録画。
画面は画面外（offscreen）で開くので、ウィンドウは出ない。OBS・VRChat の状態は撮影用に差し替える。
押す場所の枠は、画面の部品の位置から targets.json に書き出す。画面を変えたら撮り直すこと。
--only を付けると、その画面の絵だけを撮り直し、ほかの絵と枠はそのまま残す
（選べるもの: home, setup, capture, import, inquiry, review。recording は review と一緒に撮る）。
"""
from __future__ import annotations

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
    args = [a for a in sys.argv[1:] if not a.startswith("--only=")]
    only = [o for a in sys.argv[1:] if a.startswith("--only=") for o in a[len("--only="):].split(",") if o]
    if len(args) != 2 or any(o not in SECTIONS for o in only):
        sys.exit(__doc__)
    src_home, video = Path(args[0]).resolve(), Path(args[1]).resolve()
    work = Path(tempfile.mkdtemp(prefix="aegis-shots-"))
    shutil.copytree(src_home / "matches", work / "home" / "matches")
    os.environ["AEGIS_HOME"] = str(work / "home")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_SCALE_FACTOR"] = SCALE
    sys.path.insert(0, str(STUDIO))
    rec_dir = work / "Videos"
    rec_dir.mkdir()
    rec = rec_dir / "2026-12-07 21-04-12.mp4"
    try:
        rec.symlink_to(video)
    except OSError:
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


class Shooter:
    def __init__(self, rec: Path):
        from PySide6.QtWidgets import QApplication

        from aegis import obs, settings
        from aegis.ui import theme

        self.rec = rec
        self.app = QApplication(sys.argv)
        theme.apply(self.app)
        settings.set_flag("tutorial_seen", True)
        self.targets: dict[str, dict[str, list[float]]] = {}
        # OBS は入っているが、ほかはまだ（初めて使う人のよくある状態）
        self.ready = obs.Readiness(exe=Path("C:/Program Files/obs-studio/bin/64bit/obs64.exe"), spout=False,
                                   installed=False, record_dir=None, encoder=None, camera_path=False)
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
        return [round(p.x() / W, 4), round(p.y() / H, 4), round(w.width() / W, 4), round(w.height() / H, 4)]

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
        self.shot("home_matches.png", match_card=card, setup_button=h.setup_button, capture_button=h.capture_button,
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
        win.show_setup()
        s = win.setup_page
        self.shot("setup.png", setup_obs=s.s_obs, setup_spout=s.s_spout, setup_profile=s.s_profile,
                  setup_vrc=s.s_vrc, setup_folder=s.s_folder, setup_check=s.s_check)

    def capture(self) -> None:
        from aegis import capture
        from aegis.ui.capture import report_html

        win = self.win
        c = win.capture_page
        c._poll = lambda: None   # OBS には話しかけない
        win.show_capture()
        c._status = capture.Status(False, False, False)
        c._render()
        from PySide6.QtWidgets import QLabel

        before = next(w for w in c.findChildren(type(c.prep))
                      if any(lb.text().startswith("はじめに VRChat") for lb in w.findChildren(QLabel)))
        self.shot("capture_idle.png", capture_before=before, capture_prep=c.b_prep)
        rep = capture.Report()
        rep.add(capture.OK, "OBS を AEGIS の設定で開きました")
        rep.add(capture.OK, "VRChat のカメラをストリームにし、Spout を ON にして、2 視点のパスで再生しました")
        c.prep_text.setText(report_html(rep))
        c._status = capture.Status(True, True, False)
        c._render()
        self.shot("capture_ready.png", capture_rec=c.b_rec)
        c._status = capture.Status(True, True, True, 83000)
        c._render()
        self.shot("capture_recording.png", capture_rec=c.rec)
        c._saved = [self.rec]
        c._status = capture.Status(True, True, False)
        c._render()
        self.shot("capture_saved.png", capture_import=c.b_import, capture_end=c.end)

    def import_pages(self) -> None:
        from PySide6.QtWidgets import QPushButton

        win = self.win
        win.show_import()
        p = win.import_page
        p.latest_label.setText(f"{self.rec.name}　・　12/07 21:04 に録画　・　0.4 GB　（C:\\Users\\あなた\\Videos\\AEGIS）")
        latest_btn = next(b for b in p.latest_card.findChildren(QPushButton) if b.text() == "これを取り込む")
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
        # 映える場面: プレーが多いラリー
        i = max(range(len(rallies)), key=lambda k: (len(rallies[k].get("plays", [])), -k))
        r._select(i)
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
        r.play_btn.setText("⏸")  # 再生しているように見せる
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

    def recording(self) -> None:
        """2 画面並列の録画そのもの（OBS に映る形）。"""
        from aegis.detect import ffmpeg_exe

        t0 = self.review_start / 30.0
        clip = OUT / "clip_recording"
        clip.mkdir(exist_ok=True)
        subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", f"{t0:.3f}", "-i", str(self.rec), "-frames:v", str(CLIP_FRAMES),
                        "-vf", "fps=8,scale=1280:-2", "-q:v", "5", str(clip / "%03d.jpg")], check=True)
        subprocess.run([ffmpeg_exe(), "-v", "error", "-ss", f"{t0:.3f}", "-i", str(self.rec), "-frames:v", "1",
                        "-vf", "scale=1920:-2", "-q:v", "3", str(OUT / "recording_frame.jpg")], check=True)
        self.targets["recording_frame.jpg"] = {"frame_overhead": [0.0, 0.0, 0.5, 1.0], "frame_side": [0.5, 0.0, 0.5, 1.0]}
        print("clip clip_recording")


if __name__ == "__main__":
    main()
