# 録画サーバーへの中継（Cloudflare Worker）

利用者の AEGIS と、録画サーバー（録画専用の VRChat アカウントを動かす PC）のあいだを取り次ぐ（ADR 0228）。

- 録画サーバーは家のルーターの内側に居るので、自分から数秒おきに中継へ聞きに来る（`POST /recorder/poll`）。ルーターに穴は開けない。
- 利用者は利用コード（合言葉）で確かめる。撮影は同時に 1 件だけで、使用中に頼まれたら断る。
- 録画は R2（`aegis-recordings`）に分割して上げ、頼んだ本人だけが受け取れる。終わった撮影は 3 日で録画ごと消す（1 時間おきの定期実行）。
- 状態は Durable Object（`Hub`、1 つだけ）が持つ。中身は `src/hub.js` で、Cloudflare に依存しない形にしてあり、`npm test` で確かめる。

道の一覧は `src/index.js` の先頭。

## 置き方

GitHub の Actions で `deploy-recorder-relay` を手で実行する。必要なもの:

| 種類 | 名前 | 中身 |
|---|---|---|
| シークレット | `CLOUDFLARE_API_TOKEN` | 問い合わせの中継と同じ。R2 と Durable Object を置ける権限が要る |
| 変数 | `CLOUDFLARE_ACCOUNT_ID` | 問い合わせの中継と同じ |
| シークレット | `RECORDER_ACCESS_CODES` | 利用コードと名前の対応（JSON）。例 `{"k3x9-…": "白金"}`。コードは 8 文字以上 |
| シークレット | `RECORDER_TOKEN` | 録画サーバーだけが持つ合言葉（長い乱数） |

Cloudflare のアカウントで R2 を有効にしておく（ダッシュボードの R2 で申し込む。無料枠は月 10 GB まで）。バケット `aegis-recordings` はワークフローが無ければ作る。

利用コードを足す・止めるときは、`RECORDER_ACCESS_CODES` を書き換えてもう一度実行する。

## テスト

```bash
cd services/recorder-relay
npm test
```

## 録画サーバーで録画係を動かす

録画サーバー（録画アカウントで VRChat にログイン済み、OBS を「撮影の準備」で入れた Windows の PC）で、リポジトリの `apps/studio` から動かす。

1. 中継の合言葉（`RECORDER_TOKEN` と同じ値）を `%LOCALAPPDATA%\AEGIS\recorder\token.txt` に 1 行で書く（環境変数 `AEGIS_RECORDER_TOKEN` でもよい）。
2. `python -m aegis.remote serve` を動かす（中継の URL がアプリに入るまでは、環境変数 `AEGIS_RECORDER_RELAY_URL` で指す）。

動いているあいだ、数秒おきに中継へ聞きに行き、頼まれた撮影を進める。記録は `%LOCALAPPDATA%\AEGIS\logs\recorder.log`。VRChat の窓は 1280×720・日本語表示・メインの画面にある前提で操作する。手で 1 件だけ試すときは `python -m aegis.remote prepare --self-instance --record 30`。
