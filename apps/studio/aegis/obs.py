"""OBS Studio に、試合を撮るための設定を入れる・OBS を開く（ADR 0197）。

設定はリポジトリ直下の obs/（配布版では同梱物の obs/）にある
「AEGIS用プロファイル」とシーンコレクション「AEGIS」。OBS の設定フォルダ
（%APPDATA%/obs-studio）へ直接写し、OBS 自身のインポート画面は使わない。
OBS は終わるときに設定を書き戻すので、OBS が開いているあいだは入れない。

画面（Qt）には依存しない。
"""
from __future__ import annotations

import configparser
import json
import os
import secrets
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import vrchat
from .paths import bundle_dir

PROFILE = "AEGIS用プロファイル"
COLLECTION = "AEGIS"
COLLECTION_FILE = "AEGIS.json"
DOWNLOAD_URL = "https://obsproject.com/download"
SPOUT_PLUGIN_URL = "https://github.com/Off-World-Live/obs-spout2-plugin/releases"
# 入れ直しても、その人が決めた録画の保存先は引き継ぐ
_KEEP_KEYS = [("SimpleOutput", "FilePath"), ("AdvOut", "RecFilePath"), ("AdvOut", "FFFilePath")]

# 録画のエンコーダ（OBS の「出力（基本）」の値）。PC の GPU に合わせて入れるときに選ぶ。
ENCODERS = {
    "nvidia": ("nvenc", "NVIDIA NVENC"),
    "amd": ("amd", "AMD AMF"),
    "intel": ("qsv", "Intel QuickSync"),
    None: ("x264", "ソフトウェア (x264)"),
}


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


def gpu_names() -> list[str]:
    """この PC のグラフィックスの名前。Windows 以外と、読めなかったときは空。"""
    if sys.platform != "win32":
        return []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-CimInstance Win32_VideoController | ForEach-Object { $_.Name }"],
            capture_output=True, text=True, errors="replace", timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def gpu_vendor(names: list[str]) -> str | None:
    """録画に使う GPU の作り手。NVIDIA → AMD → Intel の順に選び、どれも無ければ None（ソフトウェア）。"""
    low = " ".join(names).lower()
    if "nvidia" in low:
        return "nvidia"
    if "amd" in low or "radeon" in low:
        return "amd"
    if "intel" in low:
        return "intel"
    return None


def encoder_for(vendor: str | None) -> tuple[str, str]:
    """(OBS に書く値, 人に見せる名前)"""
    return ENCODERS.get(vendor, ENCODERS[None])


def default_record_dir() -> Path:
    """OBS が最初に使う録画の保存先（各自の「ビデオ」フォルダ）。"""
    return Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Videos"


def record_dir(cfg: Path | None = None) -> Path | None:
    """AEGIS 用プロファイルの録画の保存先。設定が入っていなければ None。"""
    ini = _profile_dir(cfg or config_dir()) / "basic.ini"
    if not ini.is_file():
        return None
    v = _read_ini(ini).get("SimpleOutput", "FilePath", fallback="").strip()
    return Path(v) if v else default_record_dir()


def record_encoder(cfg: Path | None = None) -> str | None:
    """AEGIS 用プロファイルの録画エンコーダ（OBS に書いてある値）。"""
    ini = _profile_dir(cfg or config_dir()) / "basic.ini"
    if not ini.is_file():
        return None
    return _read_ini(ini).get("SimpleOutput", "RecEncoder", fallback=None)


def encoder_label(value: str | None) -> str:
    for v, name in ENCODERS.values():
        if v == value:
            return name
    return value or "不明"


