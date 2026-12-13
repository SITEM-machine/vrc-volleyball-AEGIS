"""自動更新（ADR 0044・0045・0192）。

配布場所に置いた latest.json（版・インストーラーの URL・SHA-256）を読み、今より新しければ
インストーラーを落として SHA-256 を照らし合わせ、/UPDATE=1 付きで起動する。
インストーラーはアプリが閉じるのを待ってから入れ替え、終わったらアプリを起動し直す。

画面（Qt）には依存しない。通信は更新だけで、試合の映像や解析結果は送らない（ADR 0009）。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from . import __version__

log = logging.getLogger(__name__)

# 配布場所の latest.json。AEGIS_UPDATE_URL で差し替えられる（検証用）
MANIFEST_URL = "https://github.com/SITEM-machine/vrc-volleyball-AEGIS/releases/latest/download/latest.json"
TIMEOUT = 8  # 秒。ネットが無いときに長く待たせない
CHUNK = 1024 * 1024


class UpdateError(Exception):
    """更新を確かめられない・落とせない・照合できない。文面はそのまま人に見せる。"""


@dataclass(frozen=True)
class Release:
    version: str
    url: str
    sha256: str
    size: int
    notes: str = ""


def manifest_url() -> str:
    return os.environ.get("AEGIS_UPDATE_URL") or MANIFEST_URL


def auto_check_enabled() -> bool:
    """起動時の確認は配布版だけ（開発中は AEGIS_UPDATE_URL を付けたときだけ）。"""
    return bool(getattr(sys, "frozen", False) or os.environ.get("AEGIS_UPDATE_URL"))


def parse_version(v: str) -> tuple[int, ...]:
    m = re.fullmatch(r"\s*v?(\d+(?:\.\d+)*)\s*", v)
    if not m:
        raise ValueError(f"版の形が違います: {v!r}")
    return tuple(int(x) for x in m.group(1).split("."))


def is_newer(candidate: str, current: str | None = None) -> bool:
    a, b = parse_version(candidate), parse_version(current or __version__)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) > b + (0,) * (n - len(b))


def _allowed(url: str) -> bool:
    """https だけ。http はこの PC の中（検証用のサーバー）だけ許す。"""
    u = urlparse(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))


def _open(url: str):
    if not _allowed(url):
        raise UpdateError(f"更新の取得先が安全ではありません: {url}")
    # GitHub は releases/latest/download の転送先を User-Agent ごとにしばらく覚えていて、新しい版を
    # 出した直後も古い版の latest.json へ送ることがある。キャッシュを使わず、今の latest を聞く
    req = urllib.request.Request(url, headers={
        "User-Agent": f"AEGIS/{__version__}", "Cache-Control": "no-cache", "Pragma": "no-cache",
    })
    return urllib.request.urlopen(req, timeout=TIMEOUT)


def parse_manifest(data: bytes) -> Release:
    try:
        d = json.loads(data.decode("utf-8"))
        r = Release(version=str(d["version"]), url=str(d["url"]), sha256=str(d["sha256"]).lower(),
                    size=int(d["size"]), notes=str(d.get("notes", "")))
        parse_version(r.version)
    except (ValueError, KeyError, TypeError) as e:
        raise UpdateError(f"更新の情報を読めませんでした（{e}）") from e
    if not re.fullmatch(r"[0-9a-f]{64}", r.sha256):
        raise UpdateError("更新の情報の SHA-256 の形が違います")
    if not _allowed(r.url):
        raise UpdateError(f"更新の取得先が安全ではありません: {r.url}")
    return r


def check(url: str | None = None) -> Release | None:
    """今より新しい版があれば返す。無ければ None。確かめられなければ UpdateError。"""
    url = url or manifest_url()
    try:
        with _open(url) as res:
            data = res.read(64 * 1024)
    except UpdateError:
        raise
    except Exception as e:  # noqa: BLE001 ネットが無い・相手が答えない など
        raise UpdateError(f"更新を確かめられませんでした（{e}）") from e
    r = parse_manifest(data)
    log.info("更新の確認: 今 %s / 配布 %s", __version__, r.version)
    return r if is_newer(r.version) else None


def download_dir() -> Path:
    import tempfile

    return Path(tempfile.gettempdir()) / "AEGIS-update"


# 回線が途中で細くなったり止まったりしたら、届いた所からつなぎ直す（ADR 0235）
STALL_SECONDS = 20.0  # この秒数のあいだに STALL_BYTES も届かなければ「止まった」とみなす
STALL_BYTES = 1024 * 1024
RETRIES = 5  # つなぎ直す回数の上限


class _Stalled(Exception):
    pass


def _remove_quietly(path: Path, tries: int = 10) -> None:
    """消せなくても例外にしない。Windows ではウイルス対策が閉じた直後のファイルを少しのあいだ掴むので、待って数回試す。"""
    import time

    for i in range(tries):
        try:
            path.unlink(missing_ok=True)
            return
        except OSError as e:
            if i == tries - 1:
                log.info("更新の途中のファイルを消せませんでした（次回に消します）: %s（%s）", path, e)
                return
            time.sleep(0.3)


def _open_from(url: str, offset: int):
    """offset バイト目から落とし始める。相手が続きに応じなければ最初から（返り値の 2 つ目が False）。"""
    if not _allowed(url):
        raise UpdateError(f"更新の取得先が安全ではありません: {url}")
    headers = {"User-Agent": f"AEGIS/{__version__}", "Cache-Control": "no-cache", "Pragma": "no-cache"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    res = urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=TIMEOUT)
    return res, bool(offset) and getattr(res, "status", 200) == 206


def download(r: Release, progress: Callable[[float], bool] | None = None, dest: Path | None = None,
             status: Callable[[str], None] | None = None) -> Path:
    """インストーラーを落とし、SHA-256 が合えばその場所を返す。progress が False を返したら取りやめる。

    途中で止まったり細くなったりしたら、届いた所から自動でつなぎ直す（status にそのことを知らせる）。
    """
    import time

    dest = dest or download_dir()
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("AEGIS-Setup-*"):  # 前回の残り（掴まれていて消せなければそのまま）
        try:
            old.unlink()
        except OSError:
            pass
    out = dest / f"AEGIS-Setup-{r.version}.exe"
    # 前回の残りが掴まれたままでも書けるよう、途中のファイルは毎回別の名前にする
    part = out.with_name(f"{out.name}.{os.getpid()}-{int(time.time())}.part")
    h = hashlib.sha256()
    done = 0
    attempt = 0
    try:
        with open(part, "wb") as f:
            while True:
                try:
                    res, resumed = _open_from(r.url, done)
                    with res:
                        if done and not resumed:  # 続きに応じてくれなかった: 最初から
                            f.seek(0)
                            f.truncate()
                            h = hashlib.sha256()
                            done = 0
                        window_at, window_bytes = time.monotonic(), 0
                        while chunk := res.read1(CHUNK):  # 届いた分だけ受け取る（細い回線でも取りやめにすぐ応じる）
                            f.write(chunk)
                            h.update(chunk)
                            done += len(chunk)
                            window_bytes += len(chunk)
                            if done > r.size:
                                raise UpdateError("更新のファイルが大きすぎます")
                            if progress is not None and progress(done / r.size if r.size else 1.0) is False:
                                raise InterruptedError()
                            now = time.monotonic()
                            if now - window_at >= STALL_SECONDS:
                                if window_bytes < STALL_BYTES:
                                    raise _Stalled(f"{STALL_SECONDS:.0f} 秒で {window_bytes // 1024} KB しか届かない")
                                window_at, window_bytes = now, 0
                    if done >= r.size:
                        break
                    raise _Stalled(f"途中で切れた（{done} / {r.size} バイト）")
                except (UpdateError, InterruptedError):
                    raise
                except Exception as e:  # noqa: BLE001 止まった・切れた・時間切れ など
                    attempt += 1
                    log.warning("更新の受け取りが止まったので、つなぎ直します（%d 回目, %d / %d バイト）: %s",
                                attempt, done, r.size, e)
                    if attempt > RETRIES:
                        raise UpdateError(f"更新を落とせませんでした。回線が途中で何度も止まりました（{e}）") from e
                    if status is not None:
                        status(f"回線が止まったので、つなぎ直しています（{attempt} 回目）…")
                    time.sleep(min(2.0 * attempt, 6.0))
        if h.hexdigest() != r.sha256:
            raise UpdateError("落とした更新のファイルが壊れているか、別のものです（SHA-256 が合いません）")
        part.replace(out)
    except (UpdateError, InterruptedError):
        raise
    except Exception as e:  # noqa: BLE001
        raise UpdateError(f"更新を落とせませんでした（{e}）") from e
    finally:
        _remove_quietly(part)  # 取りやめ・失敗のあとで消せなくても、止まったり落ちたりしない
    log.info("更新を落としました: %s", out)
    return out


def launch_installer(path: Path) -> None:
    """インストーラーを起動する。呼んだあとアプリはすぐ閉じる（インストーラーは閉じるのを待つ）。"""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1"],
                     creationflags=flags, close_fds=True)
    log.info("インストーラーを起動しました: %s", path)
