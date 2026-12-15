# 録画係を、利用者の AEGIS とは別のアプリ「AEGIS 録画係」にする

録画係（ADR 0228）は、録画サーバーの PC に git のリポジトリと Python の仮想環境を置いて動かしていた。新しい PC を録画サーバーにするには、合言葉のファイルを手で書き、Google Cloud でプロジェクトと OAuth クライアントを作ってコマンドでサインインし、自動起動をコマンドで登録する必要があった。将来、自分の PC を録画サーバーにしてよい利用者が増えたときに、この手順では頼めない。白金さんの判断（2026-12-15）: 録画係は利用者の AEGIS とは別のインストーラーにし、Google のサインイン設定は「外部」に切り替える。

決め方:

- コードを分ける。録画係だけが使う部品は `aegis/recorder/` に置く（serve・自動起動・中継への聞きに行き・Drive へ上げる・VRChat の操作）。利用者と録画係が共有するのは `aegis/remote/` の中継とのやり取りの共通の部分（状態の名前・`RelayError`・`_Http`）と、Drive からの受け取りだけ。利用者側のコードは `aegis.recorder` を読み込まない（`tests/test_recorder_split.py`）。利用者の配布物（`packaging/aegis.spec`）は `aegis.recorder` と VRChat 画面の見本を入れない。
- 配布物を 2 つにする。リポジトリは 1 つのまま、`packaging/recorder.spec` と `packaging/installer-recorder.iss` で「AEGIS 録画係」（`AEGIS-Recorder.exe`、入れ先 `AEGIS Recorder`、別の AppId）を作る。`build.ps1 -Target recorder`。
- 版を分ける。録画係の版は `aegis/recorder/__init__.py` の `__version__`（1.0.0 から）。上げると `release-recorder` ワークフローが `recorder-v<版>` のリリースを作る。録画係だけの変更では利用者の AEGIS を出し直さない（auto-release の対象から外す）。録画係のリリースは「latest」にしない。利用者の AEGIS は `releases/latest` の latest.json を見るため。
- 録画係の更新は、決まった名前のリリース `recorder-latest` に置き直す `recorder-latest.json` で確かめる。設定画面の「最新版を確かめる」から手で行い、VRChat が動いているあいだ（撮影の途中かもしれない）は更新しない。インストーラーは入れ替えの前に、自動起動のタスクと `AEGIS-Recorder.exe` を止め、入れたあとタスクを動かし直す。
- 設定画面を作る（`aegis/recorder/app.py`）。exe を命令なしで開くと出る。上から 1. 中継の合言葉を貼る、2. Google でサインイン、3. この PC の確認（VRChat のログインしたアカウント・OBS と Spout2・OBS の録画設定）、4. ログイン時に自動で動かす（ADR 0241 のタスク）。下に、録画係が動いているか（serve の鍵）と記録の終わりの数行。画面を閉じても録画係は止まらない。ADR 0241 で取らなかった「常駐の窓・トレイ」は今も作らない。
- Google Cloud の手順をなくす。運営者が作ったデスクトップ アプリの OAuth クライアントを、ビルドのときにシークレット `AEGIS_RECORDER_GOOGLE_CLIENT_JSON` からインストーラーに同梱する（リポジトリには置かない）。デスクトップ アプリのクライアントの secret は Google も秘密として扱わず、PKCE で守る。同意画面は「外部」「本番環境」にする（テストのままだとサインインが 7 日で切れる）。権限は今までどおり `drive.file` だけ。同梱が無い版では、設定画面で JSON を選べる。
- 自動起動のタスクは、配布版では `AEGIS-Recorder.exe autostart run` を、リポジトリからは `pythonw -m aegis.recorder autostart run` を登録する。前の入口 `python -m aegis.remote …` は `aegis.recorder` へそのまま渡すので、登録済みのタスクも動き続ける。
- 合言葉・Google の更新用トークン・記録の置き場（`%LOCALAPPDATA%\AEGIS\recorder`・`logs`）は今までと同じ。リポジトリから動かしていた PC にアプリを入れても、サインインし直さずに済む。アンインストールでは自動起動を解除し、合言葉と更新用トークンを消す。

中継は変えない。録画係はまだ 1 台で、合言葉も全台共通の `RECORDER_TOKEN` のまま。複数台に対応するのは次の段階（録画係ごとの合言葉、台ごとの状態、振り分け、無料枠に収める聞きに行く間隔）。

## Considered Options

- 利用者の AEGIS に「録画係として使う」スイッチを付けて、1 つの配布物にする。利用者が使わない部品を全員に配り、録画係を直すたびに利用者の版も出し直すことになるので取らない。
- リポジトリを分ける。中継とのやり取りの取り決めや OBS・カメラの部品を両方で使うので、取り決めがずれやすくなる。配布物を分ければ足りるので取らない。
- 録画係も利用者の AEGIS と同じく起動時に自動で更新する。撮影の途中で止まると試合の録画が失われるので、今は手で、撮影していないときだけにする。