def _write_profile(cfg: Path, values: dict[tuple[str, str], str]) -> None:
    path = _profile_dir(cfg) / "basic.ini"
    ini = _read_ini(path)
    for (s, k), v in values.items():
        if not ini.has_section(s):
            ini.add_section(s)
        ini.set(s, k, v)
    with open(path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        ini.write(f, space_around_delimiters=False)


def set_record_dir(folder: Path, cfg: Path | None = None) -> None:
    """録画の保存先を AEGIS 用プロファイルに書く。OBS が閉じているときだけ呼ぶ。"""
    cfg = cfg or config_dir()
    if not (_profile_dir(cfg) / "basic.ini").is_file():
        raise ObsError("先に AEGIS の録画設定を OBS に入れてください。")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        _write_profile(cfg, {("SimpleOutput", "FilePath"): str(folder)})
    except OSError as e:
        raise ObsError(f"録画の保存先を変えられませんでした。\n場所: {folder}\n{e}") from e


def latest_recording(folder: Path | None) -> Path | None:
    """保存先でいちばん新しい mp4。無ければ None。"""
    if folder is None or not folder.is_dir():
        return None
    try:
        files = [p for p in folder.iterdir() if p.suffix.lower() == ".mp4" and p.is_file()]
    except OSError:
        return None
    return max(files, key=lambda p: p.stat().st_mtime, default=None)


def is_running() -> bool:
    if sys.platform != "win32":
        return False
    out = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH", "/FO", "CSV"],
        capture_output=True, text=True, errors="replace", creationflags=subprocess.CREATE_NO_WINDOW,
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


def install(src: Path | None = None, cfg: Path | None = None, encoder: str | None = None) -> Installed:
    """設定を OBS の設定フォルダへ写す。前からあったものは日時つきの名前で残す。

    encoder を渡すと、録画のエンコーダをそれに書き換える（PC の GPU に合わせる）。
    """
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
        if encoder:
            kept[("SimpleOutput", "RecEncoder")] = encoder
            kept[("SimpleOutput", "StreamEncoder")] = encoder
        if kept:
            _write_profile(cfg, kept)
        collection.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_collection, collection)
    except OSError as e:
        raise ObsError(f"OBS の設定フォルダに書き込めませんでした。\n場所: {cfg}\n{e}") from e
    return Installed(profile, collection, backups)


# ------------------------------------------------------------------ obs-websocket（ADR 0206）

WEBSOCKET_PORT = 4455


@dataclass(frozen=True)
class Websocket:
    enabled: bool
    port: int
    password: str | None  # パスワードを掛けていなければ None


def websocket_config(cfg: Path | None = None) -> Path:
    """obs-websocket（OBS 同梱）の設定。OBS 30 以降はここに置く。"""
    return (cfg or config_dir()) / "plugin_config" / "obs-websocket" / "config.json"


def _read_websocket(path: Path) -> dict:
    try:
        d = json.loads(path.read_text(encoding="utf-8-sig"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def websocket(cfg: Path | None = None) -> Websocket:
    d = _read_websocket(websocket_config(cfg))
    port = d.get("server_port")
    password = d.get("server_password") if d.get("auth_required", True) else None
    return Websocket(
        enabled=d.get("server_enabled") is True,
        port=port if isinstance(port, int) and 0 < port < 65536 else WEBSOCKET_PORT,
        password=password or None,
    )


def enable_websocket(cfg: Path | None = None) -> bool:
    """OBS から録画を操作できるよう、WebSocket サーバーを有効にする。OBS が閉じているときだけ呼ぶ。

    その人が決めたポートとパスワードはそのまま使う。パスワードが無ければ作って掛ける
    （サーバーは PC の外からも届くので、掛けずには開けない）。書き換えたら True。
    """
    path = websocket_config(cfg)
    d = _read_websocket(path)
    want = dict(d)
    want["server_enabled"] = True
    want["first_load"] = False
    want.setdefault("alerts_enabled", False)
    if not d.get("server_password"):
        want["server_password"] = secrets.token_urlsafe(18)
        want["auth_required"] = True
    if want == d:
        return False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(want, indent=4), encoding="utf-8")
    except OSError as e:
        raise ObsError(f"OBS の WebSocket の設定を書けませんでした。\n場所: {path}\n{e}") from e
    return True


def close() -> bool:
    """開いている OBS を、OBS 自身の「終了」と同じ形で閉じる（強制終了はしない）。閉じる指示を出せたら True。"""
    if sys.platform != "win32" or not is_running():
        return False
    # /F を付けない taskkill は窓に WM_CLOSE を送る。OBS は設定を書き戻してから終わる。
    r = subprocess.run(["taskkill", "/IM", "obs64.exe"], capture_output=True, text=True, errors="replace",
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0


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


@dataclass(frozen=True)
class Readiness:
    """撮影の準備がどこまで済んでいるか（初回セットアップの案内に出す）。"""
    exe: Path | None
    spout: bool
    installed: bool
    record_dir: Path | None
    encoder: str | None
    camera_path: bool = False
    camera_path_outdated: bool = False  # 前の版（古いカメラ配置）のパスが入っている

    @property
    def remaining(self) -> int:
        """まだ済んでいない手順の数（OBS・Spout2・録画設定・VRChat のカメラパス）。"""
        return (self.exe is None) + (not self.spout) + (not self.installed) + (not self.camera_path)


def readiness(cfg: Path | None = None) -> Readiness:
    exe = find_obs()
    cam = vrchat.install_state()
    return Readiness(
        exe=exe,
        spout=exe is not None and has_spout_plugin(exe),
        installed=is_installed(cfg),
        record_dir=record_dir(cfg),
        encoder=record_encoder(cfg),
        camera_path=cam == "ok",
        camera_path_outdated=cam == "outdated",
    )
