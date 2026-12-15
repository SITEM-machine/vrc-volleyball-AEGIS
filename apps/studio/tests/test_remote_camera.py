"""録画係: VRChat のカメラを画面の操作で開く。窓の操作と 9001 の返事は偽物に置き換える。"""
import pytest

from aegis import osc
from aegis.capture import OK
from aegis.recorder import camera_open, vrc_input
from aegis.recorder.camera_open import LAYOUT, MULTIPLE, NONE

SAMPLES = {MULTIPLE: vrc_input.load_sample(MULTIPLE), NONE: vrc_input.load_sample(NONE)}


def test_samples_are_the_streaming_box():
    w, h = LAYOUT.streaming_box[2:]
    assert all(len(s) == w * h * 4 for s in SAMPLES.values())
    assert vrc_input.diff(SAMPLES[MULTIPLE], SAMPLES[NONE]) > camera_open.MATCH_LIMIT / 4
    assert vrc_input.closest(SAMPLES[NONE], SAMPLES) == (NONE, 0.0)


def test_diff_and_png():
    assert vrc_input.diff(b"\x00\x10", b"\x00\x00") == 8.0
    assert vrc_input.diff(b"\x00", b"\x00\x00") == float("inf")
    data = vrc_input.png(2, 1, bytes([0, 0, 255, 255, 255, 0, 0, 255]))
    assert data.startswith(b"\x89PNG\r\n\x1a\n") and b"IHDR" in data and data.endswith(b"IEND\xaeB`\x82")


class FakeUi:
    """VRChat の窓の偽物。ストリームカメラを押すと開いた知らせを出し、ストリーミングの右矢印で値が変わる。"""

    def __init__(self, heard, opens=(True,), streaming=NONE, toggles=True, size=(1280, 720), front=True):
        self.heard = heard
        self.opens = list(opens)
        self.streaming = streaming
        self.toggles = toggles
        self.size = size
        self.front = front
        self.actions = []
        self.shots = []

    def wait_window(self):
        return 1234

    def client_rect(self, hwnd):
        return (0, 0, *self.size)

    def load_sample(self, name):
        return SAMPLES[name]

    def bring_to_front(self, hwnd):
        self.actions.append("front")
        return self.front

    def press(self, name):
        self.actions.append(name)

    def click(self, hwnd, x, y):
        where = {v: k for k, v in vars(LAYOUT).items() if isinstance(v, tuple) and len(v) == 2}[(x, y)]
        self.actions.append(where)
        if where == "stream_camera" and (self.opens.pop(0) if self.opens else True):
            self.heard.replies.append(("/usercamera/Mode", osc.MODE_STREAM))
        if where == "streaming_right" and self.toggles:
            self.streaming = MULTIPLE if self.streaming == NONE else NONE

    def grab(self, hwnd, x, y, w, h):
        assert (x, y, w, h) == LAYOUT.streaming_box
        return SAMPLES[self.streaming] if self.streaming in SAMPLES else bytes(w * h * 4)

    def screenshot(self, hwnd, path):
        self.shots.append(path.name)
        return path


class FakeListener:
    def __init__(self, available=True):
        self.available = available
        self.replies = []

    def wait_for(self, address, value=None, timeout=2.0):
        for i, (a, v) in enumerate(self.replies):
            if a == address and (value is None or v == value):
                del self.replies[i]
                return [v]
        return None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass


class FakeClient:
    def __init__(self, heard):
        self.heard = heard
        self.sent = []

    def send(self, address, *args):
        self.sent.append((address, args))
        if address == "/usercamera/Close":
            self.heard.replies.append(("/usercamera/Mode", osc.MODE_OFF))


def run(ui, heard, tmp_path, client=None, **kw):
    return camera_open.open_camera(ui=ui, client=client or FakeClient(heard), listener=lambda: heard,
                                   sleep=lambda s: None, shots=tmp_path, **kw)


def test_opens_camera_sets_anchor_and_multiple_streaming(tmp_path):
    heard = FakeListener()
    ui = FakeUi(heard)
    report = run(ui, heard, tmp_path)
    assert ui.actions == ["front", "esc", "camera_tab", "stream_camera", "anchor", "anchor_world", "next_page",
                          "dolly", "streaming_right"]
    assert report.camera_ok is True and report.ok
    assert report.lines == [(OK, "VRChat のカメラ（ストリーム）を開きました（1 回目）"),
                            (OK, "カメラのアンカーをワールドにしました"),
                            (OK, "ドリーのストリーミングを「複数」にしました")]


def test_multiple_already_set_is_left_alone(tmp_path):
    heard = FakeListener()
    ui = FakeUi(heard, streaming=MULTIPLE)
    report = run(ui, heard, tmp_path)
    assert "streaming_right" not in ui.actions
    assert report.lines[-1] == (OK, "ドリーのストリーミングは「複数」になっていました")


def test_retries_when_camera_does_not_open(tmp_path):
    heard = FakeListener()
    ui = FakeUi(heard, opens=(False, True))
    report = run(ui, heard, tmp_path)
    assert report.lines[0] == (OK, "VRChat のカメラ（ストリーム）を開きました（2 回目）")
    assert ui.actions.count("stream_camera") == 2
    assert len(ui.shots) == 1  # うまくいかなかった回の画面を残す


def test_gives_up_with_reasons(tmp_path):
    heard = FakeListener()
    ui = FakeUi(heard, toggles=False)  # 矢印を押しても「なし」のまま
    client = FakeClient(heard)
    with pytest.raises(camera_open.CameraOpenError) as e:
        run(ui, heard, tmp_path, client=client, tries=2)
    text = str(e.value)
    assert "2 回試しても" in text and "1 回目: ドリーのストリーミングを「複数」にできませんでした" in text
    assert "最後の画面:" in text
    assert ui.actions.count("stream_camera") == 2
    # カメラは開いていたので、やり直す前に閉じてからメニューを閉じている
    assert client.sent == [("/usercamera/Close", (True,))] * 2
    assert ui.actions.count("esc") == 4


def test_unknown_screen_is_not_taken_as_none(tmp_path):
    heard = FakeListener()
    ui = FakeUi(heard, streaming="dark")
    with pytest.raises(camera_open.CameraOpenError, match="画面が想定と違います"):
        run(ui, heard, tmp_path, tries=1)
    assert "streaming_right" not in ui.actions  # 読めない値のときは押さない


def test_prerequisites(tmp_path):
    heard = FakeListener()
    with pytest.raises(camera_open.CameraOpenError, match="1920x1080"):
        run(FakeUi(heard, size=(1920, 1080)), heard, tmp_path)
    busy = FakeListener(available=False)
    with pytest.raises(camera_open.CameraOpenError, match="9001"):
        run(FakeUi(busy), busy, tmp_path)
