"""録画係: 1 件の仕事の状態の移り変わり。VRChat・OBS・カメラは偽物に置き換える。"""
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aegis.capture import OK, Report
from aegis.recorder import recorder, vrc_avatars, vrc_launch, vrc_log
from aegis.recorder.recorder import IDLE, PREPARING, READY, RECORDING

ME = "usr_11111111-1111-4111-8111-111111111111"
HOST = "usr_22222222-2222-4222-8222-222222222222"
STRANGER = "usr_33333333-3333-4333-8333-333333333333"
LOCATION = f"wrld_00000000-0000-4000-8000-000000000001:06124~private({HOST})~region(jp)"
NOW = datetime(2026, 12, 10, 6, 10, 0, tzinfo=timezone.utc)


def invite(name="ばれー太郎", uid=HOST, created=NOW, nid="not_a1", location=LOCATION):
    return vrc_log.Notification("invite", name, uid, nid, created, location, "VRC Volleyball")


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


class FakeGame:
    """vrc_launch の偽物。呼ばれた順を log に残す。"""

    def __init__(self, log, running=True, quits=True):
        self.log = log
        self._running = running
        self.quits = quits
        self.joined_error = None

    def running(self):
        return self._running

    def quit(self):
        self.log.append("quit")
        if self.quits:
            self._running = False
        return self.quits

    def launch(self, location):
        self.log.append(("launch", location))
        self._running = True

    def wait_joined(self, tail, location, cancel=None):
        self.log.append(("wait_joined", location))
        if self.joined_error:
            raise self.joined_error
        me = vrc_log.Login("rec-staff", ME)
        return vrc_launch.Joined(location, "VRC Volleyball", me,
                                 [vrc_log.PlayerJoined("ばれー太郎", HOST), vrc_log.PlayerJoined("rec-staff", ME)])


class FakeSession:
    def __init__(self, log):
        self.log = log

    def prepare(self):
        self.log.append("session.prepare")
        r = Report(camera_ok=True, test_ok=True)
        r.add(OK, "テスト撮影: 見下ろし・横とも正しく映っています")
        return r

    def start(self):
        self.log.append("session.start")
        r = Report()
        r.add(OK, "OBS の録画を始めました")
        return r

    def stop(self):
        self.log.append("session.stop")
        return Path("C:/rec/match.mkv")

    def finish(self):
        self.log.append("session.finish")
        return Report(), None


class FakeTail:
    def __init__(self, batches):
        self.batches = batches

    def read_events(self):
        return self.batches.pop(0) if self.batches else []


def camera(log):
    def open_camera(progress=None):
        log.append("camera")
        r = Report(camera_ok=True)
        r.add(OK, "VRChat のカメラ（ストリーム）を開きました（1 回目）")
        return r
    return open_camera


def make(events=(), running=True, status_ok=True, **kw):
    log, clock = [], Clock()
    game = FakeGame(log, running=running)
    batches = [list(b) for b in events]
    def status(kind):
        log.append(f"status {kind}")
        return status_ok
    rec = recorder.Recorder(session=FakeSession(log), game=game, camera=camera(log), status=status,
                            tail=lambda from_end=True: FakeTail(batches), clock=clock, now=lambda: NOW,
                            sleep=clock.sleep, watchdog=False,
                            **{"world": LOCATION.split(":")[0], "avatars": lambda mode: vrc_avatars.Result(), **kw})
    return rec, log, clock, game


@pytest.fixture(autouse=True)
def no_ffmpeg_lookup(monkeypatch):
    monkeypatch.setattr(recorder, "ensure_ffmpeg", lambda: None)


# ------------------------------------------------------------------ 招待の送り主

def test_same_name():
    assert recorder.same_name("ばれー太郎", " ばれー太郎 ")
    assert recorder.same_name("Hakkin", "hakkin")
    assert recorder.same_name("ＡＢＣ", "abc")  # 全角と半角
    assert not recorder.same_name("ばれー太郎", "ばれー次郎")
    assert not recorder.same_name("", "")


