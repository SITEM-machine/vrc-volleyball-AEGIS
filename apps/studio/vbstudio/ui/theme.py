"""見た目（色・角丸・文字の大きさ）をまとめる。"""
from __future__ import annotations

from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import QApplication

BG = "#F4F5F9"
CARD = "#FFFFFF"
TEXT = "#1F2330"
SUB = "#6B7184"
LINE = "#E3E6EE"
ACCENT = "#FF7A2F"
ACCENT_DARK = "#E5651C"
BLUE = "#3E6BFF"
RED = "#F0483E"
BLUE_SOFT = "#E8EEFF"
RED_SOFT = "#FFE9E7"

TEAM = {"blue": BLUE, "red": RED}
TEAM_SOFT = {"blue": BLUE_SOFT, "red": RED_SOFT}
TEAM_NAME = {"blue": "青チーム", "red": "赤チーム"}


def qcolor(hex_: str, alpha: int = 255) -> QColor:
    c = QColor(hex_)
    c.setAlpha(alpha)
    return c


QSS = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-size: 14px;
}}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 26px; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 18px; font-weight: 700; }}
QLabel[role="sub"] {{ color: {SUB}; font-size: 13px; }}
QLabel[role="big"] {{ font-size: 34px; font-weight: 800; }}

QFrame[role="card"] {{
    background: {CARD};
    border: 1px solid {LINE};
    border-radius: 16px;
}}
QFrame[role="card"] QWidget {{ background: transparent; }}
QFrame[role="card"]:hover[clickable="true"] {{ border: 2px solid {ACCENT}; }}
QFrame[role="card"][selected="true"] {{ border: 2px solid {ACCENT}; background: #FFF6F0; }}

QPushButton {{
    background: {CARD};
    border: 1px solid {LINE};
    border-radius: 12px;
    padding: 8px 16px;
    font-size: 14px;
}}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:disabled {{ color: #B0B4C0; }}
QPushButton[kind="primary"] {{
    background: {ACCENT}; color: white; border: none; font-weight: 700; font-size: 15px; padding: 12px 22px;
}}
QPushButton[kind="primary"]:hover {{ background: {ACCENT_DARK}; }}
QPushButton[kind="primary"]:disabled {{ background: #F6C3A6; color: white; }}
QPushButton[kind="ghost"] {{ background: transparent; border: none; color: {SUB}; padding: 6px 10px; }}
QPushButton[kind="ghost"]:hover {{ color: {TEXT}; }}
QPushButton[kind="round"] {{
    background: {ACCENT}; color: white; border: none; border-radius: 26px; padding: 0; font-size: 20px;
}}
QPushButton[kind="round"]:hover {{ background: {ACCENT_DARK}; }}
QPushButton[kind="nav"] {{
    border-radius: 22px; min-height: 44px; padding: 0 18px; font-size: 14px;
}}
QPushButton[kind="toggle"] {{
    border-radius: 18px; padding: 8px 16px; font-size: 14px;
}}
QPushButton[kind="toggle"]:checked {{ background: {TEXT}; color: white; border-color: {TEXT}; font-weight: 700; }}
QPushButton[kind="toggle"][team="blue"]:checked {{ background: {BLUE}; border-color: {BLUE}; }}
QPushButton[kind="toggle"][team="red"]:checked {{ background: {RED}; border-color: {RED}; }}

QLineEdit {{
    background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; padding: 10px 12px; font-size: 15px;
}}
QLineEdit:focus {{ border-color: {ACCENT}; }}

QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: #CDD1DC; border-radius: 4px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}

QProgressBar {{
    background: {LINE}; border: none; border-radius: 4px; height: 8px; text-align: center; font-size: 0px;
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}

QMenu {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; padding: 6px; }}
QMenu::item {{ padding: 8px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {BG}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: 4px 8px; }}

QToolTip {{ background: {TEXT}; color: white; border: none; padding: 6px; border-radius: 6px; }}
QSlider::groove:horizontal {{ height: 6px; background: {LINE}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QComboBox {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 10px; padding: 6px 10px; }}
"""


def apply(app: QApplication) -> None:
    f = QFont()
    f.setFamilies(["Yu Gothic UI", "Meiryo UI", "Segoe UI"])
    f.setPointSizeF(10.5)
    app.setFont(f)
    app.setStyleSheet(QSS)
