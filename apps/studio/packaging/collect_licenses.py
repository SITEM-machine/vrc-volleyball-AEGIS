"""配布物に同梱する第三者ライセンスを packaging/licenses に集める（ADR 0191）。

ビルド用の仮想環境の Python で実行する（そこに入っている版のライセンス文を取るため）。
"""
from __future__ import annotations

import shutil
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "licenses"

# 配布物に入る実行時の依存（ビルド用の道具やテスト用は入らないので載せない）
PACKAGES = ["numpy", "scipy", "opencv-python-headless", "PySide6-Essentials", "shiboken6"]
LICENSE_HINTS = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS")
# wheel にライセンス文そのものが入っていないもの（Qt は商用版の文しか入っていない）へ足す全文
EXTRA_TEXTS = {
    "PySide6_Essentials": ["LGPL-3.0.txt", "GPL-3.0.txt"],
    "shiboken6": ["LGPL-3.0.txt", "GPL-3.0.txt"],
}


def _license_files(dist: metadata.Distribution) -> list[Path]:
    out = []
    for f in dist.files or []:
        name = Path(str(f)).name.upper()
        parts = Path(str(f)).parts
        in_meta = parts and parts[0].endswith(".dist-info")
        in_cv2 = parts and parts[0] == "cv2" and len(parts) == 2  # OpenCV が同梱する ffmpeg などの文
        if (in_meta or in_cv2) and name.startswith(LICENSE_HINTS):
            out.append(Path(dist.locate_file(f)))
    return out


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    lines = [
        "AEGIS が同梱している第三者ソフトウェア",
        "==========================================",
        "",
        "各ソフトのライセンス文は、このフォルダの同じ名前のサブフォルダにあります。",
        "LGPL のソフト（Qt for Python / FFmpeg）は差し替えられる別ファイル（DLL・exe）のまま置いています。",
        "",
    ]

    py = Path(sys.base_prefix) / "LICENSE.txt"
    (OUT / "Python").mkdir()
    shutil.copy2(py, OUT / "Python" / "LICENSE.txt")
    lines.append(f"- Python {sys.version.split()[0]}  (PSF License)")

    for name in PACKAGES:
        dist = metadata.distribution(name)
        files = _license_files(dist)
        if not files:
            raise SystemExit(f"{name} のライセンス文が見つかりません")
        d = OUT / dist.metadata["Name"]
        d.mkdir()
        for f in files:
            shutil.copy2(f, d / f.name)
        for t in EXTRA_TEXTS.get(dist.metadata["Name"], []):
            shutil.copy2(HERE / "license-texts" / t, d / t)
        lic = dist.metadata.get("License-Expression") or (dist.metadata.get("License") or "").splitlines()[0]
        if dist.metadata["Name"] in EXTRA_TEXTS:
            lic = "LGPL-3.0-only として利用"
        lines.append(f"- {dist.metadata['Name']} {dist.version}  ({lic[:80]})")

    ff = HERE / "ffmpeg"
    if (ff / "LICENSE-ffmpeg.txt").exists():
        (OUT / "FFmpeg").mkdir()
        for f in ff.glob("*.txt"):
            shutil.copy2(f, OUT / "FFmpeg" / f.name)
        lines.append("- FFmpeg（LGPL ビルド）  (LGPL-3.0-or-later)  ソースの入手先は FFmpeg/SOURCE.txt")

    icons = HERE.parent / "aegis" / "assets" / "icons" / "LICENSE-lucide.txt"
    (OUT / "Lucide").mkdir()
    shutil.copy2(icons, OUT / "Lucide" / icons.name)
    lines.append("- Lucide のアイコン（画面のアイコン）  (ISC、一部 MIT)")

    lines += ["", "インストーラーは Inno Setup で作っています。Copyright (C) 1997-2026 Jordan Russell, Martijn Laan. https://jrsoftware.org/"]
    (OUT / "THIRD-PARTY-NOTICES.txt").write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