def test_is_invite_from():
    since = NOW - timedelta(minutes=2)
    assert recorder.is_invite_from(invite(), "ばれー太郎", since)
    assert not recorder.is_invite_from(invite(name="だれか"), "ばれー太郎", since)
    assert not recorder.is_invite_from(invite(created=NOW - timedelta(minutes=3)), "ばれー太郎", since)  # 古い
    assert not recorder.is_invite_from(invite(location=None), "ばれー太郎", since)
    fr = vrc_log.Notification("friendRequest", "ばれー太郎", HOST, "frq_1", NOW)
    assert not recorder.is_invite_from(fr, "ばれー太郎", since)
    assert not recorder.is_invite_from(vrc_log.Joining(LOCATION), "ばれー太郎", since)


# ------------------------------------------------------------------ 流れ

def test_prepare_waits_for_the_inviter_then_relaunches_into_the_instance():
    old = invite(created=NOW - timedelta(hours=1), nid="not_old")       # VRChat がもう一度書いた古い招待
    other = invite(name="だれか", uid=STRANGER, nid="not_other")          # ほかの人の招待
    rec, log, clock, _ = make(events=[[old], [other], [], [invite()]])
    said = []
    report = rec.prepare("ばれー太郎", progress=said.append)
    assert rec.state == READY
    assert log == ["status ask", "quit", ("launch", LOCATION), ("wait_joined", LOCATION), "camera",
                   "session.prepare"]  # 移る前にオレンジ
    assert (OK, "VRChat のステータスをオレンジ（きいてみてね）にしました") in report.lines
    assert report.lines[0] == (OK, "ばれー太郎 さんの招待を受けました（VRC Volleyball）")
    assert (OK, "VRC Volleyball に入りました（ほかに 1 人）") in report.lines
    assert report.test_ok is True
    assert any("だれか さんからの招待が来ましたが" in s for s in said)
    assert said[-1] == "録画の準備ができました"


def test_prepare_launches_vrchat_to_receive_the_invite():
    rec, log, _, _ = make(events=[[invite()]], running=False)
    rec.prepare("ばれー太郎")
    assert log[:4] == [("launch", None), "status ask", "quit", ("launch", LOCATION)]


def test_prepare_into_given_instance_without_invite():
    rec, log, _, _ = make(running=False)
    rec.prepare(None, location=LOCATION)
    assert log == [("launch", LOCATION), ("wait_joined", LOCATION), "camera", "session.prepare"]


def test_invite_timeout():
    rec, log, clock, _ = make(events=[], invite_timeout=60)
    with pytest.raises(recorder.RecorderError, match="1 分待っても、ばれー太郎 さんからの招待"):
        rec.prepare("ばれー太郎")
    assert rec.state == IDLE
    assert "quit" not in log


def test_failure_returns_to_idle_and_message_is_kept():
    rec, log, _, game = make(events=[[invite()]])
    game.joined_error = vrc_launch.LaunchError("240 秒待っても、VRChat がインスタンスに入りませんでした。")
    with pytest.raises(recorder.RecorderError, match="240 秒待っても"):
        rec.prepare("ばれー太郎")
    assert rec.state == IDLE


def test_prepare_needs_an_inviter_and_idle_state():
    rec, *_ = make()
    with pytest.raises(recorder.RecorderError, match="表示名"):
        rec.prepare(" ")
    rec.prepare(None, location=LOCATION)
    with pytest.raises(recorder.RecorderError, match="準備完了"):
        rec.prepare(None, location=LOCATION)


def test_record_stop_and_finish():
    rec, log, _, game = make()
    with pytest.raises(recorder.RecorderError, match="待機"):
        rec.start()
    rec.prepare(None, location=LOCATION)
    with pytest.raises(recorder.RecorderError, match="録画していません"):
        rec.stop()
    rec.start()
    assert rec.state == RECORDING
    assert rec.stop() == Path("C:/rec/match.mkv")
    assert rec.state == READY and rec.last_saved == Path("C:/rec/match.mkv")
    rec.start()  # 何度でも撮れる
    report = rec.finish()
    assert rec.state == IDLE
    assert log[-3:] == ["session.finish", "status active", "quit"]  # 閉じる前に緑へ戻す
    assert report.lines == [(OK, "VRChat のステータスを緑（オンライン）に戻しました"), (OK, "VRChat を終了しました")]
    assert not game.running()


