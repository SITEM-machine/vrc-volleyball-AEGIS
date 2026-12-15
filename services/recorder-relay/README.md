# 録画サーバーへの中継（Cloudflare Worker）

利用者の AEGIS と、録画サーバー（録画専用の VRChat アカウントを動かす PC）のあいだを取り次ぐ（ADR 0228）。

- 録画サーバーは家のルーターの内側に居るので、自分から数秒おきに中継へ聞きに来る（`POST /recorder/poll`）。ルーターに穴は開けない。
- 利用者は利用コード（合言葉）で確かめる。撮影は同時に 1 件だけで、使用中に頼まれたら断る。
- 録画そのものは中継を通らない。録画サーバーが Google Drive（録画用の無料アカウント）へ上げ、中継はその場所を頼んだ本人にだけ渡す。終わった撮影の記録は 3 日で消す（1 時間おきの定期実行）。
- 課金の起きる仕組み（R2 など）は使わない。Cloudflare の無料プランで動く。
- 状態は Durable Object（`Hub`、1 つだけ）が持つ。中身は `src/hub.js` で、Cloudflare に依存しない形にしてあり、`npm test` で確かめる。

道の一覧は `src/index.js` の先頭。

## 置き方

GitHub の Actions で `deploy-recorder-relay` を手で実行する。必要なもの:

| 種類 | 名前 | 中身 |
|---|---|---|
| シークレット | `CLOUDFLARE_API_TOKEN` | 問い合わせの中継と同じ |
| 変数 | `CLOUDFLARE_ACCOUNT_ID` | 問い合わせの中継と同じ |
| シークレット | `RECORDER_ACCESS_CODES` | 利用コードと名前の対応（JSON）。例 `{"k3x9-…": "白金"}`。コードは 8 文字以上 |
| シークレット | `RECORDER_TOKEN` | 録画サーバーだけが持つ合言葉（長い乱数） |

利用コードを足す・止めるときは、`RECORDER_ACCESS_CODES` を書き換えてもう一度実行する。

## テスト

```bash
cd services/recorder-relay
npm test
```

## 録画サーバーで録画係を動かす

録画サーバー（録画アカウントで VRChat にログイン済み、OBS を「撮影の準備」で入れた Windows の PC）で、リポジトリの `apps/studio` から動かす。

1. 中継の合言葉（`RECORDER_TOKEN` と同じ値）を `%LOCALAPPDATA%\AEGIS\recorder\token.txt` に 1 行で書く（環境変数 `AEGIS_RECORDER_TOKEN` でもよい）。
2. 録画を上げる Google Drive にサインインする（最初に 1 度。下の「Google Drive の用意」）。
3. `python -m aegis.remote serve` を動かす（中継の URL がアプリに入るまでは、環境変数 `AEGIS_RECORDER_RELAY_URL` で指す）。

PC をつけてログインするだけで動くようにするには、3 の代わりに `python -m aegis.remote autostart install` を 1 度動かす（ADR 0241）。タスク スケジューラに「AEGIS 録画係」が登録され、ログインの 30 秒後に窓なしで動き出し、止まっても自動で動かし直す。解除は `autostart remove`、様子は `autostart status`。録画サーバーはスリープしない設定にしておく。

動いているあいだ、数秒おきに中継へ聞きに行き、頼まれた撮影を進める。記録は `%LOCALAPPDATA%\AEGIS\logs\recorder.log`。VRChat の窓は 1280×720・日本語表示・メインの画面にある前提で操作する。手で 1 件だけ試すときは `python -m aegis.remote prepare --self-instance --record 30`。

## Google Drive の用意（最初に 1 度）

録画の置き場には、運営者の Google アカウントのドライブを使う（録画は 1 時間で約 2.6 GB）。録画は専用のフォルダ「AEGIS 録画」に入り、録画係に見えるのは自分が上げたファイルだけなので、そのアカウントのほかのファイルには触れない。容量を超えたときは上げられなくなるだけで、請求は起きない。

1. そのアカウントで [Google Cloud コンソール](https://console.cloud.google.com/)を開き、プロジェクトを 1 つ作る（無料。お支払いの設定は不要）。
2. 「API とサービス」で **Google Drive API** を有効にする。
3. 「OAuth 同意画面」を作る。Google Workspace のアカウントなら対象は「内部」でよい。個人のアカウントなら「外部」にし、作ったあと公開ステータスを「本番環境」にする（「テスト」のままだと、サインインが 7 日で切れる）。求める権限は「このアプリが作ったファイルだけ」（`drive.file`）なので、Google の審査は要らない。
4. 「認証情報」で OAuth クライアント ID を作る（種類は **デスクトップ アプリ**）。JSON をダウンロードして、録画サーバーに置く。
5. 録画サーバーで `python -m aegis.remote google-login <その JSON>` を動かす。ブラウザが開くので、そのアカウントでサインインして許可する（録画サーバーの PC の上のブラウザで行う。ほかの PC やスマホで許可しても届かない）。更新用のトークンが `%LOCALAPPDATA%\AEGIS\recorder\google.json` に保存される（パスワードは保存しない）。

録画係は、上げた録画を「リンクを知っている人が受け取れる」にし、3 日過ぎたら消す。Google Workspace で組織の外へのリンク共有が止められていると渡せないので、管理コンソールの共有の設定を確かめる。ドライブがいっぱいのときは上げられず、利用者にその旨が伝わる（録画は録画サーバーに残る）。
