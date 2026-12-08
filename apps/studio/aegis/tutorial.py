"""チュートリアルの中身（画面には依存しない）。

初回起動で自動で開き、ホームの「使い方」からいつでも見返せる。
OBS や VRChat に詳しくない人が、録画から見直しまでの流れを一通りつかめることを狙う。
撮影の準備は「録画しようとしたら、先に準備が要る」という実際の順で紹介する。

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
        "VRC Volleyball の試合の録画から、ラリー・得点・選手とボールの動き・プレーを自動でまとめ、"
        "作戦ボードで振り返れるアプリです。<br>"
        "流れは <b>録画 → 解析 → 見直し</b> です。初めて録画するときだけ、その前に撮影の準備をします。"
        "この順に、実際の画面で紹介します。",
        (
            Shot("clip_review", "たとえば、解析した試合はこのように、映像と作戦ボードを並べて見直せます", clip=True),
            Shot("clip_recording", "そのために、左に見下ろし・右に横の 2 画面を並べて試合を録画します", clip=True),
        ),
    ),
    Page(
        "video", "1. 試合を録画する",
        "VRChat の試合は、無料の録画ソフト <b>OBS Studio</b> で録画します。"
        "録画は、ホームの「試合を録画する」から始めます。"
        "<br><b>※ VRChat のカメラドリーを使うには VRChat+ への加入が必要です。</b>",
        (
            Shot("home_matches.png", "ホームの「試合を録画する」を押します", "capture_button"),
            Shot("capture_need_setup.png", "初めてのときは、いちばん上に撮影の準備の案内が出ます。「撮影の準備をする」を押します",
                 "capture_setup"),
        ),
    ),
    Page(
        "wrench", "2. 撮影の準備（最初の 1 回だけ）",
        "OBS と録画の設定を、この PC に用意します。済んだ手順には自動で ✓ が付くので、細かい設定を覚える必要はありません。",
        (
            Shot("setup.png", "手順が上から並んでいます。順にボタンを押して進めると、済んだ手順に ✓ が付きます"),
            Shot("setup.png", "「試合を録画する」から来たときは、済んだら右上の「試合を録画するへ戻る」で録画の画面へ戻れます", "setup_back"),
        ),
    ),
    Page(
        "radio-tower", "3. 録画できる状態にする",
        "準備が済むと、録画の画面から OBS と VRChat のカメラをまとめて動かせます。",
        (
            Shot("capture_idle.png", "いちばん上に、VRChat の中で手ですることが書いてあります。OSC などの設定は最初の 1 回だけ、"
                 "カメラを開くのは録画のたびです", "capture_before"),
            Shot("capture_idle.png", "①「録画できる状態にする」を押すと、OBS が開き、VRChat のカメラが見下ろしと横の 2 視点で動き出します。"
                 "初めてのときは Windows の「ネットワークへのアクセスを許可」の確認が出ることがあるので、「許可」を押します",
                 "capture_prep"),
            Shot("clip_recording", "OBS の左に見下ろし、右に横の映像が並び、スコアの表示まで見えていれば、録画できる状態です", clip=True),
        ),
    ),
    Page(
        "circle-dot", "4. 録画する",
        "OBS に 2 つの映像が並んだら、試合を録画します。",
        (
            Shot("capture_recording.png", "②「録画をはじめる」を押すと、VRChat のドリーを再生してから録画が始まります。試合が終わったら「録画を止めて保存」を押します。何度でも繰り返せます", "capture_rec"),
            Shot("capture_saved.png", "撮り終えたら ③ の「OBS とカメラを閉じる」で、まとめて閉じます", "capture_end"),
            Shot("setup.png", "初めて撮ったときは、「試合を録画する」画面の右上の「撮影の準備」を開き、「テスト録画で確かめる」で正しく撮れたかを確かめられます。録画があれば「最新の録画が使えるか確かめる」を押すだけです",
                 "setup_check"),
        ),
    ),
    Page(
        "inbox", "5. 録画を解析する",
        "撮った録画を AEGIS で解析します。試合の始まりと終わりを決めると、あとは自動で解析が進みます。"
        "解析はこの PC の中だけで行い、録画を外へ送ることはありません。",
        (
            Shot("home_matches.png", "ホームの「録画を解析する」を押します", "import_button"),
            Shot("import_pick.png", "いちばん新しい録画が出ているので「この録画を選ぶ」を押します。ほかの録画はドラッグか、クリックして選びます。"
                 "「試合を録画する」の画面の「この録画を解析する」からも、ここへ来られます", "import_latest"),
            Shot("import_bounds.png", "試合が始まる場面で「ここを試合のはじまりにする」、終わる場面で「ここを試合の終わりにする」を押し、名前を付けて「解析をはじめる」を押します", "import_bounds"),
            Shot("home_analyzing.png", "解析の進み具合はホームの試合に出ます。終わるまで待つあいだ、ほかの試合を見ていてもかまいません", "analyzing_card"),
        ),
    ),
    Page(
        "clipboard-check", "6. 見直す・直す",
        "解析が終わった試合をホームで押して開くと、映像・作戦ボード・ラリーの一覧が並びます。違っているところはその場で直せます。"
        "<br>キー操作：<b>Space</b> 再生/停止、<b>← →</b> 1 コマ、<b>Shift + ← →</b> 1 秒、<b>↑ ↓</b> 前後のラリー、<b>T</b> ボール軌道、<b>B</b> 理想ブロック、<b>D</b> 理想レシーブ、<b>S</b> 理想初期",
        (
            Shot("review.png", "左がラリーの一覧です。押すとそのラリーの始まりへ移ります", "review_list"),
            Shot("clip_review", "再生すると、作戦ボードの選手とボールも一緒に動きます", clip=True),
            Shot("review.png", "右で、得点した側・結末・だれが・プレーを直せます。確かめたら「確認OK、次のラリーへ」を押します", "review_detail"),
        ),
    ),
    Page(
        "message-circle", "7. 困ったときは",
        "うまく動かないとき、ほしい機能があるときは、ホームの右下の「お問い合わせ・ご提案」から送れます。"
        "新しい版が出ていれば、その下の「最新版にする」で入れられます。",
        (
            Shot("home_matches.png", "ホームの右下、版の上に浮いている「お問い合わせ・ご提案」を押します", "inquiry_button"),
            Shot("inquiry.png", "種類・件名・内容を書いて「送る」を押します。動作の記録を添えると原因を探しやすくなります", "inquiry_form"),
            Shot("home_matches.png", "いちばん右下は今の版です。そのとなりの「最新版にする」で、新しい版が出ていれば入れられます", "update_button"),
        ),
    ),
    Page(
        "circle-check-big", "これで使い方はおしまいです",
        "このあと、撮影の準備がまだなら「撮影の準備」の画面を開きます。済んでいればホームへ進みます。<br>"
        "<b>この使い方は、ホームの右上にある「使い方」から、いつでももう一度見られます。</b>",
        (
            Shot("home_matches.png", "使い方をもう一度見るときは、ホームの「使い方」を押します", "tutorial_button"),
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
