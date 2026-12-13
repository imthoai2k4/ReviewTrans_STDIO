from __future__ import annotations

import threading
import time

from PyQt6 import QtCore, QtWidgets

from reviewtrans.core import model_cache, piper
from reviewtrans.core.config import SettingsStore
from reviewtrans.core.proc import StopRequested
from reviewtrans.ui.pages.resources import ResourcesPage
from reviewtrans.ui.state import AppState


def wait(qapp, condition):
    deadline = time.monotonic() + 4
    while not condition() and time.monotonic() < deadline:
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(10, loop.quit)
        loop.exec()
        qapp.processEvents()
    assert condition()


def test_private_repo_connection_clears_token_and_retries_voice_download(qapp, home, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    seen = []

    def connect(token, stop):
        seen.append(token)
        entered.set()
        assert release.wait(2)

    monkeypatch.setattr(model_cache, "connect", connect)
    page = ResourcesPage(AppState(SettingsStore()))
    requested = []
    monkeypatch.setattr(page, "download_piper", lambda: requested.append(True))
    try:
        page.hf_token.setText("test-read-token")
        assert page.hf_token.echoMode() == QtWidgets.QLineEdit.EchoMode.Password
        page.hf_connect.click()
        assert page.hf_token.text() == ""
        assert not page.hf_connect.isEnabled()
        assert entered.wait(1)
        release.set()
        wait(qapp, page.hf_connect.isEnabled)
        assert seen == ["test-read-token"] and requested == [True]
    finally:
        release.set()
        page.shutdown()
        for thread in page.threads:
            thread.wait()
        page.close()


def test_voice_download_can_be_cancelled_without_blocking_ui(qapp, home, monkeypatch):
    entered = threading.Event()

    def ensure(_ids, progress, stop, **_kwargs):
        progress(25, "Đang tải giọng thử")
        entered.set()
        assert stop.wait(3)
        raise StopRequested()

    # Test cancelling the voice download without installing the runtime on a fresh clone.
    monkeypatch.setattr(piper.worker, "runtime_present", lambda: True)
    monkeypatch.setattr(model_cache.cache, "ensure", ensure)
    page = ResourcesPage(AppState(SettingsStore()))
    try:
        page.piper_button.click()
        assert entered.wait(1)
        assert page.piper_cancel.isEnabled()
        page.piper_cancel.click()
        wait(qapp, page.piper_button.isEnabled)
        assert "dừng" in page.piper_status.text().lower()
    finally:
        page.shutdown()
        for thread in page.threads:
            thread.wait()
        page.close()