def test_finish_reports_vrchat_that_does_not_quit():
    rec, log, _, game = make()
    rec.prepare(None, location=LOCATION)
    game.quits = False
    assert rec.finish().lines[-1][0] == "warn"
    assert rec.state == IDLE


# ------------------------------------------------------------------ ステータスの色

def test_status_failure_does_not_stop_the_shoot():
    rec, log, _, _ = make(events=[[invite()]], status_ok=False)
    report = rec.prepare("ばれー太郎")
    assert rec.state == READY and report.test_ok is True
    assert ("warn", "VRChat のステータスをオレンジにできませんでした（撮影は続けます）") in report.lines
    lines = rec.finish().lines  # 変わっていたかもしれないので、終えるときは緑を確かめに行く
    assert log[-2:] == ["status active", "quit"]
    assert lines[0][0] == "warn" and "緑に戻せませんでした" in lines[0][1]


def test_finish_without_orange_leaves_the_status_alone():
    rec, log, _, _ = make(events=[], invite_timeout=60)
    with pytest.raises(recorder.RecorderError):
        rec.prepare("ばれー太郎")  # 招待が来なかった＝オレンジにしていない
    rec.finish()
    assert not any(str(x).startswith("status") for x in log)


def test_cleanup_after_a_failed_prepare_turns_green_again():
    rec, log, _, game = make(events=[[invite()]])
    game.joined_error = vrc_launch.LaunchError("入れませんでした。")
    with pytest.raises(recorder.RecorderError):
        rec.prepare("ばれー太郎")
    rec.finish()  # 準備に失敗したら、上位（agent）が片付けを呼ぶ
    assert rec.state == IDLE
    assert [x for x in log if str(x).startswith("status")] == ["status ask", "status active"]


# ------------------------------------------------------------------ 30 分の時間切れ

def test_ready_too_long_finishes_by_itself():
    rec, log, clock, _ = make()
    rec.prepare(None, location=LOCATION)
    clock.t += recorder.READY_LIMIT - 1
    assert rec.poll() is False and rec.state == READY
    clock.t += 1
    assert rec.poll() is True
    assert rec.state == IDLE and log[-3:] == ["session.finish", "status active", "quit"]


def test_recording_is_never_timed_out_and_stop_restarts_the_clock():
    rec, log, clock, _ = make()
    rec.prepare(None, location=LOCATION)
    clock.t += 20 * 60
    rec.start()
    clock.t += 2 * 3600
    assert rec.poll() is False and rec.state == RECORDING
    rec.stop()
    clock.t += recorder.READY_LIMIT - 1
    assert rec.poll() is False
    clock.t += 1
    assert rec.poll() is True and rec.state == IDLE


def test_finish_during_prepare_stops_the_wait():
    """招待を待っているあいだに finish すると、待ちを止めてから片付ける。"""
    log = []
    waiting = threading.Event()

    class Tail:
        def read_events(self):
            waiting.set()
            return []

    rec = recorder.Recorder(session=FakeSession(log), game=FakeGame(log), camera=camera(log),
                            tail=lambda from_end=True: Tail(), sleep=lambda s: threading.Event().wait(0.01),
                            watchdog=False)
    errors = []

    def run():
        try:
            rec.prepare("ばれー太郎")
        except recorder.RecorderError as e:
            errors.append(e)

    t = threading.Thread(target=run)
    t.start()
    assert waiting.wait(5)
    assert rec.state == PREPARING
    rec.finish()
    t.join(5)
    assert isinstance(errors[0], recorder.Cancelled)
    assert rec.state == IDLE
    assert log == ["session.finish", "quit"]
    rec.prepare(None, location=LOCATION)  # 止めたあとも次の仕事を受けられる
    assert rec.state == READY


# ------------------------------------------------------------------ ffmpeg

