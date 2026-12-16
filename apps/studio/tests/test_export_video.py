"""動画の書き出し（ADR 0248）: ラリーの選び方・エンコーダの選び方・ffmpeg への渡し方。"""
import subprocess

from aegis import export_video as ev


def _r(start, end, provisional=False):
    return {"start": start, "end": end, "provisional": provisional, "plays": []}


def test_pick_rallies_confirmed_only_and_skips_inferred():
    rallies = [_r(0, 10), _r(20, 30, True), _r(None, None), {"start": 40, "end": 50}, _r(60, 70)]
    assert ev.pick_rallies(rallies, True) == [0, 4]  # 印の無い古いラリーは未確認とみなす
    assert ev.pick_rallies(rallies, False) == [0, 1, 3, 4]  # 映像の場面が無い補った 1 点は書けない


def test_spans_add_two_seconds_but_stay_out_of_neighbours():
    rallies = [_r(100, 200), _r(None, None), _r(230, 400, True), _r(600, 700), _r(950, 990)]
    # 30fps なら前後 60 コマ。前のラリーの終わり・次のラリーの始まり・映像の端は越えない
    assert ev.spans(rallies, [0, 3, 4], 30.0, 1000) == [(40, 229), (540, 760), (890, 999)]
    assert ev.spans([_r(10, 20)], [0], 60.0, 1000) == [(0, 140)]


def test_frame_total_counts_padding_titles_and_grades():
    rallies = [_r(100, 159), _r(500, 529)]
    assert ev.frame_total(rallies, [0, 1], 30.0, 2000) == (60 + 120) + (30 + 120) + 2 * 30
    assert ev.frame_total(rallies, [1], 30.0, 2000, 8) == 30 + 120 + 30 + 8 * 180


def test_default_name_is_windows_safe():
    assert ev.default_name('2026-12-10 23:34 "練習"') == "2026-12-10 23_34 _練習__見直し.mp4"
    assert ev.default_name("") == "試合_見直し.mp4"


def test_current_play_uses_three_frame_margin():
    plays = [{"frame": 10}, {"frame": 40}, {"frame": 80}]
    assert ev.current_play(plays, 5) is None
    assert ev.current_play(plays, 7) == 0
    assert ev.current_play(plays, 37) == 1
    assert ev.current_play(plays, 200) == 2


def test_ffmpeg_cmd_reads_rgb_from_stdin():
    enc = ev.ENCODERS[-1]
    cmd = ev.ffmpeg_cmd("ffmpeg", "out.mp4", 60.0, enc)
    assert cmd[cmd.index("-pix_fmt") + 1] == "rgb24"
    assert cmd[cmd.index("-s") + 1] == "1920x1080"
    assert cmd[cmd.index("-r") + 1] == "60"
    assert cmd[cmd.index("-i") + 1] == "-"
    assert cmd[cmd.index("-c:v") + 1] == "mpeg4"
    assert cmd[-1] == "out.mp4"


class FakeRun:
    """ffmpeg の代わり。-encoders の一覧と、試しに書けるエンコーダを決めておく。"""

    def __init__(self, listed, working):
        self.listed, self.working, self.tried = listed, working, []

    def __call__(self, cmd, **kw):
        if "-encoders" in cmd:
            out = "Encoders:\n V....D = Video\n ------\n" + "".join(f" V....D {n:<20} desc\n" for n in self.listed)
            return subprocess.CompletedProcess(cmd, 0, out, "")
        name = cmd[cmd.index("-c:v") + 1]
        self.tried.append(name)
        return subprocess.CompletedProcess(cmd, 0 if name in self.working else 1, b"", b"")


def test_pick_encoder_prefers_gpu_then_falls_back():
    run = FakeRun(["h264_nvenc", "h264_amf", "h264_mf", "mpeg4"], ["h264_amf", "h264_mf"])
    assert ev.pick_encoder("ffmpeg", run).name == "h264_amf"
    assert run.tried == ["h264_nvenc", "h264_amf"]  # 一覧に無い QSV は試さない


def test_pick_encoder_uses_mpeg4_when_nothing_works():
    run = FakeRun(["h264_nvenc", "libopenh264", "mpeg4"], [])
    assert ev.pick_encoder("ffmpeg", run).name == "mpeg4"


def test_encoders_are_lgpl_only():
    """配布版の ffmpeg は LGPL のビルド（ADR 0191）。GPL の x264 / x265 には頼らない。"""
    assert not any(e.name in ("libx264", "libx265") for e in ev.ENCODERS)
