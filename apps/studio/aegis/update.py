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


def download(r: Release, progress: Callable[[float], bool] | None = None, dest: Path | None = None) -> Path:
    """インストーラーを落とし、SHA-256 が合えばその場所を返す。progress が False を返したら取りやめる。"""
    dest = dest or download_dir()
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.glob("AEGIS-Setup-*"):  # 前回の残り
        try:
            old.unlink()
        except OSError:
            pass
    out = dest / f"AEGIS-Setup-{r.version}.exe"
    part = out.with_name(out.name + ".part")
    h = hashlib.sha256()
    done = 0
    try:
        with _open(r.url) as res, open(part, "wb") as f:
            while chunk := res.read(CHUNK):
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if done > r.size:
                    raise UpdateError("更新のファイルが大きすぎます")
                if progress is not None and progress(done / r.size if r.size else 1.0) is False:
                    raise InterruptedError()
        if h.hexdigest() != r.sha256:
            raise UpdateError("落とした更新のファイルが壊れているか、別のものです（SHA-256 が合いません）")
        part.replace(out)
    except (UpdateError, InterruptedError):
        raise
    except Exception as e:  # noqa: BLE001
        raise UpdateError(f"更新を落とせませんでした（{e}）") from e
    finally:
        part.unlink(missing_ok=True)
    log.info("更新を落としました: %s", out)
    return out


def launch_installer(path: Path) -> None:
    """インストーラーを起動する。呼んだあとアプリはすぐ閉じる（インストーラーは閉じるのを待つ）。"""
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen([str(path), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/UPDATE=1"],
                     creationflags=flags, close_fds=True)
    log.info("インストーラーを起動しました: %s", path)