def test_ensure_ffmpeg_uses_installed_aegis(tmp_path, monkeypatch):
    monkeypatch.undo()  # autouse の差し替えを外して本物を試す
    install = tmp_path / "AEGIS"
    (install / "_internal" / "ffmpeg").mkdir(parents=True)
    for n in ("ffmpeg", "ffprobe"):
        (install / "_internal" / "ffmpeg" / f"{n}.exe").write_bytes(b"")
    env = {}
    recorder.ensure_ffmpeg(env, which=lambda n: None, installs=[tmp_path / "none", install])
    assert env == {"AEGIS_FFMPEG": str(install / "_internal" / "ffmpeg" / "ffmpeg.exe"),
                   "AEGIS_FFPROBE": str(install / "_internal" / "ffmpeg" / "ffprobe.exe")}
    env = {"AEGIS_FFMPEG": "x"}  # 指定済み・PATH にあるものはそのまま
    recorder.ensure_ffmpeg(env, which=lambda n: "C:/bin/ffprobe.exe" if n == "ffprobe" else None, installs=[install])
    assert env == {"AEGIS_FFMPEG": "x"}


def test_招待の案内は_録画アカウントのログインを見てから出す():
    login = vrc_log.Login("rec-staff", ME)
    rec, _, _, _ = make(events=[[], [], [login], [invite()]], running=False)
    said = []
    rec.prepare("ばれー太郎", progress=said.append)
    assert "起動しています" in said[0] and "招待を待っています" not in said[0]
    assert said[1] == "録画アカウントがログインしました。ばれー太郎 さんからの招待を待っています"


def test_ログインの行を見逃しても_しばらくしたら招待の案内を出す():
    rec, _, clock, _ = make(events=[[] for _ in range(int(recorder.LOGIN_WAIT) + 2)] + [[invite()]], running=False)
    said = []
    rec.prepare("ばれー太郎", progress=said.append)
    assert said[1] == "ばれー太郎 さんからの招待を待っています"


def test_VRChat_が動いていれば_すぐ招待の案内を出す():
    rec, _, _, _ = make(events=[[invite()]])
    said = []
    rec.prepare("ばれー太郎", progress=said.append)
    assert said[0] == "ばれー太郎 さんからの招待を待っています"


def test_バレーのワールドでない招待は受けずに_招待し直しを待つ():
    elsewhere = vrc_log.Notification("invite", "ばれー太郎", HOST, "not_home", NOW,
                                     f"wrld_99999999-9999-4999-8999-999999999999:1~private({HOST})", "だれかの家")
    rec, log, _, _ = make(events=[[elsewhere], [elsewhere], [invite()]])
    said = []
    rec.prepare("ばれー太郎", progress=said.append)
    assert rec.state == READY and ("launch", LOCATION) in log
    wrong = [s for s in said if "VRC Volleyball ではない" in s]
    assert len(wrong) == 1 and "だれかの家" in wrong[0] and "もう一度招待" in wrong[0]


# ------------------------------------------------------------------ アバターの表示

def test_非表示を頼まれたら_VRChat_を起動する直前に切り替え_終えたら戻す():
    def avatars(mode):
        log.append(f"avatars {mode}")
        text = {"hide": "ほかの人のアバターを非表示にして入ります（ロボットの見た目）",
                "show": "ほかの人のアバターを表示する設定に戻しました"}[mode]
        return vrc_avatars.Result(changed=1, text=text)

    rec, log, _, game = make(events=[[invite()]], avatars=avatars)
    report = rec.prepare("ばれー太郎", avatars=vrc_avatars.HIDE)
    assert log[:4] == ["status ask", "quit", "avatars hide", ("launch", LOCATION)]
    assert (OK, "ほかの人のアバターを非表示にして入ります（ロボットの見た目）") in report.lines
    report = rec.finish()
    assert log[-2:] == ["quit", "avatars show"]  # 終了したあとに戻す（動いているあいだは終了時に上書きされる）
    assert report.lines[-1] == (OK, "ほかの人のアバターを表示する設定に戻しました")


def test_アバターの切り替えに失敗しても撮影は続ける():
    rec, log, _, _ = make(running=False, avatars=lambda mode: vrc_avatars.Result(ok=False, text="変えられませんでした"))
    report = rec.prepare(None, location=LOCATION, avatars=vrc_avatars.HIDE)
    assert rec.state == READY
    assert ("warn", "変えられませんでした") in report.lines


def test_VRChat_が終了しなければ_アバターの設定は戻さない():
    calls = []
    rec, log, _, game = make(avatars=lambda mode: calls.append(mode) or vrc_avatars.Result())
    rec.prepare(None, location=LOCATION, avatars=vrc_avatars.HIDE)
    game.quits = False
    rec.finish()
    assert calls == ["hide"]
