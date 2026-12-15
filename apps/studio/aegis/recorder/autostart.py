"""録画係を Windows のログイン時に自動で動かす（ADR 0241）。`AEGIS-Recorder.exe autostart <install|remove|status|run>`
（リポジトリからは `python -m aegis.recorder autostart …`）。設定画面（app.py）の「ログイン時に自動で動かす」もこれを使う。

- install: タスク スケジューラに「AEGIS 録画係」を登録する。ログインすると 30 秒後に `autostart run` が裏で動く
  （窓は出ない）。管理者の権限は要らない。VRChat と OBS を画面に出すので、ログインしている人として動かす。
- run: 録画係（`serve`）を子のプロセスで動かし、終わってしまったら少し待って動かし直す（見張り役）。
  起動直後でネットがまだつながらず serve が始められないときも、つながるまで動かし直し続ける。
- serve は同時に 1 つだけ（single_instance）。手で開いた serve が動いていれば、見張り役はそれが終わるのを待つ。

記録: 見張り役は %LOCALAPPDATA%/AEGIS/logs/autostart.log、serve の出力は同じ所の serve.out / serve.err、
録画係そのものは recorder.log。
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Iterator
from xml.sax.saxutils import escape

from ..paths import app_home

log = logging.getLogger(__name__)

TASK_NAME = "AEGIS 録画係"
LOGON_DELAY = "PT30S"  # ログインしてから動かすまで（ネットと VRChat の下準備を待つ）
ALREADY_RUNNING = 3  # serve の終わりの番号: ほかの serve が動いている

# 動かし直すまでの待ち（秒）。続けて落ちるほど延ばす。しばらく動いていたら最初に戻す
RETRY_WAITS = (10, 20, 40, 60)
HEALTHY_AFTER = 300
BUSY_WAIT = 60  # ほかの serve が動いているときに、もう一度確かめるまで


class AutostartError(Exception):
    """登録・解除ができない。文面はそのまま人に見せる。"""


def studio_dir() -> Path:
    """apps/studio（`-m aegis.recorder` を動かす場所）。"""
    return Path(__file__).resolve().parents[2]


def frozen() -> bool:
    """配布版（AEGIS-Recorder.exe）として動いているか。"""
    return bool(getattr(sys, "frozen", False))


def launcher(is_frozen: bool | None = None, exe: str | None = None) -> tuple[Path, list[str], Path]:
    """録画係を動かすもの・頭に付ける引数・作業フォルダ。配布版は exe そのもの、リポジトリからは pythonw -m aegis.recorder。"""
    is_frozen = frozen() if is_frozen is None else is_frozen
    if is_frozen:
        p = Path(exe or sys.executable)
        return p, [], p.parent
    return windowless_python(exe), ["-m", "aegis.recorder"], studio_dir()


def windowless_python(exe: str | None = None) -> Path:
    """窓を出さずに動く Python（python.exe の隣の pythonw.exe）。無ければそのまま。"""
    p = Path(exe or sys.executable)
    w = p.with_name("pythonw.exe")
    if p.name.lower() == "python.exe" and w.is_file():
        return w
    return p


def current_user(env=None) -> str:
    env = os.environ if env is None else env
    user = env.get("USERNAME", "")
    domain = env.get("USERDOMAIN", "")
    return f"{domain}\\{user}" if domain and user else user


def task_xml(command: Path, arguments: str, workdir: Path, user: str) -> str:
    """タスク スケジューラに渡す定義。時間の上限なし・電池でも止めない・2 つ目は起こさない。"""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>AEGIS の録画サーバー: ログインしたら録画係を動かし、止まったら動かし直す</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger>
      <Enabled>true</Enabled>
      <UserId>{escape(user)}</UserId>
      <Delay>{LOGON_DELAY}</Delay>
    </LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{escape(user)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT1M</Interval>
      <Count>999</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(str(command))}</Command>
      <Arguments>{escape(arguments)}</Arguments>
      <WorkingDirectory>{escape(str(workdir))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(args: list[str], run=subprocess.run) -> subprocess.CompletedProcess:
    try:
        return run(["schtasks", *args], capture_output=True, text=True, errors="replace")
    except FileNotFoundError as e:
        raise AutostartError("タスク スケジューラ（schtasks）が見つかりません。Windows で動かしてください。") from e


def install(run=subprocess.run, user: str | None = None, save_to: Path | None = None,
            how: tuple[Path, list[str], Path] | None = None) -> Path:
    """登録する（もうあれば置き換える）。定義を書いたファイルを返す。how は launcher() と同じ形（試験用）。"""
    command, prefix, workdir = how or launcher()
    arguments = subprocess.list2cmdline([*prefix, "autostart", "run"])
    path = save_to or app_home() / "recorder" / "autostart.xml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(task_xml(command, arguments, workdir, user or current_user()), encoding="utf-16")
    r = _schtasks(["/Create", "/TN", TASK_NAME, "/XML", str(path), "/F"], run)
    if r.returncode != 0:
        raise AutostartError(f"登録できませんでした: {(r.stderr or r.stdout).strip()}")
    return path


def remove(run=subprocess.run) -> None:
    _schtasks(["/End", "/TN", TASK_NAME], run)  # 見張り役を止める（動いていなければ何もしない）
    r = _schtasks(["/Delete", "/TN", TASK_NAME, "/F"], run)
    if r.returncode != 0:
        raise AutostartError(f"解除できませんでした: {(r.stderr or r.stdout).strip()}")


def start_now(run=subprocess.run) -> None:
    """登録したタスクを、ログインを待たずにいま動かす。"""
    r = _schtasks(["/Run", "/TN", TASK_NAME], run)
    if r.returncode != 0:
        raise AutostartError(f"動かせませんでした: {(r.stderr or r.stdout).strip()}")


def query(run=subprocess.run) -> str | None:
    """登録の様子（schtasks の一覧の文）。登録されていなければ None。"""
    r = _schtasks(["/Query", "/TN", TASK_NAME, "/V", "/FO", "LIST"], run)
    return r.stdout.strip() if r.returncode == 0 else None


# ------------------------------------------------------------------ serve を 1 つだけに

def _try_lock(f) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


@contextmanager
def single_instance(path: Path | None = None) -> Iterator[bool]:
    """この PC で serve が自分だけなら True。ほかの serve が持っているあいだは False。

    ファイルの鍵はプロセスが終われば（落ちても）外れるので、残ったファイルで止まることはない。
    """
    path = path or app_home() / "recorder" / "serve.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+b")
    try:
        if f.seek(0, 2) == 0:
            f.write(b"\0")
            f.flush()
        f.seek(0)
        yield _try_lock(f)
    finally:
        f.close()


# ------------------------------------------------------------------ 見張り役

def serve_command(how: tuple[Path, list[str], Path] | None = None) -> list[str]:
    command, prefix, _ = how or launcher()
    unbuffered = [] if not prefix else ["-u"]  # 配布版の exe には -u が無い（出力はファイルへ行を区切って書く）
    return [str(command), *unbuffered, *prefix, "-v", "serve"]


def _spawn(cmd: list[str], cwd: Path, logs: Path) -> int:
    logs.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    with open(logs / "serve.out", "ab") as out, open(logs / "serve.err", "ab") as err:
        return subprocess.run(cmd, cwd=cwd, stdout=out, stderr=err, stdin=subprocess.DEVNULL,
                              creationflags=flags, env=env).returncode


def supervise(spawn: Callable[[], int], sleep: Callable[[float], None] = time.sleep,
              clock: Callable[[], float] = time.monotonic, rounds: int | None = None) -> None:
    """serve を動かし、終わったら待って動かし直す。rounds は試験用（その回数で抜ける）。"""
    fails = 0
    n = 0
    while rounds is None or n < rounds:
        n += 1
        began = clock()
        log.info("録画係を動かします")
        try:
            code = spawn()
        except Exception:  # noqa: BLE001
            log.exception("録画係を動かせませんでした")
            code = -1
        lived = clock() - began
        if code == ALREADY_RUNNING:
            log.info("ほかの録画係が動いているので、%d 秒後にもう一度確かめます", BUSY_WAIT)
            fails = 0
            sleep(BUSY_WAIT)
            continue
        if lived >= HEALTHY_AFTER:
            fails = 0
        wait = RETRY_WAITS[min(fails, len(RETRY_WAITS) - 1)]
        fails += 1
        log.warning("録画係が終わりました（終わりの番号 %s、%.0f 秒動いた）。%d 秒後に動かし直します", code, lived, wait)
        sleep(wait)


def setup_logging() -> Path:
    d = app_home() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    path = d / "autostart.log"
    handler = RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return path


def run_supervisor() -> int:
    setup_logging()
    how = launcher()
    log.info("見張り役を始めました（%s）", how[0])
    cmd = serve_command(how)
    supervise(lambda: _spawn(cmd, how[2], app_home() / "logs"))
    return 0


def main(action: str) -> int:
    if action == "run":
        return run_supervisor()
    try:
        if action == "install":
            path = install()
            print(f"「{TASK_NAME}」を登録しました。次にログインしたときから、録画係が裏で自動で動きます。（定義: {path}）")
            start_now()
            print("いまも動かしました。数十秒で撮影画面が「録画サーバー: 空いています」になります。")
        elif action == "remove":
            remove()
            print(f"「{TASK_NAME}」を解除しました。まだ動いている録画係は、タスク マネージャーで止めてください。")
        elif action == "status":
            text = query()
            print(text if text else f"「{TASK_NAME}」は登録されていません。")
    except AutostartError as e:
        print(str(e))
        return 1
    return 0
