"""見た目（色・角丸・文字の大きさ）をまとめる。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette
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

GREEN = "#1FA971"
WARN = "#D99A00"

# AEGIS のしるしの色（ロゴの盾と照準の色。docs/logo/build_logo.py の LIGHT / DARK の sig）。
# 「押すもの」はオレンジのまま、「AEGIS が読んだ・解析した」ことを示すところ（解析中のバー・完了の知らせ・
# 解析が出した数字）に使う。INK は起動の演出と同じ黒で、知らせの地などに使う
SIGNAL = "#0FA89A"
SIGNAL_BRIGHT = "#3FE0D0"
SIGNAL_SOFT = "#E2F5F2"
INK = "#0B0F14"
STEEL = "#2A323D"

# 数字（スコア・時間・点数）の字体。計器のように読める幅の詰まった字体にする（Windows に入っている）
NUM_FONT = "Bahnschrift"
FONT_JA = "Yu Gothic UI"  # 数字の字体と並べて書くときの、日本語の字体

# ---- 形と余白のきまり（どの画面もこれを使う。数字を画面ごとに書かない）
PAGE_MARGINS = (32, 24, 32, 20)   # 画面のふち（左・上・右・下）
CARD_PAD = (20, 16, 20, 16)       # カードの内側
GAP = 12                          # カードとカード、部品と部品のあいだ
HEAD_GAP = 14                     # 見出しの帯と中身のあいだ
RADIUS_CARD = 14                  # カード
RADIUS_CTRL = 10                  # ボタン・入力欄・カードの中の小さな枠
CTRL_H = 38                       # ボタン・入力欄の高さ（並べたときに高さがそろう）
ROUND = 40                        # 丸い再生ボタンの直径

TEAM = {"blue": BLUE, "red": RED}
TEAM_SOFT = {"blue": BLUE_SOFT, "red": RED_SOFT}
TEAM_NAME = {"blue": "青チーム", "red": "赤チーム"}


def qcolor(hex_: str, alpha: int = 255) -> QColor:
    c = QColor(hex_)
    c.setAlpha(alpha)
    return c


# ボタン・入力欄・進み具合のバー。カードの中では「QFrame[role="card"] QWidget」（中身を透明にする規則）
# の方が強く効いてしまい、オレンジのボタンが白地に白文字で見えなくなるので、カードの中向けに
# 同じ規則をもう一度、カードを前に付けて書く。カードから開くメニュー・確認の小窓・入力の小窓・
# リストも同じで、背景が透明になると Windows では黒く塗られて文字が読めなくなる。
_CONTROLS = """
@P QDialog { background: @BG; color: @TEXT; }

