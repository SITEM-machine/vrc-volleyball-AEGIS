"""録画係（remote.agent）と、中継とのやり取り（remote.relay）。実機も中継も使わない。"""
from __future__ import annotations

import io
import json
import urllib.error
from pathlib import Path

import pytest

from aegis import capture
from aegis.recorder import agent, relay_client
from aegis.remote import relay


class FakeClient:
    """RecorderClient の代わり。poll の返事を順に返し、返された進み具合を覚える。"""

    def __init__(self):
        self.polls: list = []
        self.events: list[dict] = []
        self.started: list[tuple[str, str]] = []
        self.uploaded: list[tuple[str, str, str]] = []
        self.fail_poll = False

    def poll(self):
        if self.fail_poll:
            raise relay.RelayError("届かない")
        return self.polls.pop(0) if self.polls else relay_client.Poll(self.current, 0)

    current: str | None = None

    def event(self, session_id, *, state=None, lines=(), error=None):
        self.events.append({"sid": session_id, "state": state, "lines": list(lines), "error": error})

    def upload_start(self, session_id, path):
        self.started.append((session_id, path.name))
        return f"r{len(self.started)}"

    def upload(self, session_id, recording_id, path, **_):
        self.uploaded.append((session_id, recording_id, path.name))

    def states(self):
        return [e["state"] for e in self.events if e["state"]]


class FakeRecorder:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.calls: list[str] = []
        self.prepare_report = capture.Report(lines=[(capture.OK, "準備ができました")], camera_ok=True, test_ok=True)
        self.prepare_error: Exception | None = None
        self.n = 0

    def _file(self) -> Path:
        self.n += 1
        p = self.tmp / f"rec{self.n}.mp4"
        p.write_bytes(b"x" * 10)
        return p

    def prepare(self, inviter, progress):
        self.calls.append(f"prepare:{inviter}")
        progress(capture.OK, "招待を受け取りました")
        if self.prepare_error:
            raise self.prepare_error
        return self.prepare_report

    def start(self):
        self.calls.append("start")
        return capture.Report(lines=[(capture.OK, "録画を始めました")])

    def stop(self):
        self.calls.append("stop")
        return self._file()

    def finish(self):
        self.calls.append("finish")
        return capture.Report(lines=[(capture.OK, "片付けました")]), None

    def cancel(self):
        self.calls.append("cancel")


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def cmd(name, sid="s1", **args):
    return relay_client.Command(seq=1, session_id=sid, command=name, args=args)


@pytest.fixture
def rig(tmp_path):
    client, rec, clock = FakeClient(), FakeRecorder(tmp_path), Clock()
    store = agent.RecordingStore(tmp_path / "recordings.json", now=lambda: clock.t)
    a = agent.Agent(client, rec, store, clock=clock, inline=True)
    return a, client, rec, clock, store


def test_通しで準備から終了まで進み録画を上げる(rig):
    a, client, rec, _, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="はっきん"),))]
    assert a.step() == agent.POLL_ACTIVE
    assert rec.calls == ["prepare:はっきん"]
    assert client.events[0]["lines"] == [(capture.OK, "招待を受け取りました")]
    assert a.state == relay.READY

    for name in ("start", "stop", "start", "stop", "finish"):
        client.polls = [relay_client.Poll("s1", 0, (cmd(name),))]
        a.step()
    assert rec.calls == ["prepare:はっきん", "start", "stop", "start", "stop", "finish"]
    assert client.states() == ["ready", "recording", "ready", "recording", "ready", "finished"]
    assert client.uploaded == [("s1", "r1", "rec1.mp4"), ("s1", "r2", "rec2.mp4")]
    assert a.session_id is None and a.state is None
    client.current = None
    assert a.step() == agent.POLL_IDLE


@pytest.mark.parametrize("broken", ["error", "camera", "test"])
def test_準備できなければ片付けて空きに戻る(rig, broken):
    a, client, rec, _, _ = rig
    if broken == "error":
        rec.prepare_error = capture.CaptureError("招待が届きませんでした。")
    elif broken == "camera":
        rec.prepare_report = capture.Report(lines=[(capture.WARN, "VRChat から返事がありませんでした")], camera_ok=False)
    else:
        rec.prepare_report = capture.Report(lines=[(capture.NG, "横の映像が映っていません")], camera_ok=True, test_ok=False)
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),))]
    a.step()
    assert rec.calls == ["prepare:x", "finish"]
    assert client.states() == ["failed"]
    assert client.events[-1]["error"]
    assert a.session_id is None


def test_準備完了のまま30分録画が始まらなければ自分で終える(rig):
    a, client, rec, clock, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),))]
    a.step()
    clock.t += agent.READY_IDLE_LIMIT - 1
    a.step()
    assert "finish" not in rec.calls
    clock.t += 2
    a.step()
    assert rec.calls[-1] == "finish"
    assert client.states()[-1] == "finished"
    assert "30 分" in client.events[-1]["lines"][0][1]


