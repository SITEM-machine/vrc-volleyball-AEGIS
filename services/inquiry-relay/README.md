# 問い合わせの中継（Cloudflare Worker）

AEGIS の「問い合わせ」画面から `POST /inquiry` で受けた JSON を確かめ、GitHub Issue（ラベル `inquiry`）を作る（ADR 0204）。
GitHub のトークンはここのシークレットだけに置き、アプリには埋め込まない。

置き方は [docs/inquiry-autofix.md](../../docs/inquiry-autofix.md) の「中継（Cloudflare Worker）を置く」。

## 受け付けるもの

```json
{"category": "bug|request|question|other", "title": "…（80 文字まで）", "body": "…（10〜4000 文字）",
 "app_version": "0.1.8", "os": "Windows 10 …", "log": "…（任意、6000 文字まで）"}
```

- `User-Agent` が `AEGIS/` で始まるものだけ。16 KB まで。
- 1 つの IP から 1 分に 3 件、全体で 1 分に 20 件まで（`wrangler.toml`）。超えたら 429。
- 返事: 201 `{"number": 12, "url": "https://github.com/…/issues/12"}`、400 / 413 / 429 / 502 は `{"error": "…"}`。
- Issue の本文では `@名前` と `#番号` を無害にし（通知や参照にしない）、利用者が書いた文であることを示す。

## テスト

```bash
cd services/inquiry-relay
npm test
```
