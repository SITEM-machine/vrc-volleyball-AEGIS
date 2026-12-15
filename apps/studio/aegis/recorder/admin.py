"""運営者の道具: 利用コードと録画係の合言葉を配る・止める（ADR 0243）。

中継（Firebase）にはサーバーのプログラムが無いので、使ってよい人の名簿（members・recorder_accounts）を
運営者が自分のアカウントで書く。運営者のアカウントは `admin init` で 1 度だけ作り、Firebase のコンソールで
admins/<uid> に true を書く（データベースの決まりは、コンソールからの書き込みには当たらない）。

  python -m aegis.recorder admin init                    運営者のアカウントを作る（最初に 1 度）
  python -m aegis.recorder admin add-user 名前 [--code C]     利用コードを作る（--code で今のコードを引き継ぐ）
  python -m aegis.recorder admin add-recorder 名前 [--code C] 録画係の合言葉を作る（1 台に 1 つ）
  python -m aegis.recorder admin list                    名簿を見る
  python -m aegis.recorder admin remove <uid>            名簿から外す（そのコードは使えなくなる）

運営者のコードは、環境変数 AEGIS_FIREBASE_ADMIN_CODE か、打ち込んで渡す（画面には出さない）。
"""
from __future__ import annotations

import getpass
import os

from ..remote import firebase

ADMIN_ENV = "AEGIS_FIREBASE_ADMIN_CODE"
ROSTERS = {"user": "members", "recorder": "recorder_accounts"}


class AdminError(Exception):
    pass


def _config(config: firebase.Config | None) -> firebase.Config:
    config = config or firebase.Config.load()
    if not config.ready:
        raise AdminError("Firebase の設定（API キーとデータベースの URL）がありません。"
                         f"環境変数 {firebase.ENV_API_KEY} と {firebase.ENV_DATABASE_URL} に入れてください。")
    return config


def init(config: firebase.Config | None = None, opener=None, code: str | None = None) -> tuple[str, str]:
    """運営者のアカウントを作る。(コード, uid) を返す。"""
    code = code or firebase.new_code()
    auth = firebase.Auth(_config(config), code, opener)
    auth.sign_up()
    return code, auth.uid


def _admin_db(config, opener, admin_code: str | None) -> firebase.Db:
    config = _config(config)
    admin_code = admin_code or os.environ.get(ADMIN_ENV) or getpass.getpass("運営者のコード: ")
    auth = firebase.Auth(config, admin_code, opener)
    auth.sign_in()
    return firebase.Db(config, auth, opener)


def add(kind: str, name: str, code: str | None = None, *, config=None, opener=None, admin_code: str | None = None
        ) -> tuple[str, str]:
    """利用者（kind="user"）か録画係（"recorder"）を名簿に足す。(コード, uid) を返す。"""
    name = " ".join(name.split())[:64]
    if not name:
        raise AdminError("名前を入れてください。")
    code = (code or firebase.new_code()).strip()
    if len(code) < 8:
        raise AdminError("コードは 8 文字以上にしてください。")
    db = _admin_db(config, opener, admin_code)
    acct = firebase.Auth(_config(config), code, opener)
    acct.sign_up()
    db.put(f"{ROSTERS[kind]}/{acct.uid}", {"name": name}, silent=True)
    return code, acct.uid


def listing(*, config=None, opener=None, admin_code: str | None = None) -> dict[str, dict]:
    db = _admin_db(config, opener, admin_code)
    return {kind: (db.get(path) or {}) for kind, path in ROSTERS.items()}


def remove(uid: str, *, config=None, opener=None, admin_code: str | None = None) -> None:
    db = _admin_db(config, opener, admin_code)
    db.patch("", {f"{path}/{uid}": None for path in ROSTERS.values()}, silent=True)


def main(args) -> int:
    try:
        if args.action == "init":
            code, uid = init()
            print(f"運営者のアカウントを作りました。\n  コード: {code}\n  uid:    {uid}\n"
                  "このコードは人に見せず、なくさないように控えてください。\n"
                  f"Firebase のコンソールの Realtime Database で、admins/{uid} に true を書くと使えるようになります。")
        elif args.action in ("add-user", "add-recorder"):
            kind = "user" if args.action == "add-user" else "recorder"
            code, uid = add(kind, args.name, args.code)
            what = "利用コード" if kind == "user" else "録画係の合言葉"
            print(f"{args.name} の{what}を作りました。\n  コード: {code}\n  uid:    {uid}")
        elif args.action == "list":
            for kind, rows in listing().items():
                print("利用者" if kind == "user" else "録画係")
                for uid, row in sorted(rows.items(), key=lambda kv: str(kv[1].get("name", ""))):
                    print(f"  {row.get('name', '')}\t{uid}")
        elif args.action == "remove":
            remove(args.uid)
            print(f"{args.uid} を名簿から外しました。")
    except (AdminError, firebase.FirebaseError) as e:
        print(f"できませんでした: {e}")
        return 1
    return 0
