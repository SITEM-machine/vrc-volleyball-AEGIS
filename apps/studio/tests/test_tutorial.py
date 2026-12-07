"""チュートリアルの中身。"""
from aegis import tutorial


def test_pages_cover_the_flow():
    titles = [p.title for p in tutorial.PAGES]
    assert len(titles) >= 6
    for word in ("準備", "録画できる", "録画する", "解析する", "見直す", "困った"):
        assert any(word in t for t in titles), word


def test_setup_comes_after_trying_to_record():
    """撮影の準備は「録画しようとしたら、先に準備が要る」順で紹介する（いきなり準備から始めない）。"""
    titles = [p.title for p in tutorial.PAGES]
    rec = next(i for i, t in enumerate(titles) if "試合を録画する" in t)
    setup = next(i for i, t in enumerate(titles) if "撮影の準備" in t)
    ready = next(i for i, t in enumerate(titles) if "録画できる状態" in t)
    assert rec < setup < ready


def test_vrchat_page_mentions_vrchat_plus():
    assert any("VRChat+" in p.body for p in tutorial.PAGES)


def test_every_page_shows_real_screens():
    """文字だけのページを作らない。どのページにも画面の絵がある。"""
    for p in tutorial.PAGES:
        assert p.shots, p.title


def test_shots_and_targets_exist():
    """絵のファイルと、示す場所（targets.json）が揃っている。画面を変えたら撮り直す。"""
    for p in tutorial.PAGES:
        for s in p.shots:
            assert tutorial.frames(s), s.image
            if s.clip:
                assert len(tutorial.frames(s)) >= 8, s.image
            if s.target:
                r = tutorial.target_rect(s)
                assert r is not None, (s.image, s.target)
                x, y, w, h = r
                assert 0 <= x < 1 and 0 <= y < 1 and 0 < w <= 1 and 0 < h <= 1, (s.image, s.target, r)


def test_tutorial_does_not_jump_to_other_screens():
    """チュートリアルの中から別の画面へ移らない（戻ってきにくいため）。Page に移り先を持たせない。"""
    assert not hasattr(tutorial.Page, "action")


def test_last_page_tells_where_to_reopen():
    last = tutorial.PAGES[-1]
    assert "使い方" in last.body
    assert any(s.target == "tutorial_button" for s in last.shots)


def test_tutorial_stays_short():
    """導線が分かる要点だけにする。細かい手順は各画面に書いてある。"""
    assert all(len(p.shots) <= 4 for p in tutorial.PAGES)
    assert sum(len(p.shots) for p in tutorial.PAGES) <= 24


def test_nothing_is_explained_before_its_page():
    """まだ紹介していない画面や手順を、先回りして説明しない（ようこその流れの一覧は除く）。"""
    def page_of(word):
        return next(i for i, p in enumerate(tutorial.PAGES) if word in p.title)

    def first_use(words):
        for i, p in enumerate(tutorial.PAGES[1:], start=1):
            text = p.body + "".join(s.caption for s in p.shots)
            if any(w in text for w in words):
                return i
        return None

    # 録画の画面の操作・VRChat の手順・テスト録画・解析の画面の操作は、それぞれのページより前に出さない
    assert first_use(["「試合を録画する」を押"]) >= page_of("試合を録画する")
    assert first_use(["撮影の準備をする", "済んだ手順"]) >= page_of("試合を録画する")
    assert first_use(["録画できる状態にする」を押", "VRChat の中で"]) >= page_of("録画できる状態")
    assert first_use(["録画をはじめる", "使えるか確かめる"]) >= page_of("4. 録画する")
    assert first_use(["この録画を選ぶ", "この録画を解析する", "解析をはじめる"]) >= page_of("解析する")
    assert first_use(["確認OK", "ラリーの一覧"]) >= page_of("見直す")


def test_home_has_no_setup_entry():
    """撮影の準備はホームから入らない（「試合を録画する」画面から入る）。チュートリアルもホームのそのボタンを指さない。"""
    for p in tutorial.PAGES:
        for s in p.shots:
            assert s.target != "setup_button", s.caption
            if s.image.startswith("home"):
                assert "撮影の準備" not in s.caption, s.caption
