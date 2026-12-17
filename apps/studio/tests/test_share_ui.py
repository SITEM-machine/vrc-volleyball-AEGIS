"""共有ファイルの画面側: 試合カードから書き出し、ホームから読み込むと、確認の状態ごと一覧に出る。"""
import os
import time

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import project, reveal, share  # noqa: E402
from aegis.project import Match, list_matches  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _wait(qapp, cond, timeout=10):
    end = time.time() + timeout
    while not cond() and time.time() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert cond()


def test_export_then_import_through_dialogs(qapp, tmp_path, monkeypatch):
    from aegis.ui import sharing

    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "me"))
    monkeypatch.setattr(project, "FREE_SPACE_MARGIN", 0)
    monkeypatch.setattr(share, "FREE_SPACE_MARGIN", 0)
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"v" * 5000)
    m = Match.create("試合", str(src), 0, 99, 30.0, 3840, 1080)
    m.analysis.status = "done"
    m.save()
    np.savez(m.tracks_path, ball=np.zeros(3))
    m.save_rallies({"rallies": [{"start": 0, "end": 9, "provisional": False, "plays": []}]})

    out = tmp_path / "渡す" / "試合"
    out.parent.mkdir()
    monkeypatch.setattr(sharing.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    revealed = []
    monkeypatch.setattr(reveal, "reveal", revealed.append)
    toasts = []
    monkeypatch.setattr(sharing.motion, "toast", lambda w, text, **k: toasts.append(text))
    parent = QtWidgets.QWidget()
    sharing.export_with_dialog(parent, parent, m)
    _wait(qapp, lambda: revealed)
    assert revealed[0].name == "試合.aegis" and revealed[0].is_file()
    assert sharing.start_dir() == str(out.parent)  # 次はここから選べる

    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "friend"))
    got = []
    sharing.import_with_dialog(parent, str(revealed[0]), got.append)
    _wait(qapp, lambda: got)
    assert [x.folder for x in list_matches()] == [got[0].folder]
    assert got[0].load_rallies()["rallies"][0]["provisional"] is False


def test_card_menu_disables_export_while_analyzing(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "me"))
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"v")
    m = Match.create("試合", str(src), 0, 99, 30.0, 3840, 1080)
    m.set_analysis("analyzing", 0.5)
    assert share.can_export(Match.load(m.folder)) == "解析が終わってから書き出してください。"


def test_import_rejects_non_share_file_before_copying(qapp, tmp_path, monkeypatch):
    from aegis.ui import sharing

    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "me"))
    bad = tmp_path / "x.aegis"
    bad.write_bytes(b"zzz")
    warned = []
    monkeypatch.setattr(sharing.QMessageBox, "warning", lambda *a: warned.append(a[2]))
    started = []
    monkeypatch.setattr(sharing, "run_job", lambda *a: started.append(a))
    sharing.import_with_dialog(QtWidgets.QWidget(), str(bad), lambda m: None)
    assert warned and not started
