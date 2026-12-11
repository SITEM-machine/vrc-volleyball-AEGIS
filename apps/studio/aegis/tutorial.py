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
        "VRC Volleyball の試合の録画から、ラリー・得点・選手とボールの動き・プレーを自動でまとめ、"
        "作戦ボードで振り返れるアプリです。<br>"
        "流れは <b>録画 → 解析 → 見直し</b> です。録画は録画サーバーに頼めるので、この PC に録画の準備は要りません。"
        "この順に、実際の画面で紹介します。",
        (
            Shot("clip_review", "たとえば、解析した試合はこのように、映像と作戦ボードを並べて見直せます", clip=True),
            Shot("clip_recording", "そのために、左に見下ろし・右に横の 2 画面を並べて試合を録画します", clip=True),
        ),
    ),
    Page(
        "video", "1. 試合を録画する",
        "録画は、ホームの「試合を録画する」から始めます。ふつうは<b>録画サーバー</b>に頼みます。"
        "録画サーバーは AEGIS が用意した録画専用の PC で、録画アカウントが試合に入って録画し、録画をこの PC へ届けます。"
        "この PC では OBS も VRChat のカメラも動かさないので、VR で試合をしながらでも重くなりません。",
        (
            Shot("home_matches.png", "ホームの「試合を録画する」を押します", "capture_button"),
            Shot("capture_remote.png", "「どこで録画するか」は、はじめから「録画サーバーに頼む」になっています。"
                 "録画サーバーが空いているかが色で出ます（緑の「空いています」なら頼めます）", "capture_where"),
        ),
    ),
    Page(
        "wrench", "2. 録画サーバーを使えるようにする（最初の 1 回だけ）",
        "録画サーバーを使うには、運営者から受け取る<b>利用コード</b>と、録画アカウントとの<b>フレンド</b>が要ります。",
        (
            Shot("capture_remote.png", "「録画サーバーの設定」を押し、利用コードと、自分の VRChat の表示名を入れて保存します",
                 "capture_account"),
            Shot("capture_remote.png", "「録画アカウントのプロフィールを開く」から、録画アカウント aegis-staff にフレンド申請を送り、"
                 "承認されるのを待ちます。招待はフレンドからしか送れません", "capture_friend"),
        ),
    ),
    Page(
        "radio-tower", "3. 録画サーバーに頼む",
        "試合のたびに、録画サーバーに撮影の準備を頼み、VRChat で録画アカウントを試合へ招待します。",
        (
            Shot("capture_remote.png", "①「録画サーバーに頼む」を押します", "capture_remote_prep"),
            Shot("capture_remote_wait.png", "「録画アカウントがログインしました」と出たら、VRChat で aegis-staff を、"
                 "VRC Volleyball の試合のインスタンスへ招待します", "capture_wait"),
            Shot("capture_remote_ready.png", "招待が届くと録画アカウントが入ってきてカメラを準備し、1〜2 分で「準備完了」になります",
                 "capture_ready"),
        ),
    ),
    Page(
        "circle-dot", "4. 録画する",
        "準備完了になったら、試合を録画します。",
        (
            Shot("capture_remote_recording.png", "②「録画をはじめる」を押すと録画が始まります。試合が終わったら「録画を止めて保存」を押します。"
                 "何度でも繰り返せます", "capture_rec"),
            Shot("capture_remote_saved.png", "止めた録画は、録画サーバーから自動でこの PC に届きます。受け取りの様子は窓の下に出ます",
                 "capture_receive"),
            Shot("capture_remote_saved.png", "撮り終えたら ③「録画サーバーの撮影を終える」を押します。録画アカウントが退出し、"
                 "録画サーバーが空きます", "capture_end"),
        ),
    ),
    Page(
        "clapperboard", "録画サーバーを使えないとき（この PC で録画する）",
        "録画サーバーが使用中・止まっているときや、利用コードが無いときは、この PC の <b>OBS Studio</b>（無料の録画ソフト）と "
        "VRChat のカメラで録画できます。初めてのときだけ、その前に撮影の準備をします。"
        "<br><b>※ VRChat のカメラドリーを使うには VRChat+ への加入が必要です。</b>",
        (
            Shot("capture_need_setup.png", "「この PC で録画する」を選びます。初めてのときは撮影の準備の案内が出るので、"
                 "「撮影の準備をする」を押します", "capture_setup"),
            Shot("setup.png", "手順を上から順に押して進めると、済んだ手順に ✓ が付きます。済んだら左上の「試合を録画するへ戻る」で戻ります",
                 "setup_back"),
            Shot("capture_idle.png", "VRChat でカメラを開き、上に書いてある設定を確かめてから、①「録画できる状態にする」を押します。"
                 "OBS が開き、カメラが見下ろしと横の 2 視点で動き出します", "capture_prep"),
            Shot("capture_recording.png", "あとは同じく ② で録画し、撮り終えたら ③「OBS とカメラを閉じる」で閉じます", "capture_rec"),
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
        "<br>キー操作：<b>Space</b> 再生/停止、<b>← →</b> 1 コマ、<b>Shift + ← →</b> 1 秒、<b>↑ ↓</b> 前後のラリー、<b>T</b> ボール軌道、<b>B</b> 理想ブロック、<b>D</b> 理想ディグ、<b>S</b> 理想初期",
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
        "このあとホームへ進みます。この PC で録画すると選んでいて、撮影の準備がまだなら「撮影の準備」の画面を開きます。<br>"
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