def test_録画中は30分の時間切れにしない_止めたら数え直す(rig):
    a, client, rec, clock, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"), cmd("start")))]
    a.step()
    clock.t += agent.READY_IDLE_LIMIT * 3
    a.step()
    assert a.state == relay.RECORDING
    client.polls = [relay_client.Poll("s1", 0, (cmd("stop"),))]
    a.step()
    clock.t += agent.READY_IDLE_LIMIT - 1
    a.step()
    assert a.state == relay.READY


def test_利用者が見に来なくなったら終える_録画中は長く待つ(rig):
    a, client, rec, _, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"), cmd("start"))),
                    relay_client.Poll("s1", agent.CLIENT_GONE_READY_MS + 1)]
    a.step()
    a.step()
    assert a.state == relay.RECORDING
    client.polls = [relay_client.Poll("s1", agent.CLIENT_GONE_RECORDING_MS + 1)]
    a.step()
    assert rec.calls[-1] == "finish" and a.session_id is None


def test_中継で撮影が閉じられていたら黙って片付ける(rig):
    a, client, rec, _, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),)), relay_client.Poll(None, 0)]
    a.step()
    n = len(client.events)
    a.step()
    assert rec.calls[-1] == "finish"
    assert len(client.events) == n  # 閉じられた撮影には、もう何も返さない
    assert a.session_id is None


def test_撮影中の別の準備と_別の撮影への指示は受けない(rig):
    a, client, rec, _, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),)),
                    relay_client.Poll("s1", 0, (cmd("prepare", sid="s2", inviter="y"), cmd("start", sid="s2")))]
    a.step()
    a.step()
    assert rec.calls == ["prepare:x"]


def test_中継に届かないまま時間が過ぎたら終える(rig):
    a, client, rec, clock, _ = rig
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),))]
    a.step()
    client.fail_poll = True
    a.step()
    clock.t += agent.RELAY_LOST_LIMIT + 1
    a.step()
    assert rec.calls[-1] == "finish"


def test_3日過ぎた録画だけを消す(tmp_path):
    clock = Clock()
    store = agent.RecordingStore(tmp_path / "r.json", now=lambda: clock.t)
    old, replaced, other = tmp_path / "old.mp4", tmp_path / "replaced.mp4", tmp_path / "other.mp4"
    for p in (old, replaced, other):
        p.write_bytes(b"12345")
    store.add(old)
    store.add(replaced)
    replaced.write_bytes(b"another recording took this name")
    clock.t += agent.KEEP_SECONDS - 1
    assert store.purge() == 0
    clock.t += 2
    assert store.purge() == 1
    assert not old.exists() and replaced.exists() and other.exists()


# ---------------------------------------------------------------- relay（HTTP の形）

class FakeHttp:
    """urlopen の代わり。道ごとの返事を決め、来た要求を覚える。"""

    def __init__(self):
        self.requests: list = []
        self.routes: dict = {}

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        key = (req.get_method(), req.full_url.replace("https://relay.example", ""))
        out = self.routes[key]
        if callable(out):
            out = out(req)
        if isinstance(out, Exception):
            raise out
        status, body = out
        res = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
        res.status = status
        res.__enter__ = lambda *a: res
        res.__exit__ = lambda *a: None
        return res


def http_error(code, data):
    return urllib.error.HTTPError("https://relay.example", code, "x", {}, io.BytesIO(json.dumps(data).encode()))


VIEW = {"id": "s_1", "state": "ready", "rev": 3, "lines": [{"level": "ok", "text": "準備ができました"}],
        "recordings": [{"id": "r_1", "name": "a.mp4", "size": 6, "ready": True, "uploaded": 6}]}


def test_利用者の頼みと断られ方():
    http = FakeHttp()
    c = relay.UserClient("code-1234", "https://relay.example", http)
    http.routes[("GET", "/status")] = (200, {"recorder": "idle", "session": None})
    assert c.status() == relay.ServerStatus(relay.IDLE, None)
    assert http.requests[0].get_header("Authorization") == "Bearer code-1234"
    assert http.requests[0].get_header("User-agent").startswith("AEGIS/")

    http.routes[("POST", "/sessions")] = (201, VIEW)
    v = c.request_session("はっきん")
    assert json.loads(http.requests[-1].data) == {"vrchat_name": "はっきん"}
    assert v.state == relay.READY and v.lines == (("ok", "準備ができました"),) and v.recordings[0].ready

    http.routes[("POST", "/sessions")] = http_error(409, {"error": "録画サーバーはいま使用中です", "session_id": "s_1"})
    with pytest.raises(relay.RelayError) as e:
        c.request_session("はっきん")
    assert e.value.status == 409 and e.value.data["session_id"] == "s_1" and "使用中" in str(e.value)

    http.routes[("GET", "/status")] = http_error(401, {"error": "利用コードが違います"})
    with pytest.raises(relay.RelayError, match="利用コード"):
        c.status()
    with pytest.raises(relay.RelayError, match="安全ではありません"):
        relay.UserClient("code-1234", "http://relay.example")


