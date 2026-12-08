"""VRChat の OSC（ADR 0206）。"""
import socket
import struct

from aegis import osc


def test_encode_matches_osc_layout():
    assert osc.encode("/dolly/Play", True) == b"/dolly/Play\0,T\0\0"
    assert osc.encode("/usercamera/Close") == b"/usercamera/Close\0\0\0,\0\0\0"  # 値なし（ボタン）
    assert osc.encode("/usercamera/Mode", 2) == b"/usercamera/Mode\0\0\0\0,i\0\0" + struct.pack(">i", 2)
    msg = osc.encode("/dolly/Import", '[{"a":1}]')
    assert len(msg) % 4 == 0
    assert osc.decode(msg) == [("/dolly/Import", ['[{"a":1}]'])]


def test_decode_roundtrip_and_bundle():
    m1 = osc.encode("/dolly/Play", False)
    m2 = osc.encode("/usercamera/Zoom", 45.0)
    bundle = b"#bundle\0" + b"\0" * 8 + struct.pack(">i", len(m1)) + m1 + struct.pack(">i", len(m2)) + m2
    assert osc.decode(bundle) == [("/dolly/Play", [False]), ("/usercamera/Zoom", [45.0])]
    assert osc.decode(b"garbage") == []


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_client_sends_and_listener_hears():
    port = _free_port()
    with osc.Listener(port) as heard:
        assert heard.available
        c = osc.Client(port=port)
        c.send("/usercamera/Mode", 2)
        c.send("/dolly/Play", True)
        assert heard.wait_for("/dolly/Play", True, timeout=2) == [True]
        assert c.sent == [("/usercamera/Mode", (2,)), ("/dolly/Play", (True,))]
        assert heard.wait_for("/dolly/Play", timeout=0.2) is None


def test_listener_reports_busy_port():
    port = _free_port()
    with osc.Listener(port) as first, osc.Listener(port) as second:
        assert first.available and not second.available
        assert second.wait_for("/dolly/Play") is None
