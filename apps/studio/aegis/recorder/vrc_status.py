"""録画アカウントの VRChat のステータス（色）を、人と同じ画面の操作で切り替える。

招待を受けて移動する前に「きいてみてね」（オレンジ）にして、ほかの人から招待やリクエストが
飛んでこないようにし、撮影を終えるときに「オンライン」（緑）へ戻す。VRChat の Web API へは
ログインせず、camera_open と同じく窓にキーとクリックを送る。ステータスの説明文は変えない。

1. Esc でメニュー（Launch Pad）を開く。左の「自分のプロフィール」のステータスの点の色で、いまの色を読む。
   すでにその色なら、メニューを閉じて終わり
2. ステータスを押すと「ステータスを更新」が開く。色の行を押して「更新」を押す
3. 変わったかは、VRChat が output_log に書く「API Update Status success status:ask me」
   （緑なら status:active）で確かめる。来なければ、メニューを開き直して点の色を見る
4. Esc でメニューを閉じる（ステータスの画面からでも 1 回で全部閉じる）

座標と色は VRChat の窓の中が 1280x720・日本語表示のときのもの（LAYOUT）。色は 1 点の RGB を
決まった色と見比べるだけで、見本の画像は使わない。録画は続けたいので、できなくても例外にせず False を返す。
"""
from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field

from . import vrc_input, vrc_log

log = logging.getLogger(__name__)

ASK, ACTIVE = "ask", "active"
NAMES = {ASK: "きいてみてね（オレンジ）", ACTIVE: "オンライン（緑）"}
# output_log の「API Update Status success status:<これ>」
LOG_WORDS = {ASK: "ask me", ACTIVE: "active"}
_UPDATED = re.compile(r"API Update Status success status:\s*(.+?)\s*$")

TRIES = 2
MENU_SETTLE = 1.5     # Esc でメニューが開くまで
DIALOG_SETTLE = 1.2   # ステータスを押して「ステータスを更新」が開くまで
CLICK_SETTLE = 0.5
UPDATE_WAIT = 6.0     # 更新を押してから output_log に書かれるまで
CLOSE_SETTLE = 1.0
POLL = 0.25
# RGB の各成分の差の合計がこれ以内なら、その色とみなす
COLOR_LIMIT = 90

# 点の色（RGB）
COLORS = {
    ASK: (235, 125, 0),
    ACTIVE: (47, 212, 22),
    "join": (0, 185, 255),   # だれでもおいで
    "busy": (201, 13, 39),   # 取り込み中
}
MENU_OPEN = (51, 215, 150)   # 左上の Esc のアイコン（メニューが開いていると緑になる）


@dataclass(frozen=True)
class Layout:
    """VRChat の窓の中（1280x720・日本語表示）で押す所・見る所。"""
    size: tuple[int, int] = (1280, 720)
    menu_icon: tuple[int, int] = (40, 41)        # 左上の Esc のアイコン
    status_tile: tuple[int, int] = (383, 349)    # Launch Pad の左「自分のプロフィール」→ ステータス
    status_dot: tuple[int, int] = (340, 350)     # そのステータスの色の点
    rows: dict = field(default_factory=lambda: {ACTIVE: (600, 302), ASK: (600, 345)})       # 色の行
    row_dots: dict = field(default_factory=lambda: {ACTIVE: (458, 302), ASK: (458, 345)})   # 行の色の点
    update: tuple[int, int] = (640, 453)         # 「更新」


LAYOUT = Layout()


def color_of(rgb: tuple[int, int, int] | None) -> str | None:
    """点の色の名前（ASK / ACTIVE / join / busy）。どれにも近くなければ None。"""
    if rgb is None:
        return None
    name = min(COLORS, key=lambda k: _gap(rgb, COLORS[k]))
    return name if _gap(rgb, COLORS[name]) <= COLOR_LIMIT else None


def updated_status(lines) -> str | None:
    """output_log の行から、最後に更新できたステータス（ASK / ACTIVE / ほかは書かれたまま）。"""
    found = None
    for line in lines:
        m = _UPDATED.search(line)
        if m:
            word = m.group(1).lower()
            found = next((k for k, w in LOG_WORDS.items() if w == word), word)
    return found


def _gap(a, b) -> int:
    return sum(abs(x - y) for x, y in zip(a, b))


