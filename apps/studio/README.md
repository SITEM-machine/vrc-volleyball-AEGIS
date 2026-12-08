# AEGIS

VRC Volleyball の 2 画面並列録画（左=見下ろし・右=横、3840×1080 / 7680×2160）を取り込み、
ラリー・スコア・選手とボールの配置・プレー・結末を解析して、見直し・直しができるデスクトップアプリ。

## 起動

リポジトリ直下の `test_launch.bat` をダブルクリックし、メニューから選ぶ（初回は依存ライブラリを入れる）。
中身は `test_launch.ps1`（bat は cmd が日本語を読み違えないよう英字だけにして、これを呼ぶだけ）。
引数でも選べる: `run`（テスト用データで起動）、`run real`（ふだんのデータで起動）、`test`（テストを通してから起動）、
`pytest`（テストだけ）、`reinstall`（依存の入れ直し）、`build`（配布版のビルド）。
依存は `.venv-dev` に `packaging/requirements-lock.txt` の固定版で入れ、その内容が変わったときだけ入れ直す。
テスト用データは `%LOCALAPPDATA%\AEGIS-dev`（`AEGIS_HOME` が付いていればそちら）。インストール版の AEGIS が起動中なら止める（一つしか開けないため）。
必要なもの: Python 3.10〜3.13、ffmpeg / ffprobe（PATH。無ければ `packaging/ffmpeg/` の写しかインストール版の同梱物を使う）。
ffmpeg は環境変数 `AEGIS_FFMPEG` / `AEGIS_FFPROBE` → 配布版の同梱物（`ffmpeg/ffmpeg.exe`）→ PATH の順に探す。
版は `aegis/__init__.py` の `__version__`。

```powershell
cd apps/studio
python -m pip install -r requirements.txt
python run_studio.py
```

## 流れ

0. **撮影**: 録画は OBS Studio で撮る。初回起動ではチュートリアル（`aegis/tutorial.py`）が開き、ホームの「使い方」からも見返せる。
   チュートリアルは実際の画面の絵を見せて押す場所を示す（ADR 0207）。絵は Windows で `docs/tutorial/build_tutorial_shots.py <録画 mp4>` を実行して撮り直す（`--only=home` などで一部の画面だけも撮れる）。
   ホームの右下には「最新版にする」と版を置き、その真上に「お問い合わせ・ご提案」を一覧の上に浮かせて置く（ADR 0209）。
   ホームの「撮影の準備」で、OBS・Spout2 プラグイン・録画設定・VRChat のカメラパス・録画の保存先を上から順に済ませる。済んだ手順には ✓ が付く。
   VRChat の 2 視点は、同梱のカメラドリーのパス（リポジトリ直下の `vrchat/`）を `ドキュメント\VRChat\CameraPaths` に置き、VRChat の中でインポートする（ADR 0202、`aegis/vrchat.py`）。
   録画設定は同梱の `obs/` を OBS の設定フォルダへ入れ、PC のグラフィックスに合う録画方式（NVENC / AMF / QuickSync / x264）を選ぶ（ADR 0197・0199、`aegis/obs.py`）。
   ホームの「試合を録画する」では、OBS（obs-websocket）と VRChat（OSC の `/usercamera/*`・`/dolly/*`）をアプリから操作する。
   「録画できる状態にする」で OBS を開き、VRChat のカメラをストリーム・Spout ON にして同梱のパスを読み込み・再生する。
   録画開始・停止は何度でも繰り返せ、「OBS とカメラを閉じる」で録画・ドリー・カメラ・OBS をまとめて閉じる（ADR 0206、`aegis/capture.py`）。
   録画のあいだは VRChat と OBS を軽く保つため、解析を休み（子プロセスごと止め、録画を止めると続きから進む）、ほかの画面へは移れない。OBS の状態は数秒に 1 回だけ聞く（ADR 0215）。
   録画していないときも、解析の子プロセスは優先度を下げて走らせ、解析中のホームは変わった試合のカードだけ描き直す（ADR 0216）。
   最後に短いテスト録画を読ませると、解像度・fps・左右の並び・コートの位置・スコア表示を判定し、直し方を出す（ADR 0200、`aegis/recording_check.py`）。

1. **取り込み**: mp4 を選び、並べプレビューで試合開始・終了のコマを決めて「取り込んで解析を始める」。
   録画はアプリの試合フォルダへコピーし、以後はそのコピーを使う（元の録画は動かしても消してもよい）。
   コピー中は進み具合を出し、取りやめられる。空き容量が足りなければ取り込まない。
