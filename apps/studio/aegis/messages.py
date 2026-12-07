"""失敗を、人に見せる文（何が起きたか＋次にやること）に直す（ADR 0201）。

画面（Qt）には依存しない。分からない失敗も、次にやることとログの場所を添えて返す。
"""
from __future__ import annotations

import errno
import subprocess

from .paths import app_home


def _log_hint() -> str:
    return f"直らなければ、ログ（{app_home() / 'logs' / 'aegis.log'}）を添えて知らせてください。"


def explain(e: BaseException) -> str:
    """例外を「原因。次にやること。」の 1〜2 文にする。"""
    if isinstance(e, MemoryError):
        return "メモリが足りませんでした。ほかのアプリを閉じてから、メニューの「最初から解析し直す」を押してください。"
    if isinstance(e, OSError) and e.errno == errno.ENOSPC:
        return "ディスクの空き容量が足りません。不要なファイルや古い試合を消してから、もう一度試してください。"
    if isinstance(e, PermissionError):
        name = f"（{e.filename}）" if getattr(e, "filename", None) else ""
        return (f"ファイルに書き込めませんでした{name}。ほかのアプリで開いていないか、"
                "OneDrive やウイルス対策ソフトが止めていないかを確かめてください。")
    if isinstance(e, FileNotFoundError) and str(getattr(e, "filename", "") or "").lower().startswith(("ffmpeg", "ffprobe")):
        return "動画を読む部品（ffmpeg）が見つかりません。AEGIS をインストールし直してください。"
    if isinstance(e, FileNotFoundError):
        name = f"（{e.filename}）" if getattr(e, "filename", None) else ""
        return f"ファイルが見つかりません{name}。試合フォルダの中身を動かしたり消したりしていないか確かめてください。"
    if isinstance(e, subprocess.CalledProcessError):
        return "録画を読めませんでした。録画が壊れていないか（OBS で録画停止を押してから閉じたか）を確かめてください。"
    if isinstance(e, OSError) and str(e):
        return f"{e} " + _log_hint()
    return f"思いがけないエラーが起きました（{type(e).__name__}: {e}）。メニューの「最初から解析し直す」を試してください。" + _log_hint()
