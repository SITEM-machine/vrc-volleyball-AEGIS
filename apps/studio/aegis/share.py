"""解析・確認済みの試合を、ほかの人の AEGIS へそのまま渡す共有ファイル（.aegis）の書き出しと読み込み（ADR 0249）。

共有ファイルは 1 つの zip で、中身は試合フォルダの写し:

- aegis-share.json : 共有ファイルの印（形式の版・書き出した AEGIS の版・試合名・書き出した日時）
- match.json       : 試合区間・表示名・解析状態・カメラ配置（元の録画の場所は書かない）
- video.mp4        : 試合の録画（AEGIS に取り込んだ写し）。もう圧縮されているので無圧縮で入れる
- tracks.npz       : 選手とボールの位置（解析の結果）
- rallies.json     : ラリー・プレー・結末と、人の直し・確認OK（provisional）
- work/detections.npz : 検出の結果（あれば。受け取った側で「ラリーと得点の判定だけやり直す」ができる）

読み込むと新しい試合フォルダを作り、録画と結果を置いてから最後に match.json を書く。
途中で止まった・失敗したときはフォルダごと消すので、半端な試合は一覧に出ない。
"""
from __future__ import annotations

import dataclasses
import json
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

from . import __version__
from .project import (COPY_CHUNK, FREE_SPACE_MARGIN, VIDEO_NAME, CopyCancelled, Match, data_root,
                      safe_folder_name)

EXT = ".aegis"
MANIFEST = "aegis-share.json"
FORMAT = 1  # これより新しい形式の共有ファイルは読まない（新しい AEGIS への更新を案内する）
DETECTIONS = "work/detections.npz"
RESULT_FILES = ("tracks.npz", "rallies.json")


class ShareError(Exception):
    """共有ファイルとして読めない・書けない（理由は人に見せる文）。"""


def can_export(m: Match) -> str | None:
    """書き出せないときはその理由を返す。"""
    if m.analysis.status != "done":
        return "解析が終わってから書き出してください。"
    if not Path(m.video).is_file():
        return "この試合の動画が見つかりません。"
    if not m.tracks_path.is_file() or not m.rallies_path.is_file():
        return "解析の結果が見つかりません。"
    return None


def default_file_name(m: Match) -> str:
    return safe_folder_name(m.name) + EXT


def _members(m: Match) -> list[tuple[Path, str, int]]:
    """（試合フォルダ内の元, zip 内の名前, 圧縮のしかた）。録画は最後（大きいので進み具合の大半を占める）。"""
    out = [(m.folder / name, name, zipfile.ZIP_DEFLATED) for name in RESULT_FILES]
    det = m.work_dir / "detections.npz"
    if det.is_file():
        out.append((det, DETECTIONS, zipfile.ZIP_STORED))  # npz はもう圧縮されている
    out.append((Path(m.video), VIDEO_NAME, zipfile.ZIP_STORED))
    return out


def _match_json(m: Match) -> bytes:
    d = json.loads(m.json_path.read_text(encoding="utf-8"))
    d["video"] = VIDEO_NAME
    d["source_video"] = ""  # 書き出した人の PC の場所は渡さない
    return json.dumps(d, ensure_ascii=False, indent=2).encode("utf-8")


def export_match(m: Match, dst: Path, progress=None) -> None:
    """試合を共有ファイル dst に書き出す。progress(0..1) が False を返したら取りやめる。

    途中で終わったときに完全なファイルと見分けられるよう、.part に書いてから名前を変える。
    """
    why = can_export(m)
    if why:
        raise ShareError(why)
    dst = Path(dst)
    members = _members(m)
    total = sum(p.stat().st_size for p, _, _ in members) or 1
    free = shutil.disk_usage(dst.parent).free
    if total > free:
        raise ShareError(f"書き出し先の空き容量が足りません。あと {(total - free) / 1024**3:.1f} GB 空けてください。")
    manifest = {
        "app": "aegis",
        "format": FORMAT,
        "app_version": __version__,
        "name": m.name,
        "exported": datetime.now().isoformat(timespec="seconds"),
    }
    part = dst.with_name(dst.name + ".part")
    done = 0
    try:
        with zipfile.ZipFile(part, "w", allowZip64=True) as zf:
            zf.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False, indent=2))
            zf.writestr("match.json", _match_json(m), compress_type=zipfile.ZIP_DEFLATED)
            for src, name, how in members:
                info = zipfile.ZipInfo.from_file(src, name)
                info.compress_type = how
                with open(src, "rb") as fi, zf.open(info, "w", force_zip64=True) as fo:
                    while chunk := fi.read(COPY_CHUNK):
                        fo.write(chunk)
                        done += len(chunk)
                        if progress is not None and progress(done / total) is False:
                            raise CopyCancelled()
        part.replace(dst)
    finally:
        part.unlink(missing_ok=True)


