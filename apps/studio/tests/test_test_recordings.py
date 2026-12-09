"""テスト撮影の録画を覚えて消す（ADR 0223）。本番の録画を消さないことを確かめる。"""
import os
import time

import pytest

from aegis import obs, test_recordings as tr


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "home"))


def test_removes_only_remembered_files(tmp_path):
    test, real = tmp_path / "test.mp4", tmp_path / "real.mp4"
    test.write_bytes(b"t")
    real.write_bytes(b"r")
    tr.remember(test)
    tr.fingerprint(test)
    assert tr.sweep() == []
    assert not test.exists() and real.exists()
    assert tr.keys() == set()


def test_changed_file_is_not_removed(tmp_path):
    """覚えたあとで中身が変わったファイル（同じ名前の別の録画）は消さずに忘れる。"""
    p = tmp_path / "a.mp4"
    p.write_bytes(b"t")
    tr.remember(p)
    tr.fingerprint(p)
    p.write_bytes(b"a real match, much longer")
    assert tr.sweep() == []
    assert p.exists() and tr.keys() == set()


def test_unfingerprinted_file_is_removed_only_near_stop_time(tmp_path):
    p = tmp_path / "a.mp4"
    p.write_bytes(b"t")
    tr.remember(p)
    old = time.time() - 3600
    os.utime(p, (old, old))  # 止めた時刻と大きく違う = テスト撮影のファイルではない
    tr.sweep()
    assert p.exists()
    q = tmp_path / "b.mp4"
    q.write_bytes(b"t")
    tr.remember(q)
    tr.sweep()
    assert not q.exists()


def test_missing_file_is_forgotten(tmp_path):
    tr.remember(tmp_path / "gone.mp4")
    assert tr.sweep() == [] and tr.keys() == set()


def test_latest_recording_skips_test_recordings(tmp_path):
    real, test = tmp_path / "real.mp4", tmp_path / "test.mp4"
    real.write_bytes(b"r")
    test.write_bytes(b"t")
    os.utime(real, (time.time() - 60, time.time() - 60))
    assert obs.latest_recording(tmp_path) == test
    tr.remember(test)
    assert obs.latest_recording(tmp_path) == real


def test_broken_store_is_ignored(tmp_path):
    tr.store_path().parent.mkdir(parents=True)
    tr.store_path().write_text("{broken", encoding="utf-8")
    assert tr.keys() == set() and tr.sweep() == []
