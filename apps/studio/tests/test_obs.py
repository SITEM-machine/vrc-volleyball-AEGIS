"""OBS に試合を撮る設定を入れる（ADR 0197）。"""
import json

import pytest

from aegis import obs


@pytest.fixture
def src(tmp_path):
    s = tmp_path / "src"
    (s / obs.PROFILE).mkdir(parents=True)
    (s / obs.PROFILE / "basic.ini").write_text(
        "[General]\nName=AEGIS用プロファイル\n\n[SimpleOutput]\nRecFormat2=hybrid_mp4\n\n[Video]\nBaseCX=3840\n",
        encoding="utf-8-sig")
    (s / obs.COLLECTION_FILE).write_text(json.dumps({"name": "AEGIS"}), encoding="utf-8")
    return s


def test_installs_into_obs_config(src, tmp_path):
    cfg = tmp_path / "obs-studio"
    assert not obs.is_installed(cfg)
    done = obs.install(src, cfg)
    assert obs.is_installed(cfg)
    assert done.backups == []
    assert "BaseCX=3840" in (cfg / "basic" / "profiles" / obs.PROFILE / "basic.ini").read_text(encoding="utf-8-sig")
    assert json.loads((cfg / "basic" / "scenes" / "AEGIS.json").read_text(encoding="utf-8"))["name"] == "AEGIS"


def test_reinstall_keeps_old_copy_and_recording_folder(src, tmp_path):
    cfg = tmp_path / "obs-studio"
    prof = cfg / "basic" / "profiles" / obs.PROFILE
    prof.mkdir(parents=True)
    (prof / "basic.ini").write_text("[SimpleOutput]\nFilePath=D:\\録画\n\n[YouTube]\nToken=x\n", encoding="utf-8-sig")
    (prof / "service.json").write_text("{}", encoding="utf-8")
    (cfg / "basic" / "scenes").mkdir(parents=True)
    (cfg / "basic" / "scenes" / "AEGIS.json").write_text("{}", encoding="utf-8")
    assert len(obs.existing(cfg)) == 2

    done = obs.install(src, cfg)

    assert len(done.backups) == 2 and all(b.exists() for b in done.backups)
    ini = (prof / "basic.ini").read_text(encoding="utf-8-sig")
    assert "FilePath=D:\\録画" in ini      # 録画の保存先は引き継ぐ
    assert "RecFormat2=hybrid_mp4" in ini
    assert "Token" not in ini              # それ以外は配る設定に置き換わる
    assert not (prof / "service.json").exists()


def test_missing_settings_is_reported(tmp_path):
    with pytest.raises(obs.ObsError):
        obs.install(tmp_path / "none", tmp_path / "obs-studio")


def test_bundled_settings_are_complete():
    s = obs.settings_dir()
    assert (s / obs.PROFILE / "basic.ini").is_file()
    assert json.loads((s / obs.COLLECTION_FILE).read_text(encoding="utf-8"))["name"] == obs.COLLECTION


def test_find_obs_and_spout(tmp_path):
    d = tmp_path / "obs-studio"
    assert obs.find_obs([d]) is None
    exe = d / "bin" / "64bit" / "obs64.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert obs.find_obs([tmp_path / "other", d]) == exe

    pd = tmp_path / "ProgramData"
    assert not obs.has_spout_plugin(exe, pd)
    (pd / "obs-studio" / "plugins" / "win-spout").mkdir(parents=True)
    assert obs.has_spout_plugin(exe, pd)
