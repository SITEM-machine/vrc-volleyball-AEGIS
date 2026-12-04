"""ログ（%LOCALAPPDATA%/VBStudio/logs/vbstudio.log）と、拾えなかった例外の知らせ。

配布版はコンソールが無いので、例外はログに残し、画面にも出す。
"""
from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable

from . import __version__
from .paths import app_home

log = logging.getLogger("vbstudio")


def log_dir() -> Path:
    return app_home() / "logs"


def setup_logging() -> Path:
    d = log_dir()
    d.mkdir(parents=True, exist_ok=True)
    path = d / "vbstudio.log"
    handler = RotatingFileHandler(path, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    if sys.stderr is not None:  # 開発中はコンソールにも出す
        root.addHandler(logging.StreamHandler())
    log.info("VB Studio %s を起動 (Python %s, frozen=%s)", __version__, sys.version.split()[0],
             getattr(sys, "frozen", False))
    return path


def install_excepthook(notify: Callable[[str], None]) -> None:
    """拾えなかった例外をログに書き、notify(文面) で人に知らせる。"""

    def hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        log.critical("拾えなかった例外", exc_info=(exc_type, exc, tb))
        try:
            notify(f"思わぬ問題が起きました。\n{exc_type.__name__}: {exc}\n\n記録: {log_dir() / 'vbstudio.log'}")
        except Exception:  # noqa: BLE001 知らせに失敗してもアプリは落とさない
            log.exception("例外の知らせに失敗")

    def thread_hook(args):
        hook(args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = hook
    threading.excepthook = thread_hook