def read_manifest(path: Path) -> dict:
    """共有ファイルの印を読む。共有ファイルでない・新しすぎるときは ShareError。"""
    try:
        with zipfile.ZipFile(path) as zf:
            return _check(zf)
    except (zipfile.BadZipFile, OSError) as e:
        raise ShareError("AEGIS の共有ファイルとして読めませんでした。") from e


def _check(zf: zipfile.ZipFile) -> dict:
    names = set(zf.namelist())
    if MANIFEST not in names:
        raise ShareError("AEGIS の共有ファイルではありません。")
    try:
        man = json.loads(zf.read(MANIFEST).decode("utf-8"))
    except ValueError as e:
        raise ShareError("共有ファイルの印が壊れています。") from e
    if not isinstance(man, dict) or man.get("app") != "aegis":
        raise ShareError("AEGIS の共有ファイルではありません。")
    if int(man.get("format", 0)) > FORMAT:
        raise ShareError(f"新しい AEGIS（v{man.get('app_version', '?')}）で書き出されたファイルです。"
                         "AEGIS を最新版にしてから読み込んでください。")
    missing = [n for n in ("match.json", VIDEO_NAME, *RESULT_FILES) if n not in names]
    if missing:
        raise ShareError("共有ファイルの中身が足りません（" + "・".join(missing) + "）。")
    return man


def _new_folder(name: str) -> Path:
    root = data_root()
    base = safe_folder_name(name)
    folder = root / base
    i = 2
    while folder.exists():
        folder = root / f"{base} ({i})"
        i += 1
    return folder


def import_match(path: Path, progress=None) -> Match:
    """共有ファイルを読み込んで新しい試合にする。progress(0..1) が False を返したら取りやめる。

    同じ名前の試合があるときは「名前 (2)」のように付け分ける。元の試合と同じ解析・確認の状態で開ける。
    """
    path = Path(path)
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise ShareError("AEGIS の共有ファイルとして読めませんでした。") from e
    with zf:
        man = _check(zf)
        meta = json.loads(zf.read("match.json").decode("utf-8"))
        infos = [i for i in zf.infolist() if i.filename in (VIDEO_NAME, DETECTIONS, *RESULT_FILES)]
        total = sum(i.file_size for i in infos) or 1
        free = shutil.disk_usage(data_root()).free
        if total + FREE_SPACE_MARGIN > free:
            need = (total + FREE_SPACE_MARGIN - free) / 1024**3
            raise ShareError(f"空き容量が足りません。あと {need:.1f} GB 空けてください。")
        folder = _new_folder(str(meta.get("name") or man.get("name") or path.stem))
        folder.mkdir(parents=True)
        done = 0
        try:
            for info in infos:
                dst = folder / info.filename
                dst.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as fi, open(dst, "wb") as fo:
                    while chunk := fi.read(COPY_CHUNK):
                        fo.write(chunk)
                        done += len(chunk)
                        if progress is not None and progress(done / total) is False:
                            raise CopyCancelled()
            # 印は最後に書く（ここまで来なかったフォルダは一覧に出ない）
            meta["name"] = folder.name
            meta["video"] = VIDEO_NAME
            meta["source_video"] = ""
            # 読み込んだ日を「取り込み」の日にする（一覧で新しく来た試合と分かるように）
            meta["created"] = datetime.now().isoformat(timespec="seconds")
            # 同じ形式の新しい版が足した項目は、この版では読めないので落とす（試合は開ける）
            known = {f.name for f in dataclasses.fields(Match)} | {"app", "version"}
            meta = {k: v for k, v in meta.items() if k in known}
            (folder / "match.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            m = Match.load(folder)
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
    return m
