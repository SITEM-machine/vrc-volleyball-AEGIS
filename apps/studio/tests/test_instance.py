"""AEGIS は一つしか起動しない。2 つ目は先に開いている AEGIS を前に出して終わる（ADR 0196）。"""
import sys
import time
import uuid

import pytest
from PySide6.QtCore import QCoreApplication

from aegis.ui import instance


@pytest.fixture(scope="module")
def qapp():
    return QCoreApplication.instance() or QCoreApplication(sys.argv)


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


def test_second_launch_asks_running_one_to_come_forward(qapp):
    name = f"AEGIS-test-{uuid.uuid4()}"
    server = instance.ActivationServer(name)
    calls = []
    server.activate.connect(lambda: calls.append(1))
    try:
        assert server.is_listening()
        assert instance.ask_running_to_activate(name)
        deadline = time.monotonic() + 2
        while not calls and time.monotonic() < deadline:
            qapp.processEvents()
        assert calls == [1]
    finally:
        server.close()


def test_no_running_one_to_ask(qapp):
    assert not instance.ask_running_to_activate(f"AEGIS-test-{uuid.uuid4()}", timeout_ms=200)
