"""録画係を動かし続ける入口（remote.service）: 合言葉の読み方と、Recorder を agent の形に合わせるところ。"""
from pathlib import Path

import pytest

from aegis import capture
from aegis.recorder import agent, recorder, relay_client, service
from aegis.remote import relay
from test_remote_agent import FakeClient, cmd
from test_remote_recorder import LOCATION, FakeGame, FakeSession, FakeTail, camera, invite


def test_合言葉は環境変数かファイルから読む(tmp_path):
    f = tmp_path / "token.txt"
    with pytest.raises(service.ServiceError, match="token.txt"):
        service.read_token({}, f)
    f.write_text("﻿  file-token \n", encoding="utf-8")  # メモ帳の BOM と前後の空白は落とす
    assert service.read_token({}, f) == "file-token"
    assert service.read_token({service.TOKEN_ENV: " env-token "}, f) == "env-token"


def test_中継の設定が無ければ始めない():
    from aegis.remote import firebase
    with pytest.raises(service.ServiceError, match="Firebase"):
        service.build("t", config=firebase.Config("", ""), rec=object())


def test_Driveの古い録画は_空いているあいだにときどき消す(tmp_path):
    from test_remote_agent import FakeRecorder
    client, t, calls = FakeClient(), [0.0], []
    a = agent.Agent(client, FakeRecorder(tmp_path), clock=lambda: t[0], inline=True,
                    housekeeping=lambda: calls.append(t[0]))
    a.step()
    a.step()
    t[0] += agent.HOUSEKEEPING_EVERY
    a.step()
    assert calls == [0.0, agent.HOUSEKEEPING_EVERY]
    client.current = "s1"  # 撮影のあいだは行わない
    client.polls = [relay_client.Poll("s1", 0, (cmd("prepare", inviter="x"),))]
    t[0] += agent.HOUSEKEEPING_EVERY
    a.step()
    assert len(calls) == 2


def make(tmp_path, events=()):
    log = []
    batches = [list(b) for b in events]
    session = FakeSession(log)
    rec = recorder.Recorder(session=session, game=FakeGame(log), camera=camera(log),
                            tail=lambda from_end=True: FakeTail(batches), sleep=lambda s: None,
                            now=lambda: invite().created_at, watchdog=False, world=LOCATION.split(":")[0],
                            status=lambda kind: log.append(f"status {kind}") or True)
    client = FakeClient()
    client.current = "s1"
    a = agent.Agent(client, service.RecorderForAgent(rec), agent.RecordingStore(tmp_path / "r.json"), inline=True)
    return a, client, rec, session, log


def step(a, client, name, **args):
    client.polls = [relay_client.Poll("s1", 0, (cmd(name, **args),))]
    a.step()


def test_本物のRecorderで準備から終了まで(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "ensure_ffmpeg", lambda: None)
    a, client, rec, session, log = make(tmp_path, events=[[invite()]])
    movie = tmp_path / "match.mkv"
    movie.write_bytes(b"x" * 10)
    session.stop = lambda: (log.append("session.stop"), movie)[1]

    step(a, client, "prepare", inviter="ばれー太郎")
    assert a.state == relay.READY and rec.state == recorder.READY
    said = [t for e in client.events for _, t in e["lines"]]
    assert "ばれー太郎 さんからの招待を待っています" in said  # 進み具合が 1 行ずつ返る
    assert "ばれー太郎 さんの招待を受けました（VRC Volleyball）" in said

    step(a, client, "start")
    step(a, client, "stop")
    assert client.uploaded == [("s1", "r1", "match.mkv")]
    step(a, client, "finish")
    assert client.states() == ["ready", "recording", "ready", "finished"]
    assert client.uploaded == [("s1", "r1", "match.mkv")]  # stop で上げた録画を、finish でもう一度は上げない
    assert rec.state == recorder.IDLE and log[-3:] == ["session.finish", "status active", "quit"]


def test_録画中に撮影終了すると_そのとき止めた録画を上げる(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "ensure_ffmpeg", lambda: None)
    a, client, rec, session, log = make(tmp_path, events=[[invite()]])
    movie = tmp_path / "last.mkv"
    movie.write_bytes(b"x" * 10)
    session.finish = lambda: (log.append("session.finish"), (capture.Report(), movie))[1]
    step(a, client, "prepare", inviter="ばれー太郎")
    step(a, client, "start")
    step(a, client, "finish")
    assert client.uploaded == [("s1", "r1", "last.mkv")]
    assert client.states()[-1] == "finished"


def test_招待が来なければ失敗として返し_空きに戻る(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "ensure_ffmpeg", lambda: None)
    a, client, rec, session, log = make(tmp_path)
    t = [0.0]
    rec.clock = lambda: t[0]
    rec.sleep = lambda s: t.__setitem__(0, t[0] + s)
    step(a, client, "prepare", inviter="ばれー太郎")
    assert client.states() == ["failed"]
    assert "10 分待っても、ばれー太郎 さんからの招待" in client.events[-1]["error"]
    assert a.session_id is None and rec.state == recorder.IDLE
