"""中継（Firebase Realtime Database）を、Firebase のエミュレーターに対して通しで確かめる（ADR 0243）。

データベースの決まり（services/recorder-firebase/database.rules.json）と、利用者の AEGIS・録画係・運営者の道具を
一緒に動かす。エミュレーターが無いと飛ばす。動かし方（services/recorder-firebase で）:

    npx firebase-tools emulators:exec --only database,auth --project demo-aegis \
        "cd ../../apps/studio && AEGIS_FIREBASE_EMULATOR_TEST=1 python -m pytest -q tests/test_relay_firebase.py"
"""
from __future__ import annotations

import json
import os
import time
import urllib.request

import pytest

from aegis.recorder import admin, relay_client
from aegis.remote import firebase, relay

pytestmark = pytest.mark.skipif(os.environ.get("AEGIS_FIREBASE_EMULATOR_TEST") != "1",
                                reason="Firebase のエミュレーターが要る")

NS = "demo-aegis-default-rtdb"
DB = "http://127.0.0.1:9000"
CFG = firebase.Config("demo-key", f"{DB}?ns={NS}", "http://127.0.0.1:9099")
ADMIN_CODE = "admin-code-0001"


def owner(method: str, path: str, body=None):
    """決まりを通さない書き込み（Firebase のコンソールで書くのと同じ）。"""
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"{DB}/{path}.json?ns={NS}", data=data, method=method,
                                 headers={"Authorization": "Bearer owner"})
    with urllib.request.urlopen(req, timeout=10) as res:
        return json.loads(res.read() or b"null")


@pytest.fixture
def world():
    owner("PUT", "", {})
    req = urllib.request.Request("http://127.0.0.1:9099/emulator/v1/projects/demo-aegis/accounts", method="DELETE")
    urllib.request.urlopen(req, timeout=10).close()
    _, admin_uid = admin.init(CFG, code=ADMIN_CODE)
    owner("PUT", f"admins/{admin_uid}", True)
    kw = dict(config=CFG, admin_code=ADMIN_CODE)
    users = {name: admin.add("user", name, f"user-code-{name}", **kw)[0] for name in ("alice", "bob")}
    recs = {name: admin.add("recorder", name, f"rec-token-{name}", **kw)[0] for name in ("pc2", "pc3")}
    return users, recs


def user(code: str) -> relay.UserClient:
    return relay.UserClient(code, CFG)


def recorder(code: str, **kw) -> relay_client.RecorderClient:
    kw.setdefault("stream", False)
    return relay_client.RecorderClient(code, CFG, **kw)


def test_頼んでから録画を受け取るまで(world, tmp_path):
    users, recs = world
    alice = user(users["alice"])
    assert alice.status().recorder == relay.OFFLINE

    pc2 = recorder(recs["pc2"])
    assert pc2.poll() == relay_client.Poll(None, 0, ())
    st = alice.status()
    assert (st.recorder, st.idle, st.online, st.session) == (relay.IDLE, 1, 1, None)

    v = alice.request_session("  はっきん ")
    assert v.state == relay.PREPARING and v.recorder_online
    sid = v.id
    p = pc2.poll()
    assert p.session_id == sid and [(c.command, c.args) for c in p.commands] == [("prepare", {"inviter": "はっきん"})]
    assert pc2.poll().commands == ()  # 受け取った指示は消える
    assert alice.status().recorder == relay.BUSY

    # 自分の撮影が続いているあいだは、もう 1 件は頼めず、続いている撮影を教わる
    with pytest.raises(relay.RelayError) as e:
        alice.request_session("はっきん")
    assert e.value.status == 409 and e.value.data["session_id"] == sid
    # ほかの人は、空いている台が無いので使用中
    bob = user(users["bob"])
    with pytest.raises(relay.RelayError, match="使用中") as e:
        bob.request_session("ぼぶ")
    assert e.value.status == 409

    pc2.event(sid, state=relay.READY, lines=[("ok", relay.INVITE_WAITING), ("ok", "準備ができました")])
    v = alice.session(sid)
    assert v.state == relay.READY and v.lines == (("ok", relay.INVITE_WAITING), ("ok", "準備ができました"))
    assert alice.status().session.id == sid

    alice.command(sid, "start")
    assert [c.command for c in pc2.poll().commands] == ["start"]
    pc2.event(sid, state=relay.RECORDING)

    class FakeDrive:
        def upload(self, path, progress=None):
            return "drive-file-id-0001"

    pc2.drive = FakeDrive()
    f = tmp_path / "rec.mp4"
    f.write_bytes(b"0123456789")
    rid = pc2.upload_start(sid, f)
    v = alice.session(sid, full=True)
    assert [(r.name, r.size, r.ready, r.file_id) for r in v.recordings] == [("rec.mp4", 10, False, "")]
    pc2.upload(sid, rid, f)
    v = alice.session(sid, full=True)
    assert [(r.ready, r.file_id, r.uploaded) for r in v.recordings] == [(True, "drive-file-id-0001", 10)]

    alice.command(sid, "finish")
    assert [c.command for c in pc2.poll().commands] == ["finish"]
    pc2.event(sid, state=relay.FINISHED, lines=[("ok", "片付けました")])
    assert pc2.poll().session_id is None
    st = alice.status()
    assert (st.recorder, st.session) == (relay.IDLE, None)
    assert alice.session(sid).state == relay.FINISHED
    with pytest.raises(relay.RelayError, match="終わって"):
        alice.command(sid, "start")