@P QPushButton {
    background: @CARD; color: @TEXT;
    border: 1px solid @LINE;
    border-radius: @RC;
    padding: 0 16px; min-height: @H1;
    font-size: 14px;
}
@P QPushButton:hover { border-color: @ACCENT; }
@P QPushButton:pressed { background: @BG; }
@P QPushButton:disabled { color: #A9AEBB; background: @CARD; border-color: @LINE; }
@P QPushButton[kind="primary"] {
    background: @ACCENT; color: white; border: none; font-weight: 700; padding: 0 18px; min-height: @H0;
}
@P QPushButton[kind="primary"]:hover { background: @ACCENT_DARK; }
@P QPushButton[kind="primary"]:pressed { background: #CC5612; }
@P QPushButton[kind="primary"]:disabled { background: #F6C3A6; color: white; }
@P QPushButton[kind="danger"] {
    background: @RED; color: white; border: none; font-weight: 700; padding: 0 18px; min-height: @H0;
}
@P QPushButton[kind="danger"]:hover { background: #D63A31; }
@P QPushButton[kind="danger"]:disabled { background: #F7B5B0; color: white; }
@P QPushButton[kind="ghost"] { background: transparent; border: none; color: @SUB; padding: 0 10px; min-height: @H0; border-radius: 8px; }
@P QPushButton[kind="ghost"]:hover { color: @TEXT; background: @LINE; }
@P QPushButton[kind="ghost"]:disabled { color: #C3C7D1; background: transparent; }
@P QPushButton[kind="help"] {
    background: #FFF0E6; color: @ACCENT_DARK; border: 1px solid #FFD2B5; border-radius: @PILL;
    padding: 0 16px; font-weight: 700;
}
@P QPushButton[kind="help"]:hover { border-color: @ACCENT; }
@P QPushButton[kind="help"]:pressed { background: #FFE2CF; }
@P QPushButton[kind="round"] {
    background: @ACCENT; color: white; border: none; border-radius: @ROUNDR; padding: 0; min-height: 0;
}
@P QPushButton[kind="round"]:hover { background: @ACCENT_DARK; }
@P QPushButton[kind="toggle"] { border-radius: @PILL; padding: 0 16px; }
@P QPushButton[kind="toggle"]:checked { background: @TEXT; color: white; border-color: @TEXT; font-weight: 700; }
@P QPushButton[kind="toggle"][team="blue"]:checked { background: @BLUE; border-color: @BLUE; }
@P QPushButton[kind="toggle"][team="red"]:checked { background: @RED; border-color: @RED; }
@P QPushButton[kind="toggle"]:checked:disabled { background: #9DA2B0; border-color: #9DA2B0; color: white; }

@P QLineEdit {
    background: @CARD; color: @TEXT; border: 1px solid @LINE; border-radius: @RC; padding: 0 12px; min-height: @H1; font-size: 14px;
    selection-background-color: @ACCENT; selection-color: white;
}
@P QLineEdit:focus { border-color: @ACCENT; }
@P QPlainTextEdit {
    background: @CARD; color: @TEXT; border: 1px solid @LINE; border-radius: @RC; padding: 8px 10px; font-size: 14px;
    selection-background-color: @ACCENT; selection-color: white;
}
@P QPlainTextEdit:focus { border-color: @ACCENT; }

@P QProgressBar {
    background: @LINE; border: none; border-radius: 4px; height: 8px; text-align: center; color: transparent;
}
@P QProgressBar::chunk { background: @ACCENT; border-radius: 4px; }
@P QProgressBar[tone="signal"]::chunk { background: @SIGNAL; }
@P QProgressBar[tone="ok"]::chunk { background: @GREEN; }

@P QMenu { background: @CARD; color: @TEXT; border: 1px solid @LINE; border-radius: @RC; padding: 6px; }
@P QMenu::item { padding: 8px 28px 8px 28px; border-radius: 6px; background: transparent; color: @TEXT; }
@P QMenu::item:selected { background: #FFF0E6; color: @TEXT; }
@P QMenu::item:disabled { color: @SUB; }
@P QMenu::separator { height: 1px; background: @LINE; margin: 4px 8px; }

@P QComboBox { background: @CARD; color: @TEXT; border: 1px solid @LINE; border-radius: @RC; padding: 0 12px; min-height: @H1; }
@P QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right; width: 24px; border: none; background: transparent; }
@P QComboBox::down-arrow { image: url(@CHEVRON); width: 12px; height: 8px; }
@P QComboBox QAbstractItemView {
    background: @CARD; color: @TEXT; border: 1px solid @LINE;
    selection-background-color: #FFF0E6; selection-color: @TEXT;
}
"""


# 選択欄の右端の矢印。Fusion の既定の矢印は、角を丸めた枠と重なって枠線が崩れるので、自前の絵にする
_CHEVRON = (Path(__file__).resolve().parent.parent / "assets" / "chevron_down.png").as_posix()


def _controls(prefix: str) -> str:
    out = _CONTROLS
    for k in ("ACCENT_DARK", "ACCENT", "SIGNAL", "GREEN", "CARD", "TEXT", "LINE", "SUB", "BLUE", "RED", "BG"):
        out = out.replace("@" + k, globals()[k])
    out = out.replace("@CHEVRON", _CHEVRON)
    # 高さ: 枠線のある部品は上下 1px ずつ引く。丸みはきまりの値
    out = (out.replace("@H1", f"{CTRL_H - 2}px").replace("@H0", f"{CTRL_H}px").replace("@RC", f"{RADIUS_CTRL}px")
           .replace("@PILL", f"{CTRL_H // 2 - 1}px").replace("@ROUNDR", f"{ROUND // 2 - 1}px"))
    out = out.replace("@P ", prefix)
    return out


CONTROLS = _controls("") + _controls('QFrame[role="card"] ')


QSS = f"""
QWidget {{
    background: {BG};
    color: {TEXT};
    font-size: 14px;
}}
QLabel {{ background: transparent; }}
QLabel[role="title"] {{ font-size: 24px; font-weight: 700; }}
QLabel[role="h2"] {{ font-size: 17px; font-weight: 700; }}
QLabel[role="field"] {{ font-size: 14px; font-weight: 700; }}
QLabel[role="sub"] {{ color: {SUB}; font-size: 13px; }}
QLabel[role="big"] {{ font-size: 34px; font-weight: 800; }}
QLabel[role="brand"] {{ font-family: "{NUM_FONT}"; font-size: 26px; font-weight: 700; letter-spacing: 5px; color: {STEEL}; }}
QLabel[role="brandsub"] {{ font-family: "{NUM_FONT}"; font-size: 11px; letter-spacing: 3px; color: {SUB}; }}
QLabel[role="chip"] {{ border-radius: 10px; padding: 2px 9px; font-size: 12px; font-weight: 700; }}

QFrame[role="card"] {{
    background: {CARD};
    border: 1px solid {LINE};
    border-radius: {RADIUS_CARD}px;
}}
QFrame[role="card"] QWidget {{ background: transparent; }}
QFrame[role="card"]:hover[clickable="true"] {{ border: 1px solid {ACCENT}; }}
QFrame[role="card"][selected="true"] {{ border: 2px solid {ACCENT}; background: #FFF6F0; }}
/* 録画中の手順のカード（赤い枠） */
QFrame[role="card"][live="true"] {{ border: 2px solid {RED}; background: #FFF6F5; }}
/* カードから開いた小窓の中のカード（中身を透明にする規則が効かないよう、もう一度書く） */
QFrame[role="card"] QFrame[role="card"] {{ background: {CARD}; }}
QFrame[role="card"] QFrame[role="card"][selected="true"] {{ background: #FFF6F0; }}

{CONTROLS}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; border: none; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; border: none; }}
QScrollBar::handle:vertical {{ background: #CDD1DC; border-radius: 3px; min-height: 30px; }}
QScrollBar::handle:horizontal {{ background: #CDD1DC; border-radius: 3px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: #AEB3C2; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; border: none; background: none; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}

QToolTip {{ background: {TEXT}; color: white; border: none; padding: 6px; border-radius: 6px; }}
QSlider::groove:horizontal {{ height: 6px; background: {LINE}; border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {ACCENT}; width: 16px; margin: -6px 0; border-radius: 8px; }}
QDialog, QMessageBox, QInputDialog {{ background: {BG}; }}
QMessageBox QPushButton, QInputDialog QPushButton, QDialogButtonBox QPushButton {{ min-width: 72px; }}
"""


def _light_palette() -> QPalette:
    """Windows がダークモードでも、標準の部品（ダイアログ・メニューの印など）を明るい配色で描く。"""
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: BG, QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: CARD, QPalette.ColorRole.AlternateBase: BG,
        QPalette.ColorRole.Text: TEXT, QPalette.ColorRole.Button: CARD,
        QPalette.ColorRole.ButtonText: TEXT, QPalette.ColorRole.BrightText: "#FFFFFF",
        QPalette.ColorRole.Highlight: ACCENT, QPalette.ColorRole.HighlightedText: "#FFFFFF",
        QPalette.ColorRole.ToolTipBase: TEXT, QPalette.ColorRole.ToolTipText: "#FFFFFF",
        QPalette.ColorRole.PlaceholderText: "#9DA2B0", QPalette.ColorRole.Link: BLUE,
        QPalette.ColorRole.Light: "#FFFFFF", QPalette.ColorRole.Midlight: LINE,
        QPalette.ColorRole.Mid: "#CDD1DC", QPalette.ColorRole.Dark: "#9DA2B0", QPalette.ColorRole.Shadow: "#6B7184",
    }
    for role, c in roles.items():
        p.setColor(role, QColor(c))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#A9AEBB"))
    return p


def apply(app: QApplication) -> None:
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8+
        hints.setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    app.setPalette(_light_palette())
    f = QFont()
    # 絵文字（💬 など）は最後の Segoe UI Emoji で描く。並べておかないと、OS の代わりの字が
    # 見つからない環境（チュートリアルの絵を撮る offscreen など）で豆腐（□）になる
    f.setFamilies(["Yu Gothic UI", "Meiryo UI", "Segoe UI", "Segoe UI Emoji"])
    f.setPointSizeF(10.5)
    app.setFont(f)
    app.setStyleSheet(QSS)
