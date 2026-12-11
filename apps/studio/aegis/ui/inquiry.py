"""問い合わせ画面（ADR 0204）。

種類・件名・内容を書いて送ると、リポジトリの GitHub Issue になる。送り先の仕組みは aegis/inquiry.py。
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLineEdit, QMessageBox, QPlainTextEdit, QWidget,
)

from .. import inquiry
from ..applog import log_dir
from . import icons, theme
from .components import Card, PageHeader, button, card_row, label, page_root

PLACEHOLDER = {
    "bug": "どの画面で、何をしたら、どうなったか（期待していたこと）を書いてください。\n"
           "例: 取り込みで「解析をはじめる」を押すと、進み具合が 0% のまま止まる。",
    "request": "あると助かる機能や、使いにくいところを書いてください。",
    "question": "分からないところを書いてください。",
    "other": "内容を書いてください。",
}


class _SendThread(QThread):
    sent = Signal(object)  # inquiry.Sent
    failed = Signal(str)

    def __init__(self, q: inquiry.Inquiry):
        super().__init__()
        self.q = q

    def run(self):
        try:
            self.sent.emit(inquiry.send(self.q))
        except inquiry.InquiryError as e:
            self.failed.emit(str(e))


class InquiryPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self._thread: _SendThread | None = None
        root = page_root(self)
        root.addWidget(PageHeader("お問い合わせ・ご提案", "不具合の報告・ご提案・ご質問を送れます。直したときは新しい版でお知らせします。",
                                  back=("ホームへ", win.show_home)))

        card = Card()
        lay = card_row(card, vertical=True)
        lay.setSpacing(8)

        # 種類と件名は 1 行に並べる
        top = QGridLayout()
        top.setHorizontalSpacing(theme.GAP)
        top.setVerticalSpacing(4)
        top.addWidget(label("種類", "field"), 0, 0)
        top.addWidget(label("件名", "field"), 0, 1)
        self.kind = QComboBox()
        for key, name, _ in inquiry.CATEGORIES:
            self.kind.addItem(name, key)
        self.kind.currentIndexChanged.connect(self._kind_changed)
        top.addWidget(self.kind, 1, 0)
        self.title = QLineEdit()
        self.title.setMaxLength(inquiry.TITLE_MAX)
        self.title.setPlaceholderText("ひとことで（例: 取り込みが 0% のまま進まない）")
        top.addWidget(self.title, 1, 1)
        top.setColumnStretch(1, 1)
        lay.addLayout(top)

        head = QHBoxLayout()
        head.addWidget(label("内容", "field"))
        head.addStretch(1)
        # 今の文字数（「123 / 4000」）。上限を超えたら赤くする。入力そのものは止めない
        self.body_count = label("", "sub")
        head.addWidget(self.body_count)
        lay.addLayout(head)
        self.body = QPlainTextEdit()
        self.body.setMinimumHeight(200)
        lay.addWidget(self.body, 1)
        self.body.textChanged.connect(self._body_changed)

        self.attach_log = QCheckBox("動作の記録（最後の数十行）を添える（原因を探す手がかりになります。ユーザー名は伏せます）")
        lay.addWidget(self.attach_log)

        warn = label(f"{icons.img_tag('triangle-alert', theme.WARN)}&nbsp;送った内容と返事は GitHub で<b>公開</b>されます。"
                     "名前・メールアドレス・パスワードなどは書かないでください。", "sub", wrap=True)
        warn.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(warn)

        row = QHBoxLayout()
        self.route = label("", "sub", wrap=True)
        row.addWidget(self.route, 1)
        self.send_btn = button("送る", "primary", self._send)
        row.addWidget(self.send_btn)
        lay.addLayout(row)
        root.addWidget(card, 1)
        self._kind_changed()
        self._body_changed()

    # ------------------------------------------------------------------
    def start(self) -> None:
        self.route.setText("" if inquiry.relay_enabled() else
                           "送ると、GitHub の Issue を書く画面がブラウザで開きます（GitHub のアカウントが要ります）。")
        self.title.setFocus()

    def _kind_changed(self, *_):
        self.body.setPlaceholderText(PLACEHOLDER.get(self.kind.currentData(), ""))
        self.attach_log.setChecked(self.kind.currentData() == "bug")

    def _body_changed(self):
        text, over = inquiry.body_count_text(self.body.toPlainText())
        self.body_count.setText(text)
        # 色だけを変える。戻すときは空にして role「sub」の見た目に戻す
        self.body_count.setStyleSheet(f"color: {theme.RED};" if over else "")

    def _current(self) -> inquiry.Inquiry:
        log_tail = inquiry.read_log_tail(log_dir() / "aegis.log") if self.attach_log.isChecked() else ""
        return inquiry.Inquiry(self.kind.currentData(), self.title.text(), self.body.toPlainText(), log_tail)

    def _send(self):
        q = self._current()
        errs = inquiry.validate(q)
        if errs:
            QMessageBox.warning(self, "お問い合わせ・ご提案", "\n".join(errs))
            return
        if not inquiry.relay_enabled():
            self._open_browser(q)
            return
        if self._thread is not None:
            return
        self.send_btn.setEnabled(False)
        self._show_status("お問い合わせ・ご提案を送っています…")
        th = _SendThread(q)
        th.sent.connect(self._sent)
        th.failed.connect(lambda msg: self._failed(q, msg))
        th.finished.connect(self._done)
        self._thread = th
        th.start()

    def _done(self):
        self._thread = None
        self.send_btn.setEnabled(True)
        self._show_status(None)

    def _show_status(self, text: str | None) -> None:
        """送っている途中は窓の下のステータスに出す（ADR 0230）。"""
        strip = getattr(self.win, "status", None)
        if strip is None:
            return
        from .status import Item
        strip.set("inquiry", Item(text, icon="message-circle", spin=True) if text else None)

    def _sent(self, s) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("お問い合わせ・ご提案")
        box.setText(f"送りました（受付番号 #{s.number}）。ありがとうございます。\n"
                    "進み具合は GitHub の Issue で見られます。")
        open_btn = box.addButton("送った内容を見る", QMessageBox.ButtonRole.ActionRole)
        box.addButton("閉じる", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        if box.clickedButton() is open_btn:
            QDesktopServices.openUrl(QUrl(s.url))
        self.title.clear()
        self.body.clear()
        self.win.show_home()

    def _failed(self, q: inquiry.Inquiry, msg: str) -> None:
        if QMessageBox.question(
            self, "お問い合わせ・ご提案",
            f"{msg}\n\n代わりに GitHub の Issue を書く画面をブラウザで開きますか？（GitHub のアカウントが要ります）",
        ) == QMessageBox.StandardButton.Yes:
            self._open_browser(q)

    def _open_browser(self, q: inquiry.Inquiry) -> None:
        QDesktopServices.openUrl(QUrl(inquiry.browser_url(q)))
