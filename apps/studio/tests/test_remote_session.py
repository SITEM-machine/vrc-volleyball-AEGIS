"""録画サーバーに頼む撮影（remote.session）。中継は使わず、返事を作って確かめる。"""
from __future__ import annotations

from pathlib import Path

import pytest

from aegis import capture, settings
from aegis.remote import relay, session


def view(state, lines=(), recordings=(), online=True, error="", sid="s_1"):
    return relay.SessionView(id=sid, state=state, rev=1, lines=tuple(lines), error=error, recorder_online=online,
                             recordings=tuple(recordings))


class FakeUser:
    def __init__(self):
        self.views: list[relay.SessionView] = []  # session() が順に返す。尽きたら最後のものを返し続ける
        self.commands: list[str] = []
        self.request_error: relay.RelayError | None = None
        self.requested: list[str] = []
        self.files: dict[str, bytes] = {}
        self.download_error: relay.RelayError | None = None

    def request_session(self, name, hide_avatars=False):
        self.requested.append(name + (" (アバター非表示)" if hide_avatars else ""))
        if self.request_error:
            raise self.request_error
        return view(relay.PREPARING)

    def session(self, sid):
        return self.views.pop(0) if len(self.views) > 1 else self.views[0]

    def command(self, sid, command):
        self.commands.append(command)
        return self.views[0]

    def download(self, sid, rec, dest, progress=None, **_):
        if self.download_error:
            raise self.download_error
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.files[rec.id])
        if progress:
            progress(rec.size, rec.size)
        return dest


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def rig(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "home"))  # 設定（アバターを非表示にするか など）は空から
    user, clock = FakeUser(), Clock()

    def sleep(s):
        clock.t += s

    seen: list = []
    s = session.RemoteSession(user, "はっきん", tmp_path / "videos", sleep=sleep, clock=clock,
                              on_progress=seen.append, background=False)
    return s, user, clock, seen


READY_LINES = [("ok", "招待を受け取りました"), ("ok", "準備ができました")]


def test_準備を頼み_進み具合を出しながら準備完了まで待つ(rig):
    s, user, _, seen = rig
    user.views = [view(relay.PREPARING), view(relay.PREPARING, READY_LINES[:1]), view(relay.READY, READY_LINES)]
    report = s.prepare()
    assert user.requested == ["はっきん"]
    assert report.lines == [(capture.OK, "招待を受け取りました"), (capture.OK, "準備ができました")]
    assert report.camera_ok is True
    assert seen == [READY_LINES[:1], READY_LINES]
    assert s.status() == capture.Status(True, True, False, 0)


def test_準備できなければ理由を出す(rig):
    s, user, _, _ = rig
    user.views = [view(relay.FAILED, [("ng", "招待が届きませんでした")], error="招待が届きませんでした")]
    with pytest.raises(capture.CaptureError, match="招待が届きません"):
        s.prepare()


def test_使用中と停止中は断りの文をそのまま出す(rig):
    s, user, _, _ = rig
    user.request_error = relay.RelayError("録画サーバーはいま使用中です", status=409)
    with pytest.raises(capture.CaptureError, match="使用中"):
        s.prepare()
    user.request_error = relay.RelayError("録画サーバーはいま止まっています", status=503)
    with pytest.raises(capture.CaptureError, match="止まっています"):
        s.prepare()


def test_前に頼んだ撮影が続いていれば_そこへ戻る(rig):
    s, user, _, _ = rig
    user.request_error = relay.RelayError("録画サーバーはいま使用中です", status=409, data={"session_id": "s_9"})
    user.views = [view(relay.RECORDING, sid="s_9")]
    s.prepare()
    assert s.session_id == "s_9"
    assert s.status().recording


def test_録画の開始と停止_録画は後から届いて保存される(rig, tmp_path):
    s, user, clock, _ = rig
    user.views = [view(relay.READY, READY_LINES)]
    s.prepare()
    user.views = [view(relay.READY, READY_LINES), view(relay.RECORDING, READY_LINES + [("ok", "OBS の録画を始めました")])]
    assert s.start().lines == [(capture.OK, "OBS の録画を始めました")]
    clock.t += 65
    st = s.status()
    assert st.recording and 65_000 <= st.duration_ms < 70_000

    uploading = relay.Recording("r_1", "試合.mp4", 4, False, 1)
    user.views = [view(relay.READY, recordings=[uploading])]
    assert s.stop() is None
    assert user.commands == ["start", "stop"]
    assert s.saved == [] and s.receiving().pending == 1

    user.files["r_1"] = b"data"
    user.views = [view(relay.READY, recordings=[relay.Recording("r_1", "試合.mp4", 4, True, 4)])]
    s.status()
    assert s.saved == [tmp_path / "videos" / "試合.mp4"]
    assert s.saved[0].read_bytes() == b"data"
    assert s.receiving().pending == 0
    s.status()
    assert len(s.saved) == 1  # 同じ録画を二度受け取らない


def test_同じ名前の録画があれば上書きしない(rig, tmp_path):
    s, user, _, _ = rig
    (tmp_path / "videos").mkdir()
    (tmp_path / "videos" / "a.mp4").write_bytes(b"old")
    user.views = [view(relay.READY)]
    s.prepare()
    user.files["r_1"] = b"new"
    user.views = [view(relay.READY, recordings=[relay.Recording("r_1", "a.mp4", 3, True, 3)])]
    s.status()
    assert s.saved == [tmp_path / "videos" / "a (2).mp4"]
    assert (tmp_path / "videos" / "a.mp4").read_bytes() == b"old"