def test_録画係は録画をDriveへ上げて_場所を中継に知らせる(tmp_path):
    http = FakeHttp()

    class FakeDrive:
        def upload(self, path, progress=None):
            progress(4, 10)
            progress(10, 10)
            return "drive-file-id-0001"

    t = [0.0]

    def clock():
        t[0] += relay_client.PROGRESS_EVERY  # 呼ぶたびに間隔ぶん進む
        return t[0]

    c = relay_client.RecorderClient("token", "https://relay.example", http, drive=FakeDrive())
    f = tmp_path / "rec.mp4"
    f.write_bytes(b"0123456789")
    http.routes[("POST", "/recorder/recordings")] = (201, {"recording_id": "r_9"})
    rid = c.upload_start("s_1", f)
    assert json.loads(http.requests[-1].data) == {"session_id": "s_1", "name": "rec.mp4", "size": 10}

    http.routes[("POST", "/recorder/recordings/s_1/r_9")] = (200, {"ok": True})
    assert c.upload("s_1", rid, f, clock=clock) == "drive-file-id-0001"
    assert [json.loads(r.data) for r in http.requests[1:]] == [{"uploaded": 4}, {"file_id": "drive-file-id-0001"}]

    with pytest.raises(relay.RelayError, match="Google Drive"):
        relay_client.RecorderClient("token", "https://relay.example", http).upload("s_1", rid, f)


def test_録画係の聞きに行く返事():
    http = FakeHttp()
    c = relay_client.RecorderClient("token", "https://relay.example", http)
    http.routes[("POST", "/recorder/poll")] = (200, {"session": "s_1", "client_idle_ms": 1200, "commands": [
        {"seq": 4, "session_id": "s_1", "command": "prepare", "args": {"inviter": "はっきん"}}]})
    p = c.poll()
    assert p == relay_client.Poll("s_1", 1200, (relay_client.Command(4, "s_1", "prepare", {"inviter": "はっきん"}),))
    http.routes[("POST", "/recorder/events")] = (200, {"ok": True})
    c.event("s_1", state=relay.READY, lines=[("ok", "準備ができました")])
    assert json.loads(http.requests[-1].data) == {"session_id": "s_1", "state": "ready",
                                                   "lines": [{"level": "ok", "text": "準備ができました"}]}


def test_準備の途中で撮影終了が来たら_待ちを止めて終了として返す(tmp_path):
    """別スレッドで準備が進んでいるあいだに finish が来る。招待待ちを止め、失敗ではなく終了で返す。"""
    import threading

    client, rec = FakeClient(), FakeRecorder(tmp_path)
    waiting, stopped = threading.Event(), threading.Event()

    def prepare(inviter, progress):
        rec.calls.append(f"prepare:{inviter}")
        waiting.set()
        assert stopped.wait(5)
        raise capture.CaptureError("準備を止めました。")

    def cancel():
        rec.calls.append("cancel")
        stopped.set()

    rec.prepare, rec.cancel = prepare, cancel
    a = agent.Agent(client, rec)
    client.current = "s1"
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),))]
    a.step()
    worker = threading.Thread(target=lambda: a._do(a._jobs.get(timeout=5)))
    worker.start()
    assert waiting.wait(5) and a.state == relay.PREPARING
    client.polls = [relay_client.Poll("s1", 0, (cmd("finish"),))]
    a.step()
    worker.join(5)
    assert rec.calls == ["prepare:x", "cancel", "finish"]
    assert client.states() == ["finished"] and client.events[-1]["error"] is None
    assert a.session_id is None
    a._do(a._jobs.get(timeout=1))  # 待ち行列に残った finish は、撮影が終わっているので何もしない
    assert rec.calls == ["prepare:x", "cancel", "finish"]


def test_録画を止めた直後は_ファイルの大きさが落ち着くまで待ってから知らせる(tmp_path, monkeypatch):
    """OBS は止めた合図のあとも少し書き続ける。途中の大きさを中継に知らせると、受け取る側と合わなくなる。"""
    import threading

    client, rec = FakeClient(), FakeRecorder(tmp_path)
    sizes = []
    client.upload_start = lambda sid, path: sizes.append(path.stat().st_size) or "r1"
    monkeypatch.setattr(agent, "SETTLE_STABLE", 0.3)
    a = agent.Agent(client, rec)
    f = tmp_path / "rec.mp4"
    f.write_bytes(b"x" * 10)

    def keep_writing():
        for _ in range(3):
            threading.Event().wait(0.1)
            with f.open("ab") as out:
                out.write(b"y" * 10)

    t = threading.Thread(target=keep_writing)
    t.start()
    a._send_out("s1", f)
    t.join()
    assert sizes == [40]
