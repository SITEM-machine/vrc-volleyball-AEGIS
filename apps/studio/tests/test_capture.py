"""撮影をアプリから一括で操作する（ADR 0206）。OBS と VRChat は偽物に置き換える。"""
import json
from pathlib import Path

import pytest

from aegis import capture, obs, osc, test_recordings, vrchat
from aegis import recording_check as rc


class FakeWs:
    def __init__(self, state):
        self.state = state

    def request(self, kind, data=None):
        s = self.state
        s["requests"].append(kind)
        s["log"].append(("obs", kind))
        if kind == "GetRecordStatus":
            return {"outputActive": s["recording"], "outputDuration": 5000}
        if kind == "StartRecord":
            s["recording"] = True
        if kind == "StopRecord":
            s["recording"] = False
            out = s.get("out", "C:/Videos/a.mp4")
            if s.get("write"):  # 偽の OBS が録画のファイルを書く
                Path(out).write_bytes(b"x" * 10)
            return {"outputPath": out}
        if kind == "GetProfileList":
            return {"currentProfileName": s["profile"]}
        if kind == "SetCurrentProfile":
            s["profile"] = data["profileName"]
        if kind == "GetSceneCollectionList":
            return {"currentSceneCollectionName": obs.COLLECTION}
        return {}

    def close(self):
        pass


class FakeListener:
    available = True
    reply = [True]

    def __init__(self, *a):
        pass

    def wait_for(self, address, value=None, timeout=2.0):
        return self.reply

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


@pytest.fixture
def env(monkeypatch, tmp_path):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "home"))  # テスト撮影の記録を本物の場所に書かない
    state = {"running": False, "recording": False, "profile": "Untitled", "requests": [], "vrchat": True,
             "launched": 0, "ws_ok": True, "log": [], "ws_enabled": True}
    for name in ("OBS_START_TIMEOUT", "OBS_FIRST_START_TIMEOUT", "OBS_RECONNECT_TIMEOUT", "OBS_EXIT_TIMEOUT"):
        monkeypatch.setattr(capture, name, 0.0)  # 待ちは sleep を差し替えても時計で回るので、0 にする
    monkeypatch.setattr(obs, "find_obs", lambda: tmp_path / "obs64.exe")
    monkeypatch.setattr(obs, "is_installed", lambda cfg=None: True)
    monkeypatch.setattr(obs, "is_running", lambda: state["running"])
    monkeypatch.setattr(obs, "enable_websocket", lambda cfg=None: state.__setitem__("ws_ok", True))
    state["old_profile"] = False
    monkeypatch.setattr(obs, "upgrade", lambda cfg=None: state.pop("old_profile", False) and True)

    def launch(exe, cfg=None):
        state["running"] = True
        state["launched"] += 1
    monkeypatch.setattr(obs, "launch", launch)

    def close():
        state["running"] = False
        return True
    monkeypatch.setattr(obs, "close", close)
    monkeypatch.setattr(obs, "websocket", lambda cfg=None: obs.Websocket(state["ws_enabled"], 4455, "pw"))

    def connect(port, password, timeout=5.0):
        if not (state["running"] and state["ws_ok"]):
            raise capture.obs_ws.WsError("つながりません")
        return FakeWs(state)
    monkeypatch.setattr(capture.obs_ws, "Obs", connect)
    monkeypatch.setattr(capture, "vrchat_running", lambda: state["vrchat"])
    monkeypatch.setattr(osc, "Listener", FakeListener)
    FakeListener.reply = [True]
    client = osc.Client()
    def send(a, *args):
        client.sent.append((a, args))
        state["log"].append(("osc", a, args))
    monkeypatch.setattr(client, "send", send)
    state["out"], state["write"] = str(tmp_path / "a.mp4"), True
    state["findings"] = [rc.Finding(rc.OK, "解像度: 3840×1080")]
    checked = state["checked"] = []

    def check(path):
        checked.append(path.is_file())
        return state["findings"]
    return state, capture.Session(client=client, sleep=lambda s: None, check=check)


def test_prepare_opens_obs_and_starts_dolly(env):
    state, s = env
    r = s.prepare()
    assert r.ok, r.lines
    assert state["launched"] == 1 and state["profile"] == obs.PROFILE
    addresses = [a for a, _ in s.osc.sent]
    assert addresses == ["/dolly/Play", "/usercamera/Mode", "/usercamera/Streaming", "/dolly/Import", "/dolly/Play"]
    sent = dict((a, args) for a, args in s.osc.sent)
    assert sent["/usercamera/Mode"] == (osc.MODE_STREAM,) and sent["/dolly/Play"] == (True,)
    points = json.loads(sent["/dolly/Import"][0])
    assert {p["PathIndex"] for p in points} == {0, 1}


def test_record_start_stop_repeats(env):
    state, s = env
    s.prepare()
    for _ in range(3):
        assert s.start().ok
        assert s.status().recording
        assert s.stop().name == "a.mp4"
        assert not s.status().recording
    assert s.stop() is None  # 止まっているときは何もしない


