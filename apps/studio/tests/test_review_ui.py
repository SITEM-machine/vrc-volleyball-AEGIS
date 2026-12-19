"""ラリー確認画面: 再生位置の帯は映像の下に横幅いっぱい、ON/OFF は「ガイド表示」プルダウン 1 つにまとまる。"""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture
def flags(monkeypatch):
    from aegis import settings

    saved: dict[str, bool] = {}
    monkeypatch.setattr(settings, "flag", lambda k, d=False: saved.get(k, d))
    monkeypatch.setattr(settings, "set_flag", lambda k, on: saved.__setitem__(k, bool(on)))
    return saved


def _page(qapp):
    from aegis.ui.review import ReviewPage

    page = ReviewPage(QtWidgets.QMainWindow())
    page.resize(1600, 1000)
    page.show()
    qapp.processEvents()
    return page


def test_timeline_spans_video_width(qapp, flags):
    page = _page(qapp)
    v, t = page.view.geometry(), page.timeline.geometry()
    assert t.top() >= v.bottom()
    assert t.left() == v.left() and t.width() == v.width()
    assert page.timeline.parent() is page.view.parent()


def test_toggles_live_in_one_dropdown(qapp, flags):
    from PySide6.QtWidgets import QPushButton

    from aegis.ui.review import VIEW_TOGGLES

    page = _page(qapp)
    texts = [b.text() for b in page.findChildren(QPushButton)]
    assert not any("ON" in s or "OFF" in s for s in texts)
    assert page.shown == {"path": False, "block": True, "dig": True, "initial": True, "overlay": True}
    assert page.view_btn.text().startswith("ガイド表示")

    page._set_view("path", True)
    page._set_view("overlay", False)
    assert page.shown["path"] and not page.view.show_overlay
    assert page.view_btn.text().startswith("ガイド表示")
    assert flags["review_ball_path"] is True and flags["review_overlay"] is False

    # 設定に残り、次に開いたときも同じ
    again = _page(qapp)
    assert again.shown["path"] and not again.view.show_overlay


def test_keyboard_shortcuts_still_toggle(qapp, flags):
    from PySide6.QtGui import QShortcut

    page = _page(qapp)
    keys = {s.key().toString(): s for s in page.findChildren(QShortcut)}
    for key, name in [("T", "path"), ("B", "block"), ("D", "dig"), ("S", "initial")]:
        before = page.shown[name]
        keys[key].activated.emit()
        assert page.shown[name] is (not before)


def test_ideal_initial_is_in_dropdown(qapp, flags):
    """理想初期位置は専用のボタンを持たず、「ガイド表示」プルダウンの 1 項目として切り替える。"""
    from PySide6.QtWidgets import QPushButton

    from aegis.ui.review import VIEW_TOGGLES

    page = _page(qapp)
    assert [t.key for t in VIEW_TOGGLES if t.shortcut == "S"] == ["initial"]
    assert not any("理想初期" in b.text() for b in page.findChildren(QPushButton))
    page._set_view("initial", False)
    assert flags["review_ideal_initial"] is False
    assert not _page(qapp).shown["initial"]


def test_dropdown_says_what_it_shows(qapp, flags):
    """ぱっと見で何の表示か分かる: ボタンはレイヤーの絵つきの「ガイド表示」、中は出る場所ごとの見出しの下に並ぶ。"""
    from aegis.ui.review import VIEW_TOGGLES

    page = _page(qapp)
    assert page.view_btn.text().startswith("ガイド表示") and not page.view_btn.icon().isNull()
    assert "/" not in page.view_btn.text()
    assert "理想のブロック位置" in page.view_btn.toolTip()
    assert all(t.group and t.tip for t in VIEW_TOGGLES)

    menu = page._build_view_menu()
    items = [(x.text(), x.isEnabled(), x.isCheckable()) for x in menu.actions() if not x.isSeparator()]
    heads = [t for t, en, chk in items if not en]
    assert heads == ["理想位置のガイド（作戦ボードと映像）", "作戦ボード", "映像"]
    checks = [t for t, en, chk in items if chk]
    assert checks[0] == "理想のブロック位置（スパイク時）\tB"
    assert "選手とボールの検出マーカー" in checks