def test_受け取りに失敗したら_次に見に行ったとき受け取り直す(rig):
    s, user, _, _ = rig
    user.views = [view(relay.READY)]
    s.prepare()
    user.files["r_1"] = b"new"
    user.views = [view(relay.READY, recordings=[relay.Recording("r_1", "a.mp4", 3, True, 3)])]
    user.download_error = relay.RelayError("届きません")
    s.status()
    assert s.saved == [] and "届きません" in s.receiving().failed
    user.download_error = None
    s.status()
    assert len(s.saved) == 1 and s.receiving().failed == ""


def test_撮影を終えたあとも_残りの録画を受け取る(rig):
    s, user, _, _ = rig
    user.views = [view(relay.READY)]
    s.prepare()
    late = relay.Recording("r_1", "a.mp4", 3, False, 0)
    user.views = [view(relay.READY), view(relay.FINISHED, [("ok", "片付けました")], recordings=[late])]
    report, path = s.finish()
    assert path is None and report.lines == [(capture.OK, "片付けました")]
    assert user.commands == ["finish"]
    assert s.status() == capture.Status(False, False, False, 0)
    user.files["r_1"] = b"new"
    user.views = [view(relay.FINISHED, recordings=[relay.Recording("r_1", "a.mp4", 3, True, 3)])]
    s.status()
    assert len(s.saved) == 1


def test_録画サーバーから返事がなければ時間切れ(rig):
    s, user, _, _ = rig
    user.views = [view(relay.READY)]
    s.prepare()
    with pytest.raises(capture.CaptureError, match="時間が過ぎました"):
        s.start()
    user.views = [view(relay.PREPARING, online=False)]
    s.session_id = None
    with pytest.raises(capture.CaptureError, match="連絡が取れなく"):
        s.prepare()


def test_アバターを非表示にする設定なら_そう頼む(rig):
    s, user, _, _ = rig
    assert not session.hide_avatars()  # 既定は表示
    settings.set_flag(session.KEY_HIDE_AVATARS, True)
    user.views = [view(relay.READY, READY_LINES)]
    s.prepare()
    assert user.requested == ["はっきん (アバター非表示)"]


def test_利用コードと表示名を設定に残す(tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path))
    assert not session.configured()
    session.save_account(" code-1234 ", "はっきん")
    assert session.saved_code() == "code-1234" and session.saved_name() == "はっきん" and session.configured()


class Flaky(FakeUser):
    """session() と command() が、決めた回数だけ失敗してから通る。"""

    def __init__(self, error, times):
        super().__init__()
        self.error, self.left = error, times

    def _maybe(self):
        if self.left > 0:
            self.left -= 1
            raise self.error

    def session(self, sid):
        self._maybe()
        return super().session(sid)

    def command(self, sid, command):
        self._maybe()
        return super().command(sid, command)


def _flaky(tmp_path, error, times):
    user, clock = Flaky(error, 0), Clock()
    s = session.RemoteSession(user, "はっきん", tmp_path, sleep=lambda x: setattr(clock, "t", clock.t + x), clock=clock,
                              background=False)
    user.views = [view(relay.READY, READY_LINES)]
    s.prepare()
    user.left = times
    return s, user


@pytest.mark.parametrize("status", [0, 429, 502])
def test_中継に一瞬届かなくても_待って聞き直す(tmp_path, status):
    s, user = _flaky(tmp_path, relay.RelayError("届きません", status=status), 0)
    user.views = [view(relay.READY, READY_LINES), view(relay.RECORDING, READY_LINES)]
    s._relay(user.command, "s_1", "start")
    user.left = 3
    assert s._wait(lambda v: v.state == relay.RECORDING, 60.0, "録画を開始").state == relay.RECORDING


def test_混雑で断られた指示は送り直す(tmp_path):
    s, user = _flaky(tmp_path, relay.RelayError("混んでいます", status=429), 2)
    user.views = [view(relay.RECORDING, READY_LINES)]
    s.start()
    assert user.commands == ["start"]


def test_届かないのが続けば_理由を出して諦める(tmp_path):
    s, user = _flaky(tmp_path, relay.RelayError("中継に届きません", status=0), 10**6)
    with pytest.raises(capture.CaptureError, match="中継に届きません"):
        s._wait(lambda v: False, 600.0, "録画を開始")


def test_断られたものは_待たずに理由を出す(tmp_path):
    s, user = _flaky(tmp_path, relay.RelayError("利用コードが違います", status=401), 1)
    with pytest.raises(capture.CaptureError, match="利用コード"):
        s._wait(lambda v: False, 600.0, "録画を開始")
    assert user.left == 0


def test_準備の途中でやめられる(rig):
    s, user, _, _ = rig
    user.views = [view(relay.PREPARING), view(relay.PREPARING), view(relay.FINISHED, [("ok", "撮影の準備を止めて、片付けました")])]
    real = user.session

    def session_(sid):  # 2 回目に見に行ったところで、別のスレッドから「やめる」が押されたことにする
        if len(user.views) == 2 and not user.commands:
            s.cancel_prepare()
        return real(sid)

    user.session = session_
    with pytest.raises(session.PrepareCancelled, match="やめました"):
        s.prepare()
    assert user.commands == ["finish"]
    # やめたあとは、もう一度頼める
    user.views = [view(relay.READY, READY_LINES)]
    assert s.prepare().test_ok is True
    assert user.requested == ["はっきん", "はっきん"]
