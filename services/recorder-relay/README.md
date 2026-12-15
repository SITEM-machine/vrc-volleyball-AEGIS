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

録画サーバー（録画アカウントで VRChat にログイン済みの Windows の PC）には、利用者の AEGIS とは別のアプリ「AEGIS 録画係」を入れる（ADR 0242）。GitHub Releases の `recorder-v` で始まるリリースから `AEGIS-Recorder-Setup-<版>.exe` を落として入れ、開いた設定画面で上から順に済ませる。

1. 中継の合言葉（`RECORDER_TOKEN` と同じ値）を貼って保存する（`%LOCALAPPDATA%\AEGIS\recorder\token.txt` に入る）。
2. 「Google でサインイン」を押し、この PC のブラウザで録画を置く Google アカウントにサインインして許可する（下の「Google Drive の用意」）。
3. この PC の確認: VRChat に録画アカウントでログインしてあること、OBS と Spout2 が入っていること。OBS の録画設定は「OBS の録画設定を入れる」で入る。
4. 「ログイン時に自動で動かす」をオンにする（ADR 0241）。タスク スケジューラに「AEGIS 録画係」が登録され、いまも動き出す。以後はログインの 30 秒後に窓なしで動き、止まっても自動で動かし直す。録画サーバーはスリープしない設定にしておく。

設定画面の下に、録画係が動いているかと記録（`%LOCALAPPDATA%\AEGIS\logs\recorder.log`）の終わりの数行が出る。画面を閉じても録画係は止まらない。VRChat の窓は 1280×720・日本語表示・メインの画面にある前提で操作する。録画係の更新は設定画面の「最新版を確かめる」で行う（VRChat が動いているあいだは撮影中とみなして更新しない）。

開発中はリポジトリの `apps/studio` から `python -m aegis.recorder <命令>` で同じことができる（`app` で設定画面、`serve`、`autostart install|remove|status`、`google-login [JSON]`、手で 1 件だけ試す `prepare --self-instance --record 30`）。前の入口 `python -m aegis.remote …` も、そのまま `aegis.recorder` に渡る。

### 録画係を出す

録画係の版は `apps/studio/aegis/recorder/__init__.py` の `__version__` で、利用者の AEGIS とは別に数える。上げて main に入れると、`release-recorder` ワークフローがインストーラーを作り、`recorder-v<版>` のリリースを作って、設定画面が見る `recorder-latest` の `recorder-latest.json` を置き直す。録画係だけの変更では利用者の AEGIS は出し直さない（`.github/release/auto_release.py`）。

出すには、リポジトリのシークレット `AEGIS_RECORDER_GOOGLE_CLIENT_JSON` に、下の 4 で作った OAuth クライアントの JSON（中身そのもの）を置いておく。インストーラーに同梱され、新しい PC では「Google でサインイン」を押すだけになる。デスクトップ アプリのクライアントの secret は Google も秘密として扱わない（PKCE で守る）が、リポジトリには置かない。

## Google Drive の用意（運営者が最初に 1 度）

録画の置き場には、録画サーバーでサインインした Google アカウント（今は運営者のもの）のドライブを使う（録画は 1 時間で約 2.6 GB）。録画は専用のフォルダ「AEGIS 録画」に入り、録画係に見えるのは自分が上げたファイルだけなので、そのアカウントのほかのファイルには触れない。容量を超えたときは上げられなくなるだけで、請求は起きない。

1. 運営者の Google アカウントで [Google Cloud コンソール](https://console.cloud.google.com/)を開き、プロジェクトを 1 つ作る（無料。お支払いの設定は不要）。
2. 「API とサービス」で **Google Drive API** を有効にする。
3. 「OAuth 同意画面」（Google Auth Platform の「対象」）を **外部** にし、公開ステータスを **本番環境** にする（「テスト」のままだとサインインが 7 日で切れ、登録したテスト ユーザーしかサインインできない）。求める権限は「このアプリが作ったファイルだけ」（`drive.file`）で、Google の分類では機密でない権限なので、重い審査は要らない。
4. 「認証情報」で OAuth クライアント ID を作る（種類は **デスクトップ アプリ**）。JSON をダウンロードし、中身をシークレット `AEGIS_RECORDER_GOOGLE_CLIENT_JSON` に置く。
5. 録画サーバーの設定画面で「Google でサインイン」を押す。ブラウザが開くので、録画を置くアカウントでサインインして許可する（録画サーバーの PC の上のブラウザで行う。ほかの PC やスマホで許可しても届かない）。更新用のトークンが `%LOCALAPPDATA%\AEGIS\recorder\google.json` に保存される（パスワードは保存しない）。

録画係は、上げた録画を「リンクを知っている人が受け取れる」にし、3 日過ぎたら消す。Google Workspace で組織の外へのリンク共有が止められていると渡せないので、管理コンソールの共有の設定を確かめる。ドライブがいっぱいのときは上げられず、利用者にその旨が伝わる（録画は録画サーバーに残る）。