2. **解析**（自動・1 試合ずつ・止める/再開/やり直し可、終了しても次回起動で続く）
   - 位置取り: 見下ろしから青/赤の足元円（リング形状の色検出）とボール（緑の模様）、横のスコア表示を毎フレーム読む。
     1 分ごとのチャンクに分けて並列処理し、終わったチャンクは再開時に飛ばす。
   - 提案: スコアが変わったフレーム = 得点（ラリー終了）。0-0 に戻ればセットの区切り。
     選手はフレーム間追跡 + 見た目（色ヒストグラム）でチームごと 4 人の ID に結びつけ、
     ワープ後のサーブ時配置で、ローテーションの規則（サーブ権を取ったチームだけ時計回りに一つ回る）に合うよう付け直す。
     サーブは、サーブ時配置で分かったサーバー（エンドラインの後ろの 1 人）の手元からネットへ向かう最初の打球とする。
     見下ろしは正射影なので、ボールは接触の間ほぼ等速直線で動く。速度が急に変わったコマを接触とし、
     近くの選手に結びつけてサーブ/レシーブ/ディグ/トス/スパイク/ブロックを数え、落ち先から結末を推定する。
3. **見直し・直し**: 映像（検出の重ね描き）+ 作戦ボード（マス目・0.5 秒のボール軌跡）+ ラリー一覧。
   ラリーを選ぶと開始へシーク、再生はラリー終了で止まる。得点チーム・結末・選手・プレーの編集、
   ラリーの挿入/削除（スコアは自動で付け直し）、開始/終了コマの指定、ラリー内の選手入れ替え、
   表示名、「直し済み」で仮印を外す。
   スパイクごとに、クロスブロックの位置（スパイカー側サイドラインから内側 1〜3.5 マスのネット際。理想ブロック位置）を出し、
   ブロック担当の人と、あと何マス動けばよかったか、スパイクが範囲の中を通ったかを示す（`aegis/block.py`）。
   ディグも、防衛方針（Ver 0.8）に沿って逆サイド前衛・対角後衛・ストレートの理想位置（理想ディグ位置）を出し、
   スパイクの瞬間に担当の人がどれだけずれていたかを示す（`aegis/dig.py`）。
   スパイクの打点がアンテナより上なら「高打点スパイク」と判定し、プレーの流れと理想ブロック位置の札に出す。
   打点の高さは、見下ろしのボールの位置の真上を横カメラで見て読む（`aegis/side_camera.py`・`aegis/spike_height.py`）。
   トスの前には、セット位置に合わせて寄せた守る側 4 人の構えの位置（理想初期位置）を出し、
   トスの 0.2 秒前に担当の人がどれだけずれていたかを示す（`aegis/initial.py`）。まだ打つサイドが決まっていないので、
   4 人は「初期前衛」2 人・「初期後衛」2 人と呼ぶ。
   ラリー枠では 3 つとも、スパイク（トス）ごとに 1 枠を左右に分け、左に攻撃側（打った人・位置・打点）、
   右に守る側の「理想位置とのギャップ」を「位置通り」「下1マス、左1マス」のように、理想位置から見たずれの事実で出す（`GapCard`）。
   3 つの見出しの右のヘルプの印（`HelpMark`）に乗せるか押すと、基準の瞬間・位置の決め方・「位置どおり」の範囲を説明する。

再生位置の帯は並んだ 2 画面の映像のすぐ下に横幅いっぱいで置き、映像と作戦ボードに重ねるガイドの ON/OFF は、レイヤーの絵つきの「ガイド表示」プルダウン 1 つにまとめる。中は出る場所ごとの見出し（理想位置のガイド／作戦ボード／映像）の下に、理想のブロック位置・理想のディグ位置・理想の初期位置・ボールの軌道・選手とボールの検出マーカーを並べ、いつ出るか（スパイク時・トスの前）を添える（`VIEW_TOGGLES` に足せば項目が増える）。

キー操作: Space 再生/停止、←→ 1 コマ、Shift+←→ 1 秒、↑↓ 前後のラリー、T ボール軌道の表示、B 理想ブロック位置の表示、D 理想ディグ位置の表示、S 理想初期位置の表示。

## 保存場所

