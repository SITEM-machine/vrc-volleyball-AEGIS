"""録画アカウントの VRChat で、ほかの人のアバターを表示するか非表示にするかの切り替え（recorder.vrc_avatars）。"""
import json

from aegis.recorder import vrc_avatars

FRIEND = "CustomTrustLevel_Friend_CanUseCustomAvatar_h1234"
UNTRUSTED = "CustomTrustLevel_Untrusted_CanUseCustomAvatar_h55"
NEGATIVE = "CustomTrustLevel_NegativeTrustLevel1_CanUseCustomAvatar_h9"
ME = "CustomTrustLevel_LocalPlayer_CanUseCustomAvatar_h7"


class FakeRegistry:
    def __init__(self, values):
        self.v = dict(values)
        self.writes = []

    def values(self):
        return {k: v for k, v in self.v.items() if vrc_avatars.NAME.match(k)}

    def set(self, name, value):
        self.writes.append((name, value))
        self.v[name] = value


def start():
    return FakeRegistry({FRIEND: 1, UNTRUSTED: 1, NEGATIVE: 0, ME: 1,
                         "CustomTrustLevel_Friend_CanUseCustomShaders_h1": 1, "VRC_SAFETY_LEVEL_h2": 5})


def test_非表示にすると_自分以外の全ランクを0にし_元の値を残す(tmp_path):
    reg, backup = start(), tmp_path / "b.json"
    res = vrc_avatars.apply(vrc_avatars.HIDE, reg, backup)
    assert res.ok and res.changed == 2
    assert reg.v[FRIEND] == reg.v[UNTRUSTED] == reg.v[NEGATIVE] == 0
    assert reg.v[ME] == 1  # 自分は変えない
    assert reg.v["CustomTrustLevel_Friend_CanUseCustomShaders_h1"] == 1  # アバター以外は変えない
    assert json.loads(backup.read_text()) == {FRIEND: 1, NEGATIVE: 0, UNTRUSTED: 1}


def test_表示に戻すと元の値に戻して退避を消す(tmp_path):
    reg, backup = start(), tmp_path / "b.json"
    vrc_avatars.apply(vrc_avatars.HIDE, reg, backup)
    res = vrc_avatars.apply(vrc_avatars.SHOW, reg, backup)
    assert res.changed == 2 and res.text
    assert reg.v[FRIEND] == reg.v[UNTRUSTED] == 1 and reg.v[NEGATIVE] == 0
    assert not backup.exists()


def test_続けて非表示にしても_最初の元の値を守る(tmp_path):
    reg, backup = start(), tmp_path / "b.json"
    vrc_avatars.apply(vrc_avatars.HIDE, reg, backup)
    vrc_avatars.apply(vrc_avatars.HIDE, reg, backup)  # 前の撮影で戻せないまま次の撮影
    vrc_avatars.apply(vrc_avatars.SHOW, reg, backup)
    assert reg.v[FRIEND] == 1


def test_退避が無ければ表示のときは何も変えない(tmp_path):
    reg = start()
    reg.v[FRIEND] = 0  # 利用者が自分で入れた設定
    res = vrc_avatars.apply(vrc_avatars.SHOW, reg, tmp_path / "b.json")
    assert res.text == "" and reg.writes == []


def test_設定が見つからなければ知らせるだけ(tmp_path):
    res = vrc_avatars.apply(vrc_avatars.HIDE, FakeRegistry({}), tmp_path / "b.json")
    assert not res.ok and "Safety" in res.text


def test_レジストリに書けなくても例外にしない(tmp_path):
    class Broken(FakeRegistry):
        def set(self, name, value):
            raise PermissionError("denied")

    res = vrc_avatars.apply(vrc_avatars.HIDE, Broken({FRIEND: 1}), tmp_path / "b.json")
    assert not res.ok and "denied" in res.text
