"""録画係の入口。配布版は `AEGIS-Recorder.exe <命令>`（命令なしで設定画面）、リポジトリからは apps/studio で
`python -m aegis.recorder <命令>`。

  app                               設定画面を開く（配布版を命令なしで開いたときと同じ）
  serve                             録画係を動かし続ける。中継から指示を受けて撮影を進め、録画を上げる（service.py）
  google-login [JSON]               録画を上げる Google Drive に、ブラウザでサインインする（最初に 1 度。JSON を省くと同梱のもの）
  autostart install|remove|status   Windows のログイン時に録画係を自動で動かす（autostart.py）
  admin init|add-user|add-recorder|list|remove   運営者の道具。利用コードと録画係の合言葉を配る（admin.py）

ここから下は、手で試すための命令。
  prepare --inviter <表示名>        その人からの招待を待って入室し、録画できる状態にする。
                                    そのあとは「start / stop / finish / status」を 1 行ずつ打って操作する
                                    （準備完了のまま 30 分たつと自分で片付ける）
  prepare --self-instance           招待を待たずに、自分だけのインスタンス（VRC Volleyball）へ入る（試験用）
  prepare ... --record <秒>         準備のあと、その秒数だけ録画して止め、片付けまで続けて行う
  start / stop / finish             別に開いた録画係に対して、録画の開始・停止・片付けだけを行う
  status                            VRChat・OBS の様子とログイン中の VRChat のアカウント

リポジトリから動かすときも、この PC に配布版 AEGIS が入っていれば、その ffmpeg を使う（recorder.ensure_ffmpeg）。
"""
from __future__ import annotations

import argparse
import logging
import random
import sys
import time

from .. import capture
from . import recorder, vrc_launch, vrc_log


def _print_report(report: capture.Report) -> None:
    for level, text in report.lines:
        print(f"  [{level}] {text}")


def _me() -> vrc_log.Login:
    """ログに残る、ログインした自分（新しいログから順に探す）。"""
    folder = vrc_log.log_dir()
    for path in sorted(folder.glob(vrc_log.LOG_GLOB), reverse=True):
        me = vrc_log.last_login(vrc_log.read_lines(path))
        if me is not None:
            return me
    raise SystemExit("VRChat のログにログインの記録がありません。一度 VRChat を起動してログインしてください。")


def _prepare(args) -> int:
    location = None
    if args.self_instance:
        me = _me()
        location = vrc_launch.self_location(me.user_id, random.randint(10000, 99999))
        print(f"自分（{me.name}）だけのインスタンスへ入ります: {location}")
    rec = recorder.Recorder()
    try:
        report = rec.prepare(args.inviter, progress=lambda t: print(f"… {t}"), location=location)
    except Exception as e:  # noqa: BLE001  文面をそのまま見せる
        print(f"準備できませんでした: {e}")
        return 1
    print("準備の結果:")
    _print_report(report)
    if args.record is not None:
        print(f"{args.record:g} 秒録画します")
        _print_report(rec.start())
        time.sleep(args.record)
        print(f"録画を止めました: {rec.stop()}")
        _print_report(rec.finish())
        return 0
    print("start / stop / finish / status を打ってください（finish で終わります）")
    for line in sys.stdin:
        cmd = line.strip()
        try:
            if cmd == "start":
                _print_report(rec.start())
            elif cmd == "stop":
                print(f"録画を止めました: {rec.stop()}")
            elif cmd == "finish":
                _print_report(rec.finish())
                return 0
            elif cmd == "status":
                print(f"状態: {rec.state}")
            elif cmd:
                print("start / stop / finish / status のどれかを打ってください")
        except Exception as e:  # noqa: BLE001
            print(f"できませんでした: {e}")
        if rec.state == recorder.IDLE:
            print("片付けが終わりました")
            return 0
    return 0


def _status() -> int:
    print(f"VRChat: {'動いています' if vrc_launch.running() else '動いていません'}（{vrc_launch.find_launcher()}）")
    path = vrc_log.latest_log()
    me = vrc_log.last_login(vrc_log.read_lines(path)) if path else None
    print(f"最新のログ: {path}" + (f"（{me.name} {me.user_id}）" if me else ""))
    st = capture.Session().status()
    print(f"OBS: {'開いています' if st.obs_running else '閉じています'}"
          f"{'・つながります' if st.connected else ''}{'・録画中' if st.recording else ''}")
    return 0


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="AEGIS-Recorder", description="AEGIS 録画係（録画サーバーで動かす）")
    sub = p.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("prepare", help="招待を待って入室し、録画できる状態にする")
    who = pp.add_mutually_exclusive_group(required=True)
    who.add_argument("--inviter", help="招待を送ってくれる人の VRChat の表示名")
    who.add_argument("--self-instance", action="store_true", help="招待なしで自分だけのインスタンスへ入る（試験用）")
    pp.add_argument("--record", type=float, metavar="秒", help="準備のあと、この秒数だけ録画して片付けまで行う")
    for name, text in (("start", "録画を始める"), ("stop", "録画を止める"), ("finish", "片付けて VRChat を終了する"),
                       ("status", "様子を見る"), ("serve", "録画係を動かし続ける（中継から指示を受ける）")):
        sub.add_parser(name, help=text)
    au = sub.add_parser("autostart", help="Windows のログイン時に録画係を自動で動かす（登録・解除・様子）")
    au.add_argument("action", choices=("install", "remove", "status", "run"),
                    help="install=登録していま動かす / remove=解除 / status=様子 / run=見張り役（タスクが動かす）")
    gl = sub.add_parser("google-login", help="録画を上げる Google Drive にサインインする（最初に 1 度）")
    gl.add_argument("client_json", nargs="?", help="デスクトップ アプリ用 OAuth クライアントの JSON（省くと同梱のもの）")
    sub.add_parser("app", help="設定画面を開く")
    ad = sub.add_parser("admin", help="運営者の道具: 利用コード・録画係の合言葉を配る")
    ad.add_argument("action", choices=("init", "add-user", "add-recorder", "list", "remove"))
    ad.add_argument("name", nargs="?", default="", help="add-user / add-recorder: 名前、remove: uid")
    ad.add_argument("--code", help="add-user / add-recorder: このコードで作る（今のコードを引き継ぐとき）")
    p.add_argument("-v", "--verbose", action="store_true", help="記録（ログ）も表示する")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    if args.cmd == "app":
        from . import app
        return app.main()
    if args.cmd == "serve":
        from . import service
        logging.getLogger().handlers.clear()  # 記録は service がファイルへ出す
        return service.serve(args.verbose)
    if args.cmd == "autostart":
        from . import autostart
        if args.action == "run":
            logging.getLogger().handlers.clear()  # 記録は autostart がファイルへ出す
        return autostart.main(args.action)
    if args.cmd == "admin":
        from . import admin
        if args.action in ("add-user", "add-recorder", "remove") and not args.name:
            p.error(f"admin {args.action} には名前（remove は uid）が要ります")
        args.uid = args.name
        return admin.main(args)
    if args.cmd == "google-login":
        from . import service
        return service.google_login(args.client_json)
    if args.cmd == "prepare":
        return _prepare(args)
    if args.cmd == "status":
        return _status()
    recorder.ensure_ffmpeg()
    try:
        if args.cmd == "start":
            _print_report(capture.Session().start())
        elif args.cmd == "stop":
            print(f"録画を止めました: {capture.Session().stop()}")
        elif args.cmd == "finish":
            _print_report(recorder.Recorder(watchdog=False).finish())
    except Exception as e:  # noqa: BLE001
        print(f"できませんでした: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