def _loaded(qapp, n=30, provisional=True):
    """映像なしで、ラリーを n 本読み込んだ状態の画面（各ラリーは 100 フレーム、合間 20 フレーム）。"""
    from aegis.ui.review import ReviewPage

    class FakeMatch:
        fps = 60.0
        start_frame = 0
        frame_count = n * 120

        def player_label(self, pid):
            return pid or ""

    page = ReviewPage(QtWidgets.QMainWindow())
    page.resize(1600, 700)
    page.show()
    page.m = FakeMatch()
    rallies = [{"id": str(i), "set": 0, "start": i * 120, "end": i * 120 + 100, "scorer": "blue",
                "outcome": "unknown", "outcome_player": None, "plays": [], "provisional": provisional}
               for i in range(n)]
    page.data = {"rallies": rallies}
    page._refresh_all()
    page._select(0, seek=False)
    qapp.processEvents()
    return page


def _frame(page, f):
    page.cur = f
    page._follow(f)


def test_list_follows_playback_position(qapp, flags):
    """再生バーを動かしたり再生が進んだりすると、その位置のラリーが一覧で選ばれ、見える所までスクロールする。"""
    page = _loaded(qapp)
    _frame(page, 5 * 120 + 50)
    assert page.sel == 5
    assert [c.idx for c in page.cards if c.property("selected") == "true"] == [5]
    _frame(page, 5 * 120 + 110)  # ラリーの合間では選択を残す
    assert page.sel == 5

    _frame(page, 28 * 120 + 10)
    qapp.processEvents()
    assert page.sel == 28
    card = next(c for c in page.cards if c.idx == 28)
    vp = page.list_scroll.viewport()
    top = card.mapTo(vp, card.rect().topLeft()).y()
    assert 0 <= top and top + card.height() <= vp.height()
    assert page.timeline.selected == 29


def test_follow_does_not_seek(qapp, flags):
    page = _loaded(qapp)
    seeks = []
    page._seek = seeks.append
    _frame(page, 3 * 120 + 70)
    assert page.sel == 3 and seeks == []


def test_follow_shows_hidden_confirmed_rally(qapp, flags):
    """「未確認だけ」で隠れている確認済みのラリーでも、再生位置が入ったら一覧に出して選ぶ。"""
    page = _loaded(qapp, provisional=False)
    page._set_filter(True)
    _frame(page, 7 * 120 + 1)
    assert page.sel == 7
    assert [c.idx for c in page.cards] == [7]


def test_follow_keeps_rally_without_scene(qapp, flags):
    """映像の場面がないラリーを選んでいる間は、はじまりを探して動かしても選択を変えない。"""
    page = _loaded(qapp)
    page.data["rallies"][2].update(start=None, end=None, inferred=True)
    page._refresh_all()
    page._select(2, seek=False)
    _frame(page, 10 * 120 + 5)
    assert page.sel == 2


def test_board_places_ball_below_its_height(qapp, flags, tmp_path):
    """作戦ボードのボールは高さで真下へ直した位置、映像の上の印は見えたままの位置（ADR 0219）。"""
    import json

    import numpy as np

    from aegis import ball_height, camera_layout, court
    from aegis.project import Match

    folder = tmp_path / "m"
    folder.mkdir()
    n = 40
    lay = camera_layout.CENTERED
    cu, cv, ch = lay.overhead_camera
    u, v, h = 12.0, 5.0, 10.0  # コートの右奥、高さ 5 m
    s = ch / (ch - h)
    with camera_layout.use(lay):
        seen = court.to_pixel(cu + (u - cu) * s, cv + (v - cv) * s)
        below = court.to_pixel(u, v)
    ball = np.tile(np.array(seen, np.float32), (n, 1))
    np.savez_compressed(folder / "tracks.npz", players=np.full((n, 8, 2), np.nan, np.float32), ball=ball)
    heights = np.full(n, np.nan, np.float32)
    heights[:30] = h  # 30 コマ目からは高さが分からない
    ball_height.save(folder, heights, np.ones(n, bool))
    (folder / "rallies.json").write_text(json.dumps({"sets": [], "rallies": [
        {"id": "r1", "set": 0, "start": 0, "end": n - 1, "plays": [], "scorer": "blue", "outcome": "unknown"}]}),
        encoding="utf-8")
    m = Match(folder=folder, name="m", video=str(folder / "none.mp4"), start_frame=0, end_frame=n - 1, fps=30.0,
              width=3840, height=1080, camera_layout="centered")
    m.save()
    page = _page(qapp)
    page.load(Match.load(folder))
    page.cur = 10
    page._render()
    assert page.board.ball == pytest.approx(below, abs=0.5)
    assert page.view.overlay["ball"] == pytest.approx(tuple(seen), abs=0.5)
    assert all(xy == pytest.approx(below, abs=0.5) for xy in page.board.trail)
    page.cur = 35
    page._render()
    assert page.board.ball == pytest.approx(tuple(seen), abs=0.5)  # 分からないコマは見えたまま
    page.close_reader()


