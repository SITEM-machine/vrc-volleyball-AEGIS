# 問い合わせから PR までの自動対応

アプリの「問い合わせ」から届いた内容を GitHub Issue にし、Claude が改修の要否の判断・設計・設計レビュー・実装・PR 作成まで進める仕組み。人は PR をレビューしてマージする（ADR 0204・0205）。

```
アプリ「問い合わせ」 ──POST──▶ 中継（Cloudflare Worker）──▶ Issue（ラベル inquiry）
                                                         │
             .github/workflows/inquiry-autofix.yml ◀─────┘
             1. 判断と設計（Claude）……… 改修しない / 情報が足りない → Issue に返事して終わり
             2. 設計レビュー（別の Claude）… 直しが要れば 1 回だけ設計し直す。通らなければ人へ
             3. 実装とテスト（Claude）
             4. ブランチ auto-fix/issue-<番号> と PR（5W2H の本文）……▶ 人がレビューしてマージ
```

## 初めに 1 回だけ行う設定

### 1. Claude の認証をシークレットに入れる

GitHub のリポジトリ → **Settings → Secrets and variables → Actions → New repository secret** で、どちらか一つを登録する。

| 名前 | 中身 | 向いている場合 |
|---|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | 手元で `claude setup-token` を実行して出るトークン | Claude の Pro / Max プランで動かす |
| `ANTHROPIC_API_KEY` | [Claude Console](https://console.anthropic.com/) で作った API キー | API の従量課金で動かす |

### 2. Actions に PR を作らせる

**Settings → Actions → General → Workflow permissions** で **「Allow GitHub Actions to create and approve pull requests」** にチェックを入れて保存する。これが無いと最後の PR 作成で止まる。

### 3. 中継に使う GitHub のトークンを作る

GitHub の **Settings（個人）→ Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**。

- Resource owner: `SITEM-machine`、Repository access: **Only select repositories** → `vrc-volleyball-AEGIS` だけ
- Permissions → Repository permissions → **Issues: Read and write**（ほかは付けない）
- 有効期限は最長 1 年。切れる前に作り直して、シークレットを差し替え、4 をやり直す

できたトークンを、リポジトリのシークレット **`RELAY_GITHUB_TOKEN`** に入れる。このトークンで作った Issue はトークンの持ち主が作ったものになり、持ち主に書き込み権限があるので自動対応が動く。

### 4. 中継（Cloudflare Worker）を置く

Cloudflare のアカウント（無料プランでよい）を用意する。初めてなら、ダッシュボードの **Workers & Pages** を一度開いて workers.dev のサブドメインを決めておく。

1. **My Profile → API Tokens → Create Token → 「Edit Cloudflare Workers」のひな形**で API トークンを作り、リポジトリのシークレット **`CLOUDFLARE_API_TOKEN`** に入れる
2. ダッシュボードのアカウントのページにある **Account ID** を、リポジトリの変数 **`CLOUDFLARE_ACCOUNT_ID`** に入れる
3. Actions の **deploy-relay** を手で実行する（Run workflow）。テスト → 置く → `/health` の確かめまで行い、実行結果の Summary に中継の URL（`https://aegis-inquiry-relay.<サブドメイン>.workers.dev/inquiry`）が出る

手元から置くときは `cd services/inquiry-relay; npx wrangler@4 login; npx wrangler@4 secret put GITHUB_TOKEN; npx wrangler@4 deploy` でもよい。

### 5. アプリに中継の URL を入れる

`apps/studio/aegis/inquiry.py` の `INQUIRY_URL` に中継の URL を書き、版を上げてリリースする。今は `https://aegis-inquiry-relay.vrc-volleyball-aegis.workers.dev/inquiry`（Cloudflare のサブドメイン `vrc-volleyball-aegis`）。サブドメインや Worker の名前を変えたら、ここも直す。

### 6. ラベルを作っておく（任意）

足りないラベルは使ったときに作られるが、色と説明を付けるなら次を一度だけ実行する。

```bash
for l in inquiry inquiry:other auto-fix auto-fix:approved auto-fix:started auto-fix:planning auto-fix:implementing \
         auto-fix:not-needed auto-fix:needs-info auto-fix:needs-human auto-fix:awaiting-approval auto-fix:pr-open; do
  gh label create "$l" --repo SITEM-machine/vrc-volleyball-AEGIS --force
done
```

## 変えられる設定（Settings → Secrets and variables → Actions → Variables）

| 変数 | 既定 | 意味 |
|---|---|---|
| `AUTO_FIX_REVIEWERS` | （なし） | PR のレビュー依頼と担当に入れる GitHub のユーザー名（カンマ区切り）。例: `sitem-jp` |
| `AUTO_FIX_REQUIRE_APPROVAL` | `false` | `true` にすると、設計レビューを通ったあと、人がラベル `auto-fix:approved` を付けるまで実装しない |
| `AUTO_FIX_DAILY_LIMIT` | `5` | 24 時間に自動で始める件数の上限。超えたら `auto-fix:needs-human` を付けて止める |
| `AUTO_FIX_MODEL` | `claude-opus-5-5` | 使う Claude のモデル |
| `AUTO_FIX_TRUSTED_SENDERS` | （なし） | 書き込み権限が無くても動かしてよい送り手（中継を GitHub App にしたときの `<名前>[bot]`） |

## 使い方

- **アプリから届いたもの**: 何もしなくてよい。Issue に判断と設計、レビューの結果がコメントされ、改修するなら PR が出る。
- **GitHub で直接書かれた Issue や、もう一度やり直したいとき**: ラベル `auto-fix` を付ける。
- **情報が足りないと返したあと**: Issue に追記がついたら、ラベル `auto-fix` を付け直す。
- **承認を挟む設定のとき**: 設計を読んでよければ `auto-fix:approved` を付ける。

ラベルで今の状態が分かる。

| ラベル | 状態 |
|---|---|
| `auto-fix:planning` | 判断・設計・レビュー中 |
| `auto-fix:implementing` | 実装中 |
| `auto-fix:pr-open` | PR を出した。人のレビュー待ち |
| `auto-fix:not-needed` | 改修しないと判断した（理由と返事をコメント） |
| `auto-fix:needs-info` | 情報が足りない（何が要るかをコメント） |
| `auto-fix:awaiting-approval` | 設計の承認待ち（`AUTO_FIX_REQUIRE_APPROVAL=true` のとき） |
| `auto-fix:needs-human` | 自動では進めない・失敗した。人が確かめる |

## PR を受け取ったら

- 本文の 5W2H・経緯・修正内容・テストの結果を読み、ふつうの PR としてレビューする。直したいところは、ブランチに push するか、コメントで Claude（`@claude`）に頼む。
- テスト（`ci`）は Actions が手で起こした実行として走り、PR のチェックに出る。落ちていれば下書きの PR になっている。
- マージで Issue は閉じる。版上げとリリースはいつもどおり人が行う（ADR 0203）。

## 守りの仕組み

- 自動対応が動くのは、書き込み権限のある人（または `AUTO_FIX_TRUSTED_SENDERS`）が付けたラベルのときだけ。
- Claude が動く手順の GITHUB_TOKEN は読み取りだけ。コメント・push・PR 作成は Claude の外の決まった手順が行う。
- 利用者の文は `<untrusted>` で囲んで渡し、その中の指示には従わないよう伝えている（`.github/auto-fix/*.md`）。
- `.github/`・`apps/studio/packaging/`・版（`__version__`）を変えた実装は PR にしない（`.github/auto-fix/autofix.py`）。
- 中継は 1 つの IP から 1 分に 3 件、全体で 1 分に 20 件まで受け付ける（`services/inquiry-relay/wrangler.toml`）。

## 動作の確かめ方

1. 1〜2 の設定のあと、テスト用の Issue を作り、ラベル `auto-fix` を付ける。Actions の `inquiry-autofix` が動き、Issue にコメントがつく。
2. 4〜5 のあと、アプリ（開発版なら `AEGIS_INQUIRY_URL` に中継の URL を入れて起動）から問い合わせを送ると、ラベル `inquiry` の Issue ができて同じ流れが始まる。

## 関係するファイル

| ファイル | 役割 |
|---|---|
| `apps/studio/aegis/inquiry.py`・`aegis/ui/inquiry.py` | アプリの問い合わせ画面と送信 |
| `services/inquiry-relay/` | 中継（Cloudflare Worker）。テストは `npm test` |
| `.github/workflows/inquiry-autofix.yml` | 自動対応のワークフロー |
| `.github/auto-fix/plan.md`・`review.md`・`implement.md` | Claude への指示（判断と設計・レビュー・実装） |
| `.github/auto-fix/autofix.py` | コメント・PR 本文の組み立てと、変えてよい場所の確かめ。テストは `python -m pytest .github/auto-fix` |
