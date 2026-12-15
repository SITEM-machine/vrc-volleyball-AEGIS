"""録画係から中継（services/recorder-relay）へ（ADR 0228）。録画係だけが持つ合言葉で名乗る。

中継とのやり取りの共通の部分（_Http・状態の名前・RelayError）は aegis.remote.relay にあり、利用者の AEGIS と共有する。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from ..remote.relay import RelayError, _Http, relay_url
from . import drive as gdrive

log = logging.getLogger(__name__)

PROGRESS_EVERY = 5.0  # 録画を上げている量を中継に知らせる間隔（秒）


@dataclass(frozen=True)
class Command:
    seq: int
    session_id: str
    command: str
    args: dict


@dataclass(frozen=True)
class Poll:
    session_id: str | None  # 中継がいま進行中としている撮影
    client_idle_ms: int
    commands: tuple[Command, ...] = ()


class RecorderClient:
    """録画係から中継へ。"""

    def __init__(self, token: str, url: str | None = None, opener=None, drive=None):
        self.http = _Http(url if url is not None else relay_url(), token.strip(), opener)
        self.drive = drive  # gdrive.Drive。録画を上げる先

    def poll(self) -> Poll:
        d = self.http.json("POST", "/recorder/poll")
        try:
            cmds = tuple(Command(seq=int(c["seq"]), session_id=str(c["session_id"]), command=str(c["command"]),
                                 args=dict(c.get("args") or {})) for c in d.get("commands", []))
        except (KeyError, TypeError, ValueError) as e:
            raise RelayError("中継の指示を読めませんでした。") from e
        return Poll(session_id=d.get("session") or None, client_idle_ms=int(d.get("client_idle_ms") or 0), commands=cmds)

    def event(self, session_id: str, *, state: str | None = None, lines=(), error: str | None = None) -> None:
        body: dict = {"session_id": session_id, "lines": [{"level": lv, "text": t} for lv, t in lines]}
        if state is not None:
            body["state"] = state
        if error is not None:
            body["error"] = error
        self.http.json("POST", "/recorder/events", body)

    def upload_start(self, session_id: str, path: Path) -> str:
        """これから上げる録画を中継に知らせる（利用者に「あと 1 本ある」と見せる）。"""
        d = self.http.json("POST", "/recorder/recordings",
                           {"session_id": session_id, "name": path.name, "size": path.stat().st_size})
        return str(d["recording_id"])

    def upload(self, session_id: str, recording_id: str, path: Path, progress=None, clock=time.monotonic) -> str:
        """録画を Google Drive へ上げ、その場所を中継に知らせる。途中の量も、ときどき知らせる。"""
        if self.drive is None:
            raise RelayError("録画を上げる先（Google Drive）が決まっていません。")
        base = f"/recorder/recordings/{quote(session_id)}/{quote(recording_id)}"
        told = [clock()]

        def step(sent: int, total: int) -> None:
            if progress:
                progress(sent, total)
            if sent < total and clock() - told[0] >= PROGRESS_EVERY:
                told[0] = clock()
                try:
                    self.http.json("POST", base, {"uploaded": sent})
                except RelayError as e:  # 途中の量が伝わらなくても、上げるのは続ける
                    log.warning("上げている量を中継に知らせられませんでした: %s", e)

        try:
            file_id = self.drive.upload(path, progress=step)
        except gdrive.DriveError as e:
            raise RelayError(str(e), status=e.status) from e
        self.http.json("POST", base, {"file_id": file_id})
        return file_id
