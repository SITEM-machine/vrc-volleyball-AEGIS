# VB Studio

VRC Volleyball の 2 画面並列録画（左=見下ろし・右=横、3840×1080 / 7680×2160）を取り込み、
ラリー・スコア・選手とボールの配置・プレー・結末を解析して、見直し・直しができるデスクトップアプリ。
本リポジトリのアプリ本体（旧 Tauri 版 `apps/desktop` は削除済み）。

## 起動

リポジトリ直下の `run_studio.bat` をダブルクリック（初回は依存ライブラリを入れる）。
必要なもの: Python 3.10+、ffmpeg / ffprobe（PATH）。
ffmpeg は環境変数 `VBSTUDIO_FFMPEG` / `VBSTUDIO_FFPROBE` → 配布版の同梱物（`ffmpeg/ffmpeg.exe`）→ PATH の順に探す。
版は `vbstudio/__init__.py` の `__version__`。

```powershell
cd apps/studio
python -m pip install -r requirements.txt
python run_studio.py
```

## 流れ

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
     近くの選手に結びつけてサーブ/レシーブ/トス/スパイク/ブロックを数え、落ち先から結末を推定する。
3. **見直し・直し**: 映像（検出の重ね描き）+ 作戦ボード（マス目・0.5 秒のボール軌跡）+ ラリー一覧。
   ラリーを選ぶと開始へシーク、再生はラリー終了で止まる。得点チーム・結末・選手・プレーの編集、
   ラリーの挿入/削除（スコアは自動で付け直し）、開始/終了コマの指定、ラリー内の選手入れ替え、
   表示名、「直し済み」で仮印を外す。

キー操作: Space 再生/停止、←→ 1 コマ、Shift+←→ 1 秒、↑↓ 前後のラリー。

## 保存場所

`%LOCALAPPDATA%\VBStudio\`（`VBSTUDIO_HOME` で差し替え可）

| 場所 | 内容 |
|---|---|
| `matches\<試合名>\` | 試合フォルダ（下表）。アンインストールで残すこともできる |
| `settings.json` | アプリの設定（「最後に開いた」など）。試合フォルダとは分け、アンインストールで消す |
| `logs\vbstudio.log` | 動作の記録と、拾えなかった例外（2 MB × 4 世代） |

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
powershell -ExecutionPolicy Bypass -File packaginguild.ps1
```

`dist\VBStudio\VBStudio.exe`（onedir）ができる。専用の仮想環境 `.venv-build` に
`packaging/requirements-lock.txt` の版を入れ、テストを通してから PyInstaller（`packaging/vbstudio.spec`）で固める。
ffmpeg / ffprobe は `packaging/fetch_ffmpeg.ps1` が LGPL ビルドを固定 URL と SHA-256 で取って同梱する（ADR 0191）。
続けて第三者ライセンスを `licenses\` に集め、Inno Setup 6（`winget install JRSoftware.InnoSetup`）で
`dist\VBStudio-Setup-<版>.exe` を作る（`packaging/installer.iss`）。

インストーラーはユーザー単位で `%LOCALAPPDATA%\Programs\VB Studio` に入れ、「アプリの追加と削除」に載る。
アンインストールは試合フォルダを「すべて消す / すべて残す（既定）」から一度だけ選ぶ。設定とログはいつも消す。
サイレント（`/VERYSILENT`）では残す。`/DELETEMATCHES=1` を付けたときだけ聞かずに消す。

## 自動更新

アプリは起動 3 秒後に裏で `latest.json`（`vbstudio/update.py` の `MANIFEST_URL`）を読み、新しい版があれば知らせる。
ホームの「更新を確認」でも確かめられる。ネットが無ければ起動時は黙って飛ばす。
更新を選ぶとインストーラーを落として SHA-256 を照らし合わせ、解析を区切ってアプリを閉じ、
インストーラー（`/UPDATE=1`）がアプリの終わりを待って入れ替え、開き直す。中断した解析は次の起動で続く。

リリースの手順:
1. `vbstudio/__init__.py` の `__version__` を上げる。
2. `packaginguild.ps1 -Notes "変更の一言"` で `dist\VBStudio-Setup-<版>.exe` と `dist\latest.json` を作る。
3. タグを付けて GitHub Releases に両方を上げる（`latest.json` の url は `-ReleaseBaseUrl` で決まる。既定は本リポジトリの Releases、ADR 0193）。
   ```powershell
   git tag -a v<版> -m "VB Studio <版>"; git push origin v<版>
   gh release create v<版> apps\studio\dist\VBStudio-Setup-<版>.exe apps\studio\dist\latest.json --verify-tag --latest --title "VB Studio <版>" --notes "..."
   ```
   `latest.json` は必ず最新のリリースに付ける（アプリは `releases/latest/download/latest.json` を読む）。

`VBSTUDIO_UPDATE_URL` で確認先を差し替えられる（開発中はこれを付けたときだけ起動時に確かめる）。

## テスト

```powershell
cd apps/studio
python -m pytest -q tests
```
