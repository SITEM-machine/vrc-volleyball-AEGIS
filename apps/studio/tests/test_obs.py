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


@pytest.mark.parametrize("names, vendor, encoder", [
    (["NVIDIA GeForce RTX 4070"], "nvidia", "nvenc"),
    (["AMD Radeon RX 7800 XT"], "amd", "amd"),
    (["Intel(R) UHD Graphics 770"], "intel", "qsv"),
    (["Intel(R) UHD Graphics 770", "NVIDIA GeForce RTX 3060"], "nvidia", "nvenc"),  # 内蔵より外付けを選ぶ
    (["Microsoft Basic Display Adapter"], None, "x264"),
    ([], None, "x264"),
])
def test_encoder_follows_gpu(names, vendor, encoder):
    assert obs.gpu_vendor(names) == vendor
    assert obs.encoder_for(vendor)[0] == encoder


def test_install_writes_encoder_for_this_pc(src, tmp_path):
    cfg = tmp_path / "obs-studio"
    obs.install(src, cfg, encoder="x264")
    assert obs.record_encoder(cfg) == "x264"
    assert obs.encoder_label(obs.record_encoder(cfg)) == "ソフトウェア (x264)"
    ini = (cfg / "basic" / "profiles" / obs.PROFILE / "basic.ini").read_text(encoding="utf-8-sig")
    assert "BaseCX=3840" in ini            # ほかの設定はそのまま


def test_record_dir_default_and_change(src, tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    cfg = tmp_path / "obs-studio"
    assert obs.record_dir(cfg) is None      # 設定が入っていない
    with pytest.raises(obs.ObsError):
        obs.set_record_dir(tmp_path / "rec", cfg)
    obs.install(src, cfg)
    assert obs.record_dir(cfg) == tmp_path / "home" / "Videos"
    obs.set_record_dir(tmp_path / "録画", cfg)
    assert obs.record_dir(cfg) == tmp_path / "録画"
    assert (tmp_path / "録画").is_dir()
    obs.install(src, cfg)                    # 入れ直しても保存先は残る
    assert obs.record_dir(cfg) == tmp_path / "録画"


def test_latest_recording(tmp_path):
    import os
    assert obs.latest_recording(None) is None
    assert obs.latest_recording(tmp_path / "none") is None
    old, new = tmp_path / "a.mp4", tmp_path / "b.MP4"
    for i, p in enumerate((old, new, tmp_path / "c.mkv")):
        p.write_bytes(b"")
        os.utime(p, (1000 + i, 1000 + i))
    assert obs.latest_recording(tmp_path) == new


def test_readiness_counts_missing_steps(src, tmp_path, monkeypatch):
    monkeypatch.setattr(obs, "find_obs", lambda: None)
    monkeypatch.setattr(obs.vrchat, "install_state", lambda: "missing")
    r = obs.readiness(tmp_path / "obs-studio")
    assert r.remaining == 4
    monkeypatch.setattr(obs.vrchat, "install_state", lambda: "outdated")  # 古いカメラ位置は済みにしない
    r = obs.readiness(tmp_path / "obs-studio")
    assert r.remaining == 4 and r.camera_path_outdated
    monkeypatch.setattr(obs.vrchat, "install_state", lambda: "ok")
    exe = tmp_path / "obs64.exe"
    monkeypatch.setattr(obs, "find_obs", lambda: exe)
    monkeypatch.setattr(obs, "has_spout_plugin", lambda e: True)
    cfg = tmp_path / "obs-studio"
    obs.install(src, cfg)
    assert obs.readiness(cfg).remaining == 0


# ------------------------------------------------------------------ obs-websocket（ADR 0206）

def test_enable_websocket_sets_password_once(tmp_path):
    cfg = tmp_path / "obs-studio"
    assert obs.websocket(cfg).enabled is False
    assert obs.enable_websocket(cfg) is True
    ws = obs.websocket(cfg)
    assert ws.enabled and ws.port == obs.WEBSOCKET_PORT and ws.password
    assert obs.enable_websocket(cfg) is False  # もう有効なら書かない
    assert obs.websocket(cfg).password == ws.password


def test_enable_websocket_keeps_users_port_and_password(tmp_path):
    cfg = tmp_path / "obs-studio"
    path = obs.websocket_config(cfg)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"server_enabled": False, "server_port": 4460, "auth_required": False,
                                "server_password": "mine", "first_load": False}), encoding="utf-8")
    assert obs.websocket(cfg).password is None  # パスワードを掛けていない
    obs.enable_websocket(cfg)
    d = json.loads(path.read_text(encoding="utf-8"))
    assert d["server_enabled"] is True and d["server_port"] == 4460 and d["server_password"] == "mine"
    assert d["auth_required"] is False
