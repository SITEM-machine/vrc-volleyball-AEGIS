"""録画係の自動起動（recorder.autostart）: タスクの定義、登録の呼び方、見張り役の動かし直し、serve を 1 つだけに。"""
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from aegis.recorder import autostart, service

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


def test_タスクはログイン時に窓なしで動き_時間切れで止めない():
    xml = autostart.task_xml(Path(r"C:\Py\pythonw.exe"), "-m aegis.recorder autostart run",
                             Path(r"C:\aegis-recorder\repo\apps\studio"), r"PC\sanad & co")
    root = ET.fromstring(xml.split("\n", 1)[1])  # 先頭の UTF-16 の宣言は、文字列のままでは読めないので外す
    assert root.find("t:Triggers/t:LogonTrigger/t:UserId", NS).text == r"PC\sanad & co"
    assert root.find("t:Principals/t:Principal/t:LogonType", NS).text == "InteractiveToken"  # VRChat を画面に出す
    s = root.find("t:Settings", NS)
    assert s.find("t:ExecutionTimeLimit", NS).text == "PT0S"
    assert s.find("t:MultipleInstancesPolicy", NS).text == "IgnoreNew"
    assert s.find("t:StopIfGoingOnBatteries", NS).text == "false"
    ex = root.find("t:Actions/t:Exec", NS)
    assert ex.find("t:Command", NS).text == r"C:\Py\pythonw.exe"
    assert ex.find("t:Arguments", NS).text == "-m aegis.recorder autostart run"
    assert ex.find("t:WorkingDirectory", NS).text == r"C:\aegis-recorder\repo\apps\studio"


def test_登録は定義をUTF16で書いて_schtasksに渡す(tmp_path):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    path = autostart.install(run, user="me", save_to=tmp_path / "a.xml",
                             how=(Path("pythonw.exe"), ["-m", "aegis.recorder"], tmp_path))
    assert path.read_bytes()[:2] in (b"\xff\xfe", b"\xfe\xff")
    assert "autostart run" in path.read_text(encoding="utf-16")
    assert calls == [["schtasks", "/Create", "/TN", autostart.TASK_NAME, "/XML", str(path), "/F"]]


def test_登録に失敗したら理由を見せる(tmp_path):
    def run(args, **kw):
        return subprocess.CompletedProcess(args, 1, "", "アクセスが拒否されました。")

    with pytest.raises(autostart.AutostartError, match="拒否"):
        autostart.install(run, user="me", save_to=tmp_path / "a.xml", how=(Path("p"), [], tmp_path))


def test_窓なしのPythonがあれば使う(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    assert autostart.windowless_python(str(tmp_path / "python.exe")) == tmp_path / "python.exe"
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert autostart.windowless_python(str(tmp_path / "python.exe")) == tmp_path / "pythonw.exe"


def test_配布版は_exeそのものを登録し_serveもexeで動かす(tmp_path):
    exe = Path(r"C:\Users\me\AppData\Local\Programs\AEGIS Recorder\AEGIS-Recorder.exe")
    how = autostart.launcher(is_frozen=True, exe=str(exe))
    assert how == (exe, [], exe.parent)
    assert autostart.serve_command(how) == [str(exe), "-v", "serve"]

    def run(args, **kw):
        return subprocess.CompletedProcess(args, 0, "", "")

    path = autostart.install(run, user="me", save_to=tmp_path / "a.xml", how=how)
    root = ET.fromstring(path.read_text(encoding="utf-16").split("\n", 1)[1])
    ex = root.find("t:Actions/t:Exec", NS)
    assert ex.find("t:Command", NS).text == str(exe)
    assert ex.find("t:Arguments", NS).text == "autostart run"


def test_リポジトリからは_pythonwでaegis_recorderを動かす(tmp_path):
    (tmp_path / "python.exe").write_bytes(b"")
    (tmp_path / "pythonw.exe").write_bytes(b"")
    how = autostart.launcher(is_frozen=False, exe=str(tmp_path / "python.exe"))
    assert how == (tmp_path / "pythonw.exe", ["-m", "aegis.recorder"], autostart.studio_dir())
    assert autostart.serve_command(how) == [str(tmp_path / "pythonw.exe"), "-u", "-m", "aegis.recorder", "-v", "serve"]


def _clock(times):
    it = iter(times)
    return lambda: next(it)


def test_見張り役は_落ちるたびに待ちを延ばし_しばらく動けば戻す():
    codes, waits = iter([1, 1, 1, 1, 1, 0, 1]), []
    # 1〜5 回目はすぐ落ちる、6 回目は 10 分動いてから落ちる、7 回目はまたすぐ落ちる
    t = _clock([0, 1, 10, 11, 20, 21, 30, 31, 40, 41, 50, 650, 700, 701])
    autostart.supervise(lambda: next(codes), sleep=waits.append, clock=t, rounds=7)
    assert waits == [10, 20, 40, 60, 60, 10, 20]


def test_ほかのserveが動いていれば_待ってから確かめ直す():
    codes, waits = iter([autostart.ALREADY_RUNNING, 1]), []
    autostart.supervise(lambda: next(codes), sleep=waits.append, clock=_clock([0, 1, 2, 3]), rounds=2)
    assert waits == [autostart.BUSY_WAIT, 10]


def test_動かせなくても_見張り役は止まらない():
    waits = []

    def boom():
        raise OSError("python が無い")

    autostart.supervise(boom, sleep=waits.append, clock=_clock([0, 0, 1, 1]), rounds=2)
    assert waits == [10, 20]


def test_serveは同時に1つだけ(tmp_path):
    lock = tmp_path / "serve.lock"
    with autostart.single_instance(lock) as first:
        assert first
        # 別のプロセスからは取れない
        code = subprocess.run(
            ["python", "-c", "import sys; from pathlib import Path; from aegis.recorder import autostart as a\n"
             "with a.single_instance(Path(sys.argv[1])) as ok: sys.exit(0 if ok else 3)", str(lock)],
            cwd=Path(__file__).resolve().parents[1]).returncode
        assert code == 3
    with autostart.single_instance(lock) as again:  # 外れたらまた取れる
        assert again


def test_serveは_ほかが動いていれば始めずに知らせる(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AEGIS_HOME", str(tmp_path))
    monkeypatch.setattr(autostart, "single_instance", _held)
    assert service.serve(sleep=lambda s: None) == autostart.ALREADY_RUNNING
    assert "もう動いています" in capsys.readouterr().out


class _held:
    def __init__(self, *a):
        pass

    def __enter__(self):
        return False

    def __exit__(self, *a):
        return False
