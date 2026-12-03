"""60fps の映像でも、30fps と同じ時間の場面から同じ解析結果になる。"""
import numpy as np

from vbstudio import court
from vbstudio.analyze import classify_rally, contact_candidates, find_serve
from vbstudio.points import extract_points
from vbstudio.timebase import frames, per_frame


def _to_60(a: np.ndarray) -> np.ndarray:
    """30fps の列を 60fps に（あいだのコマは前後の中間）。NaN の列は NaN のまま。"""
    n = len(a)
    t = np.arange(2 * n - 1) / 2
    flat = a.reshape(n, -1)
    out = np.stack([np.interp(t, np.arange(n), flat[:, k]) for k in range(flat.shape[1])], 1)
    return out.reshape((2 * n - 1,) + a.shape[1:]).astype(a.dtype)


def _timeline(*segments):
    rows = []
    for (b, r), n in segments:
        rows += [(b, r)] * n
    return np.array(rows, np.int16)


def test_timebase():
    assert frames(12, 30) == 12 and frames(12, 60) == 24 and frames(12, 59.94) == 24
    assert frames(1, 15) == 1  # 0 にはしない
    assert per_frame(90.0, 60) == 45.0


def test_points_use_seconds_not_frames():
    # 20 コマの表示は 30fps なら 0.67 秒で採るが、60fps なら 0.33 秒なので採らない
    s = _timeline(((0, 0), 100), ((1, 0), 20), ((-1, -1), 4), ((0, 0), 100))
    assert [p.score for p in extract_points(s, 30)[0]] == [(1, 0)]
    assert extract_points(s, 60)[0] == []
    # 同じ時間の場面なら、得点のコマ番号が 2 倍になるだけ
    s30 = _timeline(((0, 0), 50), ((1, 0), 50), ((1, 1), 50))
    s60 = np.repeat(s30, 2, axis=0)
    p30 = [(p.frame, p.team) for p in extract_points(s30, 30)[0]]
    p60 = [(p.frame, p.team) for p in extract_points(s60, 60)[0]]
    assert p60 == [(f * 2, t) for f, t in p30]


def test_contact_found_at_60fps():
    t = np.arange(60, dtype=np.float32)
    speed = 30 * np.exp(-t / 40)
    x = 100 + np.cumsum(speed)
    ball = np.stack([x, np.full_like(x, 500)], 1)
    turn = ball.copy()
    turn[30:, 1] = 500 + (t[30:] - 30) * 12
    turn[30:, 0] = turn[29, 0]
    assert contact_candidates(_to_60(ball), 0, 120, fps=60) == []
    found = [f for f, _ in contact_candidates(_to_60(turn), 0, 120, fps=60)]
    assert any(abs(f - 58) <= 4 for f in found)


def test_serve_found_at_60fps():
    n = 60
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 0] = court.to_pixel(-16.5, 9)
    players[:, 4] = court.to_pixel(8, 9)
    ball = np.full((n, 2), np.nan, np.float32)
    sx, sy = court.to_pixel(-16.5, 9)
    for f in range(n):
        ball[f] = (sx + (f % 4) * 0.5, sy) if f <= 20 else (sx + 25.0 * (f - 20), sy)
    p60, b60 = _to_60(players), _to_60(ball)
    f = find_serve(p60, b60, 0, 118, server=0, fps=60)
    assert f is not None and 30 <= f <= 50
    assert find_serve(p60, b60, 0, 118, server=1, fps=60) is None


def test_serve_miss_at_60fps():
    n = 80
    players = np.full((n, 8, 2), np.nan, np.float32)
    players[:, 0] = court.to_pixel(-17, 9)
    players[:, 1] = court.to_pixel(-5, 9)
    players[:, 4] = court.to_pixel(8, 9)
    ball = np.full((n, 2), np.nan, np.float32)
    s, t = np.array(court.to_pixel(-17, 9)), np.array(court.to_pixel(-5, 9))
    for f in range(n):
        ball[f] = s + (t - s) * f / 40 if f <= 40 else t + np.array([-15.0, 8.0]) * (f - 40)
    p60, b60 = _to_60(players), _to_60(ball)
    plays, outcome, who = classify_rally(p60, b60, 0, len(b60) - 1, "red", serve=0, server=0, fps=60)
    assert [(p["kind"], p["player"]) for p in plays] == [("serve", "blue-1")]
    assert (outcome, who) == ("miss", "blue-1")


def test_player_tracking_at_60fps():
    # 1 人が 60fps で 2 秒歩き、途中 10 コマ（30fps の 5 コマぶん）見えない → 1 本の軌跡のまま
    from vbstudio.tracking import track_players

    rows, feats = [], []
    for f in range(120):
        if 50 <= f < 60:
            continue
        rows.append((f, 0, 500 + 2.0 * f, 400, 1.0))
        feats.append(np.full(56, 1 / 56, np.float32))
    pos, by_team = track_players(np.array(rows, np.float32), np.array(feats), 120, fps=60)
    assert len(by_team[0]) == 1
    assert not np.isnan(pos[55]).all()  # 短い欠けは補間される
