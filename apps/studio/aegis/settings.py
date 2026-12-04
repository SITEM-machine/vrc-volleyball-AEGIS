"""アプリの設定（%LOCALAPPDATA%/AEGIS/settings.json）。

試合フォルダには書かない。アンインストールで試合を残しても設定は消す（ADR 0080・0081）ため、
「最後に開いた」日時や並びの選択はここに持つ。試合は試合フォルダの名前で引く。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

from .paths import app_home

log = logging.getLogger(__name__)


def settings_path() -> Path:
    return app_home() / "settings.json"


def load() -> dict:
    p = settings_path()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        log.warning("設定を読めないので初期状態で始めます: %s", p, exc_info=True)
        return {}


def save(d: dict) -> None:
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _opened(d: dict) -> dict:
    v = d.get("last_opened")
    if not isinstance(v, dict):
        v = d["last_opened"] = {}
    return v


def last_opened(match_name: str) -> str | None:
    return _opened(load()).get(match_name)


def record_opened(match_name: str, when: str | None = None) -> None:
    d = load()
    _opened(d)[match_name] = when or datetime.now().isoformat(timespec="seconds")
    save(d)


def rename_match(old: str, new: str) -> None:
    d = load()
    opened = _opened(d)
    if old in opened:
        opened[new] = opened.pop(old)
        save(d)


def forget_match(match_name: str) -> None:
    d = load()
    if _opened(d).pop(match_name, None) is not None:
        save(d)


def flag(key: str, default: bool = False) -> bool:
    """画面の ON/OFF の選択（見直しのボール軌道など）。"""
    v = load().get("flags", {})
    return bool(v.get(key, default)) if isinstance(v, dict) else default


def set_flag(key: str, on: bool) -> None:
    d = load()
    v = d.get("flags")
    if not isinstance(v, dict):
        v = d["flags"] = {}
    v[key] = bool(on)
    save(d)
