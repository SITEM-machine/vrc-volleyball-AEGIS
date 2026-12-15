"""VRChat の output_log を読んで、録画係に要る出来事を取り出す。

VRChat はデスクトップでも VR でも、起動のたびに
%USERPROFILE%/AppData/LocalLow/VRChat/VRChat/output_log_<日時>.txt を新しく作って書き足していく。
読むのは次の行だけ（どれも 1 行で完結する）。

- Received Notification: <Notification from username:…, sender user id:usr_… … of type: invite, …>
  招待（type: invite）や友だち申請（type: friendRequest）が届いた。招待には行き先（worldId=wrld_…:インスタンス）が付く
- [Behaviour] Joining wrld_…:…        行き先のインスタンスへ入り始めた
- [Behaviour] Entering Room: <ワールド名>
- [Behaviour] OnPlayerJoined <表示名> (usr_…)  だれかが部屋に入った。自分の分が出たら入室が終わっている
- Preforming post login checks for <表示名> (usr_…)  ログインした自分（綴りは VRChat のまま）
- [VRC_Camera]Toggle: Streaming        カメラの Spout ストリームが切り替わった

VRChat は起動し直すと、まだ消していない通知をもう一度「Received Notification」で書く。
古い招待に反応しないよう、通知の「created at」（UTC）と id で見分けられるようにしてある。

画面（Qt）にも Windows にも依存しない（場所の既定値だけ Windows の決まりに従う）。
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

LOG_GLOB = "output_log_*.txt"

# 行の頭の「2026.12.10 15:04:08 Debug      -  」
_STAMP = re.compile(r"^(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}:\d{2})\s+\w+\s+-\s+")
_NOTIFICATION = re.compile(
    r"Received Notification: <Notification from username:(?P<name>.*?), sender user id:(?P<uid>\S*) "
    r"to (?P<to>\S+) of type: (?P<kind>\w+), id: (?P<id>[^,]+), created at: (?P<created>[^,]+?) UTC, "
    r"details: \{\{(?P<details>.*?)\}\}, type:")
_WORLD_ID = re.compile(r"worldId=(wrld_[^,}\s]+)")
_WORLD_NAME = re.compile(r"worldName=(.*)$")
_JOINING = re.compile(r"\[Behaviour\] Joining (wrld_\S+)")
_ENTERING = re.compile(r"\[Behaviour\] Entering Room: (.*)$")
_PLAYER_JOINED = re.compile(r"\[Behaviour\] OnPlayerJoined (.*?)(?: \((usr_[0-9a-fA-F-]+)\))?$")
_LOGIN = re.compile(r"post login checks for (.*?) \((usr_[0-9a-fA-F-]+)\)")
_STREAMING = "[VRC_Camera]Toggle: Streaming"


# ------------------------------------------------------------------ 出来事

@dataclass(frozen=True)
class Notification:
    """届いた通知。kind は "invite" / "friendRequest" / "requestInvite" / "message" など VRChat の呼び名のまま。"""
    kind: str
    sender_name: str
    sender_id: str
    id: str
    created_at: datetime | None  # UTC（読めなければ None）
    location: str | None = None  # 招待の行き先（wrld_…:インスタンス の全体）
    world_name: str | None = None


@dataclass(frozen=True)
class Joining:
    """行き先のインスタンスへ入り始めた。location は wrld_…:インスタンス の全体。"""
    location: str


@dataclass(frozen=True)
class EnteringRoom:
    world_name: str


@dataclass(frozen=True)
class PlayerJoined:
    name: str
    user_id: str | None  # 古い VRChat は id を書かないことがある


@dataclass(frozen=True)
class Login:
    """ログインした自分。"""
    name: str
    user_id: str


@dataclass(frozen=True)
class CameraStreaming:
    """カメラの Spout ストリームが切り替わった（ON か OFF かは書かれない）。"""


Event = Notification | Joining | EnteringRoom | PlayerJoined | Login | CameraStreaming


def _created(text: str) -> datetime | None:
    try:  # VRChat は「12/10/2026 06:04:08」（月/日/年）で書く
        return datetime.strptime(text.strip(), "%m/%d/%Y %H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def line_time(line: str) -> datetime | None:
    """行の頭の時刻（PC の時計の、時差の付かない時刻）。無ければ None。"""
    m = _STAMP.match(line)
    return datetime.strptime(m.group(1), "%Y.%m.%d %H:%M:%S") if m else None


def parse(line: str) -> Event | None:
    """1 行を出来事にする。録画係に関係のない行は None。"""
    line = line.rstrip("\r\n")
    if "Received Notification: " in line:
        m = _NOTIFICATION.search(line)
        if not m:
            return None
        details = m.group("details")
        world = _WORLD_ID.search(details)
        world_name = None
        if world:
            n = _WORLD_NAME.search(details)
            world_name = n.group(1).strip() if n else None
        return Notification(kind=m.group("kind"), sender_name=m.group("name"), sender_id=m.group("uid"),
                            id=m.group("id").strip(), created_at=_created(m.group("created")),
                            location=world.group(1) if world else None, world_name=world_name)
    if "[Behaviour] " in line:
        if m := _JOINING.search(line):
            return Joining(m.group(1))
        if m := _ENTERING.search(line):
            return EnteringRoom(m.group(1).strip())
        if m := _PLAYER_JOINED.search(line):
            return PlayerJoined(m.group(1).strip(), m.group(2))
        return None
    if "post login checks for " in line:
        if m := _LOGIN.search(line):
            return Login(m.group(1).strip(), m.group(2))
        return None
    if _STREAMING in line:
        return CameraStreaming()
    return None


def parse_all(lines) -> list[Event]:
    return [e for e in (parse(line) for line in lines) if e is not None]


def split_location(location: str) -> tuple[str, str]:
    """「wrld_…:12345~private(usr_…)~region(jp)」を (ワールド ID, インスタンス ID) に分ける。"""
    world, _, instance = location.partition(":")
    return world, instance


def last_login(lines) -> Login | None:
    """ログの中で最後にログインした自分。"""
    found = None
    for e in parse_all(lines):
        if isinstance(e, Login):
            found = e
    return found


# ------------------------------------------------------------------ ファイル

def log_dir() -> Path:
    """VRChat がログを書くフォルダ（%USERPROFILE%/AppData/LocalLow/VRChat/VRChat）。"""
    home = os.environ.get("USERPROFILE") or str(Path.home())
    return Path(home) / "AppData" / "LocalLow" / "VRChat" / "VRChat"


def latest_log(folder: Path | None = None) -> Path | None:
    """いちばん新しいログ。名前に起動した日時が入っているので、名前の順で決める。"""
    folder = folder or log_dir()
    try:
        logs = sorted(folder.glob(LOG_GLOB))
    except OSError:
        return None
    return logs[-1] if logs else None


def read_lines(path: Path) -> list[str]:
    try:
        return path.read_bytes().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return []


class Tail:
    """いちばん新しいログの、書き足された行を読む。

    VRChat を起動し直してログが新しくなったら、新しい方を頭から読む。
    from_end=True なら、作った時点ですでにある行は読まない（これから起きることだけを見る）。
    書きかけの最後の行は、改行が来るまで持っておく。
    """

    def __init__(self, folder: Path | None = None, from_end: bool = True):
        self.folder = folder or log_dir()
        self.path: Path | None = latest_log(self.folder)
        self.pos = 0
        self._rest = b""
        if from_end and self.path is not None:
            try:
                self.pos = self.path.stat().st_size
            except OSError:
                self.pos = 0

    def read(self) -> list[str]:
        """前に読んだところから後の、そろった行。"""
        out: list[str] = []
        newest = latest_log(self.folder)
        if newest is not None and newest != self.path:
            if self.path is not None:
                out += self._read_more()  # 前のログの書き残しを読み切ってから移る
            self.path, self.pos, self._rest = newest, 0, b""
        return out + self._read_more()

    def read_events(self) -> list[Event]:
        return parse_all(self.read())

    def _read_more(self) -> list[str]:
        if self.path is None:
            return []
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read()
        except OSError:
            return []
        self.pos += len(data)
        data = self._rest + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._rest = data
            return []
        self._rest = data[cut + 1:]
        return data[:cut].decode("utf-8", errors="replace").splitlines()
