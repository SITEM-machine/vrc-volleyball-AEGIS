"""チュートリアルの中身（画面には依存しない）。

初回起動で自動で開き、ホームの「使い方」からいつでも見返せる。
OBS や VRChat に詳しくない人が、録画から見直しまでの流れを一通りつかめることを狙う。
録画は録画サーバーに頼む撮り方を先に紹介する（ADR 0233）。この PC で録画する撮り方は、
録画サーバーを使えないときの 1 ページにまとめ、撮影の準備は「録画しようとしたら、先に準備が要る」順で紹介する。

文字だけでは伝わりにくいので、各ページは実際の画面の絵（Shot）を順に流して見せる。
絵は docs/tutorial/build_tutorial_shots.py が本物の画面から撮り、aegis/assets/tutorial/ に置く。
押す場所（target）の枠も同じスクリプトが画面の部品の位置から書き出す（targets.json）ので、
画面を変えたら撮り直せば絵と枠がずれない。

チュートリアルの中には、ほかの画面へ移るボタンを置かない。移った先で迷うと、
自分からチュートリアルへ戻ってくるのは難しいため。説明はチュートリアルの中で完結させる。
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

SEEN_FLAG = "tutorial_seen"
ASSETS = Path(__file__).resolve().parent / "assets" / "tutorial"
CLIP_FPS = 8  # 動画のように流す絵（clip）の毎秒のコマ数

# 終えたとき（スキップを含む）にホームで出す案内
REOPEN_HINT = "使い方は、いつでもここからもう一度見られます"


@dataclass(frozen=True)
class Shot:
    """ページの中で流す 1 場面。"""
    image: str                 # assets/tutorial/ の中の絵。clip のときはコマの入ったフォルダ
    caption: str               # その場面の一言
    target: str | None = None  # 絵の中で「ここを押す・ここを見る」と示す場所（targets.json の名前）
    clip: bool = False         # True ならフォルダの中のコマを動画のように流す


@dataclass(frozen=True)
class Page:
    icon: str                  # 見出しのアイコン（assets/icons/ の名前。絵文字は使わない）
    title: str
    body: str                  # 絵の上に出す短い説明（リッチテキスト）
    shots: tuple[Shot, ...] = ()


PAGES: list[Page] = [
    Page(
        "volleyball", "AEGIS へようこそ",
        "AEGIS は、バレーの試合をふり返るためのアプリです。<br>"
        "やることは 3 つだけです。<b>① 試合を録画する → ② AEGIS に読み取ってもらう（解析） → ③ 見直す</b>。<br>"
        "このあと、ひとつずつ、本物の画面で見せます。「次へ」を押して進んでください。",
        (
            Shot("clip_review", "最後には、こんなふうに試合の映像と、上から見た図を並べて見られます", clip=True),
            Shot("clip_recording", "そのために、まず試合を録画します。上から見た映像と、横から見た映像の 2 つを撮ります", clip=True),
        ),
    ),
    Page(
        "video", "1. 試合を録画する",
        "録画は、<b>録画サーバー</b>にまかせます。<br>"
        "録画サーバーは、録画だけをする別のパソコンです。そこから「aegis-staff」という名前の人が試合に来て、"
        "かわりに撮ってくれます。撮った録画は、あとであなたのパソコンに届きます。<br>"
        "あなたのパソコンで、むずかしい準備をする必要はありません。",
        (
            Shot("home_matches.png", "まず、ホームの「試合を録画する」を押します", "capture_button"),
            Shot("capture_remote.png", "「録画サーバーに頼む」が、はじめから選ばれています。そのままで大丈夫です。"
                 "下の丸が緑で「空いています」と出ていれば、いま頼めます", "capture_where"),
        ),
    ),
    Page(
        "wrench", "2. 録画サーバーを使えるようにする（最初の 1 回だけ）",
        "はじめての時だけ、2 つ用意します。<br>"
        "<b>・利用コード</b>（録画サーバーを使うための合言葉。運営の人からもらいます）<br>"
        "<b>・aegis-staff とフレンドになる</b>（フレンドでないと、試合に呼べないため）",
        (
            Shot("capture_remote.png", "「録画サーバーの設定」を押します。もらった利用コードと、VRChat での自分の名前を入れて、"
                 "「保存」を押します", "capture_account"),
            Shot("capture_remote.png", "「録画アカウントのプロフィールを開く」を押すと、aegis-staff のページが開きます。"
                 "そこでフレンド申請を送り、OK されるのを待ちます", "capture_friend"),
        ),
    ),
    Page(
        "radio-tower", "3. 録画サーバーに頼む",
        "試合のたびに、この 3 つをします。<b>頼む → aegis-staff を呼ぶ → 準備ができるのを待つ</b>。",
        (
            Shot("capture_remote.png", "試合の前に、①「録画サーバーに頼む」を押します", "capture_remote_prep"),
            Shot("capture_remote_wait.png", "「録画アカウントがログインしました」と出たら、VRChat で aegis-staff を、"
                 "試合をする VRC Volleyball のワールドへ招待します", "capture_wait"),
            Shot("capture_remote_ready.png", "aegis-staff が試合に入ってきて、カメラを用意します。1〜2 分待つと「準備完了」と出ます",
                 "capture_ready"),
        ),
    ),
    Page(
        "circle-dot", "4. 録画する",
        "「準備完了」と出たら、あとはボタンを押すだけです。",
        (
            Shot("capture_remote_recording.png", "試合が始まったら ②「録画をはじめる」を押します。試合が終わったら「録画を止めて保存」を押します。"
                 "何回でもできます", "capture_rec"),
            Shot("capture_remote_saved.png", "止めた録画は、自動でこの PC に届きます。届いている様子は、いちばん下に出ます",
                 "capture_receive"),
            Shot("capture_remote_saved.png", "全部撮り終えたら、③「録画サーバーの撮影を終える」を押します。aegis-staff が帰って、"
                 "ほかの人が使えるようになります", "capture_end"),
        ),
    ),
    Page(
        "clapperboard", "録画サーバーを使えないとき（この PC で録画する）",
        "録画サーバーがほかの人に使われているときや、止まっているときは、自分のパソコンで録画することもできます。<br>"
        "そのためには、<b>OBS Studio</b>（無料の録画アプリ）を入れる準備が、最初に 1 回だけ要ります。<br>"
        "<b>※ この方法では、VRChat のカメラドリーを使うため、VRChat+ への加入が必要です。</b>",
        (
            Shot("capture_need_setup.png", "「この PC で録画する」を選びます。はじめての時は「撮影の準備をする」を押します", "capture_setup"),
            Shot("setup.png", "上から順にボタンを押していきます。済んだ手順には ✓ が付きます。全部済んだら、左上の「試合を録画するへ戻る」を押します",
                 "setup_back"),
            Shot("capture_idle.png", "VRChat でカメラを開いてから、①「録画できる状態にする」を押します。"
                 "録画アプリとカメラが自動で動き出します", "capture_prep"),
            Shot("capture_recording.png", "あとは同じです。② で録画して、終わったら ③「OBS とカメラを閉じる」を押します", "capture_rec"),
        ),
    ),
    Page(
        "inbox", "5. 録画を解析する",
        "撮った録画を、AEGIS に読み取ってもらいます。これを「解析」と呼びます。<br>"
        "試合のはじまりと終わりを教えるだけで、あとは AEGIS が自動でやります。録画がどこかへ送られることはありません。",
        (
            Shot("home_matches.png", "ホームの「録画を解析する」を押します", "import_button"),
            Shot("import_pick.png", "いちばん新しい録画が出ています。「この録画を選ぶ」を押します", "import_latest"),
            Shot("import_bounds.png", "試合が始まるところで「ここを試合のはじまりにする」、終わるところで「ここを試合の終わりにする」を押します。"
                 "名前を付けて「解析をはじめる」を押します", "import_bounds"),
            Shot("home_analyzing.png", "終わるまで少し待ちます。どこまで進んだかはホームに出ます。待つあいだ、ほかのことをしていて大丈夫です", "analyzing_card"),
        ),
    ),
    Page(
        "clipboard-check", "6. 見直す・直す",
        "解析が終わったら、ホームでその試合を押します。映像と、上から見た図（作戦ボード）が出ます。<br>"
        "まちがっているところは、その場で直せます。",
        (
            Shot("review.png", "左は、ラリーの一覧です。押すと、そのラリーの最初に飛びます", "review_list"),
            Shot("clip_review", "再生すると、図の中の選手とボールも一緒に動きます", clip=True),
            Shot("review.png", "右で、どちらが点を取ったか・だれが何をしたかを直せます。合っていたら「確認OK、次のラリーへ」を押します", "review_detail"),
            Shot("review.png", "キーボードでも動かせます。Space で再生と停止、← → で少しずつ、↑ ↓ で前後のラリーへ動きます", "review_video"),
        ),
    ),
    Page(
        "message-circle", "7. 困ったときは",
        "うまく動かないときや、ほしい機能があるときは、AEGIS から知らせてください。",
        (
            Shot("home_matches.png", "ホームの右下の「お問い合わせ・ご提案」を押します", "inquiry_button"),
            Shot("inquiry.png", "困っていることを書いて「送る」を押します。「動作の記録を添える」にチェックすると、原因が見つかりやすくなります", "inquiry_form"),
            Shot("home_matches.png", "「最新版にする」が出ていたら、押すと新しい AEGIS になります", "update_button"),
        ),
    ),
    Page(
        "circle-check-big", "これで使い方はおしまいです",
        "おつかれさまでした。下のボタンを押すと、使い始められます。<br>"
        "<b>この使い方は、ホームの右上の「使い方」から、いつでもまた見られます。</b>",
        (
            Shot("home_matches.png", "もう一度見たいときは、ホームの「使い方」を押します", "tutorial_button"),
        ),
    ),
]


@lru_cache(maxsize=1)
def targets() -> dict[str, dict[str, list[float]]]:
    """絵ごとの示す場所。{絵の名前: {場所の名前: [x, y, 幅, 高さ]}}（絵の大きさに対する 0〜1 の割合）。"""
    p = ASSETS / "targets.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def target_rect(shot: Shot) -> tuple[float, float, float, float] | None:
    if not shot.target:
        return None
    r = targets().get(shot.image, {}).get(shot.target)
    return tuple(r) if r else None


def frames(shot: Shot) -> list[Path]:
    """その場面で流す絵のファイル。clip ならフォルダの中のコマを順に、そうでなければ 1 枚。"""
    p = ASSETS / shot.image
    if shot.clip:
        return sorted(p.glob("*.jpg")) if p.is_dir() else []
    return [p] if p.is_file() else []