def _look(hwnd: int, x: int, y: int) -> tuple[int, int, int]:
    """窓の中の (x, y) の 1 点の RGB。"""
    px = vrc_input.grab(hwnd, x, y, 1, 1)
    return px[2], px[1], px[0]


def set_status(kind: str, *, sleep=time.sleep, clock=time.monotonic, send=vrc_input, look=None,
               log_tail=vrc_log.Tail, tries: int = TRIES, layout: Layout = LAYOUT) -> bool:
    """VRChat のステータスを kind（ASK / ACTIVE）にする。確かめられたら True。

    すでにその色なら何もせず True。できなければ例外にせず False（録画は続ける）。メニューは必ず閉じて戻る。
    send は窓の操作（既定は vrc_input）、look は 1 点の RGB を返すもの、log_tail は output_log を
    これから書かれる分だけ読むもの（既定は vrc_log.Tail）。テストでは差し替える。
    """
    if kind not in LOG_WORDS:
        raise ValueError(f"ステータスは {ASK} か {ACTIVE} です: {kind}")
    look = look or _look
    try:
        hwnd = send.find_window()
        if not hwnd:
            log.warning("ステータスを変えられません: VRChat の窓が見つかりません")
            return False
        size = tuple(send.client_rect(hwnd)[2:])
        if size != layout.size:
            log.warning("ステータスを変えられません: VRChat の窓の大きさが %sx%s です", *size)
            return False
        for n in range(1, tries + 1):
            started = clock()
            try:
                result = _attempt(kind, hwnd, send, look, log_tail, sleep, clock, layout)
            finally:
                _close_menu(hwnd, send, look, sleep, layout)
            if result is True:
                log.info("ステータスを%sにしました（%d 回目、%.1f 秒）", NAMES[kind], n, clock() - started)
                return True
            log.warning("ステータスを%sにする %d 回目: %s", NAMES[kind], n, result)
        return False
    except (vrc_input.InputError, OSError) as e:
        log.warning("ステータスを変えられません: %s", e)
        return False


def _attempt(kind, hwnd, send, look, log_tail, sleep, clock, layout: Layout):
    """1 回分。できたら True、できなければ理由の文。"""
    if not send.bring_to_front(hwnd):
        return "VRChat の窓を前面に出せませんでした"
    if not _menu_open(hwnd, look, layout):
        send.press("esc")
        sleep(MENU_SETTLE)
    now = color_of(look(hwnd, *layout.status_dot))
    if now is None:
        return "メニューのステータスの点が見つかりません（画面が想定と違います）"
    if now == kind:
        log.info("ステータスはもう%sです", NAMES[kind])
        return True
    tail = log_tail()
    tail.read()  # いまある行は読み捨てる（これからの更新だけを見る）
    send.click(hwnd, *layout.status_tile)
    sleep(DIALOG_SETTLE)
    if color_of(look(hwnd, *layout.row_dots[kind])) != kind:
        return "「ステータスを更新」が開きませんでした"
    send.click(hwnd, *layout.rows[kind])
    sleep(CLICK_SETTLE)
    send.click(hwnd, *layout.update)
    end = clock() + UPDATE_WAIT
    while True:
        got = updated_status(tail.read())
        if got == kind:
            return True
        if got is not None:
            return f"VRChat は別のステータス（{got}）に更新しました"
        if clock() >= end:
            break
        sleep(POLL)
    # 書かれなかったときは、メニューを開き直して点の色を見る
    _close_menu(hwnd, send, look, sleep, layout)
    send.press("esc")
    sleep(MENU_SETTLE)
    if color_of(look(hwnd, *layout.status_dot)) == kind:
        return True
    return "更新を押しても、ステータスが変わったのを確かめられませんでした"


def _menu_open(hwnd, look, layout: Layout) -> bool:
    return _gap(look(hwnd, *layout.menu_icon), MENU_OPEN) <= COLOR_LIMIT


def _close_menu(hwnd, send, look, sleep, layout: Layout) -> None:
    """メニュー（とステータスの画面）が開いていれば Esc で閉じる。"""
    try:
        if _menu_open(hwnd, look, layout):
            send.press("esc")
            sleep(CLOSE_SETTLE)
    except (vrc_input.InputError, OSError) as e:
        log.warning("メニューを閉じられませんでした: %s", e)
