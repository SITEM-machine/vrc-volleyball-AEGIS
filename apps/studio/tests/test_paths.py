"""旧名 VB Studio のデータ置き場を AEGIS に引き継ぐ。"""
from aegis import paths


def _env(monkeypatch, tmp_path):
    monkeypatch.delenv("AEGIS_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))


def test_moves_legacy_home(tmp_path, monkeypatch):
    _env(monkeypatch, tmp_path)
    old = tmp_path / "VBStudio"
    (old / "matches" / "試合").mkdir(parents=True)
    (old / "matches" / "試合" / "match.json").write_text("{}", encoding="utf-8")
    (old / "logs").mkdir()
    (old / "logs" / "vbstudio.log").write_text("x", encoding="utf-8")

    assert paths.migrate_legacy_home() == tmp_path / "AEGIS"
    assert not old.exists()
    assert (tmp_path / "AEGIS" / "matches" / "試合" / "match.json").is_file()
    assert (tmp_path / "AEGIS" / "logs" / "aegis.log").is_file()


def test_keeps_existing_new_home(tmp_path, monkeypatch):
    _env(monkeypatch, tmp_path)
    (tmp_path / "VBStudio").mkdir()
    (tmp_path / "AEGIS").mkdir()
    assert paths.migrate_legacy_home() is None
    assert (tmp_path / "VBStudio").is_dir()


def test_nothing_to_move(tmp_path, monkeypatch):
    _env(monkeypatch, tmp_path)
    assert paths.migrate_legacy_home() is None
    assert not (tmp_path / "AEGIS").exists()


def test_skips_when_home_overridden(tmp_path, monkeypatch):
    _env(monkeypatch, tmp_path)
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path / "custom"))
    (tmp_path / "VBStudio").mkdir()
    assert paths.migrate_legacy_home() is None
    assert (tmp_path / "VBStudio").is_dir()
