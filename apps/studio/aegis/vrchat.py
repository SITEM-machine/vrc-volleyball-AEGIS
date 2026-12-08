"""VRChat のカメラドリーに読み込ませる、2 視点のカメラパス（ADR 0202）。

パス 1 が見下ろし（Spout の VRCSender1）、パス 2 が横（VRCSender2）。座標はワールド基準
（IsLocal=false）なので、VRC Volleyball のワールドでアンカーを「ワールド」にして読み込む。
AEGIS は json を VRChat のパス保存先（Documents/VRChat/CameraPaths）へ写し、
インポート画面に貼るためのファイルの場所をクリップボードに入れる。VRChat の中の操作は人が行う。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from .paths import bundle_dir

PATH_FILE = "AEGIS用_2視点録画.json"


class VrchatError(Exception):
    """文面はそのまま人に見せる。"""


def source_dir() -> Path:
    """配るパスの置き場。配布版は同梱物、開発中はリポジトリ直下の vrchat/。"""
    b = bundle_dir()
    return (b / "vrchat") if b is not None else Path(__file__).resolve().parents[3] / "vrchat"


def documents_dir() -> Path:
    if os.name == "nt":
        try:  # OneDrive などで「ドキュメント」を移している人もいるので、Windows に聞く
            import ctypes
            from ctypes import wintypes

            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:  # CSIDL_PERSONAL
                return Path(buf.value)
        except (OSError, AttributeError):
            pass
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Documents"


def camera_paths_dir(documents: Path | None = None) -> Path:
    """VRChat がカメラパスを保存・読み込みする既定のフォルダ。"""
    return (documents or documents_dir()) / "VRChat" / "CameraPaths"


def installed_path(documents: Path | None = None) -> Path:
    return camera_paths_dir(documents) / PATH_FILE


def is_installed(documents: Path | None = None) -> bool:
    """同梱のパスと同じ中身が、VRChat の保存先に入っているか（古い配置のままなら False）。"""
    return install_state(documents) == "ok"


def install_state(documents: Path | None = None, src: Path | None = None) -> str:
    """VRChat の保存先のパスの状態。"missing"（無い）・"outdated"（前の版のカメラ位置）・"ok"。"""
    dest = installed_path(documents)
    if not dest.is_file():
        return "missing"
    try:
        same = load_paths(dest) == load_paths((src or source_dir()) / PATH_FILE)
    except VrchatError:
        return "outdated"
    return "ok" if same else "outdated"


def load_paths(path: Path) -> list[dict]:
    """json を読み、2 本のパス（PathIndex 0 と 1）がそろっているか確かめる。"""
    try:
        points = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as e:
        raise VrchatError(f"カメラのパスを読めませんでした。\n場所: {path}\n{e}") from e
    if not isinstance(points, list) or {p.get("PathIndex") for p in points if isinstance(p, dict)} != {0, 1}:
        raise VrchatError(f"カメラのパスの形が違います（見下ろしと横の 2 本が必要です）。\n場所: {path}")
    return points


def install(src: Path | None = None, documents: Path | None = None) -> Path:
    """パスを VRChat の保存先へ写し、その場所を返す。同じ名前があれば上書きする。"""
    src = (src or source_dir()) / PATH_FILE
    load_paths(src)
    dest = installed_path(documents)
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    except OSError as e:
        raise VrchatError(f"VRChat のフォルダに書き込めませんでした。\n場所: {dest.parent}\n{e}") from e
    return dest
