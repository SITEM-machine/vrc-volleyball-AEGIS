"""VRChat を探す・起動する・終了する・入室を待つ。

- VRChat は Steam のライブラリの steamapps/common/VRChat/launch.exe から起動する。Steam の場所は
  レジストリ（HKCU/HKLM の Valve\\Steam）から、ほかのライブラリは steamapps/libraryfolders.vdf から探す。
- 録画係はデスクトップ（--no-vr）・1280x720 の窓で起動する。カメラを開く操作（camera_open）が
  この大きさの画面の座標を前提にしているため。
- 行き先は「vrchat://launch?ref=vrchat.com&id=<wrld_…:インスタンス>」を起動引数に付けて指定する。
  VRChat が動いているときにこれを開くと、2 つ目の VRChat が立ち上がって OSC のポート 9000 を取れなくなるので、
  動いているあいだは起動しない（終了してから起動するかは上位が決める）。
- 終了は /F なしの taskkill（窓に WM_CLOSE を送る、VRChat 自身の「終了」と同じ）で行う。

画面（Qt）には依存しない。Windows 専用の所は関数の中で import する。
"""
from __future__ import annotations

import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from . import vrc_log

EXE_NAME = "VRChat.exe"
APP_DIR = Path("steamapps") / "common" / "VRChat"
LAUNCHER = "launch.exe"
WIDTH, HEIGHT = 1280, 720
# VRC Volleyball のワールド（自分だけのインスタンスで試すときの行き先）
VOLLEYBALL_WORLD = "wrld_99123966-6b37-46d9-835c-25c2f6e0706c"
QUIT_TIMEOUT = 60.0
JOIN_TIMEOUT = 240.0
START_TIMEOUT = 60.0


class LaunchError(Exception):
    """文面はそのまま人に見せる。"""


# ------------------------------------------------------------------ 探す

def library_paths(vdf_text: str) -> list[Path]:
    """libraryfolders.vdf に書かれたライブラリの場所（"path" の値）を、書かれた順に。"""
    out = []
    for m in re.finditer(r'"path"\s+"((?:[^"\\]|\\.)*)"', vdf_text):
        out.append(Path(m.group(1).replace("\\\\", "\\")))
    return out


def steam_roots() -> list[Path]:
    """レジストリに書かれた Steam の場所。Windows 以外・見つからなければ空。"""
    if sys.platform != "win32":
        return []
    import winreg

    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    ]
    out: list[Path] = []
    for hive, sub, name in keys:
        try:
            with winreg.OpenKey(hive, sub) as k:
                value, _ = winreg.QueryValueEx(k, name)
        except OSError:
            continue
        if value:
            p = Path(str(value))
            if p not in out:
                out.append(p)
    return out


def find_launcher(roots: list[Path] | None = None) -> Path | None:
    """VRChat の launch.exe。Steam の各ライブラリを順に見る。"""
    libraries: list[Path] = []
    for root in steam_roots() if roots is None else roots:
        for lib in [root] + _libraries_of(root):
            if lib not in libraries:
                libraries.append(lib)
    for lib in libraries:
        exe = lib / APP_DIR / LAUNCHER
        if exe.is_file():
            return exe
    return None


