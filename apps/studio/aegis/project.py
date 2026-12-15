"""試合フォルダ（%LOCALAPPDATA%/AEGIS/matches/<試合名>/）の読み書き。

- match.json   : 試合区間・表示名・解析状態（アプリが書いた試合の印）
- video.mp4    : 取り込み時にコピーした録画（元の録画を動かしても開ける）
- work/        : 検出の途中結果（チャンク）と detections.npz
- tracks.npz   : フレームごとの選手 8 人とボールの位置（試合開始 = フレーム 0）
- rallies.json : 提案と直し（ラリー・プレー・結末）

match.json の source_video は、取り込む前の元の録画の場所（「動画の場所を開く」で使う。
古い試合には書いていない）。

match.json の camera_layout は、どのカメラ配置で撮った録画か（camera_layout.LAYOUTS の id）。
書いていない古い試合は旧配置として読む（ADR 0218）。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from . import settings
from .paths import app_home

TEAMS = ("blue", "red")
TEAM_LABEL = {"blue": "青", "red": "赤"}
PLAYER_IDS = [f"{t}-{i}" for t in TEAMS for i in range(1, 5)]

# whiff（空振り）はボールに触れていないプレー。解析では見つからないので手で足す。
# 失点側の最後に置けば、決まり手がミスのとき「だれがミスした？」がその人になる
PLAY_KINDS = ["serve", "receive", "dig", "toss", "attack", "block", "touch", "whiff"]
PLAY_LABEL = {
    "serve": "サーブ",
    "receive": "レシーブ",
    "dig": "ディグ",
    "toss": "トス",
    "attack": "スパイク",
    "block": "ブロック",
    "touch": "タッチ",
    "whiff": "空振り",
}
OUTCOME_KINDS = ["attack", "block", "serve", "receive", "miss", "unknown"]
OUTCOME_LABEL = {
    "attack": "スパイク",
    "block": "ブロック",
    "serve": "サーブ",
    "receive": "レシーブ",
    "miss": "ミス",
    "unknown": "不明",
}


VIDEO_NAME = "video.mp4"
COPY_CHUNK = 16 * 1024 * 1024
FREE_SPACE_MARGIN = 1024 * 1024 * 1024  # コピー後も 1 GB は残す


class CopyCancelled(Exception):
    """取り込み中のコピーを人が取りやめた。"""


def copy_video(src: Path, dst: Path, progress=None) -> None:
    """src を dst へコピーする。progress(0..1) が False を返したら取りやめる。

    途中で終わったときに完全な録画と見分けられるよう、.part に書いてから名前を変える。
    """
    total = src.stat().st_size
    free = shutil.disk_usage(dst.parent).free
    if total + FREE_SPACE_MARGIN > free:
        need = (total + FREE_SPACE_MARGIN - free) / 1024**3
        raise OSError(f"空き容量が足りません。あと {need:.1f} GB 空けてください。")
    part = dst.with_name(dst.name + ".part")
    done = 0
    try:
        with open(src, "rb") as fi, open(part, "wb") as fo:
            while chunk := fi.read(COPY_CHUNK):
                fo.write(chunk)
                done += len(chunk)
                if progress is not None and progress(done / total if total else 1.0) is False:
                    raise CopyCancelled()
        part.replace(dst)
    finally:
        part.unlink(missing_ok=True)


def data_root() -> Path:
    p = app_home() / "matches"
    p.mkdir(parents=True, exist_ok=True)
    return p


def safe_folder_name(name: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip().rstrip(".")
    return s or "試合"


@dataclass(frozen=True)
class VideoFile:
    kind: str  # copy（AEGIS が取り込んだ写し）| source（取り込む前の元の録画）
    path: Path

    @property
    def exists(self) -> bool:
        return self.path.is_file()


@dataclass
class Analysis:
    status: str = "pending"  # pending | detecting | analyzing | done | stopped | error
    progress: float = 0.0
    message: str = ""


@dataclass
class Match:
    folder: Path
    name: str
    video: str
    start_frame: int
    end_frame: int
    fps: float
    width: int
    height: int
    created: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    player_names: dict[str, str] = field(default_factory=lambda: {p: "" for p in PLAYER_IDS})
    analysis: Analysis = field(default_factory=Analysis)
    camera_layout: str = ""  # 空は旧配置（配置を書くようになる前の試合）
    source_video: str = ""  # 取り込む前の元の録画（空は記録する前の古い試合）

    # ---------------------------------------------------------------- パス
    @property
    def json_path(self) -> Path:
        return self.folder / "match.json"

    @property
    def work_dir(self) -> Path:
        return self.folder / "work"

    @property
    def tracks_path(self) -> Path:
        return self.folder / "tracks.npz"

    @property
    def rallies_path(self) -> Path:
        return self.folder / "rallies.json"

    @property
    def frame_count(self) -> int:
        return self.end_frame - self.start_frame + 1

    # ---------------------------------------------------------------- 保存
    def save(self) -> None:
        d = asdict(self)
        d.pop("folder")
        v = Path(self.video)
        if v.parent == self.folder:  # 試合フォルダ内の録画はフォルダごと動かせるよう名前だけ書く
            d["video"] = v.name
        d["app"] = "aegis"
        d["version"] = 1
        tmp = self.json_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
        _retry_locked(lambda: tmp.replace(self.json_path))

    def set_analysis(self, status: str | None = None, progress: float | None = None, message: str | None = None) -> None:
        """解析状態だけを書き換える（画面側の表示名の直しを上書きしない）。"""
        if status is not None:
            self.analysis.status = status
        if progress is not None:
            self.analysis.progress = progress
        if message is not None:
            self.analysis.message = message
        try:
            disk = Match.load(self.folder)
        except FileNotFoundError:
            return
        disk.analysis = Analysis(**asdict(self.analysis))
        disk.save()

    @classmethod
    def load(cls, folder: Path) -> "Match":
        d = json.loads(_retry_locked(lambda: (folder / "match.json").read_text(encoding="utf-8")))
        d.pop("app", None)
        d.pop("version", None)
        old_opened = d.pop("last_opened", None)  # 以前は試合フォルダに書いていた。設定へ移す
        if old_opened and settings.last_opened(folder.name) is None:
            settings.record_opened(folder.name, old_opened)
        d["analysis"] = Analysis(**d.get("analysis", {}))
        names = {p: "" for p in PLAYER_IDS}
        names.update(d.get("player_names", {}))
        d["player_names"] = names
        if not Path(d["video"]).is_absolute():
            d["video"] = str(folder / d["video"])
        return cls(folder=folder, **d)

    @classmethod
    def create(cls, name: str, video: str, start: int, end: int, fps: float, width: int, height: int,
               progress=None, camera_layout: str = "") -> "Match":
        """試合フォルダを作り、録画をコピーしてから印（match.json）を書く。

        コピーが終わるまで印を書かないので、途中で止まったフォルダは試合一覧に出ない。
        失敗・取りやめのときはフォルダごと消して例外を投げ直す。
        """
        root = data_root()
        base = safe_folder_name(name)
        folder = root / base
        i = 2
        while folder.exists():
            folder = root / f"{base} ({i})"
            i += 1
        folder.mkdir(parents=True)
        try:
            dst = folder / VIDEO_NAME
            copy_video(Path(video), dst, progress)
            m = cls(folder=folder, name=folder.name, video=str(dst), start_frame=start, end_frame=end,
                    fps=fps, width=width, height=height, camera_layout=camera_layout,
                    source_video=os.path.abspath(video))
            m.save()
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return m

    def rename(self, new_name: str) -> None:
        target = self.folder.parent / safe_folder_name(new_name)
        if target != self.folder:
            if target.exists():
                raise FileExistsError(f"同じ名前の試合があります: {target.name}")
            self.folder.rename(target)
            settings.rename_match(self.folder.name, target.name)
            v = Path(self.video)
            if v.parent == self.folder:
                self.video = str(target / v.name)
            self.folder = target
        self.name = self.folder.name
        self.save()

    def video_files(self) -> list["VideoFile"]:
        """この試合の動画ファイル（「動画の場所を開く」に並べる）。

        2 視点は左右に並べた 1 本の録画なので、ふつうは AEGIS が取り込んだ写しと、取り込む前の元の録画の 2 つ。
        元の録画を記録していない古い試合や、写しを作らずに元の録画を直接読んでいる試合は 1 つだけ。
        """
        main = Path(self.video)
        copied = main.parent == self.folder
        out = [VideoFile("copy" if copied else "source", main)]
        if copied and self.source_video and Path(self.source_video) != main:
            out.append(VideoFile("source", Path(self.source_video)))
        return out

    @property
    def last_opened(self) -> str | None:
        return settings.last_opened(self.folder.name)

    def mark_opened(self) -> None:
        settings.record_opened(self.folder.name)

    def delete(self) -> None:
        shutil.rmtree(self.folder)
        settings.forget_match(self.folder.name)

    # ---------------------------------------------------------------- 表示名
    def player_label(self, pid: str | None) -> str:
        if not pid:
            return ""
        name = self.player_names.get(pid, "")
        if name:
            return name
        team, num = pid.split("-")
        return f"{TEAM_LABEL[team]}{num}"

    # ---------------------------------------------------------------- 結果
    def load_tracks(self) -> dict[str, np.ndarray] | None:
        if not self.tracks_path.exists():
            return None
        d = np.load(self.tracks_path)
        return {k: d[k] for k in d.files}

    def load_rallies(self) -> dict | None:
        if not self.rallies_path.exists():
            return None
        data = json.loads(self.rallies_path.read_text(encoding="utf-8"))
        for r in data.get("rallies", []) if isinstance(data, dict) else []:
            name_digs(r.get("plays", []))
        return data

    def save_rallies(self, data: dict) -> None:
        tmp = self.rallies_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.rallies_path)


def _retry_locked(fn, tries: int = 20, wait_s: float = 0.02):
    """Windows では、解析のスレッドが match.json を置き換えている一瞬に画面のスレッドが読む（またはその逆）と
    PermissionError になる。少し待って読み直す・置き直す。"""
    for i in range(tries):
        try:
            return fn()
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(wait_s)


def name_digs(plays: list[dict]) -> None:
    """前の版で「レシーブ」にしていた、スパイク（ブロックに当たったものも）を受けたプレーを「ディグ」に直す。
    サーブを受けたプレーはレシーブのまま。"""
    prev = None
    for p in sorted(plays, key=lambda p: p.get("frame", 0)):
        if p.get("kind") == "receive" and prev is not None and prev.get("kind") in ("attack", "block"):
            p["kind"] = "dig"
        prev = p


SCENE_KEYS = ("frame", "x", "y")  # プレーの場面（いつ・どこで触ったか）。並べ替えても場面は動かさない


def move_play(plays: list[dict], src: int, dst: int) -> list[dict]:
    """プレーの流れで src 番目のプレーを dst 番目へ動かした、新しい並び。

    場面（時刻と触った位置）は時刻の順のまま残し、「何のプレーを・だれが」だけを動かす。
    並びは時刻で決まるので、場面ごと動かすと元の並びに戻ってしまうため。
    動いたプレーは人が決めたものとして by_hand を付ける（ネット下の返球の判定でも変えない）。
    """
    n = len(plays)
    if not (0 <= src < n and 0 <= dst < n) or src == dst:
        return [dict(p) for p in plays]
    scenes = sorted(({k: p[k] for k in SCENE_KEYS if k in p} for p in plays), key=lambda s: s.get("frame", 0))
    order = list(range(n))
    order.insert(dst, order.pop(src))
    out = []
    for k, j in enumerate(order):
        q = dict(scenes[k])
        q.update({key: v for key, v in plays[j].items() if key not in SCENE_KEYS})
        if j != k:
            q["by_hand"] = True
        out.append(q)
    return out


OUTCOME_FROM_PLAY = ("serve", "attack", "block", "receive")  # そのまま決まり手になるプレーの種類


def outcome_kind(play_kind: str | None) -> str:
    """点を取った側の最後のプレーの種類から決まり手を決める。トスやディグがそのまま入ったときはスパイク扱い。"""
    return play_kind if play_kind in OUTCOME_FROM_PLAY else "attack"


def _team(pid: str | None) -> str | None:
    return pid.split("-")[0] if pid else None


def _other(team: str | None) -> str | None:
    return {"blue": "red", "red": "blue"}.get(team or "")


def outcome_play(r: dict) -> dict | None:
    """決まり手が指しているプレー。ミスなら失点側の最後のプレー、それ以外は点を取った側の最後のプレー。

    決まり手は「流れの一番最後」ではない（相手が触って返せなかったときは、流れの最後は相手のプレーになる）。
    """
    outcome = r.get("outcome") or "unknown"
    if outcome == "unknown":
        return None
    team = _other(r.get("scorer")) if outcome == "miss" else r.get("scorer")
    own = [p for p in sorted(r.get("plays") or [], key=lambda p: p.get("frame", 0))
           if (p.get("team") or _team(p.get("player"))) == team]
    return own[-1] if own else None


def outcome_from_plays(r: dict) -> None:
    """プレーの流れ（または点を取った側）を直したあと、決まり手を流れに合わせる。流れのほうを正とする。

    ミスとわからないは流れから決められないので種類はそのまま。ミスの「だれが」だけ失点側の最後の人に合わせる。
    """
    outcome = r.get("outcome") or "unknown"
    if outcome == "unknown":
        return
    if outcome == "miss" and r.get("miss_untouched"):
        # 空振りなど、流れに出ていない人のミスは人が選んだまま。失点側が変わったら選び直し
        if _team(r.get("outcome_player")) == _other(r.get("scorer")):
            return
        r.pop("miss_untouched", None)
    p = outcome_play(r)
    if outcome != "miss" and p is not None:
        r["outcome"] = outcome_kind(p.get("kind"))
    r["outcome_player"] = p.get("player") if p is not None else None


def outcome_to_plays(r: dict, key: str, value) -> None:
    """決まり手（種類か、だれが）を直したとき、流れのほうの該当するプレーも同じに直す。

    種類をスパイク・ブロック・サーブ・レシーブにしたら、点を取った側の最後のプレーの種類をそれにする。
    「だれが」を変えたら、決まり手が指しているプレーの人を変える。該当するプレーが無ければ決まり手だけ直す。
    ただしミスの「だれが」は流れを変えない（空振りした人など、ボールに触っていない人のミスがあるため）。
    """
    r[key] = value
    if key == "outcome":
        r.pop("miss_untouched", None)
        p = outcome_play(r)
        if value in OUTCOME_FROM_PLAY and p is not None and p.get("kind") != value:
            p["kind"] = value
            p["by_hand"] = True  # 人が決めた種類は、ネット下の返球の判定でも変えない
            p.pop("under_net", None)
        r["outcome_player"] = p.get("player") if p is not None else None
    elif key == "outcome_player" and r.get("outcome") == "miss":
        # 失点側の最後に触った人と違う人を選んだら、触っていない人のミス（空振りなど）として残す
        p = outcome_play(r)
        if value is not None and (p is None or p.get("player") != value):
            r["miss_untouched"] = True
        else:
            r.pop("miss_untouched", None)
    elif key == "outcome_player":
        p = outcome_play(r)
        if p is not None and value is not None and p.get("player") != value:
            p["player"] = value
            p["team"] = _team(value)
            p["by_hand"] = True


def list_matches() -> list[Match]:
    out = []
    for p in sorted(data_root().iterdir()):
        if (p / "match.json").exists():
            try:
                out.append(Match.load(p))
            except Exception:  # 壊れた印は一覧から外さず読めないまま無視
                continue
    return out
