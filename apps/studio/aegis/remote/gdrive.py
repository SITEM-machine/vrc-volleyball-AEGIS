"""録画を Google Drive から受け取る（利用者の AEGIS の側、ADR 0228）。追加のライブラリは使わない。

録画係（aegis/recorder/drive.py）が録画を Drive へ上げて「リンクを知っている人が見られる」にし、
ファイルの id を中継ごしに頼んだ本人へ渡す。利用者の AEGIS は、その id からサインインなしで受け取る
（途中で切れたら続きから）。Drive へ上げる・サインインする部品は録画係の配布物にだけ入る（ADR 0242）。
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

from .. import __version__

log = logging.getLogger(__name__)

DOWNLOAD_URL = "https://drive.usercontent.google.com/download?id={id}&export=download&confirm=t"
VIEW_URL = "https://drive.google.com/file/d/{id}/view"
DOWNLOAD_CHUNK = 1024 * 1024
DOWNLOAD_TRIES = 8


class DriveError(Exception):
    """Google Drive とやり取りできなかった。文面はそのまま人に見せる。"""

    def __init__(self, message: str, status: int = 0, reason: str = ""):
        super().__init__(message)
        self.status = status
        self.reason = reason


def _open(req, timeout, opener=None):
    return (opener or urllib.request.urlopen)(req, timeout=timeout)


def _error(e: urllib.error.HTTPError, what: str) -> DriveError:
    reason, detail = "", ""
    try:
        d = json.loads(e.read(64 * 1024).decode("utf-8"))
        err = d.get("error") if isinstance(d, dict) else None
        if isinstance(err, dict):
            detail = str(err.get("message") or "")
            errors = err.get("errors") or [{}]
            reason = str(errors[0].get("reason") or err.get("status") or "")
        elif isinstance(err, str):  # トークンの窓口はこの形
            reason, detail = err, str(d.get("error_description") or "")
    except (ValueError, OSError, AttributeError, IndexError):
        pass
    if reason == "storageQuotaExceeded":
        msg = "Google Drive がいっぱいで、録画を上げられませんでした。古い録画が消えるまで待ってください。"
    elif reason == "invalid_grant":
        msg = "Google へのサインインが切れています。録画サーバーの録画係の設定画面で、もう一度「Google でサインイン」を押してください。"
    else:
        msg = f"Google Drive に{what}できませんでした（{e.code} {detail or reason}）。"
    return DriveError(msg, status=e.code, reason=reason)


def _total_size(res, have: int) -> int | None:
    """返事から、ファイル全体の大きさを読む。続きの返事なら Content-Range、頭からなら Content-Length。"""
    rng = res.headers.get("Content-Range") or ""
    if "/" in rng and rng.rsplit("/", 1)[1].isdigit():
        return int(rng.rsplit("/", 1)[1])
    length = res.headers.get("Content-Length") or ""
    if getattr(res, "status", 200) == 200 and str(length).isdigit():
        return int(length)
    return None


def download(file_id: str, size: int, dest: Path, progress=None, sleep=time.sleep, opener=None) -> Path:
    """Drive の録画を dest へ受け取る。途中で切れたら、受け取れた所の続きから取り直す。

    書きかけは dest に「.part」を付けた名前で持ち、全部そろってから dest にする。
    """
    if not file_id:
        raise DriveError("録画の場所がまだ届いていません。")
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    url = DOWNLOAD_URL.format(id=quote(file_id))
    by_hand = f"ブラウザで {VIEW_URL.format(id=quote(file_id))} を開くと、手で保存できます。"
    # 全体の大きさは、Drive が返す値を正とする。中継から聞いた size は目安で、録画係が録画を止めた直後に
    # 測るため、実際のファイルと違うことがある（合わないと決めつけて受け取り直すと、終わらなくなる）
    total: int | None = None
    failures = 0
    while True:
        have = part.stat().st_size if part.exists() else 0
        if total is not None and have == total:
            break
        if total is not None and have > total:
            part.unlink()
            have = 0
        try:
            headers = {"User-Agent": f"AEGIS/{__version__}"}
            if have:
                headers["Range"] = f"bytes={have}-"
            with _open(urllib.request.Request(url, headers=headers), 60, opener) as res:
                if (res.headers.get("Content-Type") or "").lower().startswith("text/html"):
                    # 録画ではなく案内のページが返った（共有が外れた・Google 側の制限 など）
                    raise DriveError("Google Drive が録画を渡してくれませんでした。" + by_hand, status=403)
                if have and getattr(res, "status", 206) != 206:
                    have = 0  # 続きを返してくれなかったので、頭から受け取り直す
                total = _total_size(res, have) or total
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        data = res.read(DOWNLOAD_CHUNK)
                        if not data:
                            break
                        f.write(data)
                        have += len(data)
                        if progress:
                            progress(have, total or size)
            if total is None and have >= size:  # 大きさを教えてくれなかった。聞いていた分は届いたので、これで全部とする
                total = have
            failures = 0
        except DriveError:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 416 and have:
                if total is None:  # 「その先は無い」と言われた。大きさを聞けていないので、手元の分で全部とする
                    total = have
                    continue
                # 手元の書きかけが、Drive のファイルより長い。頭から受け取り直す
                part.unlink()
                failures += 1
                if failures >= DOWNLOAD_TRIES:
                    raise DriveError("録画を受け取れませんでした（416）。" + by_hand, status=416) from e
                continue
            if e.code in (403, 404):
                raise DriveError("録画はもう残っていないか、受け取れなくなっています（保存は 3 日間です）。" + by_hand,
                                 status=e.code) from e
            failures += 1
            if failures >= DOWNLOAD_TRIES:
                raise DriveError(f"録画を受け取れませんでした（{e.code}）。" + by_hand, status=e.code) from e
            sleep(min(30.0, 2.0 * failures))
        except OSError as e:
            failures += 1
            if failures >= DOWNLOAD_TRIES:
                raise DriveError(f"録画を受け取れませんでした（{e}）。あとでもう一度試してください。") from e
            log.warning("録画の受け取りが途中で切れました。続きから取り直します: %s", e)
            sleep(min(30.0, 2.0 * failures))
    part.replace(dest)
    return dest
