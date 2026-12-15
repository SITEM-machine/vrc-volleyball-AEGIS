"""VRChat の窓への入力とスクリーンショット（Windows 専用）。

VRChat の OSC にはカメラを開く・メニューを操作する手段が無いので、録画係は人と同じように
窓を前面に出してキーとクリックを送る。キーは SendInput のスキャンコード（VRChat は仮想キーを受けない）、
クリックはメイン画面の絶対座標で送る（VRChat の窓はメイン画面に置く前提）。

座標はどれも窓の中（クライアント領域）の座標。画素は BGRA（Windows の並び）のまま扱う。
見比べ（diff / closest）は画素の並びだけを見る純粋な処理で、どの OS でも動く。
"""
from __future__ import annotations

import struct
import sys
import time
import zlib
from pathlib import Path

from ..paths import bundle_dir

WINDOW_TITLE = "VRChat"
WINDOW_CLASS = "UnityWndClass"

# スキャンコード（拡張キーは True）
SCAN = {
    "esc": (0x01, False), "tab": (0x0F, False), "enter": (0x1C, False), "space": (0x39, False),
    "lshift": (0x2A, False), "rshift": (0x36, False), "f12": (0x58, False),
    "up": (0x48, True), "down": (0x50, True), "left": (0x4B, True), "right": (0x4D, True),
    **{c: (s, False) for c, s in zip("1234567890", range(0x02, 0x0C))},
    **{c: (s, False) for c, s in zip("qwertyuiop", range(0x10, 0x1A))},
    **{c: (s, False) for c, s in zip("asdfghjkl", range(0x1E, 0x27))},
    **{c: (s, False) for c, s in zip("zxcvbnm", range(0x2C, 0x33))},
}
ALT_SCAN = 0x38


class InputError(Exception):
    """文面はそのまま人に見せる。"""


# ------------------------------------------------------------------ 見本と見比べ（どの OS でも動く）

def assets_dir() -> Path:
    b = bundle_dir()
    base = (b / "aegis" / "assets") if b is not None else Path(__file__).resolve().parents[1] / "assets"
    return base / "recorder"


def load_sample(name: str) -> bytes:
    """aegis/assets/recorder/<name>.bgra（見比べの見本。BGRA の画素をそのまま並べたもの）。"""
    return (assets_dir() / f"{name}.bgra").read_bytes()


def diff(a: bytes, b: bytes) -> float:
    """2 つの画素の並びの、1 バイトあたりの差の平均（0 で同じ、255 で正反対）。長さが違えば inf。"""
    if len(a) != len(b) or not a:
        return float("inf")
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def closest(image: bytes, samples: dict[str, bytes]) -> tuple[str, float]:
    """いちばん近い見本の名前と、その差。"""
    name = min(samples, key=lambda k: diff(image, samples[k]))
    return name, diff(image, samples[name])


def png(width: int, height: int, bgra: bytes) -> bytes:
    """BGRA の画素（上の行から）を PNG にする。"""
    def chunk(t: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    rows = bytearray()
    stride = width * 4
    for r in range(height):
        row = bgra[r * stride:(r + 1) * stride]
        px = bytearray(width * 3)
        px[0::3], px[1::3], px[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\0" + px
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b""))


# ------------------------------------------------------------------ Windows

_api = None


def _win():
    """user32 / gdi32 と構造体。最初に使うときに用意する（Windows 以外では InputError）。"""
    global _api
    if _api is not None:
        return _api
    if sys.platform != "win32":
        raise InputError("VRChat の窓の操作は Windows でだけ使えます。")
    import ctypes
    import ctypes.wintypes as wt

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32")
    # 画面の拡大率に関係なく、画素の座標で扱う（このプロセスの中だけの設定）
    user32.SetProcessDPIAware()

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wt.WORD), ("wScan", wt.WORD), ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                    ("dwExtraInfo", ctypes.c_size_t)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                    ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wt.DWORD), ("u", _U)]

    _api = dict(ctypes=ctypes, wt=wt, user32=user32, gdi32=gdi32, INPUT=INPUT, KEYBDINPUT=KEYBDINPUT,
                MOUSEINPUT=MOUSEINPUT)
    return _api


def find_window(title: str = WINDOW_TITLE, cls: str = WINDOW_CLASS) -> int | None:
    """見えている VRChat の窓のハンドル。無ければ None。"""
    w = _win()
    ctypes, wt, user32 = w["ctypes"], w["wt"], w["user32"]
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def each(h, _):
        if user32.IsWindowVisible(h):
            name = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(h, name, 256)
            text = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(h, text, 256)
            if text.value == title and name.value == cls:
                found.append(h)
        return True

    user32.EnumWindows(each, 0)
    return found[0] if found else None


