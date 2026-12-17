"""録画サーバーへの中継（Firebase Realtime Database）の決まりを作る（ADR 0243）。

    python build_rules.py            # database.rules.json を書き直す
    python build_rules.py --check    # 書き直しが要らないか確かめる（CI）

中継にはサーバーのプログラムが無いので、ここが唯一の守り。考え方:
- 名乗りは Firebase Authentication（利用コード・合言葉でサインイン）。アカウントを作るだけなら誰でもできるので、
  使ってよい人は members/<uid>（利用者）と recorder_accounts/<uid>（録画係）に運営者が書いた人だけ。
  運営者は admins/<uid> に居る人（Firebase のコンソールで 1 度だけ手で書く）。
- 録画係を取る（recorders/<台>/session）のは、撮影を作るのと同じ 1 回の書き込みでだけできる。空いていて、
  動いている台だけ。取り合いになっても、データベースが 1 つずつ順に決まりを当てるので、先に書いた人だけが通る。
- 撮影の中身は、録画係だけが書く（状態・進み具合・録画）。利用者が書けるのは「見ている印」と、録画係が
  止まっているときの「撮影終了」だけ。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

OUT = Path(__file__).with_name("database.rules.json")

# aegis/remote/relay.py の OFFLINE_AFTER_MS・KEEP_MS と同じ値にする
OFFLINE_AFTER_MS = 45_000
KEEP_MS = 3 * 24 * 3600 * 1000

SID = r"/^s_[0-9a-f]{24}$/"
STATES = r"/^(preparing|ready|recording|finished|failed)$/"
ACTIVE = "(data.val() === 'preparing' || data.val() === 'ready' || data.val() === 'recording')"

SIGNED = "auth != null"
ADMIN = "root.child('admins').child(auth.uid).exists()"
MEMBER = "root.child('members').child(auth.uid).exists()"
RECORDER = "root.child('recorder_accounts').child(auth.uid).exists()"


def alive(rec: str) -> str:
    """rec（recorders/<台> を指す式）が、動いている（seen が新しい）か。"""
    return f"({rec}.child('seen').isNumber() && {rec}.child('seen').val() > now - {OFFLINE_AFTER_MS})"


def session_at(sid_expr: str, base: str = "root") -> str:
    return f"{base}.child('sessions').child({sid_expr})"


def string(max_len: int, min_len: int = 0) -> dict:
    return {".validate": f"newData.isString() && newData.val().length >= {min_len} && newData.val().length <= {max_len}"}


def same_or_new(extra: str) -> dict:
    """作ったあと変えられない値。"""
    return {".validate": f"{extra} && (!data.exists() || data.val() === newData.val())"}


NO_OTHER = {"$other": {".validate": False}}


def roster() -> dict:
    """members / recorder_accounts: 運営者だけが書く。本人は自分の行だけ読める。"""
    return {
        ".read": f"{SIGNED} && {ADMIN}",
        "$uid": {
            ".read": f"{SIGNED} && auth.uid === $uid",
            ".write": f"{SIGNED} && {ADMIN}",
            ".validate": "newData.hasChildren(['name'])",
            "name": string(64, 1),
            **NO_OTHER,
        },
    }


def rules() -> dict:
    new_root = "newData.parent().parent().parent()"  # recorders/$rid/session・commands/$rid/$cid から見た、書いたあとの根
    me_rec = f"{SIGNED} && auth.uid === $rid && {RECORDER}"
    # sessions/$sid の下から見た、その撮影の録画係・持ち主
    s_rec = "root.child('sessions').child($sid).child('recorder').val()"
    s_owner = "root.child('sessions').child($sid).child('owner').val()"
    by_rec = f"{SIGNED} && auth.uid === {s_rec} && {RECORDER}"
    by_owner = f"{SIGNED} && auth.uid === {s_owner}"
    s_rec_node = "root.child('recorders').child(" + s_rec + ")"
    rec_down = "!" + alive(s_rec_node)
    owner_finish = f"{by_owner} && {rec_down}"
    claimed = session_at("newData.val()", new_root)
    cmd_session = session_at("newData.child('session_id').val()", new_root)
    return {"rules": {
        ".read": False,
        ".write": False,
        "admins": {".read": False, ".write": False},
        "members": roster(),
        "recorder_accounts": roster(),
        "recorders": {
            ".read": f"{SIGNED} && ({MEMBER} || {RECORDER})",
            "$rid": {
                "seen": {".write": me_rec, ".validate": "newData.isNumber() && newData.val() <= now"},
                "session": {
                    ".write": " || ".join([
                        f"({me_rec})",
                        # 利用者が撮影を作るときに、空いていて動いている台を取る
                        f"({SIGNED} && {MEMBER} && !data.exists() && newData.exists()"
                        f" && {claimed}.child('owner').val() === auth.uid && {claimed}.child('recorder').val() === $rid"
                        f" && {alive('data.parent()')})",
                        # 録画係が止まっているあいだに、持ち主が撮影を終えて台を空ける
                        f"({SIGNED} && data.exists() && !newData.exists()"
                        f" && root.child('sessions').child(data.val()).child('owner').val() === auth.uid"
                        f" && !{alive('data.parent()')})",
                    ]),
                    ".validate": f"newData.isString() && newData.val().matches({SID})",
                },
                **NO_OTHER,
            },
        },
        "users": {
            "$uid": {
                ".read": f"{SIGNED} && auth.uid === $uid",
                "active": {
                    ".write": f"{SIGNED} && auth.uid === $uid && {MEMBER}",
                    ".validate": f"newData.isString() && newData.val().matches({SID})",
                },
                **NO_OTHER,
            },
        },
        "sessions": {
            ".read": f"{SIGNED} && {RECORDER}",  # 録画係は古い撮影を探して片付ける
            ".indexOn": ["updated"],
            "$sid": {
                ".read": f"{SIGNED} && (data.child('owner').val() === auth.uid || data.child('recorder').val() === auth.uid)",
                ".write": " || ".join([
                    # 利用者が作る（中身は準備中から。進み具合と録画は録画係が書く）
                    f"({SIGNED} && {MEMBER} && !data.exists() && newData.child('owner').val() === auth.uid"
                    f" && newData.child('state').val() === 'preparing'"
                    f" && !newData.child('lines').exists() && !newData.child('recordings').exists() && !newData.child('ended').exists()"
                    f" && root.child('recorder_accounts').child(newData.child('recorder').val()).exists())",
                    # 録画係が、3 日より前に動きの止まった撮影を消す
                    f"({SIGNED} && {RECORDER} && data.exists() && !newData.exists() && data.child('updated').val() < now - {KEEP_MS})",
                ]),
                ".validate": f"newData.hasChildren(['owner', 'recorder', 'vrchat_name', 'state', 'rev', 'created', 'updated']) && $sid.matches({SID})",
                "owner": same_or_new("newData.isString()"),
                "recorder": same_or_new("newData.isString()"),
                "vrchat_name": same_or_new("newData.isString() && newData.val().length >= 1 && newData.val().length <= 64"),
                "created": same_or_new("newData.isNumber() && newData.val() <= now"),
                "state": {
                    ".write": f"({by_rec}) || ({owner_finish} && newData.val() === 'finished' && {ACTIVE})",
                    ".validate": f"newData.isString() && newData.val().matches({STATES})",
                },
                "ended": {".write": f"({by_rec}) || ({owner_finish})", ".validate": "newData.isNumber() && newData.val() <= now"},
                "updated": {".write": f"({by_rec}) || ({by_owner})", ".validate": "newData.isNumber() && newData.val() <= now"},
                "rev": {".write": f"({by_rec}) || ({owner_finish})",
                        ".validate": "newData.isNumber() && (!data.exists() || newData.val() > data.val())"},
                "client_seen": {".write": by_owner, ".validate": "newData.isNumber() && newData.val() <= now"},
                "error": {".write": by_rec, **string(500)},
                "lines": {
                    "$lid": {
                        ".write": by_rec,
                        ".validate": "newData.hasChildren(['level', 'text'])",
                        "level": {".validate": "newData.isString() && newData.val().matches(/^(ok|warn|ng|info)$/)"},
                        "text": string(300),
                        **NO_OTHER,
                    },
                },
                "recordings": {
                    "$rec": {
                        ".write": by_rec,
                        ".validate": "newData.hasChildren(['name', 'size', 'uploaded', 'ready'])",
                        "name": string(120, 1),
                        "size": {".validate": f"newData.isNumber() && newData.val() > 0 && newData.val() <= {40 * 1024 ** 3}"},
                        "uploaded": {".validate": "newData.isNumber() && newData.val() >= 0"},
                        "ready": {".validate": "newData.isBoolean()"},
                        "file_id": {".validate": "newData.isString() && newData.val().matches(/^[A-Za-z0-9_-]{0,128}$/)"},
                        **NO_OTHER,
                    },
                },
                **NO_OTHER,
            },
        },
        "commands": {
            "$rid": {
                ".read": me_rec,
                ".write": f"{SIGNED} && auth.uid === $rid && !newData.exists()",  # 録画係が受け取った指示を消す
                "$cid": {
                    ".write": f"{SIGNED} && {MEMBER} && !data.exists() && newData.exists()"
                              f" && {cmd_session}.child('owner').val() === auth.uid && {cmd_session}.child('recorder').val() === $rid",
                    ".validate": "newData.hasChildren(['session_id', 'command', 'at']) && $cid.matches(/^c[0-9]{13}[0-9a-f]{8}$/)",
                    "session_id": {".validate": f"newData.isString() && newData.val().matches({SID})"},
                    "command": {".validate": "newData.isString() && newData.val().matches(/^(prepare|start|stop|finish)$/)"},
                    # avatars: 録画アカウントから見たほかの人のアバターを非表示にする（"hide" のときだけ送る。ADR 0249）
                    "args": {"inviter": string(64, 1),
                             "avatars": {".validate": "newData.isString() && newData.val() === 'hide'"}, **NO_OTHER},
                    "at": {".validate": "newData.isNumber() && newData.val() <= now"},
                    **NO_OTHER,
                },
            },
        },
    }}


def render() -> str:
    return json.dumps(rules(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    text = render()
    if "--check" in sys.argv:
        if not OUT.exists() or OUT.read_text(encoding="utf-8") != text:
            sys.exit("database.rules.json が build_rules.py と合っていません。python build_rules.py で書き直してください。")
        print("ok")
    else:
        OUT.write_text(text, encoding="utf-8")
        print(f"wrote {OUT}")
