"""録画係: VRChat のステータスを画面の操作で切り替える。窓の操作・画面の色・output_log は偽物に置き換える。"""
import pytest

from aegis.recorder import vrc_input, vrc_status
from aegis.recorder.vrc_status import ACTIVE, ASK, COLORS, LAYOUT, MENU_OPEN

CLOSED_ICON = (194, 185, 178)
NOWHERE = (30, 30, 30)


class FakeVrc:
    """VRChat の窓の偽物。Esc でメニューが開閉し、ステータスを押すと更新の画面、色の行と「更新」で色が変わる。"""

    def __init__(self, status=ACTIVE, size=(1280, 720), front=True, window=True, dialog_opens=True,
                 writes_log=True, applies=True, menu_open=False, menu_ok=True):
        self.status = status
        self.size = size
        self.front = front
        self.window = window
        self.dialog_opens = dialog_opens
        self.writes_log = writes_log
        self.applies = applies
        self.menu = menu_open
        self.menu_ok = menu_ok
        self.dialog = False
        self.picked = None
        self.lines = ["2026.12.11 17:00:00 Debug      -  API Update Status success status:ask me"]  # 前の行
        self.actions = []

    # vrc_input の代わり
    def find_window(self):
        return 1234 if self.window else None

    def client_rect(self, hwnd):
        return (0, 0, *self.size)

    def bring_to_front(self, hwnd):
        self.actions.append("front")
        return self.front

    def press(self, name):
        assert name == "esc"
        self.actions.append("esc")
        if self.menu:
            self.menu, self.dialog, self.picked = False, False, None
        else:
            self.menu = True

    def click(self, hwnd, x, y):
        where = self._where((x, y))
        self.actions.append(where)
        if where == "status_tile" and self.menu and self.dialog_opens:
            self.dialog = True
        elif where.startswith("row:") and self.dialog:
            self.picked = where[4:]
        elif where == "update" and self.dialog and self.picked:
            if self.applies:
                self.status = self.picked
            if self.writes_log:
                word = vrc_status.LOG_WORDS[self.picked]
                self.lines.append(f"2026.12.11 17:01:00 Debug      -  API Update Status success status:{word}")
            self.dialog = False

    @staticmethod
    def _where(point):
        for name, value in vars(LAYOUT).items():
            if value == point:
                return name
            if isinstance(value, dict):
                for kind, p in value.items():
                    if p == point:
                        return f"{name[:-1]}:{kind}"
        raise AssertionError(f"押す所ではありません: {point}")

    # 画面の色
    def look(self, hwnd, x, y):
        if (x, y) == LAYOUT.menu_icon:
            return MENU_OPEN if self.menu else CLOSED_ICON
        if (x, y) == LAYOUT.status_dot:
            return COLORS[self.status] if self.menu and not self.dialog and self.menu_ok else NOWHERE
        for kind, p in LAYOUT.row_dots.items():
            if (x, y) == p:
                return COLORS[kind] if self.dialog else NOWHERE
        return NOWHERE

    # output_log
    def tail(self):
        vrc = self

        class Tail:
            pos = 0

            def read(self):
                out = vrc.lines[self.pos:]
                self.pos = len(vrc.lines)
                return out

        return Tail()


class Clock:
    def __init__(self):
        self.now = 0.0

    def sleep(self, s):
        self.now += s

    def __call__(self):
        return self.now


def run(vrc, kind, **kw):
    clock = Clock()
    return vrc_status.set_status(kind, sleep=clock.sleep, clock=clock, send=vrc, look=vrc.look,
                                 log_tail=vrc.tail, **kw)


def test_color_of_and_updated_status():
    assert vrc_status.color_of((235, 125, 0)) == ASK
    assert vrc_status.color_of((50, 210, 25)) == ACTIVE
    assert vrc_status.color_of((0, 185, 255)) == "join"
    assert vrc_status.color_of((128, 128, 128)) is None
    assert vrc_status.color_of(None) is None
    lines = ["x", "2026.12.11 17:28:54 Debug      -  API Update Status success status:ask me",
             "2026.12.11 17:30:38 Debug      -  API Update Status success status:active"]
    assert vrc_status.updated_status(lines) == ACTIVE
    assert vrc_status.updated_status(lines[:2]) == ASK
    assert vrc_status.updated_status(["… API Update Status success status:busy"]) == "busy"
    assert vrc_status.updated_status(["nothing"]) is None


@pytest.mark.parametrize("start, kind", [(ACTIVE, ASK), (ASK, ACTIVE)])
def test_switches_and_closes_menu(start, kind):
    vrc = FakeVrc(status=start)
    assert run(vrc, kind) is True
    assert vrc.status == kind
    assert vrc.actions == ["front", "esc", "status_tile", f"row:{kind}", "update", "esc"]
    assert not vrc.menu


def test_already_that_color_does_nothing():
    vrc = FakeVrc(status=ASK)
    assert run(vrc, ASK) is True
    assert vrc.actions == ["front", "esc", "esc"]
    assert len(vrc.lines) == 1 and not vrc.menu


def test_menu_already_open_is_not_toggled_shut():
    vrc = FakeVrc(status=ACTIVE, menu_open=True)
    assert run(vrc, ASK) is True
    assert vrc.actions == ["front", "status_tile", "row:ask", "update", "esc"]
    assert not vrc.menu


def test_falls_back_to_the_dot_when_log_is_silent():
    vrc = FakeVrc(status=ACTIVE, writes_log=False)
    assert run(vrc, ASK) is True
    assert vrc.status == ASK and not vrc.menu
    assert vrc.actions[-3:] == ["esc", "esc", "esc"]  # 閉じて、開き直して点を見て、閉じる


def test_gives_up_without_raising_when_it_does_not_change():
    vrc = FakeVrc(status=ACTIVE, writes_log=False, applies=False)
    assert run(vrc, ASK) is False
    assert vrc.status == ACTIVE and not vrc.menu
    assert vrc.actions.count("update") == vrc_status.TRIES


def test_dialog_that_does_not_open_is_retried():
    vrc = FakeVrc(status=ACTIVE, dialog_opens=False)
    assert run(vrc, ASK) is False
    assert "update" not in vrc.actions and not vrc.menu
    assert vrc.actions.count("status_tile") == vrc_status.TRIES


def test_unexpected_menu_is_left_closed():
    vrc = FakeVrc(status=ACTIVE, menu_ok=False)
    assert run(vrc, ASK) is False
    assert "status_tile" not in vrc.actions and not vrc.menu


@pytest.mark.parametrize("kw", [dict(window=False), dict(size=(1920, 1080)), dict(front=False)])
def test_no_window_wrong_size_or_not_in_front(kw):
    vrc = FakeVrc(status=ACTIVE, **kw)
    assert run(vrc, ASK) is False
    assert vrc.status == ACTIVE and not vrc.menu


def test_input_errors_become_false():
    vrc = FakeVrc(status=ACTIVE)

    def broken(name):
        raise vrc_input.InputError("送れません")

    vrc.press = broken
    assert run(vrc, ASK) is False


def test_unknown_kind_is_a_programming_error():
    with pytest.raises(ValueError):
        run(FakeVrc(), "busy")
