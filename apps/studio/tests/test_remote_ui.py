"""撮影の画面で、録画する場所（この PC・録画サーバー）を切り替える。"""
import time
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from aegis import capture, settings  # noqa: E402
from aegis.remote import relay, session  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Win(QtWidgets.QMainWindow):
    queue = None

    def show_setup(self, *_):
        pass

    def show_home(self):
        pass


class FakeUser:
    def __init__(self, *a, **k):
        pass

    def status(self):
        return relay.ServerStatus(relay.BUSY, None)


@pytest.fixture
def page(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path))
    monkeypatch.setattr(relay, "UserClient", FakeUser)

    def make(url="https://relay.example"):
        monkeypatch.setenv("AEGIS_RECORDER_RELAY_URL", url)
        from aegis.ui.capture import CapturePage
        win = Win()
        p = CapturePage(win)
        win.setCentralWidget(p)
        p._win_keep = win
        return p
    return make


def test_中継が決まっていなければ_録画する場所は出さない(page):
    p = page(url="")
    assert p.where.isHidden() and p.mode == "local" and p.session is p.local


def test_録画サーバーに切り替えると_操作の相手と文が替わる(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    assert not p.where.isHidden() and p.mode == "local"
    p._choose_mode("remote")
    assert p.session is p.remote and isinstance(p.remote, session.RemoteSession)
    assert p.b_prep.text() == "録画サーバーに頼む"
    assert "aegis-staff" in p.invite_text.text() and "はっきん" in p.invite_text.text()
    assert p.before.isHidden() and not p.invite.isHidden() and p.need_setup.isHidden()
    assert settings.flag(session.KEY_USE)
    p._server_status(relay.ServerStatus(relay.BUSY, None), None)
    assert "使用中" in p.where_text.text()
    p._server_status(relay.ServerStatus(relay.IDLE, None), None)
    assert "空いています" in p.where_text.text() and "いま頼めます" in p.where_text.text()
    p._server_status(relay.ServerStatus(relay.OFFLINE, None), None)
    assert "止まっています" in p.where_text.text()
    # 次に開いたときも録画サーバーのまま
    assert page().mode == "remote"
    p._choose_mode("local")
    assert p.session is p.local and p.b_prep.text() == "録画できる状態にする" and not settings.flag(session.KEY_USE)


def test_撮影の途中は_録画する場所を切り替えられない(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    p._set_status(capture.Status(True, True, False))
    p._render()
    assert not p.where_choice.isEnabled() and not p.b_prep.isEnabled() and p.b_rec.isEnabled()


def test_撮影の途中は_画面が隠れても中継に聞き続ける(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    p._win_keep.show()
    assert p._timer.isActive()
    p._set_status(capture.Status(True, True, True))
    p._win_keep.hide()  # 別の画面へ移った・最小化した
    assert p._timer.isActive()
    # 隠れたまま撮影が終われば、次の時計で止まる
    p._set_status(capture.Status(False, False, False))
    p._tick()
    assert not p._timer.isActive()


def test_撮影していなければ_画面が隠れたら聞くのをやめる(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    p._win_keep.show()
    p._win_keep.hide()
    assert not p._timer.isActive()


def test_準備の途中は_やめるボタンになる(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    called = []
    p.remote.cancel_prepare = lambda: called.append(1)
    p._busy = "prepare"
    p._render()
    assert p.b_end.isEnabled() and p.b_end.text() == "準備をやめる"
    p._finish()
    for _ in range(50):
        if called:
            break
        time.sleep(0.01)
    assert called == [1] and not p.b_end.isEnabled()
    p._finished("prepare", None, session.PrepareCancelled("撮影の準備をやめました。"))
    assert p._busy is None and p.b_end.text() == "録画サーバーの撮影を終える" and p.b_prep.isEnabled()


def test_この_PC_で録画する人にも_録画サーバーの空きを見せる(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    assert p.mode == "local"
    p._server_status(relay.ServerStatus(relay.IDLE, None), None)
    assert "空いています" in p.where_text.text()
    p._render()
    assert "空いています" in p.where_text.text()


def test_自分の撮影のあいだは_この撮影で使っていると出す(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    p._set_status(capture.Status(True, True, False))
    p._render()
    assert "この撮影で使っています" in p.where_text.text()


def test_録画アカウントへフレンド申請する先を開ける(page, monkeypatch):
    from aegis.ui import capture as ui_capture
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    opened = []
    monkeypatch.setattr(ui_capture.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    assert "フレンド申請" in p.invite_text.text() and not p.b_friend.isHidden()
    p.b_friend.click()
    assert opened == [relay.RECORDER_PROFILE_URL] and opened[0].startswith("https://vrchat.com/home/user/usr_")


def test_招待を促すのは_録画アカウントがログインしてから(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    p._busy = "prepare"
    assert "招待してください" not in p._prepare_note() and "ログインが済んでから" in p._prepare_note()
    p._remote_progress([("ok", "録画アカウントの VRChat を起動しています（ログインが済むまで、招待は少し待ってください）")])
    assert "招待してください" not in p._prepare_note()
    p._remote_progress([("ok", "起動しています"), ("ok", "録画アカウントがログインしました。はっきん さんからの招待を待っています")])
    assert "いま aegis-staff を招待してください" in p._prepare_note()
    p._remote_progress([("ok", "起動"), ("ok", "招待を待っています"), ("ok", "VRChat を起動して、招待されたインスタンスへ入っています")])
    assert "招待してください" not in p._prepare_note() and "準備を進めています" in p._prepare_note()
