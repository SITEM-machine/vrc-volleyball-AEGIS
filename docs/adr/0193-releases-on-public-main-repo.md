# 配布場所は本体リポジトリの GitHub Releases とし、リポジトリを公開する

インストーラーと latest.json は SITEM-machine/vrc-volleyball-AEGIS の GitHub Releases に `v<版>` のタグで置く。アプリは `releases/latest/download/latest.json` を読んで更新を確かめる。利用者が認証なしで落とせるよう、リポジトリは公開にする。ソースが読めるようになるが、再利用は許さない（ADR 0191）。

## Considered Options

- リリース専用の公開リポジトリを別に作り、本体は非公開のままにする。置き場所が二つに分かれ、リリースのたびに両方を扱うため採らない。
- 自社サーバーやクラウドのストレージに置く。置き場所の用意と管理が要るため採らない。
