"""AEGIS 録画係の起動口（ADR 0242）。命令なしで設定画面、命令があれば aegis.recorder の命令（serve・autostart など）。"""
import multiprocessing
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from aegis.recorder.__main__ import main

    sys.exit(main(sys.argv[1:] or ["app"]))
