"""obs-websocket で録画を操作する（ADR 0206）。偽の OBS を立てて、つなぎ方と認証を確かめる。"""
import base64
import hashlib
import json
import socket
import struct
import threading

import pytest

from aegis import obs_ws


def _recv_frame(conn) -> tuple[int, bytes]:
    def take(n):
        b = b""
        while len(b) < n:
            chunk = conn.recv(n - len(b))
            if not chunk:
                raise ConnectionError
            b += chunk
        return b
    b0, b1 = take(2)
    n = b1 & 0x7F
    if n == 126:
        (n,) = struct.unpack(">H", take(2))
    elif n == 127:
        (n,) = struct.unpack(">Q", take(8))
    assert b1 & 0x80, "クライアントのフレームはマスクする"
    mask = take(4)
    return b0 & 0x0F, bytes(b ^ mask[i % 4] for i, b in enumerate(take(n)))


def _send_text(conn, text: str) -> None:
    p = text.encode()
    head = bytes([0x81]) + (bytes([len(p)]) if len(p) < 126 else bytes([126]) + struct.pack(">H", len(p)))
    conn.sendall(head + p)


class FakeObs:
    def __init__(self, password=None):
        self.password = password
        self.recording = False
        self.requests = []
        self.not_ready = 0  # この回数だけ「まだ準備中」（207）と断る
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen()
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        req = b""
        while b"\r\n\r\n" not in req:
            req += conn.recv(4096)
        key = [l.split(b": ")[1] for l in req.split(b"\r\n") if l.lower().startswith(b"sec-websocket-key")][0]
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).decode()
        conn.sendall(f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     f"Sec-WebSocket-Accept: {accept}\r\n\r\n".encode())
        hello = {"obsWebSocketVersion": "5.5.0", "rpcVersion": 1}
        if self.password:
            hello["authentication"] = {"salt": "s4lt", "challenge": "ch4ll"}
        _send_text(conn, json.dumps({"op": 0, "d": hello}))
        try:
            while True:
                op, payload = _recv_frame(conn)
                if op == 0x8:
                    conn.close()
                    return
                msg = json.loads(payload)
                if msg["op"] == 1:
                    if self.password and msg["d"].get("authentication") != obs_ws.auth_string(self.password, "s4lt", "ch4ll"):
                        conn.sendall(bytes([0x88, 2]) + struct.pack(">H", 4009))
                        conn.close()
                        return
                    _send_text(conn, json.dumps({"op": 2, "d": {"negotiatedRpcVersion": 1}}))
                elif msg["op"] == 6:
                    d = msg["d"]
                    self.requests.append(d["requestType"])
                    data, ok = {}, True
                    if self.not_ready:
                        self.not_ready -= 1
                        _send_text(conn, json.dumps({"op": 7, "d": {
                            "requestType": d["requestType"], "requestId": d["requestId"],
                            "requestStatus": {"result": False, "code": 207,
                                              "comment": "OBS is not ready to perform the request."}}}))
                        continue
                    if d["requestType"] == "StartRecord":
                        ok, self.recording = not self.recording, True
                    elif d["requestType"] == "StopRecord":
                        ok, self.recording = self.recording, False
                        data = {"outputPath": "C:/Videos/rec.mp4"}
                    elif d["requestType"] == "GetRecordStatus":
                        data = {"outputActive": self.recording, "outputDuration": 1234}
                    _send_text(conn, json.dumps({"op": 7, "d": {
                        "requestType": d["requestType"], "requestId": d["requestId"],
                        "requestStatus": {"result": ok, "code": 100 if ok else 501},
                        "responseData": data}}))
        except (ConnectionError, OSError):
            conn.close()

    def stop(self):
        self.srv.close()


@pytest.fixture
def fake():
    f = FakeObs(password="pw")
    yield f
    f.stop()


def test_auth_string_matches_protocol_example():
    # プロトコル文書の手順どおり: base64(sha256(base64(sha256(pw+salt)) + challenge))
    secret = base64.b64encode(hashlib.sha256(b"pwsalt").digest())
    want = base64.b64encode(hashlib.sha256(secret + b"chal").digest()).decode()
    assert obs_ws.auth_string("pw", "salt", "chal") == want


def test_start_and_stop_recording_repeatedly(fake):
    with obs_ws.Obs(fake.port, "pw") as o:
        for _ in range(3):
            o.request("StartRecord")
            assert o.request("GetRecordStatus")["outputActive"] is True
            assert o.request("StopRecord")["outputPath"] == "C:/Videos/rec.mp4"
    assert fake.requests.count("StartRecord") == 3


def test_refused_request_raises(fake):
    with obs_ws.Obs(fake.port, "pw") as o:
        with pytest.raises(obs_ws.WsError, match="StopRecord"):
            o.request("StopRecord")


def test_waits_while_obs_is_not_ready(fake):
    """起動した直後の OBS は「まだ準備中」と断る。少し待って送り直す。待っても駄目なら、そのまま伝える。"""
    fake.not_ready = 3
    waits = []
    with obs_ws.Obs(fake.port, "pw") as o:
        assert o.request("GetRecordStatus", sleep=waits.append)["outputActive"] is False
        assert waits == [obs_ws.READY_RETRY] * 3
        fake.not_ready = 100
        with pytest.raises(obs_ws.WsError, match="207"):
            o.request("GetRecordStatus", ready_timeout=1.0, sleep=lambda s: None)


def test_wrong_password(fake):
    with pytest.raises(obs_ws.WsError, match="パスワード"):
        obs_ws.Obs(fake.port, "nope")


def test_no_server():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    with pytest.raises(obs_ws.WsError, match="つながりません"):
        obs_ws.Obs(port, None, timeout=1)
