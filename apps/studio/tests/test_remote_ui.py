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

    def make(url="https://aegis-test.firebasedatabase.app"):
        monkeypatch.setenv("AEGIS_FIREBASE_API_KEY", "test-key")
        monkeypatch.setenv("AEGIS_FIREBASE_DATABASE_URL", url)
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


def test_録画サーバーに頼むのが初めの選択(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    assert not p.where.isHidden() and p.mode == "remote"
    assert p.session is p.remote and isinstance(p.remote, session.RemoteSession)
    assert p.b_prep.text() == "録画サーバーに頼む"
    assert "aegis-staff" in p.invite_text.text() and "はっきん" in p.invite_text.text()
    assert p.before.isHidden() and not p.invite.isHidden() and p.need_setup.isHidden()
    p._server_status(relay.ServerStatus(relay.BUSY, None), None)
    assert "使用中" in p.where_text.text() and "この PC で録画する" in p.where_text.text()
    p._server_status(relay.ServerStatus(relay.IDLE, None), None)
    assert "空いています" in p.where_text.text() and "いま頼めます" in p.where_text.text()
    assert "この PC で録画する" not in p.where_text.text()
    p._server_status(relay.ServerStatus(relay.OFFLINE, None), None)
    assert "止まっています" in p.where_text.text()


def test_この_PC_を選んだ人は_次もこの_PC(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("local")
    assert p.session is p.local and p.b_prep.text() == "録画できる状態にする" and not settings.flag(session.KEY_USE)
    assert page().mode == "local"
    p._choose_mode("remote")
    assert p.session is p.remote and settings.flag(session.KEY_USE)
    assert page().mode == "remote"


def test_利用コードがまだでも録画サーバーを選び_頼むときに聞く(page, monkeypatch):
    from aegis.ui import capture as capture_ui
    p = page()
    assert p.mode == "remote" and p.remote is None and p.session is p.local
    p._ask_server()
    assert "利用コードがまだ" in p.where_text.text()
    # この PC の OBS の様子を録画サーバーのものとして出さない
    p.local.status = lambda: pytest.fail("この PC の OBS に聞いた")
    p._poll()
    asked = []

    class Dialog:
        def __init__(self, *_):
            asked.append(True)

        def exec(self):
            session.save_account("code-1234", "はっきん")
            return QtWidgets.QDialog.DialogCode.Accepted
    monkeypatch.setattr(capture_ui, "AccountDialog", Dialog)
    monkeypatch.setattr(p, "_run", lambda name, fn, *a: asked.append(fn))
    p._prepare(False)
    assert asked[0] is True and p.remote is not None and asked[1] == p.remote.prepare


def test_利用コードを聞かれてやめたら_頼まない(page, monkeypatch):
    from aegis.ui import capture as capture_ui

    class Dialog:
        def __init__(self, *_):
            pass

        def exec(self):
            return QtWidgets.QDialog.DialogCode.Rejected
    p = page()
    monkeypatch.setattr(capture_ui, "AccountDialog", Dialog)
    monkeypatch.setattr(p, "_run", lambda *a: pytest.fail("頼んだ"))
    p._prepare(False)
    assert p.remote is None and p.mode == "remote"


def test_録画サーバーの設定の表示名に括弧の説明を付けない(page):
    from aegis.ui.capture import AccountDialog
    d = AccountDialog()
    texts = [w.text() for w in d.findChildren(QtWidgets.QLabel)]
    assert "VRChat の表示名" in texts
    assert not any("（" in t for t in texts if "表示名" in t)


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
    p._choose_mode("local")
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


def test_アバターを非表示にするかは録画サーバーのときだけ選べて_設定に残る(page):
    session.save_account("code-1234", "はっきん")
    p = page()
    assert p.mode == "remote" and not p.hide_avatars.isHidden() and not p.hide_avatars.isChecked()
    p.hide_avatars.setChecked(True)
    assert session.hide_avatars()
    p._choose_mode("local")
    assert p.hide_avatars.isHidden()


def test_録画を受け取り終えるまで_解析するボタンは回る輪を出して押せない(page, tmp_path):
    from aegis.ui.components import is_loading
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    rv = {"v": session.Receiving(1)}
    p.remote.receiving = lambda: rv["v"]
    p._set_status(capture.Status(True, True, False))
    p._finished("stop", None, None)
    # 録画サーバーが送り出している途中
    assert p.b_import.isVisibleTo(p) and is_loading(p.b_import) and not p.b_import.isEnabled()
    # 受け取りの途中は割合も出す
    rv["v"] = session.Receiving(1, "match.mp4", 50, 200)
    p._render()
    assert "25%" in p.b_import.findChild(QtWidgets.QLabel, "loading_text").text()
    # 受け取り終えたら、元の文字に戻って押せる
    f = tmp_path / "match.mp4"
    f.write_bytes(b"x")
    p.remote.saved.append(f)
    rv["v"] = session.Receiving(0)
    p._render()
    assert not is_loading(p.b_import) and p.b_import.isEnabled() and p.b_import.text() == "この録画を解析する"


def test_止めた直後_中継に載る前でも_前の録画を解析させない(page, tmp_path):
    from aegis.ui.components import is_loading
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    old = tmp_path / "old.mp4"
    old.write_bytes(b"x")
    p.remote.saved.append(old)
    p.remote.receiving = lambda: session.Receiving(0)
    p._set_status(capture.Status(True, True, False))
    p._render()
    assert p.b_import.isEnabled() and not is_loading(p.b_import)
    p._finished("stop", None, None)
    assert is_loading(p.b_import) and not p.b_import.isEnabled()
    # 待つ期限を過ぎても何も来なければ、前の録画を解析できる形に戻す
    p._awaiting = (1, time.monotonic() - 1)
    p._render()
    assert not is_loading(p.b_import) and p.b_import.isEnabled()


def test_撮影を終えるも_準備と同じログの板で出す(page, monkeypatch):
    from aegis.ui import motion
    from aegis.ui.syslog import DONE, SYS
    session.save_account("code-1234", "はっきん")
    p = page()
    p._choose_mode("remote")
    p.session.finish = lambda: (capture.Report([(capture.OK, "録画サーバーの撮影を終えました")]), None)
    p._set_status(capture.Status(True, True, False))
    monkeypatch.setattr(motion, "enabled", lambda: False)  # 打ち出しを待たずに最後の形を見る
    p._finish()
    assert p.end_log.isVisibleTo(p) and not p.end_text.isVisibleTo(p)
    p._finished("finish", p.session.finish(), None)
    assert p.end_log.state == DONE
    assert p.end_log.lines()[1:] == [(capture.OK, "録画サーバーの撮影を終えました"), (SYS, "撮影を終えました。お疲れさまでした")]
    # 次の撮影の準備を始めたら、終わりのログは片づけて説明に戻す
    p._busy = None
    p.session.prepare = lambda restart: capture.Report()
    p._prepare(False)
    assert not p.end_log.isVisibleTo(p) and p.end_text.isVisibleTo(p)


def test_撮影を終えた結果から状態を決める():
    from aegis.ui.capture import finish_outcome
    from aegis.ui.syslog import CHECK, DONE, FAILED
    assert finish_outcome(capture.Report([(capture.OK, "x")]))[0] == DONE
    assert finish_outcome(capture.Report([(capture.WARN, "x")]))[0] == CHECK
    assert finish_outcome(capture.Report([(capture.NG, "x")]))[0] == FAILED