def wait_window(timeout: float = 15.0, sleep=time.sleep, clock=time.monotonic) -> int | None:
    end = clock() + timeout
    while True:
        h = find_window()
        if h or clock() >= end:
            return h
        sleep(0.5)


def client_rect(hwnd: int) -> tuple[int, int, int, int]:
    """窓の中（クライアント領域）の、画面上の左上と幅・高さ。"""
    w = _win()
    ctypes, wt, user32 = w["ctypes"], w["wt"], w["user32"]
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    p = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    return p.x, p.y, r.right, r.bottom


def _send(inp) -> None:
    w = _win()
    ctypes, user32 = w["ctypes"], w["user32"]
    if user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(w["INPUT"])) != 1:
        raise InputError(f"VRChat に入力を送れませんでした（Windows のエラー {ctypes.get_last_error()}）。")


def _key(scan: int, up: bool, extended: bool = False) -> None:
    w = _win()
    flags = 0x0008 | (0x0002 if up else 0) | (0x0001 if extended else 0)  # SCANCODE | KEYUP | EXTENDEDKEY
    inp = w["INPUT"](type=1)
    inp.u.ki = w["KEYBDINPUT"](0, scan, flags, 0, 0)
    _send(inp)


def bring_to_front(hwnd: int, settle: float = 0.3) -> bool:
    """窓を前面に出す。出せたら True。"""
    user32 = _win()["user32"]
    # Alt を一度押して離すと、別のプロセスの窓でも前面に出しやすくなる
    _key(ALT_SCAN, False)
    _key(ALT_SCAN, True)
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    time.sleep(settle)
    return user32.GetForegroundWindow() == hwnd


def press(name: str, hold: float = 0.08) -> None:
    """キーを 1 回押す（前面の窓へ）。name は SCAN の名前。"""
    try:
        scan, ext = SCAN[name]
    except KeyError:
        raise InputError(f"送れないキーです: {name}") from None
    _key(scan, False, ext)
    time.sleep(hold)
    _key(scan, True, ext)


def click(hwnd: int, x: int, y: int, gap: float = 0.06) -> None:
    """窓の中の (x, y) を左クリックする。"""
    w = _win()
    user32 = w["user32"]
    x0, y0, _, _ = client_rect(hwnd)
    sw, sh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)  # メイン画面の大きさ
    ax, ay = int((x0 + x) * 65535 / (sw - 1)), int((y0 + y) * 65535 / (sh - 1))
    for flags in (0x8001, 0x0002, 0x0004):  # MOVE|ABSOLUTE, LEFTDOWN, LEFTUP
        inp = w["INPUT"](type=0)
        inp.u.mi = w["MOUSEINPUT"](ax, ay, 0, flags, 0, 0)
        _send(inp)
        time.sleep(gap)


def grab(hwnd: int, x: int = 0, y: int = 0, width: int | None = None, height: int | None = None) -> bytes:
    """窓の中の矩形の画素（BGRA、上の行から）。大きさを省くと窓の中全体。"""
    w = _win()
    ctypes, user32, gdi32 = w["ctypes"], w["user32"], w["gdi32"]
    x0, y0, cw, ch = client_rect(hwnd)
    width, height = width or cw, height or ch
    screen = user32.GetDC(0)
    mem = gdi32.CreateCompatibleDC(screen)
    bmp = gdi32.CreateCompatibleBitmap(screen, width, height)
    try:
        gdi32.SelectObject(mem, bmp)
        gdi32.BitBlt(mem, 0, 0, width, height, screen, x0 + x, y0 + y, 0x00CC0020)  # SRCCOPY
        info = struct.pack("<IiiHHIIiiII", 40, width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(width * height * 4)
        gdi32.GetDIBits(mem, bmp, 0, height, buf, info, 0)
        return buf.raw
    finally:
        gdi32.DeleteObject(bmp)
        gdi32.DeleteDC(mem)
        user32.ReleaseDC(0, screen)


def screenshot(hwnd: int, path: Path) -> Path:
    """窓の中全体を PNG で保存する。"""
    _, _, cw, ch = client_rect(hwnd)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png(cw, ch, grab(hwnd, 0, 0, cw, ch)))
    return path
