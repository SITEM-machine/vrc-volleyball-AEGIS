"""問い合わせ（ADR 0204）。

アプリの「問い合わせ」画面で書いた内容を、リポジトリの GitHub Issue にする。

- 送り先は中継（services/inquiry-relay、Cloudflare Worker）。GitHub のトークンは中継だけが持ち、
  アプリには埋め込まない。中継の URL は INQUIRY_URL（AEGIS_INQUIRY_URL で差し替えられる）。
- 中継がまだ無い・届かないときは、GitHub の「Issue を書く」画面を中身を入れた状態でブラウザで開く
  （GitHub のアカウントが要る）。
- 送るのは人が書いた文面と、版・OS だけ。試合の映像や解析結果は送らない（ADR 0009）。
  動作の記録（ログ）は人が選んだときだけ、末尾を少しだけ、ユーザー名を伏せて添える。

Issue は公開されるので、画面でも「名前や連絡先を書かない」ことを案内する。
画面（Qt）には依存しない。
"""
from __future__ import annotations

import json
import logging
import os
import platform
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlencode, urlparse

from . import __version__

log = logging.getLogger(__name__)

REPO = "SITEM-machine/vrc-volleyball-AEGIS"
# 中継（services/inquiry-relay）の URL。空にするとブラウザで GitHub を開く
INQUIRY_URL = "https://aegis-inquiry-relay.vrc-volleyball-aegis.workers.dev/inquiry"
TIMEOUT = 15  # 秒

# 種類: (キー, 画面の名前, Issue のラベル)
CATEGORIES: list[tuple[str, str, str]] = [
    ("bug", "不具合の報告", "bug"),
    ("request", "要望・改善の提案", "enhancement"),
    ("question", "使い方の質問", "question"),
    ("other", "その他", "inquiry:other"),
]
CATEGORY_NAMES = {k: name for k, name, _ in CATEGORIES}
CATEGORY_LABELS = {k: lb for k, _, lb in CATEGORIES}

TITLE_MAX = 80
BODY_MIN = 10
BODY_MAX = 4000
LOG_LINES = 80
LOG_MAX = 6000
# ブラウザで開く URL が長すぎると GitHub が受け付けないので、本文を縮める目安
BROWSER_URL_MAX = 7000


class InquiryError(Exception):
    """送れなかった。文面はそのまま人に見せる。"""


@dataclass(frozen=True)
class Inquiry:
    category: str
    title: str
    body: str
    log_tail: str = ""


@dataclass(frozen=True)
class Sent:
    number: int
    url: str


def inquiry_url() -> str:
    return os.environ.get("AEGIS_INQUIRY_URL", INQUIRY_URL).strip()


def relay_enabled() -> bool:
    return bool(inquiry_url())


def body_length(body: str) -> int:
    """内容の文字数。前後の空白・改行は数えない。送るときの確かめ（validate）と画面の表示で同じ数え方にする。"""
    return len(body.strip())


def body_count_text(body: str) -> tuple[str, bool]:
    """画面に出す文字数（「123 / 4000」）と、上限を超えているかどうか。"""
    n = body_length(body)
    return f"{n} / {BODY_MAX}", n > BODY_MAX


def validate(q: Inquiry) -> list[str]:
    """足りないところを人向けの文で返す。空なら送れる。"""
    errs = []
    if q.category not in CATEGORY_NAMES:
        errs.append("種類を選んでください。")
    t = q.title.strip()
    if not t:
        errs.append("件名を書いてください。")
    elif len(t) > TITLE_MAX:
        errs.append(f"件名は {TITLE_MAX} 文字までにしてください（今 {len(t)} 文字）。")
    n = body_length(q.body)
    if n < BODY_MIN:
        errs.append(f"内容をもう少し詳しく書いてください（{BODY_MIN} 文字以上）。")
    elif n > BODY_MAX:
        errs.append(f"内容は {BODY_MAX} 文字までにしてください（今 {n} 文字）。")
    return errs


def environment() -> dict[str, str]:
    """Issue に添える動作環境。人を特定できるものは入れない。"""
    return {
        "app_version": __version__,
        "os": f"{platform.system()} {platform.release()} ({platform.version()})".strip(),
        "python": platform.python_version(),
    }


_HOME_PATTERNS = [
    # C:\Users\名前\... / C:/Users/名前/...
    (re.compile(r"(?i)([a-z]:[\\/]+users[\\/]+)[^\\/\r\n:*?\"<>|]+"), r"\1<user>"),
    # /home/名前/... /Users/名前/...
    (re.compile(r"(/(?:home|Users)/)[^/\s]+"), r"\1<user>"),
]


