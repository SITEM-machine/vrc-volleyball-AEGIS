"""テスト撮影の録画を覚えておき、確実に消す（ADR 0225）。

「録画できる状態にする」の最後に撮る数秒のテスト録画は、映りを確かめたら要らない。
OBS の録画フォルダには本番の録画も入るので、消すのは「テスト撮影で OBS が返したパス」と
同じファイルだけにする。名前の形や長さで当て推量はしない。

- remember(): 録画を止めて OBS がパスを返したら、すぐ覚える（このあとアプリが落ちても後で消せるように）
- fingerprint(): 書き終えたら大きさと更新時刻も覚える。消す前に同じファイルかを確かめるため
- sweep(): 覚えているファイルを消す。Windows では OBS がしばらく掴んでいて消せないことがあるので、
  消せなかったものは覚えたままにし、次の機会（録画の開始・撮影を終える・アプリの起動）に消し直す
- is_test(): 「最新の録画」などの候補から外すために使う

覚えておく場所は %LOCALAPPDATA%/AEGIS/test_recordings.json（settings.json とは分け、書き込みがぶつからないようにする）。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path

from .paths import app_home

log = logging.getLogger(__name__)

# 大きさを覚える前（書き終える前にアプリが落ちた）のテスト録画は、止めた時刻の前後この秒数に
# 更新されたファイルのときだけ消す。同じ名前の別の録画を消さないため
UNFINGERPRINTED_WINDOW_S = 120.0

_lock = threading.Lock()


def store_path() -> Path:
    return app_home() / "test_recordings.json"


def key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _load() -> list[dict]:
    try:
        d = json.loads(store_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        log.warning("テスト撮影の記録を読めません: %s", store_path(), exc_info=True)
        return []
    return [e for e in d if isinstance(e, dict) and isinstance(e.get("path"), str)] if isinstance(d, list) else []


def _save(entries: list[dict]) -> None:
    p = store_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        log.warning("テスト撮影の記録を書けません: %s", p, exc_info=True)


def remember(path: str | Path) -> None:
    """テスト撮影で OBS が返したパスを覚える。"""
    with _lock:
        entries = [e for e in _load() if key(e["path"]) != key(path)]
        entries.append({"path": str(path), "stopped_at": time.time()})
        _save(entries)


def fingerprint(path: str | Path) -> None:
    """書き終えたテスト録画の大きさと更新時刻を覚える。"""
    try:
        st = Path(path).stat()
    except OSError:
        return
    with _lock:
        entries = _load()
        for e in entries:
            if key(e["path"]) == key(path):
                e["size"], e["mtime_ns"] = st.st_size, st.st_mtime_ns
        _save(entries)


def keys() -> set[str]:
    """覚えているテスト録画（key() の形）。"""
    with _lock:
        return {key(e["path"]) for e in _load()}


def is_test(path: str | Path) -> bool:
    return key(path) in keys()


def _same_file(e: dict, st: os.stat_result) -> bool:
    if "size" in e:
        return st.st_size == e["size"] and st.st_mtime_ns == e.get("mtime_ns")
    stopped = float(e.get("stopped_at") or 0)
    return abs(st.st_mtime - stopped) <= UNFINGERPRINTED_WINDOW_S


def _sweep_once(last: bool) -> list[str]:
    with _lock:
        entries = _load()
        if not entries:
            return []
        left: list[dict] = []
        for e in entries:
            p = Path(e["path"])
            try:
                st = p.stat()
            except FileNotFoundError:
                continue  # もう無い
            except OSError:
                st = None
            if st is not None and not _same_file(e, st):
                log.warning("テスト撮影のときと中身が違うので消しません: %s", p)
                continue
            try:
                p.unlink(missing_ok=True)
                log.info("テスト撮影の録画を消しました: %s", p)
            except OSError as err:
                if last:
                    log.warning("テスト撮影の録画をまだ消せません（あとで消し直します）: %s（%s）", p, err)
                left.append(e)
        _save(left)
        return [e["path"] for e in left]


def sweep(tries: int = 1, wait: float = 0.5, sleep=time.sleep) -> list[str]:
    """覚えているテスト録画を消す。消せずに残ったパスを返す（覚えたままにして、次の機会に消し直す）。

    中身が変わっていた（大きさ・更新時刻が覚えたものと違う）ファイルは、別の録画の恐れがあるので消さずに忘れる。
    """
    tries = max(1, tries)
    for i in range(tries):
        left = _sweep_once(i + 1 >= tries)
        if not left or i + 1 >= tries:
            return left
        sleep(wait)  # 鍵を持たずに待つ（そのあいだも画面から is_test を呼べるように）
    return []
