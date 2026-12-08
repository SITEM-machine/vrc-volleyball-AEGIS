<p align="center">
  <img src="docs/logo/out/aegis-lockup-light.png" alt="AEGIS" width="360">
</p>

# AEGIS

VRC Volleyball の試合録画から、ラリー・スコア・選手とボールの配置・プレー・結末を読み取り、
一覧と作戦ボードで見直し・直しができる Windows 向けデスクトップアプリ。

- **取り込み**: 見下ろしと横の 2 画面並列録画（3840×1080 / 7680×2160、30 / 60 fps の mp4）を選び、試合の始まりと終わりのコマを決める。
- **解析**: 足元円・ボール・スコア表示をフレームごとに読み、得点・ラリー・プレー（サーブ/レシーブ/ディグ/トス/スパイク/ブロック）と結末を提案する。解析は手元の PC だけで行う。
- **見直し・直し**: 映像と作戦ボードを並べ、ラリーごとに得点側・結末・選手・プレーを直す。スコアは自動で付け直す。

## 入れる

[Releases](https://github.com/SITEM-machine/vrc-volleyball-AEGIS/releases/latest) から `AEGIS-Setup-<版>.exe` を落として実行する。
ユーザー単位で入り、管理者権限は要らない。新しい版はアプリが知らせ、そのまま入れ替えられる。

## ソースから動かす

必要なもの: Python 3.10〜3.13、ffmpeg / ffprobe（PATH）。

動作確認には、リポジトリ直下の `test_launch.bat` をダブルクリックする。
メニューから「起動」「テストしてから起動」「テストだけ」「依存の入れ直し」「配布版のビルド」を選べる。
依存は `apps/studio/.venv-dev` に CI と同じ固定版で入れ、試合や設定はテスト用の `%LOCALAPPDATA%\AEGIS-dev` に置く（ふだんのデータには触れない）。
ffmpeg が PATH に無ければ、ビルド用に取った写しやインストール版の同梱物を使う。

手で動かすときは次のとおり。

```powershell
cd apps/studio
python -m pip install -r requirements.txt
python run_studio.py
```

テスト:

```powershell
cd apps/studio
python -m pytest -q tests
```

保存場所、配布版のビルド、リリースの手順、キー操作などの詳しいことは [apps/studio/README.md](apps/studio/README.md) にある。

## リポジトリの中身

| 場所 | 内容 |
|---|---|
| [apps/studio/](apps/studio/) | アプリ本体（Python / PySide6 / OpenCV）とテスト、配布用の `packaging/` |
| [CONTEXT.md](CONTEXT.md) | ラリー・得点・プレーなど、このアプリで使う言葉の定義 |
| [docs/adr/](docs/adr/) | 設計の判断の記録（ADR） |
| [docs/logo/](docs/logo/) | ロゴとその生成スクリプト |
| [.github/workflows/](.github/workflows/) | テスト（`ci`）、マージ時の版上げ（`auto-release`）、配布版のビルド・リリース（`release`）、問い合わせの自動対応（`inquiry-autofix`）、中継の配置（`deploy-relay`） |
| [services/inquiry-relay/](services/inquiry-relay/) | アプリの問い合わせを GitHub Issue にする中継（Cloudflare Worker） |
| [docs/inquiry-autofix.md](docs/inquiry-autofix.md) | 問い合わせから PR までの自動対応の仕組みと設定 |

## ライセンス

Copyright (c) 2026 SITEM. All rights reserved.
ソースは閲覧のために公開しており、書面による許可なく複製・改変・再配布はできない。詳しくは [LICENSE](LICENSE) を参照。
同梱・依存する第三者のソフトウェアは、それぞれのライセンスに従う。
