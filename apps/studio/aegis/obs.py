"""OBS Studio に、試合を撮るための設定を入れる・OBS を開く（ADR 0197）。

設定はリポジトリ直下の obs/（配布版では同梱物の obs/）にある
「AEGIS用プロファイル」とシーンコレクション「AEGIS」。OBS の設定フォルダ
（%APPDATA%/obs-studio）へ直接写し、OBS 自身のインポート画面は使わない。
OBS は終わるときに設定を書き戻すので、OBS が開いているあいだは入れない。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import configparser
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .paths import bundle_dir

PROFILE = "AEGIS用プロファイル"
COLLECTION = "AEGIS"
COLLECTION_FILE = "AEGIS.json"
DOWNLOAD_URL = "https://obsproject.com/download"
SPOUT_PLUGIN_URL = "https://github.com/Off-World-Live/obs-spout2-plugin/releases"
# 入れ直しても、その人が決めた録画の保存先は引き継ぐ
_KEEP_KEYS = [("SimpleOutput", "FilePath"), ("AdvOut", "RecFilePath"), ("AdvOut", "FFFilePath")]


class ObsError(Exception):
    """設定を入れられない・OBS を開けない。文面はそのまま人に見せる。"""


@dataclass(frozen=True)
class Installed:
    profile: Path
    collection: Path
    backups: list[Path]


def settings_dir() -> Path:
    """配る設定の置き場。配布版は同梱物、開発中はリポジトリ直下の obs/。"""
    b = bundle_dir()
    return (b / "obs") if b is not None else Path(__file__).resolve().parents[3] / "obs"


def config_dir() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "obs-studio"


def _registry_install_dirs() -> list[Path]:
    if sys.platform != "win32":
        return []
    import winreg

    found = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\OBS Studio", 0, winreg.KEY_READ | view) as k:
                found.append(Path(winreg.QueryValueEx(k, "")[0]))
        except OSError:
            pass
    return found


def find_obs(install_dirs: list[Path] | None = None) -> Path | None:
    """obs64.exe の場所。インストーラーが書くレジストリ → 既定のインストール先の順に探す。"""
    if install_dirs is None:
        install_dirs = _registry_install_dirs() + [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "obs-studio"]
    for d in install_dirs:
        exe = d / "bin" / "64bit" / "obs64.exe"
        if exe.is_file():
            return exe
    return None


def has_spout_plugin(exe: Path, program_data: Path | None = None) -> bool:
    """Spout2 プラグイン（win-spout）があるか。無いと映像のソースが2つとも空になる。"""
    if program_data is None:
        program_data = Path(os.environ.get("ProgramData", r"C:\ProgramData"))
    install = exe.parent.parent.parent
    return (program_data / "obs-studio" / "plugins" / "win-spout").is_dir() or \
        (install / "obs-plugins" / "64bit" / "win-spout.dll").is_file()


def is_running() -> bool:
    if sys.platform != "win32":
        return False
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH", "/FO", "CSV"],
        capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
    ).stdout
    return "obs64.exe" in out.lower()


def _profile_dir(cfg: Path) -> Path:
    return cfg / "basic" / "profiles" / PROFILE


def _collection_file(cfg: Path) -> Path:
    return cfg / "basic" / "scenes" / COLLECTION_FILE


def is_installed(cfg: Path | None = None) -> bool:
    cfg = cfg or config_dir()
    return (_profile_dir(cfg) / "basic.ini").is_file() and _collection_file(cfg).is_file()


def existing(cfg: Path | None = None) -> list[Path]:
    """入れると上書きになるもの。"""
    cfg = cfg or config_dir()
    return [p for p in (_profile_dir(cfg), _collection_file(cfg)) if p.exists()]


def _read_ini(path: Path) -> configparser.RawConfigParser:
    cp = configparser.RawConfigParser(strict=False, interpolation=None)
    cp.optionxform = str
    cp.read(path, encoding="utf-8-sig")
    return cp


def install(src: Path | None = None, cfg: Path | None = None) -> Installed:
    """設定を OBS の設定フォルダへ写す。前からあったものは日時つきの名前で残す。"""
    src = src or settings_dir()
    cfg = cfg or config_dir()
    src_profile, src_collection = src / PROFILE, src / COLLECTION_FILE
    if not (src_profile / "basic.ini").is_file() or not src_collection.is_file():
        raise ObsError(f"配る OBS 設定が見つかりません。\n場所: {src}")

    profile, collection = _profile_dir(cfg), _collection_file(cfg)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backups = []
    kept: dict[tuple[str, str], str] = {}
    try:
        if (profile / "basic.ini").is_file():
            old = _read_ini(profile / "basic.ini")
            kept = {(s, k): old.get(s, k) for s, k in _KEEP_KEYS if old.has_option(s, k)}
        for p in (profile, collection):
            if p.exists():
                b = p.with_name(f"{p.stem}.bak-{stamp}{p.suffix}")
                p.rename(b)
                backups.append(b)

        shutil.copytree(src_profile, profile)
        if kept:
            ini = _read_ini(profile / "basic.ini")
            for (s, k), v in kept.items():
                if not ini.has_section(s):
                    ini.add_section(s)
                ini.set(s, k, v)
            with open(profile / "basic.ini", "w", encoding="utf-8-sig", newline="\r\n") as f:
                ini.write(f, space_around_delimiters=False)
        collection.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_collection, collection)
    except OSError as e:
        raise ObsError(f"OBS の設定フォルダに書き込めませんでした。\n場所: {cfg}\n{e}") from e
    return Installed(profile, collection, backups)


def launch(exe: Path, cfg: Path | None = None) -> None:
    """OBS を開く。AEGIS の設定が入っていれば、そのプロファイルとシーンコレクションで開く。"""
    args = [str(exe)]
    if is_installed(cfg):
        args += ["--profile", PROFILE, "--collection", COLLECTION]
    try:
        # OBS は作業フォルダが exe の隣でないと翻訳ファイルなどを見つけられない
        subprocess.Popen(args, cwd=str(exe.parent), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    except OSError as e:
        raise ObsError(f"OBS を開けませんでした。\n{e}\n\n場所: {exe}") from e
