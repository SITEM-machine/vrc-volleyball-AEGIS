"""録画係: VRChat の場所・起動引数・入室の待ち。"""
import threading
from pathlib import Path

import pytest

from aegis.recorder import vrc_launch, vrc_log

ME = "usr_11111111-1111-4111-8111-111111111111"
HOST = "usr_22222222-2222-4222-8222-222222222222"
LOCATION = f"wrld_00000000-0000-4000-8000-000000000001:06124~private({HOST})~region(jp)"

VDF = r'''"libraryfolders"
{
	"0"
	{
		"path"		"C:\\Steam"
		"label"		""
		"apps"
		{
			"438100"		"1196423010"
		}
	}
	"1"
	{
		"path"		"D:\\SteamLibrary"
	}
}
'''


def test_library_paths_from_vdf():
    assert vrc_launch.library_paths(VDF) == [Path("C:\\Steam"), Path("D:\\SteamLibrary")]


def test_find_launcher_in_other_library(tmp_path):
    root, other = tmp_path / "Steam", tmp_path / "Games"
    (root / "steamapps").mkdir(parents=True)
    (root / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n "0" {{ "path" "{str(root).replace(chr(92), chr(92) * 2)}" }}\n'
        f' "1" {{ "path" "{str(other).replace(chr(92), chr(92) * 2)}" }}\n}}\n', encoding="utf-8")
    assert vrc_launch.find_launcher([root]) is None
    exe = other / "steamapps" / "common" / "VRChat" / "launch.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert vrc_launch.find_launcher([root]) == exe
    assert vrc_launch.find_launcher([]) is None


def test_launch_args():
    exe = Path("C:/Steam/steamapps/common/VRChat/launch.exe")
    assert vrc_launch.launch_args(exe) == [
        str(exe), "--no-vr", "-screen-width", "1280", "-screen-height", "720", "-screen-fullscreen", "0"]
    args = vrc_launch.launch_args(exe, LOCATION)
    assert args[1] == f"vrchat://launch?ref=vrchat.com&id={LOCATION}"
    assert args[2:] == ["--no-vr", "-screen-width", "1280", "-screen-height", "720", "-screen-fullscreen", "0"]


def test_self_location():
    assert vrc_launch.self_location(ME, 42) == \
        f"{vrc_launch.VOLLEYBALL_WORLD}:00042~private({ME})~region(jp)"


def test_parse_tasklist():
    out = ('"VRChat.exe","21740","Console","1","1,234,567 K"\n'
           '"VRChat.exe","21384","Console","1","2,000 K"\n'
           '"情報: 指定された条件に一致するタスクは実行されていません。"\n')
    assert vrc_launch.parse_tasklist(out, "VRChat.exe") == [21740, 21384]
    assert vrc_launch.parse_tasklist("INFO: No tasks", "VRChat.exe") == []


def test_launch_refuses_while_running(monkeypatch):
    monkeypatch.setattr(vrc_launch, "running", lambda: True)
    with pytest.raises(vrc_launch.LaunchError, match="終了してから"):
        vrc_launch.launch(LOCATION, exe=Path("x"))


def test_launch_without_vrchat(monkeypatch):
    monkeypatch.setattr(vrc_launch, "running", lambda: False)
    monkeypatch.setattr(vrc_launch, "find_launcher", lambda roots=None: None)
    with pytest.raises(vrc_launch.LaunchError, match="見つかりませんでした"):
        vrc_launch.launch()


class FakeTail:
    """read_events を呼ぶたびに、用意した行を 1 回分ずつ返す。"""

    def __init__(self, *batches):
        self.batches = list(batches)

    def read_events(self):
        return vrc_log.parse_all(self.batches.pop(0)) if self.batches else []


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


LOGIN = f"x Debug      -  [Authentication] Preforming post login checks for rec-staff ({ME})"
JOINING = f"x Debug      -  [Behaviour] Joining {LOCATION}"
ENTERING = "x Debug      -  [Behaviour] Entering Room: VRC Volleyball"
JOINED_HOST = f"x Debug      -  [Behaviour] OnPlayerJoined ばれー太郎 ({HOST})"
JOINED_ME = f"x Debug      -  [Behaviour] OnPlayerJoined rec-staff ({ME})"


def test_wait_joined_until_my_own_join():
    c = Clock()
    tail = FakeTail([LOGIN], [ENTERING, JOINING, JOINED_HOST], [], [JOINED_ME])  # 実際のログの順
    j = vrc_launch.wait_joined(tail, LOCATION, sleep=c.sleep, clock=c)
    assert j.location == LOCATION and j.world_name == "VRC Volleyball"
    assert j.me == vrc_log.Login("rec-staff", ME)
    assert [p.name for p in j.players] == ["ばれー太郎", "rec-staff"]
    assert c.t == 3.0


def test_wait_joined_wrong_instance():
    other = LOCATION.replace("06124", "99999")
    tail = FakeTail([LOGIN, f"x Debug      -  [Behaviour] Joining {other}", JOINED_ME])
    with pytest.raises(vrc_launch.LaunchError, match="違うインスタンス"):
        vrc_launch.wait_joined(tail, LOCATION, sleep=lambda s: None)


def test_wait_joined_times_out_and_can_be_cancelled():
    c = Clock()
    with pytest.raises(vrc_launch.LaunchError, match="10 秒待っても"):
        vrc_launch.wait_joined(FakeTail([LOGIN, JOINING]), LOCATION, timeout=10, sleep=c.sleep, clock=c)
    stop = threading.Event()
    stop.set()
    with pytest.raises(vrc_launch.LaunchError, match="止めました"):
        vrc_launch.wait_joined(FakeTail(), LOCATION, sleep=lambda s: None, cancel=stop)


def test_wait_joined_with_known_id():
    # ログインの行を見る前に入室が出ても、自分の id を知っていれば分かる
    j = vrc_launch.wait_joined(FakeTail([JOINING, JOINED_ME]), None, sleep=lambda s: None, me_id=ME)
    assert j.location == LOCATION and j.me is None
