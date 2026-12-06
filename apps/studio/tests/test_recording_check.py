"""テスト録画を確かめる（ADR 0200）。実録画の代わりに、コートの形だけを描いた絵で確かめる。"""
import cv2
import numpy as np

from aegis import court
from aegis import recording_check as rc

CYAN = (220, 200, 60)      # BGR の水色（床）
ORANGE = (40, 150, 240)    # BGR のオレンジ（コート面）


def overhead(dx: int = 0, dy: int = 0, scale: float = 1.0) -> np.ndarray:
    img = np.full((1080, 1920, 3), CYAN, np.uint8)
    cx, cy = (court.LEFT_X + court.RIGHT_X) / 2 + dx, (court.TOP_Y + court.BOTTOM_Y) / 2 + dy
    hw, hh = (court.RIGHT_X - court.LEFT_X) / 2 * scale, (court.BOTTOM_Y - court.TOP_Y) / 2 * scale
    cv2.rectangle(img, (int(cx - hw), int(cy - hh)), (int(cx + hw), int(cy + hh)), ORANGE, -1)
    return img


def side() -> np.ndarray:
    img = np.full((1080, 1920, 3), (40, 30, 20), np.uint8)
    cv2.rectangle(img, (0, 600), (1919, 1079), CYAN, -1)
    return img


def frame(left, right):
    return np.hstack([left, right])


def levels(findings):
    return [f.level for f in findings]


def test_court_in_place():
    fit = rc.fit_court(overhead())
    assert fit.found and abs(fit.dx) < 2 and abs(fit.dy) < 2 and 0.98 < fit.scale < 1.02
    out = rc.check_frames([frame(overhead(), side())] * 3)
    assert out[0].level == rc.OK
    assert out[1].level == rc.WARN          # 絵にはスコア表示が無い


def test_court_shifted_or_scaled():
    for img in (overhead(dx=30), overhead(dy=-20), overhead(scale=0.9)):
        out = rc.check_frames([frame(img, side())] * 3)
        assert out[0].level == rc.NG and "ずれ" in out[0].title


def test_swapped_and_blank():
    out = rc.check_frames([frame(side(), overhead())] * 3)
    assert levels(out) == [rc.NG] and "逆" in out[0].title
    black = np.zeros((1080, 1920, 3), np.uint8)
    out = rc.check_frames([frame(black, black)] * 3)
    assert levels(out) == [rc.NG] and "左右とも" in out[0].title
    out = rc.check_frames([frame(black, side())] * 3)
    assert "左（見下ろし）の映像" in out[0].title
    out = rc.check_frames([frame(overhead(), black)] * 3)
    assert out[0].level == rc.OK and "右（横）の映像" in out[1].title


def test_4k_frames_are_scaled():
    big = cv2.resize(frame(overhead(), side()), (7680, 2160), interpolation=cv2.INTER_NEAREST)
    assert rc.check_frames([big])[0].level == rc.OK


def test_format():
    from pathlib import Path
    assert rc.passed(rc.check_format(3840, 1080, 60.0, Path("a.mp4")))
    assert rc.passed(rc.check_format(7680, 2160, 29.97, Path("a.MP4")))
    assert not rc.passed(rc.check_format(1920, 1080, 60.0, Path("a.mp4")))
    assert not rc.passed(rc.check_format(3840, 1080, 50.0, Path("a.mp4")))
    assert not rc.passed(rc.check_format(3840, 1080, 60.0, Path("a.mkv")))


def test_unreadable_file(tmp_path):
    p = tmp_path / "broken.mp4"
    p.write_bytes(b"not a video")
    out = rc.check(p)
    assert not rc.passed(out) and "読めません" in out[0].title