def test_空いている台へ振り分ける(world):
    users, recs = world
    pc2, pc3 = recorder(recs["pc2"]), recorder(recs["pc3"])
    pc2.poll(), pc3.poll()
    a = user(users["alice"]).request_session("あ")
    b = user(users["bob"]).request_session("べ")
    got = {pc.rid: [c.session_id for c in pc.poll().commands] for pc in (pc2, pc3)}
    assert sorted(sum(got.values(), [])) == sorted([a.id, b.id]) and all(len(v) == 1 for v in got.values())


def test_アバターを非表示にする指示が届く(world):
    users, recs = world
    pc2 = recorder(recs["pc2"])
    pc2.poll()
    sid = user(users["alice"]).request_session("あ", hide_avatars=True).id
    p = pc2.poll()
    assert p.session_id == sid and [c.args for c in p.commands] == [{"inviter": "あ", "avatars": "hide"}]


def test_決まりで守られていること(world):
    users, recs = world
    pc2 = recorder(recs["pc2"])
    pc2.poll()
    alice, bob = user(users["alice"]), user(users["bob"])
    sid = alice.request_session("あ").id

    # ほかの人の撮影は読めない・指示も置けない
    with pytest.raises(relay.RelayError) as e:
        bob.session(sid)
    assert e.value.status in (401, 403)
    with pytest.raises(firebase.FirebaseError):
        bob.db.put(f"commands/{pc2.rid}/{firebase.ordered_key('c')}",
                   {"session_id": sid, "command": "finish", "at": firebase.SERVER_TIME})
    # 持ち主でも、撮影の状態や進み具合は書けない（録画係だけ）
    for path, value in ((f"sessions/{sid}/state", "ready"), (f"sessions/{sid}/lines/x", {"level": "ok", "text": "x"})):
        with pytest.raises(firebase.FirebaseError):
            alice.db.put(path, value)
    # 使用中の台を横取りできない
    with pytest.raises(firebase.FirebaseError):
        bob.db.put(f"recorders/{pc2.rid}/session", "s_" + "0" * 24)
    # 名簿に無いアカウントは何も読めない
    stranger = firebase.Auth(CFG, "stranger-code-01")
    stranger.sign_up()
    with pytest.raises(relay.RelayError, match="使えません"):
        user("stranger-code-01").status()
    # 名簿は運営者だけが書ける
    with pytest.raises(firebase.FirebaseError):
        alice.db.put(f"members/{stranger.uid}", {"name": "x"})
    # 違う利用コード
    with pytest.raises(relay.RelayError, match="利用コードが違います"):
        user("wrong-code-0001").status()


