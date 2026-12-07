"""VRChat の OSC で、カメラとカメラドリーを動かす（ADR 0206）。

VRChat は 127.0.0.1:9000 で OSC を受け、状態の変化を 127.0.0.1:9001 へ送り返す。
使うのは VRChat が公開しているアドレスだけ。

- /usercamera/Mode <int>       0=閉じる 1=写真 2=ストリーム …（カメラが開いていないと効かない）
- /usercamera/Streaming <bool> Spout ストリーム
- /usercamera/Close            カメラを閉じる
- /dolly/Import <str>          カメラドリーのパス（json の中身）を読み込む。再生中は効かない
- /dolly/Play <bool>           ドリーの再生・停止。VRChat は /dolly/Play <bool> を返す

OSC には「届いたか」の返事が無いので、9001 で VRChat の返す値を聞いて確かめる。
9001 を他のアプリが使っているときは聞けないので、確かめずに進む。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass, field

HOST = "127.0.0.1"
SEND_PORT = 9000
RECEIVE_PORT = 9001

MODE_OFF = 0
MODE_STREAM = 2


# ------------------------------------------------------------------ 符号化

def _pad(b: bytes) -> bytes:
    """OSC の文字列は NUL で終え、4 バイト境界まで NUL で埋める。"""
    b += b"\0"
    return b + b"\0" * (-len(b) % 4)


def encode(address: str, *args) -> bytes:
    """OSC メッセージ 1 つ。bool は T/F、int は i、float は f、str は s。"""
    tags, data = ",", b""
    for a in args:
        if isinstance(a, bool):
            tags += "T" if a else "F"
        elif isinstance(a, int):
            tags += "i"
            data += struct.pack(">i", a)
        elif isinstance(a, float):
            tags += "f"
            data += struct.pack(">f", a)
        elif isinstance(a, str):
            tags += "s"
            data += _pad(a.encode("utf-8"))
        else:
            raise TypeError(f"OSC で送れない値です: {a!r}")
    return _pad(address.encode("utf-8")) + _pad(tags.encode("ascii")) + data


def _read_str(b: bytes, i: int) -> tuple[str, int]:
    end = b.index(b"\0", i)
    s = b[i:end].decode("utf-8", "replace")
    return s, end + 1 + (-(end + 1) % 4)


def decode(packet: bytes) -> list[tuple[str, list]]:
    """受け取った OSC（バンドルも）を (アドレス, 値の並び) にする。読めないものは捨てる。"""
    try:
        if packet.startswith(b"#bundle\0"):
            out, i = [], 16
            while i + 4 <= len(packet):
                (n,) = struct.unpack(">i", packet[i:i + 4])
                out += decode(packet[i + 4:i + 4 + n])
                i += 4 + n
            return out
        address, i = _read_str(packet, 0)
        tags, i = _read_str(packet, i)
        args: list = []
        for t in tags.lstrip(","):
            if t == "i":
                args.append(struct.unpack(">i", packet[i:i + 4])[0])
                i += 4
            elif t == "f":
                args.append(struct.unpack(">f", packet[i:i + 4])[0])
                i += 4
            elif t == "s":
                s, i = _read_str(packet, i)
                args.append(s)
            elif t in "TF":
                args.append(t == "T")
            else:
                return []
        return [(address, args)]
    except (ValueError, struct.error):
        return []


# ------------------------------------------------------------------ 送受信

class Listener:
    """VRChat が 9001 へ返す値を聞く。ポートが使われていれば available=False。"""

    def __init__(self, port: int = RECEIVE_PORT):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.sock.bind((HOST, port))
            self.available = True
        except OSError:
            self.sock.close()
            self.available = False

    def wait_for(self, address: str, value=None, timeout: float = 2.0) -> list | None:
        """address が（value を指定したらその値で）届くまで待つ。届かなければ None。"""
        if not self.available:
            return None
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                packet = self.sock.recv(65535)
            except (socket.timeout, OSError):
                return None
            for a, args in decode(packet):
                if a == address and (value is None or (args and args[0] == value)):
                    return args
        return None

    def close(self) -> None:
        if self.available:
            self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@dataclass
class Client:
    """VRChat へ送る。sent は送った順の記録（テストとログ用）。"""
    host: str = HOST
    port: int = SEND_PORT
    sent: list = field(default_factory=list)

    def send(self, address: str, *args) -> None:
        packet = encode(address, *args)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(packet, (self.host, self.port))
        self.sent.append((address, args))
