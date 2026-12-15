"""main へのマージから自動で版を上げてリリースする（ADR 0208）。.github/workflows/auto-release.yml から使う。

  decide <pr.json> <files.txt> <版> <版を変えたPRか(true/false)> <今の版のタグがあるか(true/false)>
      リリースするか・上げる幅・新しい版・PR 本文の「更新の案内」を GITHUB_OUTPUT の形（key=value）で出す。
  bump <ファイル> <新しい版>   __version__ を書き換える
  notes <候補...>             最初に使える候補を、更新の案内として整えて出す
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# 配布版に入る場所（packaging/aegis.spec）。ここが変わった PR だけ版を上げる
SHIPPED = ("apps/studio/", "obs/", "vrchat/")
# 録画係（ADR 0242）は別の配布物で、版も別（release-recorder）。録画係だけの変更では利用者の AEGIS を出し直さない
NOT_SHIPPED = ("apps/studio/tests/", "apps/studio/aegis/recorder/", "apps/studio/aegis/assets/recorder/",
               "apps/studio/run_recorder.py", "apps/studio/packaging/recorder.spec",
               "apps/studio/packaging/installer-recorder.iss")
NOT_SHIPPED_SUFFIX = (".md",)

LEVELS = ("major", "minor", "patch")
SKIP_LABEL = "release:skip"
VERSION_RE = re.compile(r'__version__ = "(\d+)\.(\d+)\.(\d+)"')
NOTES_HEADING = re.compile(r"^#{2,3}\s*更新の案内\s*$")
CONVENTIONAL = re.compile(r"^[a-z]+(\([^)]*\))?!?:\s*")
MAX_NOTES = 120


def shipped(path: str) -> bool:
    return (path.startswith(SHIPPED) and not path.startswith(NOT_SHIPPED)
            and not path.endswith(NOT_SHIPPED_SUFFIX))


def bump(version: str, level: str) -> str:
    major, minor, patch = (int(x) for x in version.split("."))
    if level == "major":
        return f"{major + 1}.0.0"
    if level == "minor":
        return f"{major}.{minor + 1}.0"
    return f"{major}.{minor}.{patch + 1}"


def notes_from_body(body: str | None) -> str:
    """PR 本文の「## 更新の案内」の下の最初の段落。コメントと空行は飛ばす。"""
    lines = re.sub(r"<!--.*?-->", "", body or "", flags=re.S).splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
        if NOTES_HEADING.match(line.strip()):
            inside = True
            continue
        if not inside:
            continue
        if line.startswith("#"):
            break
        text = line.strip().lstrip("-*").strip()
        if text:
            out.append(text)
        elif out:
            break
    return " ".join(out)


def clean(text: str | None) -> str:
    """1 行にし、conventional commits の頭（feat(x): など）と末尾の (#12) を取り、長すぎれば切る。"""
    t = " ".join((text or "").split())
    t = CONVENTIONAL.sub("", t)
    t = re.sub(r"\s*\(#\d+\)$", "", t).strip()
    if len(t) > MAX_NOTES:
        t = t[: MAX_NOTES - 1] + "…"
    return t


def pick_notes(candidates: list[str]) -> str:
    for c in candidates:
        t = clean(c)
        if t and t.lower() not in ("none", "null", "なし"):
            return t
    return ""


def decide(pr: dict, files: list[str], version: str, version_changed: bool, tag_exists: bool) -> dict:
    labels = {lab["name"] for lab in pr.get("labels", [])}
    forced = [lv for lv in LEVELS if f"release:{lv}" in labels]
    level = forced[0] if forced else "patch"
    out = {"release": "false", "level": level, "version": version, "bump": "false",
           "notes": notes_from_body(pr.get("body")), "reason": ""}
    if SKIP_LABEL in labels:
        out["reason"] = f"ラベル {SKIP_LABEL} が付いているので出しません"
    elif version_changed:
        out["reason"] = "PR の中で __version__ を変えているので、版上げのリリース（release の push）に任せます"
    elif not forced and not any(shipped(f) for f in files):
        out["reason"] = "配布版に入る場所が変わっていない（CI・ドキュメント・テストだけ）ので出しません"
    elif not tag_exists:
        # 前の自動リリースがビルドで落ちたなどで、今の版がまだ出ていない。上げずにその版で出す
        out.update(release="true", reason=f"v{version} がまだ出ていないので、版は上げずに出します")
    else:
        new = bump(version, level)
        out.update(release="true", bump="true", version=new, reason=f"{version} → {new}（{level}）")
    return out


def main(argv: list[str]) -> int:
    cmd, args = argv[0], argv[1:]
    if cmd == "decide":
        pr = json.loads(Path(args[0]).read_text(encoding="utf-8"))
        files = [f for f in Path(args[1]).read_text(encoding="utf-8").splitlines() if f.strip()]
        out = decide(pr, files, args[2], args[3] == "true", args[4] == "true")
        for k, v in out.items():
            print(f"{k}={' '.join(v.split())}")
    elif cmd == "bump":
        path, new = Path(args[0]), args[1]
        text = path.read_text(encoding="utf-8")
        text, n = VERSION_RE.subn(f'__version__ = "{new}"', text)
        if n != 1:
            print("__version__ が見つかりません", file=sys.stderr)
            return 1
        path.write_text(text, encoding="utf-8")
    elif cmd == "notes":
        print(pick_notes(args))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