`%LOCALAPPDATA%\AEGIS\`（`AEGIS_HOME` で差し替え可）

旧名 VB Studio の `%LOCALAPPDATA%\VBStudio\` があり、`AEGIS\` がまだ無ければ、インストール時と起動時にフォルダごと移す（`aegis/paths.py` の `migrate_legacy_home`）。

| 場所 | 内容 |
|---|---|
| `matches\<試合名>\` | 試合フォルダ（下表）。アンインストールで残すこともできる |
| `settings.json` | アプリの設定（「最後に開いた」など）。試合フォルダとは分け、アンインストールで消す |
| `logs\aegis.log` | 動作の記録と、拾えなかった例外（2 MB × 4 世代） |

試合フォルダの中身:

| ファイル | 内容 |
|---|---|
| `match.json` | 試合区間・表示名・解析状態（アプリが書いた試合の印） |
| `video.mp4` | 取り込み時にコピーした録画 |
| `work/` | 検出のチャンクと `detections.npz` |
| `tracks.npz` | フレームごとの選手 8 人（blue-1..4, red-1..4）とボールの位置（FHD 見下ろしピクセル） |
| `rallies.json` | ラリー・プレー・結末（提案と直し） |

## 配布版のビルド

```powershell
cd apps/studio
powershell -ExecutionPolicy Bypass -File packaging\build.ps1
```

`dist\AEGIS\AEGIS.exe`（onedir）ができる。専用の仮想環境 `.venv-build` に
`packaging/requirements-lock.txt` の版を入れ、テストを通してから PyInstaller（`packaging/aegis.spec`）で固める。
ffmpeg / ffprobe は `packaging/fetch_ffmpeg.ps1` が LGPL ビルドを固定 URL と SHA-256 で取って同梱する（ADR 0191）。
続けて第三者ライセンスを `licenses\` に集め、Inno Setup 6（`winget install JRSoftware.InnoSetup`）で
`dist\AEGIS-Setup-<版>.exe` を作る（`packaging/installer.iss`）。

インストーラーはユーザー単位で `%LOCALAPPDATA%\Programs\AEGIS` に入れ、「アプリの追加と削除」に載る。
アンインストールは試合フォルダを「すべて消す / すべて残す（既定）」から一度だけ選ぶ。設定とログはいつも消す。
サイレント（`/VERYSILENT`）では残す。`/DELETEMATCHES=1` を付けたときだけ聞かずに消す。

## 自動更新

アプリは起動 3 秒後に裏で `latest.json`（`aegis/update.py` の `MANIFEST_URL`）を読み、新しい版があれば知らせる。
ホームの「最新版にする」でも確かめられる。ネットが無ければ起動時は黙って飛ばす。
更新を選ぶとインストーラーを落として SHA-256 を照らし合わせ、解析を区切ってアプリを閉じ、
インストーラー（`/UPDATE=1`）がアプリの終わりを待って入れ替え、開き直す。中断した解析は次の起動で続く。

リリースの手順（GitHub Actions の `auto-release` と `release` が自動で行う、ADR 0208）:
1. PR を main にマージする。配布版に入る場所（`apps/studio/` のテストと `.md` 以外、`obs/`、`vrchat/`）が変わっていれば、
   `auto-release` がパッチ版を上げるコミットを main に積む。上げ幅は PR のラベル `release:minor`・`release:major`、出さないときは `release:skip`。
   更新の案内は PR 本文の「## 更新の案内」。空なら Claude が PR から書き、それも無ければ PR のタイトル。
2. 続けて `release` がテスト → PyInstaller → インストーラー → `latest.json` を作り、タグ `v<版>` を打って、リリース（latest）に載せる。
3. 出しそこねたマージ済みの PR は、Actions の画面から `auto-release` を PR 番号を入れて手で実行すれば出せる。

自分で版を上げるとき（ADR 0203）:
1. `aegis/__init__.py` の `__version__` を上げてコミットし、main に push する。
   コミットの本文の 1 行目が更新の案内（latest.json の notes）になる（無ければ「AEGIS <版>」）。
   ```
   chore(release): 0.1.9

   変更の一言（アプリの更新通知に出る）
   ```
2. Actions がテスト → PyInstaller → インストーラー → `latest.json` を作り、タグ `v<版>` を打って、リリース（latest）に載せる。
   そのタグがもうあれば何もしない。

ほかの出し方:
- 手でタグを打つ（従来どおり）: `git tag -a v<版> -m "変更の一言"; git push origin v<版>`。タグと `__version__` が違えば止まる。
- Actions の画面から手で `release` を実行する: 既定はビルドだけして成果物を残す（試し用）。「release」をオンにすると、今の `__version__` でタグとリリースを作る（案内は「notes」に書く）。

手元でビルドだけするときは `packaging\build.ps1`。ffmpeg は本リポジトリのリリース `deps-ffmpeg-n8.1.4`（写し）から取る。

`AEGIS_UPDATE_URL` で確認先を差し替えられる（開発中はこれを付けたときだけ起動時に確かめる）。

## 問い合わせ

ホームの「お問い合わせ・ご提案」から、不具合の報告・要望・質問を送れる（`aegis/inquiry.py`、ADR 0204）。
中継（`services/inquiry-relay`）を通って本リポジトリの Issue（ラベル `inquiry`）になり、
Claude が改修の要否を判断して PR まで自動で進める（ADR 0205、[docs/inquiry-autofix.md](../../docs/inquiry-autofix.md)）。
中継の URL は `aegis/inquiry.py` の `INQUIRY_URL`（`https://aegis-inquiry-relay.vrc-volleyball-aegis.workers.dev/inquiry`、
`AEGIS_INQUIRY_URL` で差し替え可）。中継に届かないときは、GitHub の Issue を書く画面をブラウザで開くかを聞く。
「内容」の入力欄の下に今の文字数（`123 / 4000`）が出て、上限を超えると赤くなる。

## テスト

```powershell
cd apps/studio
python -m pytest -q tests
```
