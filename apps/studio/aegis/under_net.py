"""ネットより下で触って相手へ返したボールを、スパイクではなくレシーブにする。

解析は見下ろしの映像だけでプレーに名前を付けるので、トスのあとチームの 3 回目に触ったボールは、
相手へ渡ればスパイクになる。ところが、ネットより低い所でレシーブのように上へ返したボールもある。
横カメラから読んだボールの高さ（ball_height）が分かったら、そういうスパイクをレシーブに直す。

ネット下の返球とみなすのは、次の両方を満たすとき。
- 触ったときのボールの中心が、ネットの上端より MARGIN 以上低い。接触のフレームは数コマずれることが
  あるので、前後 CONTACT_WIN コマで一番低い高さを、触った高さとする。ネットの上端くらいの高さで
  跳んで打ったスパイクは、高さの読みの誤差（約 0.3 マス）でネットより下に読めることがあるので、
  それより確かに低いものだけを直す。
- その一番低いところから、RISE_WIN コマのうちにボールがネットの上端より高く上がる。ネットより下で
  触って相手へ返すには、ネットを越える高さまで上へ返すしかない。打ち下ろしたスパイクは触ったあと
  下がる（床で跳ねても、ネットの高さまでは上がらない）ので、接触のフレームが打った後ろへずれて
  低く読めても、スパイクのまま残る。
高さが読めていないところでは決めない（スパイクのまま）。人が種類を直したプレーは変えない。
"""
from __future__ import annotations

import numpy as np

from . import side_camera
from .timebase import BASE_FPS, frames

NET_BELOW_ANTENNA = 1.0  # ネットの上端は、アンテナの先より約 1 マス（約 0.5 m）下
MARGIN = 0.5  # ネットの上端よりこれ（マス、約 25 cm）以上低ければ、ネットより下で触ったとする
CONTACT_WIN = 3  # 触った高さを探す、接触の前後のコマ数（30fps）
RISE_WIN = 15  # 触ったあと、ボールがネットより高く上がるかを見るコマ数（30fps）


def net_top() -> float:
    """ネットの上端の高さ（マス）。カメラ配置ごとに横画像から読んだアンテナの先から求める。"""
    return side_camera.antenna_top() - NET_BELOW_ANTENNA


def is_under_net(heights: np.ndarray, f: int, fps: float = BASE_FPS) -> bool | None:
    """フレーム f の接触が、ネットより下で触って上へ返したボールか。高さが読めていなければ None。"""
    n = len(heights)
    w = frames(CONTACT_WIN, fps)
    a, b = max(0, f - w), min(n, f + w + 1)
    near = heights[a:b]
    if a >= b or np.isnan(near).all():
        return None
    m = a + int(np.nanargmin(near))  # 触ったところ（一番低いところ）
    low = float(heights[m])
    after = heights[m + 1:min(n, m + frames(RISE_WIN, fps) + 1)]
    if after.size == 0 or np.isnan(after).all():
        return None
    top = net_top()
    return low < top - MARGIN and float(np.nanmax(after)) >= top


def relabel(rallies: list[dict], heights: np.ndarray | None, done: np.ndarray | None,
            fps: float = BASE_FPS) -> bool:
    """ネット下の返球になっているスパイクをレシーブに直す。直したら True。

    直したプレーには under_net を付ける。そのボールを受けた相手の 1 回目は、スパイクを受けたのではないので
    ディグではなくレシーブになる。その返球で点が入っていたら、決まり手もスパイクからレシーブにする。
    人が種類を直したプレー（by_hand）は変えない。
    """
    if heights is None or done is None:
        return False
    changed = False
    for r in rallies:
        ps = sorted(r.get("plays") or [], key=lambda p: p.get("frame", 0))
        for k, p in enumerate(ps):
            f = p.get("frame")
            if p.get("kind") != "attack" or p.get("by_hand") or f is None or not (0 <= f < len(heights)):
                continue
            if not done[f] or not is_under_net(heights, int(f), fps):
                continue
            p["kind"] = "receive"
            p["under_net"] = True
            changed = True
            _rename_next(ps, k)
            _rename_outcome(r, ps, p)
    return changed


def _rename_next(ps: list[dict], k: int) -> None:
    """ps[k] をネット下の返球にしたあと、それを受けた相手の 1 回目がディグならレシーブに直す。

    直後が相手のブロックなら、そのまま残す（ネット際で手を出して触ったことに変わりはない）。
    """
    team = ps[k].get("team")
    nxt = ps[k + 1] if k + 1 < len(ps) else None
    if nxt is None or nxt.get("team") == team or nxt.get("by_hand"):
        return
    if nxt.get("kind") == "dig":
        nxt["kind"] = "receive"


def _rename_outcome(r: dict, ps: list[dict], p: dict) -> None:
    """点を取った側の最後のプレーがこの返球で、決まり手がそのスパイクになっていたら、決まり手をレシーブにする。

    レシーブで返したボールで点が入ったら、相手がミスしただけでも決まり手はレシーブ。
    """
    if r.get("outcome") != "attack" or r.get("outcome_player") != p.get("player"):
        return
    own = [q for q in ps if q.get("team") == r.get("scorer")]
    if own and own[-1] is p:
        r["outcome"] = "receive"
