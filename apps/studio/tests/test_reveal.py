"""動画の場所を開く: explorer へ渡す 1 行。"""
from pathlib import PureWindowsPath

from aegis.reveal import explorer_command


def test_explorer_command_quotes_path_with_spaces_and_japanese():
    p = PureWindowsPath(r"C:\Users\a b\Videos\試合 1.mp4")
    assert explorer_command(p) == r'explorer /select,"C:\Users\a b\Videos\試合 1.mp4"'
