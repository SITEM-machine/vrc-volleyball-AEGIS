# 録画サーバーへの中継（Firebase Realtime Database）

利用者の AEGIS と、録画サーバー（録画専用の VRChat アカウントを動かす PC）のあいだを取り次ぐ（ADR 0228、0243）。

- 中継にはサーバーのプログラムが無い。利用者の AEGIS と録画係が Firebase の Realtime Database を直に読み書きし、
  誰が何を書けるかは、このフォルダのデータベースの決まり（`database.rules.json`）で守る。
- 無料の **Spark プラン**で動かす。支払い方法を登録しないので、課金は起きない。枠（通信量 月 10 GB・同時接続 100・保存 1 GB）を超えたときは止まるだけ。
  枠は「回数」ではなく「通信量」で数えるので、録画サーバーが何台あっても、待機中の通信は「生きている印」（15 秒おき）だけで済む。
- 利用者は利用コード、録画係は台ごとの合言葉で Firebase Authentication にサインインする。使ってよい人は、運営者が名簿
  （`members`・`recorder_accounts`）に書いた人だけ。コードを作る・止めるのは `python -m aegis.recorder admin`。
- 録画サーバーは何台でもよい。利用者が頼むと、空いていて動いている台を 1 台取る。取り合っても、先に書いた人だけが通る。
- 録画そのものは中継を通らない。録画係が Google Drive へ上げ、中継はその場所を頼んだ本人にだけ渡す。終わった撮影の記録は、録画係が 3 日で消す。

データベースの形と、誰が書けるかは `build_rules.py` の先頭と `apps/studio/aegis/remote/relay.py` の先頭にある。
決まりを変えるときは `build_rules.py` を直して `python build_rules.py` で `database.rules.json` を書き直す（手で直さない）。

## 用意（運営者が最初に 1 度）

1. [Firebase コンソール](https://console.firebase.google.com/)で、運営者の Google アカウントでプロジェクトを作る（Google アナリティクスは要らない）。左下のプランが **Spark** であることを確かめる。「アップグレード」は押さない。
2. 「構築」→「Authentication」→「始める」→「ログイン方法」で **メール / パスワード** を有効にする（「メールリンク」はオフのまま）。
3. 「構築」→「Realtime Database」→「データベースを作成」。場所は **シンガポール（asia-southeast1）**、「**ロックモード**で開始」。
4. Realtime Database の「ルール」タブに、このフォルダの `database.rules.json` の中身をそのまま貼って「公開」。決まりを変えたときも同じ。
5. 「プロジェクトの設定」→「全般」で **ウェブ API キー** を、Realtime Database の「データ」タブの上で **データベースの URL**（`https://…firebasedatabase.app`）を控え、
   `apps/studio/aegis/remote/firebase.py` の `API_KEY`・`DATABASE_URL` に入れる。どちらも公開してよい値（守りは決まりで行う）。
   ウェブ API キーが出ていなければ、「プロジェクトの概要」の「アプリを追加」→「ウェブ」で登録すると出る。
6. 運営者のアカウントを作る（リポジトリの `apps/studio` で）。

   ```powershell
   python -m aegis.recorder admin init
   ```

   出てきたコードは人に見せずに控える。Realtime Database の「データ」タブで、根に `admins` → `<出てきた uid>` → `true` を足す（コンソールからの書き込みには決まりが当たらない）。
7. 利用コードと録画係の合言葉を作る。今の利用コードを引き継ぐときは `--code` で今のコードを渡す（利用者は入れ直さずに済む）。

   ```powershell
   $env:AEGIS_FIREBASE_ADMIN_CODE = "<6 のコード>"   # 省くと打ち込みを求められる
   python -m aegis.recorder admin add-user 白金 --code <今の利用コード>
   python -m aegis.recorder admin add-recorder 2台目     # 録画サーバー 1 台に 1 つ。出てきた合言葉を、その台の設定画面に貼る
   python -m aegis.recorder admin list
   python -m aegis.recorder admin remove <uid>          # 名簿から外すと、そのコードは使えなくなる
   ```

使った量は Realtime Database の「使用状況」タブで見られる。

## テスト

Firebase のエミュレーター（Java が要る）に対して、決まりと利用者・録画係・運営者の道具を通しで確かめる。CI でも `recorder-firebase` ワークフローで走る。

```bash
cd services/recorder-firebase
python build_rules.py --check
npx firebase-tools emulators:exec --only database,auth --project demo-aegis \
  "cd ../../apps/studio && AEGIS_FIREBASE_EMULATOR_TEST=1 python -m pytest -q tests/test_relay_firebase.py"
```

## 録画サーバーで録画係を動かす

録画サーバー（録画アカウントで VRChat にログイン済みの Windows の PC）には、利用者の AEGIS とは別のアプリ「AEGIS 録画係」を入れる（ADR 0242）。GitHub Releases の `recorder-v` で始まるリリースから `AEGIS-Recorder-Setup-<版>.exe` を落として入れ、開いた設定画面で上から順に済ませる。

1. 中継の合言葉（上の 7 の `admin add-recorder` で、その台のために作ったもの）を貼って保存する（`%LOCALAPPDATA%\AEGIS\recorder\token.txt` に入る）。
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
