"""ワールドの試合の記録（JSON）を貼り付けて、選手の名前を最初の立ち位置から入れる画面。"""
from __future__ import annotations

import numpy as np
from PySide6.QtWidgets import QComboBox, QDialog, QHBoxLayout, QPlainTextEdit, QVBoxLayout

from .. import world_record
from ..project import Match
from . import theme
from .components import button, label


class WorldRecordDialog(QDialog):
    """貼り付けた記録から録画に合う試合を選び、プレイヤーID → 名前を作る。結果は names。"""

    def __init__(self, m: Match, players: np.ndarray | None, rallies: list[dict], parent=None):
        super().__init__(parent)
        self.setWindowTitle("ワールドの記録から名前を入れる")
        self.setMinimumWidth(640)
        self.m = m
        self.players = players
        self.rallies = [r for r in rallies if not r.get("inferred")]
        self.all_rallies = rallies
        self.matches: list[world_record.WorldMatch] = []
        self.names: dict[str, str] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 20)
        root.setSpacing(10)
        root.addWidget(label("ワールドの記録から名前を入れる", "title"))
        root.addWidget(label(
            "ワールドで写した試合の記録（JSON）を貼り付けてください。最初のサーブのときの立ち位置"
            "（左前・右前・左後・右後）から、だれがどのアバターかを決めます。", "sub", wrap=True))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText('{"matches": [ ... ]}')
        self.text.setMinimumHeight(160)
        self.text.textChanged.connect(self._parse)
        root.addWidget(self.text)
        self.pick = QComboBox()
        self.pick.setVisible(False)
        self.pick.currentIndexChanged.connect(self._preview)
        root.addWidget(self.pick)
        self.note = label("", "sub", wrap=True)
        root.addWidget(self.note)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("キャンセル", None, self.reject))
        self.ok = button("名前を入れる", "primary", self.accept)
        self.ok.setEnabled(False)
        row.addWidget(self.ok)
        root.addLayout(row)

    def _say(self, text: str, warn: bool = False) -> None:
        self.note.setText(text)
        self.note.setStyleSheet(f"color: {theme.RED if warn else theme.SUB};")

    def _parse(self) -> None:
        raw = self.text.toPlainText().strip()
        self.matches = []
        self.pick.blockSignals(True)
        self.pick.clear()
        self.pick.blockSignals(False)
        self.pick.setVisible(False)
        self.ok.setEnabled(False)
        if not raw:
            self._say("")
            return
        try:
            self.matches = world_record.parse(raw)
        except world_record.RecordError as e:
            self._say(str(e), warn=True)
            return
        score = world_record.final_score(self.all_rallies)
        when = world_record.recorded_at(self.m.source_video or self.m.video)
        best = world_record.pick(self.matches, score, when)
        self.pick.blockSignals(True)
        for wm in self.matches:
            self.pick.addItem(wm.title())
        self.pick.setCurrentIndex(best if best is not None else 0)
        self.pick.blockSignals(False)
        self.pick.setVisible(len(self.matches) > 1)
        self._preview()

    def _preview(self) -> None:
        self.names = {}
        self.ok.setEnabled(False)
        i = self.pick.currentIndex()
        if not (0 <= i < len(self.matches)):
            return
        wm = self.matches[i]
        if self.players is None or not self.rallies:
            self._say("この試合はまだ解析が終わっていないので、立ち位置を読めません。", warn=True)
            return
        try:
            starts = world_record.start_quadrants(self.players, self.rallies, self.m.fps)
            names = world_record.names_for(wm, starts)
        except world_record.RecordError as e:
            self._say(str(e), warn=True)
            return
        if not names:
            self._say("最初のサーブのときの立ち位置が読めませんでした。名前は手で入れてください。", warn=True)
            return
        self.names = names
        score = world_record.final_score(self.all_rallies)
        lines = []
        if score is not None and score != wm.points:
            lines.append(f"録画のスコア（赤 {score['red']} - {score['blue']} 青）と記録のスコアが違います。試合が合っているか確かめてください。")
        missing = [t for t in ("red", "blue") if t not in starts]
        for t in missing:
            lines.append(f"{'赤' if t == 'red' else '青'}チームは最初の立ち位置が読めなかったので、入れません。")
        lines.append("入れたあとも、選手の画像を見て直せます。")
        self._say("\n".join(lines), warn=bool(missing) or (score is not None and score != wm.points))
        self.ok.setEnabled(True)
