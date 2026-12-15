"""前の入口。録画係は aegis.recorder へ移した（ADR 0242）。

録画サーバーのタスク「AEGIS 録画係」を `-m aegis.remote autostart run` で登録したままでも動くよう、そのまま渡す。
新しく登録するときは `python -m aegis.recorder autostart install`（配布版は設定画面）を使う。
"""
import sys

from ..recorder.__main__ import main

sys.exit(main())
