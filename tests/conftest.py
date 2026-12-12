from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.name == "nt":
    os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("WINDIR", "C:/Windows"), "Fonts"))


@pytest.fixture(scope="session")
def qapp():
    from PyQt6 import QtWidgets
    from reviewtrans.ui.theme import apply_theme

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    # Như lúc khởi động ứng dụng, đặt style một lần trước khi tạo các widget.
    apply_theme(app)
    yield app


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """Cô lập dữ liệu ứng dụng và cấu hình cũ trong thư mục tạm."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setenv("REVIEWTRANS_DATA_DIR", str(tmp_path / "home" / ".video_translation_studio"))
    (tmp_path / "home").mkdir()
    return tmp_path / "home"


@pytest.fixture
def translation_clock(monkeypatch):
    """Giả lập thời gian điều tiết request; không gọi mạng hoặc chờ quota thật."""
    from reviewtrans.core.providers.translate import rate_limit

    clock = SimpleNamespace(now=100.0, sleeps=[])

    def wait(seconds, job=None):
        if job:
            job.check_stop()
        clock.sleeps.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(rate_limit, "_wait", wait)
    monkeypatch.setattr(rate_limit, "_gates", {})
    return clock