def test_ideal_sections_have_help_marks(qapp, flags):
    """理想ブロック・理想ディグ・理想初期位置の見出しの右に、判定のしくみを短く説明するヘルプの印がある（絵文字は使わない）。
    クリックで開いたままになり、もう一度クリックすると閉じる。"""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QLabel

    from aegis.ui.components import HelpMark

    page = _page(qapp)
    heads = [page.block_title, page.dig_title, page.initial_title]
    titles = [h.findChild(QLabel, "gapTitle").text() for h in heads]
    assert titles == ["理想ブロック位置", "理想ディグ位置", "理想初期位置"]
    for h, must in zip(heads, (["スパイクの瞬間", "0.5 マス"], ["スパイクの瞬間", "1.5 マス", "逆サイド前衛"],
                               ["0.2 秒前", "前衛 2.5", "後衛 7.5", "1.5 マス"])):
        mark = h.findChild(HelpMark, "gapHelp")
        assert mark is not None and not mark.pixmap().isNull()
        pop = mark.popover
        texts = [w.text() for w in pop.findChildren(QLabel, "helpText")]
        assert [w.text() for w in pop.findChildren(QLabel, "helpKey")] == ["いつ", "どこ", "位置どおり"]
        assert all(any(w in t for t in texts) for w in must)
        assert all(len(t) <= 60 for t in texts)  # 要点だけ
        assert "レシーブ" not in "".join(texts)
        assert not mark.toolTip()  # 乗せただけでは出さない

    mark = page.dig_title.findChild(HelpMark, "gapHelp")
    h = page.dig_title
    h.show()
    mark.show()
    QTest.mouseClick(mark, Qt.MouseButton.LeftButton)
    assert mark.popover.isVisible()
    qapp.processEvents()
    assert mark.popover.isVisible()  # 出したまま
    QTest.mouseClick(mark, Qt.MouseButton.LeftButton)
    assert not mark.popover.isVisible()  # もう一度押すと閉じる


class _Names:
    def player_label(self, pid):
        return {"red-3": "しなの"}.get(pid, pid.replace("blue-", "青").replace("red-", "赤"))


def _sample_grades():
    from aegis import grade
    from aegis.project import PLAYER_IDS

    g = {pid: grade.PlayerGrade(pid) for pid in PLAYER_IDS}
    for i in range(4):
        g["red-3"].events.append(grade._event("red-3", "initial", "初期後衛", i, 100 + i, True, 0, 0))
        g["red-3"].events.append(grade._event("red-3", "dig", "対角後衛", i, 200 + i, i == 3, 2.0, 0.5))
    return g


