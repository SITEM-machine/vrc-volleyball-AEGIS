"""VRChat のカメラを、人と同じ画面の操作で開いて録画できる形にする。

VRChat の OSC ではカメラを開けず、アンカーやドリーのストリーミングの設定も変えられない
（しかも VRChat を起動し直すたびに戻る）。そこで録画係は次の操作を窓に送る。

1. Esc でメニューを開き、カメラ → ストリームカメラを押す。
   開いたかは、VRChat が自分から 9001 へ送る /usercamera/Mode 2 で確かめる
2. カメラのメニューでアンカーを「ワールド」にする（同梱のパスはワールド基準の座標のため）
3. メニューの 2 ページ目 → ドリーで、ストリーミングを「複数」にする（見下ろしと横の 2 つの Spout を出すため）。
   いまの値は画面の小さな矩形を見本の画像と見比べて読む

Spout を ON にする・ドリーのパスを読み込んで再生するのは、OSC でできるので capture.Session.prepare に任せる。
9001 の受信は capture と同じ osc.Listener を使い、この関数の中だけで開いて閉じる
（capture は操作のたびに開き直すので、続けて呼んでもぶつからない）。

座標は VRChat の窓の中が 1280x720・日本語表示のときのもの（LAYOUT）。うまくいかなければ
メニューを閉じて最初からやり直し、TRIES 回だめなら理由の分かる CameraOpenError にする。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

from .. import osc
from ..capture import OK, WARN, Report
from ..paths import app_home
from . import vrc_input

log = logging.getLogger(__name__)

TRIES = 3
OPEN_WAIT = 4.0       # ストリームカメラを押してから /usercamera/Mode 2 を待つ
MENU_SETTLE = 1.5     # Esc でメニューが開くまで
TAB_SETTLE = 1.2      # カメラのページに切り替わるまで
OPEN_SETTLE = 1.0     # カメラが開いてメニューが出そろうまで
CLICK_SETTLE = 0.8
DOLLY_SETTLE = 1.0
TOGGLE_SETTLE = 0.7
CLOSE_WAIT = 2.0
# 見本との差（1 バイトあたりの平均）がこれより大きければ、どちらの見本にも似ていない＝画面が想定と違う
MATCH_LIMIT = 40.0

MULTIPLE, NONE = "streaming_multiple", "streaming_none"


@dataclass(frozen=True)
class Layout:
    """VRChat の窓の中（1280x720・日本語表示）で押す所。"""
    size: tuple[int, int] = (1280, 720)
    camera_tab: tuple[int, int] = (638, 619)        # Launch Pad 下段のカメラ
    stream_camera: tuple[int, int] = (597, 296)     # カメラ → ストリームカメラ
    anchor: tuple[int, int] = (855, 578)            # カメラのメニュー 1 ページ目 → アンカー
    anchor_world: tuple[int, int] = (725, 665)      # アンカー → ワールド
    next_page: tuple[int, int] = (962, 578)         # メニューを右（2 ページ目）へ
    dolly: tuple[int, int] = (769, 578)             # 2 ページ目 → ドリー
    streaming_right: tuple[int, int] = (293, 473)   # ドリーの詳細 → ストリーミングの右矢印（なし ⇄ 複数）
    streaming_box: tuple[int, int, int, int] = (180, 460, 90, 28)  # ストリーミングの値の矩形（x, y, 幅, 高さ）


LAYOUT = Layout()


class CameraOpenError(Exception):
    """カメラを録画できる形にできなかった。文面はそのまま人に見せる。"""


class _Retry(Exception):
    """この回はうまくいかなかった。文面はその理由。"""

    def __init__(self, reason: str, opened: bool):
        super().__init__(reason)
        self.opened = opened


def shots_dir() -> Path:
    """うまくいかなかったときの画面を残す場所。"""
    return app_home() / "remote" / "shots"


def open_camera(ui=vrc_input, client: osc.Client | None = None, listener=osc.Listener, sleep=time.sleep,
                tries: int = TRIES, layout: Layout = LAYOUT, shots: Path | None = None,
                progress=None) -> Report:
    """VRChat のカメラを開き、アンカーをワールド・ドリーのストリーミングを複数にする。

    ui は窓の操作（既定は vrc_input）、listener は 9001 を聞くもの（既定は osc.Listener）。テストでは差し替える。
    結果は capture.Report と同じ (OK/WARN/NG, 文) の並び。できなければ CameraOpenError。
    """
    say = progress or (lambda _text: None)
    client = client or osc.Client()
    report = Report()
    hwnd = ui.wait_window()
    if not hwnd:
        raise CameraOpenError("VRChat の窓が見つかりませんでした。VRChat がデスクトップ（窓）で開いているか確かめてください。")
    size = tuple(ui.client_rect(hwnd)[2:])
    if size != layout.size:
        raise CameraOpenError(f"VRChat の窓の大きさが {size[0]}x{size[1]} です。カメラを開く操作は "
                              f"{layout.size[0]}x{layout.size[1]} の窓を前提にしています。")
    samples = {MULTIPLE: ui.load_sample(MULTIPLE), NONE: ui.load_sample(NONE)}
    with listener() as heard:
        if not heard.available:
            raise CameraOpenError("VRChat の返事を聞くポート 9001 を、ほかのアプリが使っています。"
                                  "カメラが開いたか確かめられないので、そのアプリを閉じてください。")
        reasons: list[str] = []
        for n in range(1, tries + 1):
            say(f"VRChat のカメラを開いています（{n} 回目）")
            try:
                lines = _attempt(ui, hwnd, client, heard, sleep, layout, samples)
            except _Retry as e:
                shot = _shot(ui, hwnd, shots, f"camera_try{n}")
                log.warning("カメラを開く %d 回目: %s（画面: %s）", n, e, shot)
                reasons.append(f"{n} 回目: {e}")
                _back_out(ui, client, heard, sleep, e.opened)
                continue
            report.add(OK, f"VRChat のカメラ（ストリーム）を開きました（{n} 回目）")
            for line in lines:
                report.add(*line)
            report.camera_ok = True
            return report
    shot = _shot(ui, hwnd, shots, "camera_failed")
    raise CameraOpenError(f"VRChat のカメラを {tries} 回試しても、録画できる形にできませんでした。\n"
                          + "\n".join(reasons) + (f"\n最後の画面: {shot}" if shot else ""))


def _attempt(ui, hwnd, client, heard, sleep, layout: Layout, samples: dict[str, bytes]) -> list[tuple[str, str]]:
    if not ui.bring_to_front(hwnd):
        raise _Retry("VRChat の窓を前面に出せませんでした", opened=False)
    ui.press("esc")
    sleep(MENU_SETTLE)
    ui.click(hwnd, *layout.camera_tab)
    sleep(TAB_SETTLE)
    ui.click(hwnd, *layout.stream_camera)
    if heard.wait_for("/usercamera/Mode", osc.MODE_STREAM, timeout=OPEN_WAIT) is None:
        raise _Retry("ストリームカメラを押しても、VRChat から開いた知らせ（/usercamera/Mode 2）が来ませんでした",
                     opened=False)
    sleep(OPEN_SETTLE)
    lines: list[tuple[str, str]] = []
    ui.click(hwnd, *layout.anchor)
    sleep(CLICK_SETTLE)
    ui.click(hwnd, *layout.anchor_world)
    sleep(CLICK_SETTLE)
    lines.append((OK, "カメラのアンカーをワールドにしました"))
    ui.click(hwnd, *layout.next_page)
    sleep(CLICK_SETTLE)
    ui.click(hwnd, *layout.dolly)
    sleep(DOLLY_SETTLE)
    state, gap = _streaming(ui, hwnd, layout, samples)
    if state == NONE:
        ui.click(hwnd, *layout.streaming_right)
        sleep(TOGGLE_SETTLE)
        state, gap = _streaming(ui, hwnd, layout, samples)
        if state == MULTIPLE:
            lines.append((OK, "ドリーのストリーミングを「複数」にしました"))
    elif state == MULTIPLE:
        lines.append((OK, "ドリーのストリーミングは「複数」になっていました"))
    if state != MULTIPLE:
        raise _Retry("ドリーのストリーミングを「複数」にできませんでした"
                     + ("（画面が想定と違います）" if state is None else ""), opened=True)
    if gap > MATCH_LIMIT / 2:
        lines.append((WARN, f"ドリーの画面が見本と少し違います（差 {gap:.1f}）。VRChat の表示を確かめてください"))
    return lines


def _streaming(ui, hwnd, layout: Layout, samples: dict[str, bytes]) -> tuple[str | None, float]:
    """ドリーのストリーミングのいまの値。どちらの見本にも似ていなければ None。"""
    image = ui.grab(hwnd, *layout.streaming_box)
    name, gap = vrc_input.closest(image, samples)
    log.info("ドリーのストリーミング: %s（差 %.1f）", name, gap)
    return (name if gap <= MATCH_LIMIT else None), gap


def _back_out(ui, client, heard, sleep, opened: bool) -> None:
    """やり直す前に、開きかけたカメラとメニューを閉じる。"""
    if opened:
        client.send("/usercamera/Close", True)
        if heard.wait_for("/usercamera/Mode", osc.MODE_OFF, timeout=CLOSE_WAIT) is None:
            client.send("/usercamera/Mode", osc.MODE_OFF)
            heard.wait_for("/usercamera/Mode", osc.MODE_OFF, timeout=CLOSE_WAIT)
    ui.press("esc")
    sleep(1.0)


def _shot(ui, hwnd, folder: Path | None, name: str) -> Path | None:
    try:
        return ui.screenshot(hwnd, (folder or shots_dir()) / f"{time.strftime('%Y%m%d_%H%M%S')}_{name}.png")
    except (OSError, vrc_input.InputError) as e:
        log.warning("画面を残せませんでした: %s", e)
        return None