def test_録画係が止まったら_持ち主が撮影を終えて台を空ける(world):
    users, recs = world
    pc2 = recorder(recs["pc2"])
    pc2.poll()
    alice = user(users["alice"])
    sid = alice.request_session("あ").id
    owner("PUT", f"recorders/{pc2.rid}/seen", int(time.time() * 1000) - relay.OFFLINE_AFTER_MS - 5000)
    with pytest.raises(relay.RelayError, match="連絡が取れません"):
        alice.command(sid, "start")
    v = alice.command(sid, "finish")
    assert v.state == relay.FINISHED and not v.recorder_online
    assert owner("GET", f"recorders/{pc2.rid}/session") is None

    # 録画係が起き直したら、残っていた撮影と指示を片付けて、空きとして戻る
    pc2b = recorder(recs["pc2"])
    assert pc2b.poll().session_id is None
    assert alice.status().recorder == relay.IDLE


def test_起き直した録画係は_前の撮影を失敗として閉じる(world):
    users, recs = world
    pc2 = recorder(recs["pc2"])
    pc2.poll()
    alice = user(users["alice"])
    sid = alice.request_session("あ").id
    again = recorder(recs["pc2"])
    p = again.poll()
    assert p == relay_client.Poll(None, 0, ())  # 準備の指示も消えている
    v = alice.session(sid, full=True)
    assert v.state == relay.FAILED and "起動し直した" in v.error


def test_録画係は利用者が見に来ているかを知る(world):
    users, recs = world
    t = [1000.0]
    pc2 = recorder(recs["pc2"], monotonic=lambda: t[0])
    pc2.poll()
    alice = user(users["alice"])
    sid = alice.request_session("あ").id
    assert pc2.poll().client_idle_ms < 5000
    owner("PUT", f"sessions/{sid}/client_seen", int(time.time() * 1000) - 600_000)
    t[0] += relay_client.SESSION_CHECK_EVERY
    p = pc2.poll()
    assert p.session_id == sid and p.client_idle_ms >= 590_000


def test_指示はつなぎっぱなしで届く(world):
    users, recs = world
    pc2 = recorder(recs["pc2"], stream=True)
    try:
        pc2.poll()
        sid = user(users["alice"]).request_session("あ").id
        for _ in range(50):
            p = pc2.poll()
            if p.commands:
                break
            time.sleep(0.1)
        assert [c.command for c in p.commands] == ["prepare"] and p.session_id == sid
    finally:
        pc2.close()


def test_3日より前の撮影は録画係が消す(world):
    users, recs = world
    pc2 = recorder(recs["pc2"])
    pc2.poll()
    alice = user(users["alice"])
    sid = alice.request_session("あ").id
    pc2.event(sid, state=relay.FINISHED)
    assert pc2.purge() == 0
    owner("PUT", f"sessions/{sid}/updated", int(time.time() * 1000) - relay.KEEP_MS - 1000)
    assert pc2.purge() == 1
    assert owner("GET", f"sessions/{sid}") is None

    # 消えた撮影への印（users/<uid>/active）が残っていても、利用コードのエラーにせず、また頼める
    assert owner("GET", f"users/{alice.uid}/active") == sid
    owner("DELETE", f"recorders/{pc2.rid}/session")  # 録画係は撮影を終えて台を空けている
    st = alice.status()
    assert (st.recorder, st.session) == (relay.IDLE, None)
    assert owner("GET", f"users/{alice.uid}/active") is None
    owner("PUT", f"users/{alice.uid}/active", sid)
    assert alice.request_session("あ").id != sid


def test_運営者の名簿(world):
    users, recs = world
    rows = admin.listing(config=CFG, admin_code=ADMIN_CODE)
    assert sorted(r["name"] for r in rows["user"].values()) == ["alice", "bob"]
    assert sorted(r["name"] for r in rows["recorder"].values()) == ["pc2", "pc3"]
    bob_uid = next(uid for uid, r in rows["user"].items() if r["name"] == "bob")
    admin.remove(bob_uid, config=CFG, admin_code=ADMIN_CODE)
    with pytest.raises(relay.RelayError, match="使えません"):
        user(users["bob"]).status()
    with pytest.raises(firebase.FirebaseError):  # 運営者でない人は名簿を読めない
        admin.listing(config=CFG, admin_code=users["alice"])
