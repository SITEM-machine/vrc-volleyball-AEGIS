"""AEGIS のロゴ一式を作る（案 D: ボール＋分節リング＋盾）。

形と色はこのファイルが正本。SVG を書き、Qt で PNG と .ico に描き出す。
使い方（リポジトリのどこからでも）: python docs/logo/build_logo.py
文字は Windows の Bahnschrift をアウトライン化して SVG に埋めるので、フォントが無い環境でも同じ形で見える。
"""
from __future__ import annotations

import math
import struct
import sys
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QFont, QGuiApplication, QImage, QPainter, QPainterPath, QTransform
from PySide6.QtSvg import QSvgRenderer

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = HERE / "out"
APP_ASSETS = REPO / "apps" / "studio" / "aegis" / "assets"
APP_ICO = REPO / "apps" / "studio" / "packaging" / "aegis.ico"

DARK = dict(bg="#0B0F14", steel="#A9B4C4", gun="#3A4553", sig="#3FE0D0", dim="#6B7686")
LIGHT = dict(bg="#EEF1F5", steel="#2A323D", gun="#9AA5B4", sig="#0FA89A", dim="#6B7686")
ICON_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
C = 100.0  # 図の中心（200×200）


def _pt(r: float, deg: float) -> str:
    a = math.radians(deg)
    return f"{C + r * math.cos(a):.2f} {C + r * math.sin(a):.2f}"


def _seams(r: float) -> str:
    """ボールの縫い目。3 本を 120° ずつ回し、中心の盾にかからないよう縁寄りを通す。"""
    d = []
    for k in range(3):
        a = -135 + 120 * k
        d.append(f"M{_pt(r, a)} C{_pt(r * 0.50, a + 30)} {_pt(r * 0.50, a + 70)} {_pt(r, a + 100)}")
    return " ".join(d)


def _shield(cx: float, cy: float, s: float) -> str:
    """角ばった盾。s は幅の半分。"""
    pts = [(0, -1.08), (1, -0.75), (1, 0.15), (0, 1.15), (-1, 0.15), (-1, -0.75)]
    return "M" + " L".join(f"{cx + x * s:.2f} {cy + y * s:.2f}" for x, y in pts) + " Z"


def mark(c: dict, detail: str = "full") -> str:
    """マーク本体（200×200 の中身）。detail: full / mid（32px 前後）/ min（16〜24px）。"""
    if detail == "min":
        return (
            f'<circle cx="100" cy="100" r="74" fill="none" stroke="{c["steel"]}" stroke-width="20"/>'
            f'<path d="{_shield(100, 100, 40)}" fill="{c["sig"]}"/>'
        )
    if detail == "mid":
        return (
            f'<circle cx="100" cy="100" r="86" fill="none" stroke="{c["gun"]}" stroke-width="10" stroke-dasharray="58 9.55"/>'
            f'<circle cx="100" cy="100" r="62" fill="none" stroke="{c["steel"]}" stroke-width="13"/>'
            f'<path d="{_shield(100, 100, 30)}" fill="{c["sig"]}"/>'
        )
    ticks = f'<path d="M100 4 V22 M100 178 V196 M4 100 H22 M178 100 H196" stroke="{c["sig"]}" stroke-width="5"/>'
    return (
        f'<circle cx="100" cy="100" r="84" fill="none" stroke="{c["gun"]}" stroke-width="6" stroke-dasharray="41.98 10"/>'
        f'<path d="{_seams(58)}" fill="none" stroke="{c["steel"]}" stroke-width="5" stroke-linecap="round"/>'
        f'<circle cx="100" cy="100" r="58" fill="none" stroke="{c["steel"]}" stroke-width="7"/>'
        f'<path d="{_shield(100, 101, 21)}" fill="{c["sig"]}"/>'
        + ticks
    )


def icon_svg(detail: str) -> str:
    """アプリアイコン: 暗い角丸の地にマークを置く。"""
    c = DARK
    inset = {"full": 22, "mid": 14, "min": 10}[detail]
    k = (200 - 2 * inset) / 200
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">'
        f'<rect x="0" y="0" width="200" height="200" rx="40" fill="{c["bg"]}"/>'
        f'<g transform="translate({inset} {inset}) scale({k:.4f})">{mark(c, detail)}</g></svg>'
    )


def _text_path(text: str, px: float, spacing: float, weight: QFont.Weight) -> QPainterPath:
    f = QFont("Bahnschrift")
    f.setPixelSize(int(px * 10))  # 大きく取ってから縮め、輪郭を細かく保つ
    f.setWeight(weight)
    f.setStretch(QFont.Stretch.SemiCondensed)
    f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing * 10)
    p = QPainterPath()
    p.addText(QPointF(0, 0), f, text)
    p.translate(-p.boundingRect().left(), 0)
    return QTransform().scale(0.1, 0.1).map(p)


