"""画面のアイコン。絵文字や記号の文字は使わず、assets/icons/ の画像に色を付けて描く。

「▶ ✓ 💬」などの文字は Windows のフォントによってカラー絵文字になったり形が変わったりして見づらいため、
アイコンはすべてここを通す。画像は Lucide の形を黒で描いた型（docs/icons/build_icons.py で作る）で、
色はここで塗る。名前は Lucide の名前のまま（"check"、"arrow-left" など）。
"""
from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap

DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"
SCALE = 3  # 高 DPI の画面でもぼやけないよう、表示の 3 倍の細かさで作る
DISABLED = "#B5BAC6"


@lru_cache(maxsize=None)
def _mask(name: str) -> QImage:
    img = QImage(str(DIR / f"{name}.png"))
    if img.isNull():
        raise FileNotFoundError(f"アイコン {name} がありません（docs/icons/build_icons.py）")
    return img


@lru_cache(maxsize=None)
def _image(name: str, color: str, size: int) -> QImage:
    px = size * SCALE
    img = _mask(name).scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(img.rect(), QColor(color))
    p.end()
    return img


def pixmap(name: str, color: str, size: int) -> QPixmap:
    """色を付けたアイコン。size は画面上の大きさ（px）。"""
    pm = QPixmap.fromImage(_image(name, color, size))
    pm.setDevicePixelRatio(SCALE)
    return pm


def icon(name: str, color: str, size: int = 18) -> QIcon:
    """ボタンに載せるアイコン。押せないときは薄い色にする。"""
    ic = QIcon()
    ic.addPixmap(pixmap(name, color, size), QIcon.Mode.Normal)
    ic.addPixmap(pixmap(name, DISABLED, size), QIcon.Mode.Disabled)
    return ic


@lru_cache(maxsize=None)
def img_tag(name: str, color: str, size: int = 16) -> str:
    """リッチテキストの中に置くアイコン（<img>）。文の頭の印などに使う。"""
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    _image(name, color, size).save(buf, "PNG")
    data = base64.b64encode(bytes(ba)).decode("ascii")
    return f'<img src="data:image/png;base64,{data}" width="{size}" height="{size}" style="vertical-align: middle;">'


def size(n: int) -> QSize:
    return QSize(n, n)
