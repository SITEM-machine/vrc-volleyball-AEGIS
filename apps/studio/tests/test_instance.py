"""AEGIS は一つしか起動しない。2 つ目は何もせずに終わる（ADR 0196）。"""
import sys
import uuid

import pytest

from aegis.ui import instance


@pytest.mark.skipif(sys.platform != "win32", reason="名前付きミューテックスは Windows だけ")
def test_second_mutex_sees_first_one_running():
    name = f"AEGISTestMutex-{uuid.uuid4()}"
    first, first_running = instance.acquire_app_mutex(name)
    second, second_running = instance.acquire_app_mutex(name)
    try:
        assert first and not first_running
        assert second and second_running
    finally:
        instance.release_app_mutex(second)
        instance.release_app_mutex(first)
    # 先の AEGIS が閉じたら、次の起動はまた一つ目として扱われる
    again, again_running = instance.acquire_app_mutex(name)
    instance.release_app_mutex(again)
    assert not again_running
