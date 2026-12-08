"""アプリで使うアイコン画像を作る。

絵文字や「▶ ✓ ↻」などの記号は、Windows のフォントによってカラー絵文字になったり形が変わったりするため、
画面のアイコンはすべて画像にする。形は Lucide（https://lucide.dev 、ISC ライセンス）の SVG を
docs/icons/lucide/ に写して正本とし、ここで黒い PNG（形の型）に描き出す。色はアプリが描くときに付ける（aegis/ui/icons.py）。

使い方（リポジトリのどこからでも）: python docs/icons/build_icons.py
アイコンを足すときは、Lucide の SVG を docs/icons/lucide/ に置いてからこれを流す。
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QGuiApplication, QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
SRC = HERE / "lucide"
OUT = HERE.parents[1] / "apps" / "studio" / "aegis" / "assets" / "icons"
SIZE = 192  # 64px で 3 倍の画面まで、くっきり出せる大きさ
FILLED = {"play", "pause", "circle"}  # 線ではなく塗りつぶして使うもの（再生ボタンや録画中の丸）


def render(svg: str, filled: bool) -> QImage:
    svg = svg.replace("currentColor", "black")
    if filled:
        svg = re.sub(r'fill="none"', 'fill="black"', svg, count=1)
    img = QImage(SIZE, SIZE, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(p, QRectF(0, 0, SIZE, SIZE))
    p.end()
    return img


def main() -> None:
    QGuiApplication.instance() or QGuiApplication(sys.argv)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.png"):
        old.unlink()
    for svg in sorted(SRC.glob("*.svg")):
        render(svg.read_text(encoding="utf-8"), svg.stem in FILLED).save(str(OUT / f"{svg.stem}.png"))
        print(svg.stem)
    shutil.copy2(SRC / "LICENSE", OUT / "LICENSE-lucide.txt")


if __name__ == "__main__":
    main()