def _path_d(p: QPainterPath, dx: float, dy: float) -> str:
    out, i, n = [], 0, p.elementCount()
    while i < n:
        e = p.elementAt(i)
        if e.type == QPainterPath.ElementType.MoveToElement:
            out.append(f"M{e.x + dx:.1f} {e.y + dy:.1f}")
        elif e.type == QPainterPath.ElementType.LineToElement:
            out.append(f"L{e.x + dx:.1f} {e.y + dy:.1f}")
        elif e.type == QPainterPath.ElementType.CurveToElement:
            c1, c2 = p.elementAt(i + 1), p.elementAt(i + 2)
            out.append(f"C{e.x + dx:.1f} {e.y + dy:.1f} {c1.x + dx:.1f} {c1.y + dy:.1f} {c2.x + dx:.1f} {c2.y + dy:.1f}")
            i += 2
        i += 1
    return "".join(out) + "Z"


def _centered(p: QPainterPath, cx: float, baseline: float) -> str:
    # 字間は最後の字の後ろにも付くので、見た目の幅（輪郭の幅）で中央に置く
    b = p.boundingRect()
    return _path_d(p, cx - b.width() / 2 - b.left(), baseline)


def lockup_svg(c: dict, transparent: bool) -> str:
    """マークの下に AEGIS、その下に DEFENSE ANALYSIS SYSTEM。"""
    W, H = 400, 360
    word = _text_path("AEGIS", 52, 22, QFont.Weight.DemiBold)
    sub = _text_path("DEFENSE ANALYSIS SYSTEM", 12.5, 5.2, QFont.Weight.Normal)
    bg = "" if transparent else f'<rect width="{W}" height="{H}" fill="{c["bg"]}"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">{bg}'
        f'<g transform="translate(110 16) scale(0.9)">{mark(c)}</g>'
        f'<path d="{_centered(word, W / 2, 270)}" fill="{c["steel"]}"/>'
        f'<path d="{_centered(sub, W / 2, 304)}" fill="{c["dim"]}"/>'
        "</svg>"
    )


def mark_svg(c: dict) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">{mark(c)}</svg>'


def render(svg: str, w: int, h: int | None = None) -> QImage:
    h = h or w
    r = QSvgRenderer(QByteArray(svg.encode("utf-8")))
    img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r.render(p, QRectF(0, 0, w, h))
    p.end()
    return img


def png_bytes(img: QImage) -> bytes:
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def icon_detail(size: int) -> str:
    return "min" if size <= 24 else "mid" if size <= 48 else "full"


def write_ico(path: Path, images: dict[int, bytes]) -> None:
    """PNG を入れた .ico（Vista 以降の形式）。"""
    sizes = sorted(images)
    head = struct.pack("<HHH", 0, 1, len(sizes))
    off = 6 + 16 * len(sizes)
    entries, blobs = b"", b""
    for s in sizes:
        data = images[s]
        entries += struct.pack("<BBBBHHII", s % 256, s % 256, 0, 0, 1, 32, len(data), off + len(blobs))
        blobs += data
    path.write_bytes(head + entries + blobs)


def main() -> None:
    QGuiApplication.instance() or QGuiApplication(sys.argv)
    OUT.mkdir(exist_ok=True)
    APP_ASSETS.mkdir(exist_ok=True)

    files = {
        "aegis-mark-dark.svg": mark_svg(DARK),
        "aegis-mark-light.svg": mark_svg(LIGHT),
        "aegis-lockup-dark.svg": lockup_svg(DARK, transparent=False),
        "aegis-lockup-light.svg": lockup_svg(LIGHT, transparent=False),
        "aegis-lockup-dark-transparent.svg": lockup_svg(DARK, transparent=True),
        "aegis-lockup-light-transparent.svg": lockup_svg(LIGHT, transparent=True),
        "aegis-icon.svg": icon_svg("full"),
        "aegis-icon-mid.svg": icon_svg("mid"),
        "aegis-icon-min.svg": icon_svg("min"),
    }
    for name, svg in files.items():
        (OUT / name).write_text(svg, encoding="utf-8")
    for name in ("aegis-lockup-dark", "aegis-lockup-light", "aegis-lockup-dark-transparent", "aegis-lockup-light-transparent"):
        render(files[name + ".svg"], 1600, 1440).save(str(OUT / f"{name}.png"))
    render(files["aegis-mark-dark.svg"], 1024).save(str(OUT / "aegis-mark-dark.png"))
    render(files["aegis-mark-light.svg"], 1024).save(str(OUT / "aegis-mark-light.png"))
    render(files["aegis-icon.svg"], 1024).save(str(OUT / "aegis-icon-1024.png"))

    pngs = {s: png_bytes(render(icon_svg(icon_detail(s)), s)) for s in ICON_SIZES}
    write_ico(APP_ICO, pngs)
    for s in (16, 24, 32, 48, 64, 128, 256):
        (APP_ASSETS / f"icon_{s}.png").write_bytes(pngs[s])
    print("書き出しました:", OUT, APP_ICO, APP_ASSETS)


if __name__ == "__main__":
    main()