def test_grade_dialog_shows_score_and_review(qapp, flags):
    from PySide6.QtWidgets import QLabel, QPushButton

    from aegis import grade
    from aegis.ui.grade import GradeDialog

    import time

    from aegis.ui import motion

    d = GradeDialog(_Names(), _sample_grades(), first="red-3")
    d.show()
    end = time.monotonic() + motion.COUNT_MS / 1000 + 0.5  # 100 点から数え下げ終わるまで待つ
    while time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.01)
    assert d.findChild(QLabel, "detailScore").text() == "81.3 点"  # (100 × 5 + 50 × 3) / 8
    texts = "\n".join(lb.text() for lb in d.findChildren(QLabel))
    rv = grade.review(_sample_grades()["red-3"], seed="")
    assert rv["good"][0] in texts and rv["improve"][0] in texts
    jumped = []
    d.jump.connect(jumped.append)
    worst = [b for b in d.findChildren(QPushButton) if b.objectName() == "worstButton"]
    assert worst and "ラリー 1" in worst[0].text()
    worst[0].click()
    assert jumped == [200]
    # 場面の無い人は「—」
    d2 = GradeDialog(_Names(), _sample_grades(), first="blue-1")
    assert any(lb.text() == "守る側で写っている場面がありません。" for lb in d2.findChildren(QLabel))


def test_review_has_grade_button(qapp, flags):
    page = _page(qapp)
    assert page.grade_btn.text() == "守備の採点"
    assert all(not g.events for g in page.grades().values())  # 試合を開いていなければ空


def test_score_text():
    from aegis.ui.grade import minus_text, score_text

    assert score_text(100.0) == "100 点"
    assert score_text(87.5) == "87.5 点"
    assert score_text(-20.0) == "−20 点"
    assert minus_text(0) == "0" and minus_text(18.5) == "−18.5"


