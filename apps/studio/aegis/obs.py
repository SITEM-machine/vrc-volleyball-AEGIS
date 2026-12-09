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

from . import test_recordings, vrchat
from .paths import bundle_dir

PROFILE = "AEGIS用プロファイル"
COLLECTION = "AEGIS"
COLLECTION_FILE = "AEGIS.json"
DOWNLOAD_URL = "https://obsproject.com/download"
SPOUT_PLUGIN_URL = "https://github.com/Off-World-Live/obs-spout2-plugin/releases"
# 入れ直しても、その人が決めた録画の保存先は引き継ぐ
_KEEP_KEYS = [("SimpleOutput", "FilePath"), ("AdvOut", "RecFilePath"), ("AdvOut", "FFFilePath")]

# 録画のエンコーダ（AEGIS の中での呼び名, 人に見せる名前）。PC の GPU に合わせて入れるときに選ぶ。
ENCODERS = {
    "nvidia": ("nvenc", "NVIDIA NVENC"),
    "amd": ("amd", "AMD AMF"),
    "intel": ("qsv", "Intel QuickSync"),
    None: ("x264", "ソフトウェア (x264)"),
}

# 出力は「詳細」モードで使う（ADR 0227）。「基本」モードは NVENC の 2 パス圧縮と先読みを外せず、
# 録画中に VR へ映像を送るヘッドセット（PICO Connect など）と圧縮装置を取り合うため。
# 呼び名 → OBS のエンコーダ ID と、その設定（recordEncoder.json / streamEncoder.json に書く）
_CBR = {"rate_control": "CBR", "bitrate": 6000, "keyint_sec": 0}
ENCODER_IDS = {
    "nvenc": ("obs_nvenc_h264_tex", {**_CBR, "preset": "p5", "tune": "hq", "multipass": "disabled",
                                      "lookahead": False, "profile": "high", "bf": 2}),
    "amd": ("h264_texture_amf", {**_CBR, "preset": "quality", "profile": "high"}),
    "qsv": ("obs_qsv11_v2", {**_CBR, "profile": "high"}),
    "x264": ("obs_x264", {**_CBR, "preset": "veryfast", "profile": "high"}),
}
_ENCODER_FILES = ("recordEncoder.json", "streamEncoder.json")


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
    cp = _read_ini(ini)
    v = cp.get(*_REC_PATH_KEY, fallback="").strip() if _is_advanced(cp) else ""
    v = v or cp.get("SimpleOutput", "FilePath", fallback="").strip()
    return Path(v) if v else default_record_dir()


def record_encoder(cfg: Path | None = None) -> str | None:
    """AEGIS 用プロファイルの録画エンコーダ（AEGIS の中での呼び名。知らないものは OBS の値のまま）。"""
    ini = _profile_dir(cfg or config_dir()) / "basic.ini"
    if not ini.is_file():
        return None
    cp = _read_ini(ini)
    if not _is_advanced(cp):  # 前の版で入れた「基本」モードの設定
        return cp.get("SimpleOutput", "RecEncoder", fallback=None)
    v = cp.get("AdvOut", "RecEncoder", fallback=None)
    return next((name for name, (eid, _) in ENCODER_IDS.items() if eid == v), v)


_REC_PATH_KEY = ("AdvOut", "RecFilePath")


def _is_advanced(cp: configparser.RawConfigParser) -> bool:
    return cp.get("Output", "Mode", fallback="Simple").strip().lower() == "advanced"


def needs_upgrade(cfg: Path | None = None) -> bool:
    """前の版で入れた「基本」モードの録画設定のままか（入れ直すと軽い設定になる）。"""
    ini = _profile_dir(cfg or config_dir()) / "basic.ini"
    return ini.is_file() and not _is_advanced(_read_ini(ini))


def upgrade(cfg: Path | None = None) -> bool:
    """「基本」モードのままなら、録画の保存先とエンコーダを引き継いで今の設定を入れ直す。OBS が閉じているときだけ呼ぶ。

    入れ直したら True。
    """
    cfg = cfg or config_dir()
    if not needs_upgrade(cfg):
        return False
    enc = record_encoder(cfg)
    install(cfg=cfg, encoder=enc if enc in ENCODER_IDS else None)
    return True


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
        _write_profile(cfg, {("SimpleOutput", "FilePath"): str(folder), _REC_PATH_KEY: str(folder)})
    except OSError as e:
        raise ObsError(f"録画の保存先を変えられませんでした。\n場所: {folder}\n{e}") from e


def latest_recording(folder: Path | None) -> Path | None:
    """保存先でいちばん新しい mp4。無ければ None。テスト撮影の録画（まだ消せていないもの）は除く。"""
    if folder is None or not folder.is_dir():
        return None
    tests = test_recordings.keys()
    try:
        files = [p for p in folder.iterdir()
                 if p.suffix.lower() == ".mp4" and p.is_file() and test_recordings.key(p) not in tests]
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
            # 「基本」モードで決めた保存先は、「詳細」モードの保存先にも引き継ぐ
            simple_dir = kept.get(("SimpleOutput", "FilePath"), "").strip()
            if simple_dir and (not _is_advanced(old) or not kept.get(_REC_PATH_KEY, "").strip()):
                kept[_REC_PATH_KEY] = simple_dir
        for p in (profile, collection):
            if p.exists():
                b = p.with_name(f"{p.stem}.bak-{stamp}{p.suffix}")
                p.rename(b)
                backups.append(b)

        shutil.copytree(src_profile, profile)
        if encoder:
            kept[("SimpleOutput", "RecEncoder")] = encoder
            kept[("SimpleOutput", "StreamEncoder")] = encoder
            if encoder in ENCODER_IDS:
                eid, settings = ENCODER_IDS[encoder]
                kept[("AdvOut", "RecEncoder")] = eid
                kept[("AdvOut", "Encoder")] = eid
                for name in _ENCODER_FILES:
                    (profile / name).write_text(json.dumps(settings), encoding="utf-8")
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

    @property
    def remaining(self) -> int:
        """まだ済んでいない手順の数（OBS・Spout2・録画設定）。VRChat のカメラドリーのパスは
        「録画できる状態にする」が毎回同梱のものを読み込ませるので、手順に数えない。"""
        return (self.exe is None) + (not self.spout) + (not self.installed)


def readiness(cfg: Path | None = None) -> Readiness:
    exe = find_obs()
    return Readiness(
        exe=exe,
        spout=exe is not None and has_spout_plugin(exe),
        installed=is_installed(cfg),
        record_dir=record_dir(cfg),
        encoder=record_encoder(cfg),
    )