def _libraries_of(root: Path) -> list[Path]:
    vdf = root / "steamapps" / "libraryfolders.vdf"
    try:
        return library_paths(vdf.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return []


# ------------------------------------------------------------------ 起動の形

def launch_url(location: str) -> str:
    """行き先（wrld_…:インスタンス の全体）を VRChat の起動リンクにする。"""
    return f"vrchat://launch?ref=vrchat.com&id={location}"


def launch_args(exe: Path, location: str | None = None, width: int = WIDTH, height: int = HEIGHT) -> list[str]:
    """デスクトップ・窓（width x height）で起動する引数。location があればそのインスタンスへ直接入る。"""
    args = [str(exe)]
    if location:
        args.append(launch_url(location))
    args += ["--no-vr", "-screen-width", str(width), "-screen-height", str(height), "-screen-fullscreen", "0"]
    return args


def self_location(user_id: str, number: int, region: str = "jp", world: str = VOLLEYBALL_WORLD) -> str:
    """自分だけが入れるインスタンス（招待のみ・自分が持ち主）の行き先。試験用。"""
    return f"{world}:{number:05d}~private({user_id})~region({region})"


# ------------------------------------------------------------------ プロセス

def pids() -> list[int]:
    """動いている VRChat.exe のプロセス番号。Windows 以外では空。"""
    if sys.platform != "win32":
        return []
    out = subprocess.run(
        ["tasklist", "/FI", f"IMAGENAME eq {EXE_NAME}", "/NH", "/FO", "CSV"],
        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    return parse_tasklist(out, EXE_NAME)


def parse_tasklist(out: str, image: str) -> list[int]:
    """tasklist /FO CSV /NH の出力から、image のプロセス番号を取り出す。"""
    found = []
    for line in out.splitlines():
        cols = [c.strip().strip('"') for c in line.split('","')]
        if len(cols) >= 2 and cols[0].lower() == image.lower():
            try:
                found.append(int(cols[1]))
            except ValueError:
                pass
    return found


def running() -> bool:
    return bool(pids())


def launch(location: str | None = None, exe: Path | None = None) -> subprocess.Popen:
    """VRChat を起動する。動いていたら起動しない（2 つ目の VRChat は OSC を使えないため）。"""
    if running():
        raise LaunchError("VRChat がすでに動いています。終了してから起動してください。")
    exe = exe or find_launcher()
    if exe is None:
        raise LaunchError("VRChat が見つかりませんでした。Steam で VRChat を入れてください。")
    return subprocess.Popen(launch_args(exe, location), cwd=str(exe.parent))


def quit(timeout: float = QUIT_TIMEOUT, sleep=time.sleep, clock=time.monotonic) -> bool:  # noqa: A001
    """VRChat を、VRChat 自身の「終了」と同じ形で閉じる（強制終了はしない）。終わったら True。"""
    found = pids()
    if not found:
        return True
    for pid in found:
        subprocess.run(["taskkill", "/PID", str(pid)], capture_output=True, text=True, errors="replace",
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    end = clock() + timeout
    while running():
        if clock() >= end:
            return False
        sleep(0.5)
    return True


def wait_started(timeout: float = START_TIMEOUT, sleep=time.sleep, clock=time.monotonic) -> bool:
    """起動した VRChat.exe が現れるまで待つ（launch.exe はすぐ終わり、VRChat.exe を別に立ち上げる）。"""
    end = clock() + timeout
    while not running():
        if clock() >= end:
            return False
        sleep(0.5)
    return True


# ------------------------------------------------------------------ 入室を待つ

@dataclass
class Joined:
    location: str
    world_name: str | None
    me: vrc_log.Login | None
    players: list[vrc_log.PlayerJoined]


def wait_joined(tail, location: str | None, timeout: float = JOIN_TIMEOUT, sleep=time.sleep,
                clock=time.monotonic, cancel: threading.Event | None = None, me_id: str | None = None) -> Joined:
    """ログを見て、入室が終わる（自分の OnPlayerJoined が出る）まで待つ。

    tail は vrc_log.Tail（起動の前に作っておく）。location を指定したら、そのインスタンスに入ったことも確かめる。
    自分は、ログに出る「ログインした自分」か me_id で見分ける。時間切れ・違う所に入った・止めた、は LaunchError。
    """
    end = clock() + timeout
    me = None
    joining: str | None = None
    world_name: str | None = None
    players: list[vrc_log.PlayerJoined] = []
    while True:
        for e in tail.read_events():
            if isinstance(e, vrc_log.Login):
                me = e
            elif isinstance(e, vrc_log.EnteringRoom):  # VRChat は「Entering Room」を「Joining」の直前に書く
                world_name, players = e.world_name, []
            elif isinstance(e, vrc_log.Joining):
                joining, players = e.location, []
            elif isinstance(e, vrc_log.PlayerJoined) and joining:
                players.append(e)
                my_id = me_id or (me.user_id if me else None)
                if my_id and e.user_id == my_id:
                    if location and joining != location:
                        raise LaunchError(f"指定と違うインスタンスに入りました。\n指定: {location}\n入った所: {joining}")
                    return Joined(joining, world_name, me, players)
        if cancel is not None and cancel.is_set():
            raise LaunchError("入室を待つのを止めました。")
        if clock() >= end:
            raise LaunchError(f"{int(timeout)} 秒待っても、VRChat がインスタンスに入りませんでした。"
                              + (f"\n入ろうとした所: {joining}" if joining else ""))
        sleep(1.0)