def test_finish_stops_everything(env):
    state, s = env
    s.prepare()
    s.start()
    s.osc.sent.clear()
    report, saved = s.finish()
    assert saved.name == "a.mp4" and not state["recording"] and not state["running"]
    assert [a for a, _ in s.osc.sent] == ["/dolly/Play", "/usercamera/Streaming", "/usercamera/Close"]
    assert report.ok, report.lines


def test_finish_retries_close_and_warns_when_camera_stays(env):
    """閉じた返事（/usercamera/Mode 0）が来なければ、Close の形を変えて送り直し、最後にモードをオフにして、人に知らせる。"""
    state, s = env
    s.prepare()
    s.osc.sent.clear()
    FakeListener.reply = None
    report, _ = s.finish()
    assert s.osc.sent == [("/dolly/Play", (False,)), ("/usercamera/Streaming", (False,)),
                          ("/usercamera/Close", (True,)), ("/usercamera/Close", (1,)), ("/usercamera/Close", ()),
                          ("/usercamera/Mode", (osc.MODE_OFF,))]
    assert not report.ok
    assert any("手で閉じて" in t for _, t in report.lines)


def test_finish_without_reply_port_says_unconfirmed(env, monkeypatch):
    state, s = env
    s.prepare()
    FakeListener.reply = None
    monkeypatch.setattr(FakeListener, "available", False)
    report, _ = s.finish()
    assert any(level == capture.WARN and "確かめられません" in t for level, t in report.lines)


def test_running_obs_without_websocket_asks_restart(env):
    state, s = env
    state["running"], state["ws_ok"] = True, False
    with pytest.raises(capture.ObsNeedsRestart):
        s.prepare()
    r = s.prepare(restart_obs=True)
    assert state["launched"] == 1 and r.ok


def test_vrchat_not_running_or_silent_is_warned(env):
    state, s = env
    state["vrchat"] = False
    r = s.prepare()
    assert not r.ok and s.osc.sent == [] and r.camera_ok is False
    state["vrchat"] = True
    FakeListener.reply = None
    r = s.prepare()
    assert any(level == capture.WARN and "OSC" in text for level, text in r.lines)
    assert r.camera_ok is False


def test_obs_missing(env, monkeypatch):
    monkeypatch.setattr(obs, "find_obs", lambda: None)
    with pytest.raises(capture.CaptureError, match="OBS Studio"):
        env[1].prepare()


def test_dolly_json_is_compact_bundled_path():
    text = capture.dolly_json()
    assert " " not in text and len(text.encode()) < 8000  # UDP 1 通に収まる
    got, bundled = json.loads(text), vrchat.load_paths(vrchat.source_dir() / vrchat.PATH_FILE)
    # 位置・向き・ズームは同梱のまま。長さだけ延ばす（約 7 秒で止まると Spout の映像が届かなくなる）
    assert [{k: v for k, v in p.items() if k != "Duration"} for p in got] ==         [{k: v for k, v in p.items() if k != "Duration"} for p in bundled]
    assert all(p["Duration"] >= 3 * 3600 for p in got)


def test_start_plays_dolly_before_recording(env):
    state, s = env
    s.prepare()
    state["log"].clear()
    r = s.start()
    assert r.ok, r.lines
    steps = [x for x in state["log"] if x[0] == "osc" or x[1] == "StartRecord"]
    assert steps == [("osc", "/dolly/Play", (False,)), ("osc", "/dolly/Play", (True,)), ("obs", "StartRecord")]


def test_start_warns_when_dolly_is_silent(env):
    state, s = env
    s.prepare()
    FakeListener.reply = None
    r = s.start()
    assert state["recording"] and not r.ok and r.camera_ok is False


def test_first_launch_blocked_by_windows_permission_then_retry(env, monkeypatch):
    state, s = env
    real_launch = obs.launch

    def blocked_launch(exe, cfg=None):  # 開いたが、許可の確認に答えるまでつながらない
        real_launch(exe, cfg)
        state["ws_ok"] = False
    monkeypatch.setattr(obs, "launch", blocked_launch)
    monkeypatch.setattr(obs, "enable_websocket", lambda cfg=None: True)
    with pytest.raises(capture.ObsNotReady, match="許可"):
        s.prepare()
    assert state["running"] and s.osc.sent == []
    state["ws_ok"] = True  # 人が「許可」を押した
    r = s.prepare()
    assert r.ok and state["launched"] == 1  # 開き直さずに続きから


def test_running_obs_waits_before_asking_restart(env, monkeypatch):
    state, s = env
    state["running"], state["ws_ok"] = True, False
    with pytest.raises(capture.ObsNeedsRestart, match="許可"):
        s.prepare()


@pytest.mark.parametrize("check, name", [(lambda: capture.vrchat_running(), "VRChat.exe"),
                                         (lambda: obs.is_running(), "obs64.exe")])