def test_plays_reorder_by_drag(qapp, flags):
    """プレーの流れは枠をドラッグして並べ替えられ、落とした位置で並びが変わって保存される。"""
    from aegis.ui.components import DragChip

    page = _loaded(qapp)
    saved = []
    page.m.save_rallies = lambda d: saved.append(d)
    page.data["rallies"][0]["plays"] = [
        {"frame": 10, "kind": "serve", "player": "blue-1", "team": "blue", "x": 0.0, "y": 0.0},
        {"frame": 40, "kind": "toss", "player": "red-2", "team": "red", "x": 0.0, "y": 0.0},
        {"frame": 70, "kind": "receive", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
    ]
    page._select(0, seek=False)
    qapp.processEvents()
    box = page.plays_box
    chips = box.chips()
    assert [c.index for c in chips] == [0, 1, 2] and all(isinstance(c, DragChip) for c in chips)
    g = chips[1].geometry()
    assert box.drop_index(g.topLeft() + _pt(2, 2)) == 1  # 枠の左半分なら、その前へ
    assert box.drop_index(g.topRight() + _pt(-2, 2)) == 2  # 右半分なら、その後ろへ

    page._move_play(2, 1)
    plays = page.data["rallies"][0]["plays"]
    assert [p["kind"] for p in plays] == ["serve", "receive", "toss"]
    assert [p["frame"] for p in plays] == [10, 40, 70]
    assert saved
    assert [c.text().split("\n")[0] for c in page.plays_box.chips()][1:] == ["レシーブ", "トス"]


def _pt(x, y):
    from PySide6.QtCore import QPoint

    return QPoint(x, y)


def test_outcome_and_plays_stay_in_sync(qapp, flags):
    """プレーの流れを直すと決まり手が付いてきて、決まり手を直すと流れの該当するプレーも変わる。"""
    page = _loaded(qapp)
    page.m.save_rallies = lambda d: None
    r = page.data["rallies"][0]
    r.update({"scorer": "blue", "outcome": "attack", "outcome_player": "blue-3", "plays": [
        {"frame": 10, "kind": "serve", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
        {"frame": 40, "kind": "attack", "player": "blue-3", "team": "blue", "x": 0.0, "y": 0.0},
        {"frame": 70, "kind": "dig", "player": "red-2", "team": "red", "x": 0.0, "y": 0.0},
    ]})
    page._select(0, seek=False)
    page._edit_play(1, "kind", "block")
    page._edit_play(1, "player", "blue-4")
    assert (r["outcome"], r["outcome_player"]) == ("block", "blue-4")

    page._set_field("outcome", "attack")
    assert r["plays"][1]["kind"] == "attack"
    page._set_field("outcome_player", "blue-2")
    assert r["plays"][1]["player"] == "blue-2"

    page._set_field("scorer", "red")  # 赤の最後はディグ → スパイク扱い・赤2
    assert (r["outcome"], r["outcome_player"]) == ("attack", "red-2")


def test_plays_flow_marks_playback_position(qapp, flags):
    """プレーの流れに、いまの再生位置を出す。いちばん最近のプレーの枠をシアンで縁取り、
    次のプレーへ向かう途中なら、あいだの矢印をシアンの再生の印にする。"""
    page = _loaded(qapp)
    page.data["rallies"][0]["plays"] = [
        {"frame": 10, "kind": "serve", "player": "blue-1", "team": "blue", "x": 0.0, "y": 0.0},
        {"frame": 40, "kind": "receive", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
        {"frame": 70, "kind": "toss", "player": "red-2", "team": "red", "x": 0.0, "y": 0.0},
    ]
    page._select(0, seek=False)
    qapp.processEvents()
    chips = page.plays_box.chips()

    def now():
        page._mark_now()
        return [c.property("now") == "true" for c in chips], page._flow_now

    page.cur = 5  # 最初のプレーより前
    assert now() == ([False, False, False], None)
    page.cur = 10  # サーブのその場面
    assert now() == ([True, False, False], (0, False))
    page.cur = 25  # サーブからレシーブへ向かう途中
    assert now() == ([True, False, False], (0, True))
    page.cur = 38  # レシーブの直前（3 コマ以内）はレシーブの場面
    assert now() == ([False, True, False], (1, False))
    page.cur = 90  # 最後のプレーのあと。矢印はないので途中ではない
    assert now() == ([False, False, True], (2, False))
    page.cur = 110  # ラリーの外
    assert now() == ([False, False, False], None)


def test_plays_flow_mark_follows_render(qapp, flags):
    """再生で映像が進むと（_render）、プレーの流れの印も動く。"""
    page = _loaded(qapp)
    page.data["rallies"][0]["plays"] = [
        {"frame": 10, "kind": "serve", "player": "blue-1", "team": "blue", "x": 0.0, "y": 0.0},
        {"frame": 40, "kind": "receive", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
    ]
    page._select(0, seek=False)
    page.cur = 50
    page._render()
    assert page._flow_now == (1, False)
    assert page.plays_box.chips()[1].property("now") == "true"


def test_retime_play_to_current_frame(qapp, flags):
    """右クリックの「いまの場面に合わせる」で、種類とだれがはそのまま、時刻だけをいまの場面に直す。
    時刻が前後のプレーを越えたら、流れも時刻の順に並べ直し、決まり手も付いてくる。"""
    import numpy as np

    page = _loaded(qapp)
    page.m.save_rallies = lambda d: None
    r = page.data["rallies"][0]
    r.update({"scorer": "blue", "outcome": "attack", "outcome_player": "blue-3", "plays": [
        {"frame": 10, "kind": "serve", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
        {"frame": 40, "kind": "attack", "player": "blue-3", "team": "blue", "x": 0.0, "y": 0.0},
        {"frame": 70, "kind": "attack", "player": "blue-2", "team": "blue", "x": 0.0, "y": 0.0},
    ]})
    page._select(0, seek=False)
    page.ball = np.full((page.m.frame_count, 2), np.nan)
    page.ball[55] = (1.5, 2.5)
    page._measure_heights = page._measure_ball_heights = lambda: None  # 高さは映像から読み直す（ここでは映像なし）

    page.cur = 55
    page._retime_play(1)
    assert [(p["frame"], p["player"]) for p in r["plays"]] == [(10, "red-1"), (55, "blue-3"), (70, "blue-2")]
    assert (r["plays"][1]["x"], r["plays"][1]["y"]) == (1.5, 2.5)

    page.cur = 90  # ボールが見えていない場面: 位置はそのまま。後ろのプレーを越えたので並べ直す
    page._retime_play(1)
    assert [(p["frame"], p["player"]) for p in r["plays"]] == [(10, "red-1"), (70, "blue-2"), (90, "blue-3")]
    assert (r["plays"][2]["x"], r["plays"][2]["y"]) == (1.5, 2.5)
    assert r["outcome_player"] == "blue-3"  # 青の最後のプレーが入れ替わった


class _FakeReader:
    """映像の代わり。seek / play で頼まれた先を覚えるだけ（映像は届かない）。"""

    def __init__(self):
        self.playing = False
        self.seeks: list[int] = []
        self.plays: list[tuple[int, int]] = []

    def seek(self, f):
        self.playing = False
        self.seeks.append(f)

    def play(self, start, until, speed=1.0):
        self.playing = True
        self.plays.append((start, until))

    def pause(self):
        self.playing = False


def _with_plays(qapp):
    page = _loaded(qapp, n=3)
    page.reader = _FakeReader()
    page.data["rallies"][0]["plays"] = [
        {"frame": 10, "kind": "serve", "player": "blue-1", "team": "blue", "x": 0.0, "y": 0.0},
        {"frame": 40, "kind": "receive", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
    ]
    page.data["rallies"][1]["plays"] = [
        {"frame": 130, "kind": "serve", "player": "red-1", "team": "red", "x": 0.0, "y": 0.0},
    ]
    page._select(0, seek=False)
    return page


def test_play_buttons_sit_next_to_play_button(qapp, flags):
    """再生ボタンのすぐ横に 1 コマ戻す・進める、その外に前のプレー・次のプレーが並ぶ。"""
    page = _loaded(qapp, n=1)
    row = next(lay for lay in page.findChildren(QtWidgets.QHBoxLayout) if lay.indexOf(page.play_btn) >= 0)
    names = []
    for i in range(row.count()):
        w = row.itemAt(i).widget()
        if w is not None:
            names.append("play" if w is page.play_btn else "back" if w is page.step_back_btn
                         else "fwd" if w is page.step_fwd_btn else w.text())
    k = names.index("play")
    assert names[k - 2:k + 4] == ["前のプレー", "back", "play", "fwd", "", "次のプレー"]
    assert page.step_back_btn.autoRepeat() and page.step_fwd_btn.autoRepeat()  # 押しっぱなしで送れる


def test_jump_to_next_and_previous_play(qapp, flags):
    """次のプレー・前のプレーでプレーの場面へ動く。ラリーの端を越えると、となりのラリーのプレーへ。"""
    page = _with_plays(qapp)
    seeks = page.reader.seeks

    def at(f):
        page.cur, page._seek_to = f, None

    at(0)
    page._jump_play(1)
    assert seeks[-1] == 10
    at(10)  # サーブのその場面から次へ
    page._jump_play(1)
    assert seeks[-1] == 40
    at(41)  # 最後のプレーのあとは、次のラリーの最初のプレーへ（一覧も移る）
    page._jump_play(1)
    assert seeks[-1] == 130 and page.sel == 1
    at(130)  # 前へは、前のラリーの最後のプレーへ
    page._jump_play(-1)
    assert seeks[-1] == 40 and page.sel == 0
    at(25)  # プレーとプレーのあいだなら、いま見ているプレーの頭へ
    page._jump_play(-1)
    assert seeks[-1] == 10
    n = len(seeks)
    at(5)  # もう前にプレーはない: 動かない
    page._jump_play(-1)
    assert len(seeks) == n


def test_jump_play_keeps_playing(qapp, flags):
    """再生中に次のプレーへ動いたら、そこから再生を続ける。"""
    page = _with_plays(qapp)
    page.cur = 0
    page.reader.playing = True
    page._jump_play(1)
    assert page.reader.playing and page.reader.plays[-1] == (11, 100)


def test_frame_step_counts_presses_before_frame_arrives(qapp, flags):
    """1 コマ送りは、映像が届く前に続けて押しても 1 コマずつ進む（押しっぱなしの連続送り）。"""
    page = _with_plays(qapp)
    page.cur = 50
    for _ in range(3):
        page.step_fwd_btn.click()
    assert page.reader.seeks[-3:] == [51, 52, 53]
    page.view.set_image = lambda img: None
    page._render = lambda: None
    page._on_frame(53, None)  # 映像が届いたら、頼んだ先は消える
    assert page._seek_to is None and page.cur == 53
    page.step_back_btn.click()
    assert page.reader.seeks[-1] == 52
