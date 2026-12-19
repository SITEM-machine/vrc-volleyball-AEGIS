"""録画アカウントの VRChat で、ほかの人のアバターを表示するか非表示（ロボットの見た目）にするかを切り替える。

見下ろしでは、ボールに似た色（緑・赤と白）や光る飾りのアバターへボールの追跡が移ることがある。
録画アカウントから見た全員のアバターを非表示にすると、見た目がそろい、その誤判定が減る見込み（ADR 0250）。
選ぶのは頼む人で、撮影ごとに選べる（既定は表示）。

VRChat の Safety の設定は、レジストリ HKCU\\Software\\VRChat\\VRChat の
CustomTrustLevel_<ランク>_CanUseCustomAvatar（Unity の PlayerPrefs なので、名前の後ろに _h<数字> が付く、
DWORD の 0/1）にある。ランクはフレンド・ビジターから信頼度の高い人まで別々に持つ。
VRChat は起動時に読み、終了時に書き戻すので、切り替えは VRChat が止まっているあいだ（起動の直前）に行う。

- 非表示にするとき: いまの値を退避ファイルに残し（すでに退避があれば残さない＝元の値を守る）、
  自分（LocalPlayer）以外の全ランクを 0 にする。
- 表示にするとき: 退避があれば元の値に戻して退避を消す。無ければ何もしない（利用者が入れた設定を変えない）。

画面（Qt）には依存しない。Windows 以外では何もしない。
"""
from __future__ import annotations

import json
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..paths import app_home

log = logging.getLogger(__name__)

REG_PATH = r"Software\VRChat\VRChat"
NAME = re.compile(r"^CustomTrustLevel_(?P<rank>[A-Za-z0-9]+)_CanUseCustomAvatar(?:_h\d+)?$")
KEEP_RANKS = ("LocalPlayer",)  # 自分の見た目は変えない（録画には写らない）
SHOW, HIDE = "show", "hide"


class Registry(Protocol):
    def values(self) -> dict[str, int]: ...  # CanUseCustomAvatar の名前 → 値
    def set(self, name: str, value: int) -> None: ...


@dataclass
class Result:
    changed: int = 0
    ok: bool = True
    text: str = ""


class WinRegistry:
    """本物のレジストリ（Windows のみ）。"""

    def values(self) -> dict[str, int]:
        import winreg

        out: dict[str, int] = {}
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH)
        except OSError:
            return out
        with key:
            i = 0
            while True:
                try:
                    name, value, kind = winreg.EnumValue(key, i)
                except OSError:
                    break
                i += 1
                if NAME.match(name) and kind == winreg.REG_DWORD:
                    out[name] = int(value)
        return out

    def set(self, name: str, value: int) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(value))


def backup_path() -> Path:
    return app_home() / "recorder" / "avatar_safety_backup.json"


def _load(path: Path) -> dict[str, int] | None:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    return {str(k): int(v) for k, v in d.items() if isinstance(v, int)}


def _targets(values: dict[str, int]) -> list[str]:
    return sorted(n for n in values if NAME.match(n).group("rank") not in KEEP_RANKS)  # type: ignore[union-attr]


def apply(mode: str, reg: Registry | None = None, backup: Path | None = None) -> Result:
    """VRChat を起動する直前に呼ぶ。mode は SHOW か HIDE。失敗しても撮影は続けられるので、例外は投げない。"""
    if reg is None:
        if sys.platform != "win32":
            return Result(text="")
        reg = WinRegistry()
    backup = backup or backup_path()
    try:
        if mode == HIDE:
            return _hide(reg, backup)
        return _restore(reg, backup)
    except OSError as e:
        log.exception("アバターの表示の設定を変えられませんでした")
        return Result(ok=False, text=f"VRChat のアバターの表示の設定を変えられませんでした（{e}）")


def _hide(reg: Registry, backup: Path) -> Result:
    values = reg.values()
    names = _targets(values)
    if not names:
        return Result(ok=False, text="VRChat の Safety の設定が見つからず、アバターを非表示にできませんでした"
                                     "（一度 VRChat の Safety の画面を開くと作られます）")
    if _load(backup) is None:  # 前の撮影の退避が残っていれば、それが元の値
        backup.parent.mkdir(parents=True, exist_ok=True)
        tmp = backup.with_suffix(".tmp")
        tmp.write_text(json.dumps({n: values[n] for n in names}, indent=2), encoding="utf-8")
        tmp.replace(backup)
    changed = 0
    for n in names:
        if values[n] != 0:
            reg.set(n, 0)
            changed += 1
    log.info("アバターを非表示にしました（%d 個の値を 0 に）", changed)
    return Result(changed=changed, text="ほかの人のアバターを非表示にして入ります（ロボットの見た目）")


def _restore(reg: Registry, backup: Path) -> Result:
    saved = _load(backup)
    if saved is None:
        return Result()
    values = reg.values()
    changed = 0
    for n, v in saved.items():
        if n in values and values[n] != v:
            reg.set(n, v)
            changed += 1
    backup.unlink(missing_ok=True)
    log.info("アバターの表示の設定を元に戻しました（%d 個）", changed)
    return Result(changed=changed, text="ほかの人のアバターを表示する設定に戻しました" if changed else "")
