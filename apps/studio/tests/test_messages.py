"""失敗を人に見せる文にする（ADR 0201）。"""
import errno
import subprocess

from aegis.messages import explain


def test_known_failures_say_what_to_do():
    assert "メモリ" in explain(MemoryError())
    assert "空き容量" in explain(OSError(errno.ENOSPC, "No space left on device"))
    assert "OneDrive" in explain(PermissionError(errno.EACCES, "denied", "C:/x/video.mp4"))
    assert "インストールし直して" in explain(FileNotFoundError(errno.ENOENT, "no", "ffprobe"))
    assert "試合フォルダ" in explain(FileNotFoundError(errno.ENOENT, "no", "C:/m/video.mp4"))
    assert "録画停止" in explain(subprocess.CalledProcessError(1, ["ffmpeg"]))


def test_unknown_failure_keeps_detail_and_points_to_log():
    msg = explain(ValueError("boom"))
    assert "ValueError: boom" in msg and "aegis.log" in msg
    assert "空き容量が足りません。あと 3.0 GB" in explain(OSError("空き容量が足りません。あと 3.0 GB 空けてください。"))