def mask_personal(text: str) -> str:
    """ログに出るユーザー名（ホームのフォルダ名）を伏せる。"""
    for pat, rep in _HOME_PATTERNS:
        text = pat.sub(rep, text)
    for name in {os.environ.get("USERNAME", ""), os.environ.get("USER", "")}:
        if len(name) >= 3:
            text = re.sub(re.escape(name), "<user>", text, flags=re.IGNORECASE)
    return text


def read_log_tail(path: Path, lines: int = LOG_LINES, limit: int = LOG_MAX) -> str:
    """ログの末尾 lines 行（最大 limit 文字）を、ユーザー名を伏せて返す。読めなければ空。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 256 * 1024))
            data = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    tail = "\n".join(data.splitlines()[-lines:])
    tail = mask_personal(tail)
    return tail[-limit:]


def payload(q: Inquiry) -> dict:
    """中継へ送る JSON。Issue の組み立ては中継がする。"""
    d = {
        "category": q.category,
        "title": q.title.strip(),
        "body": q.body.strip(),
        **environment(),
    }
    if q.log_tail:
        d["log"] = q.log_tail
    return d


def _allowed(url: str) -> bool:
    u = urlparse(url)
    return u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))


def send(q: Inquiry, url: str | None = None) -> Sent:
    """中継へ送り、できた Issue の番号と URL を返す。送れなければ InquiryError。"""
    errs = validate(q)
    if errs:
        raise InquiryError("\n".join(errs))
    url = url or inquiry_url()
    if not url:
        raise InquiryError("送り先が設定されていません。")
    if not _allowed(url):
        raise InquiryError(f"送り先が安全ではありません: {url}")
    data = json.dumps(payload(q), ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": f"AEGIS/{__version__}",
    })
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
            body = res.read(64 * 1024)
    except urllib.error.HTTPError as e:
        msg = _error_message(e)
        raise InquiryError(msg) from e
    except Exception as e:  # noqa: BLE001 ネットが無い・相手が答えない など
        raise InquiryError(f"問い合わせを送れませんでした（{e}）") from e
    try:
        d = json.loads(body.decode("utf-8"))
        sent = Sent(number=int(d["number"]), url=str(d["url"]))
    except (ValueError, KeyError, TypeError) as e:
        raise InquiryError("送れたかどうか確かめられませんでした。少し待ってから GitHub で確かめてください。") from e
    log.info("問い合わせを送りました: #%d", sent.number)
    return sent


def _error_message(e: "urllib.error.HTTPError") -> str:
    if e.code == 429:
        return "短い間に何度も送られたため、受け付けを止めています。しばらく待ってから送ってください。"
    try:
        detail = json.loads(e.read(8 * 1024).decode("utf-8")).get("error", "")
    except Exception:  # noqa: BLE001
        detail = ""
    return f"問い合わせを送れませんでした（{e.code}{'：' + detail if detail else ''}）"


def issue_body(q: Inquiry, env: dict[str, str] | None = None) -> str:
    """Issue の本文。中継と同じ形（services/inquiry-relay/src/issue.js）にそろえる。"""
    env = env or environment()
    parts = [
        "<!-- aegis-inquiry -->",
        f"**種類**: {CATEGORY_NAMES.get(q.category, q.category)}",
        "",
        "### 内容",
        "",
        q.body.strip(),
        "",
        "### 動作環境",
        "",
        f"- AEGIS: {env.get('app_version', '')}",
        f"- OS: {env.get('os', '')}",
    ]
    if q.log_tail:
        parts += ["", "<details><summary>動作の記録（末尾）</summary>", "", "```text", q.log_tail, "```", "",
                  "</details>"]
    return "\n".join(parts) + "\n"


def browser_url(q: Inquiry) -> str:
    """GitHub の「Issue を書く」画面を、中身を入れた状態で開く URL。

    GitHub はリポジトリの権限が無い人のラベル指定を無視するので、ラベルは付けない（付くかは管理者次第）。
    URL が長すぎるときは、ログ→本文の順に縮める。
    """
    def build(qq: Inquiry) -> str:
        title = f"[{CATEGORY_NAMES.get(qq.category, '問い合わせ')}] {qq.title.strip()}"
        return f"https://github.com/{REPO}/issues/new?" + urlencode({"title": title, "body": issue_body(qq)})

    url = build(q)
    if len(url) > BROWSER_URL_MAX and q.log_tail:
        q = Inquiry(q.category, q.title, q.body, "")
        url = build(q)
    body = q.body
    while len(url) > BROWSER_URL_MAX and len(body) > 200:
        body = body[: int(len(body) * 0.8)]
        url = build(Inquiry(q.category, q.title, body + "\n\n（長いため途中までです）", ""))
    return url
