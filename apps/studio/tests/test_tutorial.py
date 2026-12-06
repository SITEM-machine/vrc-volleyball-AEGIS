"""チュートリアルの中身。"""
from aegis import tutorial


def test_pages_cover_the_flow():
    titles = [p.title for p in tutorial.PAGES]
    assert len(titles) >= 4
    assert any("準備" in t for t in titles)
    assert any("取り込む" in t for t in titles)
    assert any("見直す" in t for t in titles)
    assert sum(p.action == "setup" for p in tutorial.PAGES) >= 1


def test_vrchat_page_mentions_vrchat_plus():
    assert any("VRChat+" in p.body for p in tutorial.PAGES)
