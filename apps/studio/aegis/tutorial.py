"""チュートリアルの中身（画面には依存しない）。

初回起動で自動で開き、ホームの「チュートリアル」からいつでも見返せる。
OBS や VRChat に詳しくない人が、撮影の準備から見直しまでの流れを一通りつかめることを狙う。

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
REOPEN_HINT = "チュートリアルは、いつでもここからもう一度見られます"


@dataclass(frozen=True)
class Shot:
    """ページの中で流す 1 場面。"""
    image: str                 # assets/tutorial/ の中の絵。clip のときはコマの入ったフォルダ
    caption: str               # その場面の一言
    target: str | None = None  # 絵の中で「ここを押す・ここを見る」と示す場所（targets.json の名前）
    clip: bool = False         # True ならフォルダの中のコマを動画のように流す


@dataclass(frozen=True)
class Page:
    icon: str
    title: str
    body: str                  # 絵の上に出す短い説明（リッチテキスト）
    shots: tuple[Shot, ...] = ()


PAGES: list[Page] = [
    Page(
        "🏐", "AEGIS へようこそ",
        "VRC Volleyball の試合の録画から、ラリー・得点・選手とボールの動き・プレーを自動でまとめ、"
        "作戦ボードで振り返れるアプリです。使い始めるまでの流れを、実際の画面で紹介します。",
        (
            Shot("clip_review", "解析した試合は、映像と作戦ボードを並べて見直せます", clip=True),
            Shot("clip_recording", "使うのは、左に見下ろし・右に横の 2 画面を並べた試合の録画です", clip=True),
        ),
    ),
    Page(
        "🛠", "1. 撮影の準備（最初の 1 回だけ）",
        "録画は無料の録画ソフト <b>OBS Studio</b> で撮ります。ホームの「撮影の準備」を開き、上から順にボタンを押します。"
        "済んだ手順には自動で ✓ が付くので、細かい設定を覚える必要はありません。",
        (
            Shot("home_matches.png", "ホームの「撮影の準備」を押します。あといくつ残っているかも出ます", "setup_button"),
            Shot("setup.png", "手順が上から並んでいます。ボタンを押して進め、済んだ手順には ✓ が付きます"),
            Shot("setup.png", "最後に 10 秒ほどテスト録画をして読ませると、正しく撮れているかを判定します", "setup_check"),
        ),
    ),
    Page(
        "📡", "2. VRChat でしておくこと",
        "<b>最初の 1 回だけ</b>：VRChat の設定で <b>OSC</b> を有効にし、カメラドリーの <b>ストリーミング</b> を <b>複数</b>、"
        "カメラの <b>アンカー</b> を <b>ワールド</b> にします。<br>"
        "<b>撮影のたび</b>：VRC Volleyball のワールドに入り、<b>カメラを開いておきます</b>。"
        "<br><b>※ カメラドリーを使うには VRChat+ への加入が必要です。</b>",
        (
            Shot("capture_idle.png", "「撮影」画面のいちばん上にも、VRChat でしておくことを書いてあります", "capture_before"),
            Shot("clip_recording", "準備ができると、OBS の左に見下ろし、右に横の映像が並びます。スコアの表示まで見えていれば OK です", clip=True),
        ),
    ),
    Page(
        "🎥", "3. 撮影する",
        "撮影はホームの「撮影」から、OBS と VRChat のカメラをまとめて操作します。上から順に押すだけです。",
        (
            Shot("home_matches.png", "ホームの「撮影」を押します", "capture_button"),
            Shot("capture_idle.png", "①「まとめて準備する」で、OBS を開き、カメラのストリームと Spout の ON、パスの読み込みと再生まで行います", "capture_prep"),
            Shot("capture_recording.png", "②「録画開始」で撮り始め、試合が終わったら「録画停止」を押します。何度でも繰り返せます", "capture_rec"),
            Shot("capture_saved.png", "撮り終えたら ③「撮影を終える」で、OBS とカメラをまとめて閉じます。撮った録画は「この録画を取り込む」からそのまま取り込めます", "capture_end"),
        ),
    ),
    Page(
        "📥", "4. 録画を取り込む",
        "撮った録画を AEGIS に取り込みます。試合の始まりと終わりを決めると、あとは自動で解析が進みます。"
        "解析はこの PC の中だけで行い、録画を外へ送ることはありません。",
        (
            Shot("home_matches.png", "ホームの「＋ 試合を取り込む」を押します", "import_button"),
            Shot("import_pick.png", "いちばん新しい録画が出ているので「これを取り込む」を押します。ほかの録画はドラッグか、クリックして選びます", "import_latest"),
            Shot("import_bounds.png", "試合が始まる場面で「ここからはじまる」、終わる場面で「ここで終わる」を押し、名前を付けて「解析をはじめる」を押します", "import_bounds"),
            Shot("home_analyzing.png", "解析の進み具合はホームの試合に出ます。終わるまで待つあいだ、ほかの試合を見ていてもかまいません", "analyzing_card"),
        ),
    ),
    Page(
        "📋", "5. 見直す・直す",
        "解析が終わった試合を開くと、映像・作戦ボード・ラリーの一覧が並びます。違っているところはその場で直せます。"
        "<br>キー操作：<b>Space</b> 再生/停止、<b>← →</b> 1 コマ、<b>Shift + ← →</b> 1 秒、<b>↑ ↓</b> 前後のラリー、<b>T</b> ボール軌道",
        (
            Shot("review.png", "左がラリーの一覧です。押すとそのラリーの始まりへ移ります", "review_list"),
            Shot("clip_review", "再生すると、作戦ボードの選手とボールも一緒に動きます", clip=True),
            Shot("review.png", "右で、得点した側・結末・だれが・プレーを直せます。確かめたら「確認OK、次のラリーへ」を押します", "review_detail"),
        ),
    ),
    Page(
        "💬", "6. 困ったときは",
        "うまく動かないとき、ほしい機能があるときは、ホームの右下の「問い合わせ」から送れます。"
        "新しい版が出ていないかは、そのとなりの「更新を確認」で確かめられます。",
        (
            Shot("home_matches.png", "ホームの右下にある「💬 問い合わせ」を押します", "inquiry_button"),
            Shot("inquiry.png", "種類・件名・内容を書いて「送る」を押します。動作の記録を添えると原因を探しやすくなります", "inquiry_form"),
            Shot("home_matches.png", "いちばん右下は今の版です。となりの「更新を確認」で、新しい版が出ていないか確かめられます", "update_button"),
        ),
    ),
    Page(
        "✅", "これで準備はおしまいです",
        "まずはホームの「撮影の準備」から始めましょう。<br>"
        "<b>このチュートリアルは、ホームの右上にある「チュートリアル」から、いつでももう一度見られます。</b>",
        (
            Shot("home_matches.png", "チュートリアルをもう一度見るときは、ホームの「チュートリアル」を押します", "tutorial_button"),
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
