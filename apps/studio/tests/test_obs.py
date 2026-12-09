"""OBS に試合を撮る設定を入れる（ADR 0197）。"""
import json
from pathlib import Path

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
    r = obs.readiness(tmp_path / "obs-studio")
    assert r.remaining == 3  # OBS・Spout2・録画設定（カメラドリーのパスは録画の準備で毎回読み込ませる）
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


# ------------------------------------------------------------------ 録画を軽くする（ADR 0227）

def test_bundled_profile_records_without_multipass_or_lookahead():
    """配る設定は「詳細」モードで、NVENC の 2 パス圧縮と先読みを外している（VR の映像送りと取り合わない）。"""
    prof = obs.settings_dir() / obs.PROFILE
    ini = obs._read_ini(prof / "basic.ini")
    assert ini.get("Output", "Mode") == "Advanced"
    assert ini.get("AdvOut", "RecEncoder") == "obs_nvenc_h264_tex"
    assert ini.get("AdvOut", "RecFormat2") == "hybrid_mp4"
    assert ini.get("Video", "OutputCX") == "3840" and ini.get("Video", "FPSCommon") == "60"
    for name in ("recordEncoder.json", "streamEncoder.json"):
        s = json.loads((prof / name).read_text(encoding="utf-8"))
        assert s["multipass"] == "disabled" and s["lookahead"] is False
        assert s["rate_control"] == "CBR" and s["bitrate"] == 6000  # 画質の目安は前と同じ
    assert json.loads((prof / "recordEncoder.json").read_text(encoding="utf-8")) == obs.ENCODER_IDS["nvenc"][1]


@pytest.fixture
def adv_src(tmp_path):
    """今の配る設定（「詳細」モード）を写したもの。"""
    import shutil
    s = tmp_path / "adv"
    shutil.copytree(obs.settings_dir() / obs.PROFILE, s / obs.PROFILE)
    (s / obs.COLLECTION_FILE).write_text(json.dumps({"name": "AEGIS"}), encoding="utf-8")
    return s


@pytest.mark.parametrize("encoder, eid", [
    ("nvenc", "obs_nvenc_h264_tex"), ("amd", "h264_texture_amf"), ("qsv", "obs_qsv11_v2"), ("x264", "obs_x264"),
])
def test_install_writes_advanced_encoder(adv_src, tmp_path, encoder, eid):
    cfg = tmp_path / "obs-studio"
    obs.install(adv_src, cfg, encoder=encoder)
    prof = cfg / "basic" / "profiles" / obs.PROFILE
    ini = obs._read_ini(prof / "basic.ini")
    assert ini.get("AdvOut", "RecEncoder") == eid and ini.get("AdvOut", "Encoder") == eid
    assert json.loads((prof / "recordEncoder.json").read_text(encoding="utf-8")) == obs.ENCODER_IDS[encoder][1]
    assert obs.record_encoder(cfg) == encoder
    assert not obs.needs_upgrade(cfg)


def test_upgrade_old_simple_profile_keeps_folder_and_encoder(adv_src, tmp_path):
    cfg = tmp_path / "obs-studio"
    prof = cfg / "basic" / "profiles" / obs.PROFILE
    prof.mkdir(parents=True)
    (prof / "basic.ini").write_text(
        "[Output]\nMode=Simple\n\n[SimpleOutput]\nFilePath=D:\\録画\nRecEncoder=amd\nStreamEncoder=amd\n",
        encoding="utf-8-sig")
    (cfg / "basic" / "scenes").mkdir(parents=True)
    (cfg / "basic" / "scenes" / "AEGIS.json").write_text("{}", encoding="utf-8")
    assert obs.needs_upgrade(cfg)
    assert obs.record_dir(cfg) == Path("D:\\録画")

    import aegis.obs as m
    orig = m.settings_dir
    m.settings_dir = lambda: adv_src
    try:
        assert obs.upgrade(cfg) is True
    finally:
        m.settings_dir = orig

    assert not obs.needs_upgrade(cfg)
    assert obs.upgrade(cfg) is False                  # 2 回目は何もしない
    assert obs.record_dir(cfg) == Path("D:\\録画")     # 保存先は引き継ぐ
    assert obs.record_encoder(cfg) == "amd"           # エンコーダも引き継ぐ
    assert any(p.name.startswith(obs.PROFILE + ".bak-") for p in prof.parent.iterdir())  # 前のものは残す


def test_record_dir_change_in_advanced_profile(adv_src, tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    cfg = tmp_path / "obs-studio"
    obs.install(adv_src, cfg)
    assert obs.record_dir(cfg) == tmp_path / "home" / "Videos"
    obs.set_record_dir(tmp_path / "録画", cfg)
    assert obs.record_dir(cfg) == tmp_path / "録画"
    obs.install(adv_src, cfg)
    assert obs.record_dir(cfg) == tmp_path / "録画"
