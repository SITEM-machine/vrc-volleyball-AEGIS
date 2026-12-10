"""OBS を obs-websocket（OBS 28 以降に同梱、プロトコル v5）で操作する（ADR 0206）。

録画の開始・停止・状態だけを使う。WebSocket は標準ライブラリだけで話す（依存を増やさない）。
サーバーの有効化とパスワードは obs.enable_websocket() が OBS の設定に書く。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import struct
import time
import uuid

RPC_VERSION = 1
# 録画の開始・停止の結果だけ受け取り、ほかのイベントは購読しない
EVENT_SUBSCRIPTIONS = 0


NOT_READY = 207  # OBS がまだ準備中（起動した直後）
READY_TIMEOUT = 30.0
READY_RETRY = 0.5


class WsError(Exception):
    """つながらない・断られた。文面はそのまま人に見せる。"""


def auth_string(password: str, salt: str, challenge: str) -> str:
    """obs-websocket の認証文字列（プロトコル文書「Creating an authentication string」）。"""
    secret = base64.b64encode(hashlib.sha256((password + salt).encode()).digest()).decode()
    return base64.b64encode(hashlib.sha256((secret + challenge).encode()).digest()).decode()


# ------------------------------------------------------------------ WebSocket（RFC 6455）の最小限

def _frame(opcode: int, payload: bytes) -> bytes:
    """クライアントから送るフレーム（必ずマスクする）。"""
    head = bytes([0x80 | opcode])
    n = len(payload)
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 1 << 16:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    mask = os.urandom(4)
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))


class _Socket:
    def __init__(self, host: str, port: int, timeout: float):
        try:
            self.sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as e:
            raise WsError(f"OBS につながりません（{host}:{port}）。{e}") from e
        self.buf = b""
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((
            f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
            "Sec-WebSocket-Protocol: obswebsocket.json\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buf:
            self._fill()
        head, self.buf = self.buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            self.close()
            raise WsError("OBS が WebSocket の接続を受け付けませんでした。")

    def _fill(self) -> None:
        try:
            chunk = self.sock.recv(65536)
        except OSError as e:
            raise WsError(f"OBS からの返事がありません。{e}") from e
        if not chunk:
            raise WsError("OBS との接続が切れました。")
        self.buf += chunk

    def _take(self, n: int) -> bytes:
        while len(self.buf) < n:
            self._fill()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text: str) -> None:
        try:
            self.sock.sendall(_frame(0x1, text.encode("utf-8")))
        except OSError as e:
            raise WsError(f"OBS に送れませんでした。{e}") from e

    def recv_text(self) -> str:
        data = b""
        while True:
            b0, b1 = self._take(2)
            opcode, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                (n,) = struct.unpack(">H", self._take(2))
            elif n == 127:
                (n,) = struct.unpack(">Q", self._take(8))
            mask = self._take(4) if b1 & 0x80 else None
            payload = self._take(n)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else 0
                reason = payload[2:].decode("utf-8", "replace")
                raise WsError(f"OBS が接続を閉じました（{code} {reason}）。")
            if opcode == 0x9:  # ping には pong で返す
                self.sock.sendall(_frame(0xA, payload))
                continue
            if opcode in (0x1, 0x0):
                data += payload
                if b0 & 0x80:
                    return data.decode("utf-8")

    def close(self) -> None:
        try:
            self.sock.sendall(_frame(0x8, struct.pack(">H", 1000)))
        except OSError:
            pass
        self.sock.close()


# ------------------------------------------------------------------ obs-websocket

class Obs:
    """obs-websocket の 1 接続。with で使う。"""

    def __init__(self, port: int = 4455, password: str | None = None, host: str = "127.0.0.1", timeout: float = 5.0):
        self.ws = _Socket(host, port, timeout)
        try:
            hello = json.loads(self.ws.recv_text())
            if hello.get("op") != 0:
                raise WsError("OBS の WebSocket から思っていない返事が来ました。")
            identify = {"rpcVersion": RPC_VERSION, "eventSubscriptions": EVENT_SUBSCRIPTIONS}
            auth = hello["d"].get("authentication")
            if auth:
                if not password:
                    raise WsError("OBS の WebSocket にパスワードが掛かっています。")
                identify["authentication"] = auth_string(password, auth["salt"], auth["challenge"])
            self.ws.send_text(json.dumps({"op": 1, "d": identify}))
            msg = self._next(2)
            self.negotiated = msg["d"].get("negotiatedRpcVersion")
        except WsError as e:
            self.ws.close()
            if "4009" in str(e):
                raise WsError("OBS の WebSocket のパスワードが合いません。") from e
            raise
        except (ValueError, KeyError) as e:
            self.ws.close()
            raise WsError(f"OBS の WebSocket の返事を読めませんでした。{e}") from e

    def _next(self, op: int, request_id: str | None = None) -> dict:
        while True:
            msg = json.loads(self.ws.recv_text())
            if msg.get("op") == op and (request_id is None or msg["d"].get("requestId") == request_id):
                return msg

    def request(self, kind: str, data: dict | None = None, *, ready_timeout: float = READY_TIMEOUT,
                sleep=time.sleep) -> dict:
        """リクエストを 1 つ送り、成功なら responseData（無ければ {}）を返す。

        OBS は起動した直後、つながっても中の準備が済むまで「まだ準備中」（207）と断る。そのあいだは少し待って
        送り直す（起動してすぐ録画の準備に入る録画サーバーで起きた）。
        """
        waited = 0.0
        while True:
            rid = uuid.uuid4().hex
            d = {"requestType": kind, "requestId": rid}
            if data:
                d["requestData"] = data
            self.ws.send_text(json.dumps({"op": 6, "d": d}))
            res = self._next(7, rid)["d"]
            status = res.get("requestStatus", {})
            if status.get("result"):
                return res.get("responseData") or {}
            if status.get("code") == NOT_READY and waited < ready_timeout:
                sleep(READY_RETRY)
                waited += READY_RETRY
                continue
            raise WsError(f"OBS が「{kind}」を断りました（{status.get('code')} {status.get('comment', '')}）。")

    def close(self) -> None:
        self.ws.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