def test_running_checks_survive_non_utf8_tasklist_output(monkeypatch, check, name):
    """tasklist の日本語（cp932）を UTF-8 モードで読んでも、落ちずに「動いていない」と答える。"""
    import subprocess
    import sys
    import types

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0, raising=False)
    raw = "情報: 指定された条件に一致するタスクは実行されていません。\r\n".encode("cp932")

    def run(args, **kw):  # text=True の読み方を UTF-8 で再現する
        out = raw.decode("utf-8", kw.get("errors", "strict")) if kw.get("text") else raw
        return types.SimpleNamespace(stdout=out, returncode=1)

    monkeypatch.setattr(subprocess, "run", run)
    assert check() is False
    raw = f'"{name}","1234","Console","1","100 K"\r\n'.encode("cp932")
    assert check() is True


def test_prepare_ends_with_a_test_recording_and_removes_it(env):
    """準備の最後に数秒撮って映りを診断し、テストの録画は「最新の録画」に出ないよう消す。"""
    state, s = env
    r = s.prepare()
    assert r.ok and r.test_ok is True, r.lines
    reqs = state["requests"]
    assert reqs.index("StartRecord") < reqs.index("StopRecord")
    assert state["checked"] == [True] and not Path(state["out"]).exists()
    assert r.lines[-1] == (capture.OK, "テスト撮影: 見下ろし・横とも正しく映っています")
    assert not state["recording"]


def test_test_recording_problems_are_shown_with_how_to_fix(env):
    state, s = env
    state["findings"] = [rc.Finding(rc.OK, "解像度: 3840×1080"),
                         rc.Finding(rc.NG, "右（横）の映像が映っていません", "VRCSender2 を送っているか確かめてください。"),
                         rc.Finding(rc.WARN, "右（横）: スコア表示が読めません", "スコアボードを映してください。")]
    r = s.prepare()
    assert r.test_ok is False and not r.ok
    assert (capture.NG, "テスト撮影: 右（横）の映像が映っていません。VRCSender2 を送っているか確かめてください。") in r.lines
    assert (capture.WARN, "テスト撮影: 右（横）: スコア表示が読めません。スコアボードを映してください。") in r.lines
    assert not Path(state["out"]).exists()


def test_no_test_recording_when_camera_is_not_moving(env):
    state, s = env
    state["vrchat"] = False
    r = s.prepare()
    assert "StartRecord" not in state["requests"] and r.test_ok is None and state["checked"] == []


def test_test_recording_without_file_is_reported(env, monkeypatch):
    state, s = env
    monkeypatch.setattr(capture, "TEST_FILE_TIMEOUT", 0.0)
    state["write"] = False
    r = s.prepare()
    assert r.test_ok is False and any(level == capture.NG and "ファイル" in t for level, t in r.lines)


@pytest.fixture
def locked(monkeypatch):
    """Windows で OBS がファイルを掴んでいて消せない様子をまねる。locked["n"] 回だけ消すのに失敗する。"""
    lock = {"n": 0}
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if lock["n"] > 0:
            lock["n"] -= 1
            raise PermissionError("別のプロセスが使用中です")
        return real(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", unlink)
    return lock


def test_test_recording_is_removed_after_obs_lets_go(env, locked):
    """OBS がしばらくファイルを掴んでいても、待って消し直す。"""
    state, s = env
    locked["n"] = 5
    r = s.prepare()
    assert r.test_ok is True and not Path(state["out"]).exists()
    assert test_recordings.keys() == set()


def test_locked_test_recording_is_hidden_then_removed_later(env, locked, tmp_path):
    """準備のあいだに消せなかったテスト録画は「最新の録画」に出さず、撮影を終えるときに消す。"""
    state, s = env
    real = tmp_path / "2026-12-09 10-00-00.mp4"  # 本番の録画（テスト撮影より前）
    real.write_bytes(b"match")
    locked["n"] = 10 ** 6
    s.prepare()
    test = Path(state["out"])
    assert test.exists() and test_recordings.is_test(test)
    assert obs.latest_recording(tmp_path) == real  # テスト録画のほうが新しくても候補に出ない
    locked["n"] = 0
    s.finish()
    assert not test.exists() and real.exists()
    assert test_recordings.keys() == set()


def test_start_removes_leftover_test_recording_but_keeps_real_ones(env, locked, tmp_path):
    state, s = env
    locked["n"] = 10 ** 6
    s.prepare()
    locked["n"] = 0
    state["out"] = str(tmp_path / "match.mp4")
    s.start()
    assert not (tmp_path / "a.mp4").exists()
    out = s.stop()
    assert out.exists() and obs.latest_recording(tmp_path) == out


def test_prepare_upgrades_old_obs_profile_before_opening(env):
    """前の版で入れた「基本」モードの録画設定は、OBS を開く前に軽い設定へ入れ直す（ADR 0227）。"""
    state, s = env
    state["old_profile"] = True
    r = s.prepare()
    assert r.ok, r.lines
    assert any("VR に負担の少ない形" in str(line) for line in r.lines)
    assert state["launched"] == 1
