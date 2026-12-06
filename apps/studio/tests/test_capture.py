"""撮影をアプリから一括で操作する（ADR 0206）。OBS と VRChat は偽物に置き換える。"""
import json

import pytest

from aegis import capture, obs, osc, vrchat


class FakeWs:
    def __init__(self, state):
        self.state = state

    def request(self, kind, data=None):
        s = self.state
        s["requests"].append(kind)
        if kind == "GetRecordStatus":
            return {"outputActive": s["recording"], "outputDuration": 5000}
        if kind == "StartRecord":
            s["recording"] = True
        if kind == "StopRecord":
            s["recording"] = False
            return {"outputPath": "C:/Videos/a.mp4"}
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
    state = {"running": False, "recording": False, "profile": "Untitled", "requests": [], "vrchat": True,
             "launched": 0, "ws_ok": True}
    monkeypatch.setattr(obs, "find_obs", lambda: tmp_path / "obs64.exe")
    monkeypatch.setattr(obs, "is_installed", lambda cfg=None: True)
    monkeypatch.setattr(obs, "is_running", lambda: state["running"])
    monkeypatch.setattr(obs, "enable_websocket", lambda cfg=None: state.__setitem__("ws_ok", True))

    def launch(exe, cfg=None):
        state["running"] = True
        state["launched"] += 1
    monkeypatch.setattr(obs, "launch", launch)

    def close():
        state["running"] = False
        return True
    monkeypatch.setattr(obs, "close", close)
    monkeypatch.setattr(obs, "websocket", lambda cfg=None: obs.Websocket(True, 4455, "pw"))

    def connect(port, password, timeout=5.0):
        if not (state["running"] and state["ws_ok"]):
            raise capture.obs_ws.WsError("つながりません")
        return FakeWs(state)
    monkeypatch.setattr(capture.obs_ws, "Obs", connect)
    monkeypatch.setattr(capture, "vrchat_running", lambda: state["vrchat"])
    monkeypatch.setattr(osc, "Listener", FakeListener)
    FakeListener.reply = [True]
    client = osc.Client()
    monkeypatch.setattr(client, "send", lambda a, *args: client.sent.append((a, args)))
    return state, capture.Session(client=client, sleep=lambda s: None)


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
        s.start()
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
    assert [a for a, _ in s.osc.sent] == ["/dolly/Play", "/usercamera/Streaming", "/usercamera/Mode", "/usercamera/Close"]
    assert report.ok, report.lines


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
    assert not r.ok and s.osc.sent == []
    state["vrchat"] = True
    FakeListener.reply = None
    r = s.prepare()
    assert any(level == capture.WARN and "OSC" in text for level, text in r.lines)


def test_obs_missing(env, monkeypatch):
    monkeypatch.setattr(obs, "find_obs", lambda: None)
    with pytest.raises(capture.CaptureError, match="OBS Studio"):
        env[1].prepare()


def test_dolly_json_is_compact_bundled_path():
    text = capture.dolly_json()
    assert " " not in text and len(text.encode()) < 8000  # UDP 1 通に収まる
    assert json.loads(text) == vrchat.load_paths(vrchat.source_dir() / vrchat.PATH_FILE)
