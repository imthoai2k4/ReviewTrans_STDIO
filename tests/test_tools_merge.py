from __future__ import annotations

import threading
from pathlib import Path

import pytest

from reviewtrans.core.config import RenderSettings, SettingsStore
from reviewtrans.core.models import Layer
from reviewtrans.core.paths import find_tool
from reviewtrans.core.proc import probe, run_checked

needs_ffmpeg = pytest.mark.skipif(not find_tool("ffmpeg"), reason="cần ffmpeg trong bin/")


def _make_clip(path: Path, width: int, height: int, duration: float, *, with_audio: bool = True, fps: int = 25) -> None:
    ffmpeg = str(find_tool("ffmpeg"))
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate={fps}:duration={duration}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p"]
    if with_audio:
        cmd += ["-c:a", "aac"]
    cmd += ["-shortest", str(path)]
    run_checked(cmd, "tạo video test")


@needs_ffmpeg
def test_merge_videos_fast_copy_and_with_layers(tmp_path, home, qapp):
    from PyQt6 import QtGui

    from reviewtrans.ui.pages.tools import merge_videos

    clip1 = tmp_path / "ep1.mp4"
    clip2 = tmp_path / "ep2.mp4"
    _make_clip(clip1, 320, 240, 1.5, with_audio=True)
    _make_clip(clip2, 320, 240, 1.5, with_audio=True)

    logs: list[str] = []
    out_fast = tmp_path / "fast.mp4"
    merge_videos(
        [str(clip1), str(clip2)],
        str(out_fast),
        False,
        logs.append,
        lambda _p, _m="": None,
        threading.Event(),
    )
    info_fast = probe(out_fast)
    assert info_fast.width == 320 and info_fast.height == 240
    assert abs(info_fast.duration - 3.0) < 0.3

    logo = tmp_path / "logo.png"
    img = QtGui.QImage(60, 30, QtGui.QImage.Format.Format_ARGB32)
    img.fill(QtGui.QColor(255, 0, 0, 200))
    assert img.save(str(logo))

    layers = [
        Layer(type="blur", name="Che sub", x=0.0, y=0.8, w=1.0, h=0.14, blur_mode="blur", blur_strength=12),
        Layer(type="image", name="Logo", image_path=str(logo), x=0.02, y=0.02, w=0.2),
        Layer(type="text", name="Chữ", text="Tập 1-2", x=0.3, y=0.05, w=0.4, h=0.12, bg_enabled=True),
    ]
    out_layered = tmp_path / "layered.mp4"
    merge_videos(
        [str(clip1), str(clip2)],
        str(out_layered),
        False,
        logs.append,
        lambda _p, _m="": None,
        threading.Event(),
        layers=layers,
        render_settings=RenderSettings(video_codec="libx264"),
    )
    info_layered = probe(out_layered)
    assert info_layered.width == 320 and info_layered.height == 240
    assert info_layered.has_audio
    assert abs(info_layered.duration - 3.0) < 0.3


@needs_ffmpeg
def test_merge_videos_mixed_sizes_and_audio(tmp_path, home):
    from reviewtrans.ui.pages.tools import merge_videos

    clip1 = tmp_path / "a.mp4"
    clip2 = tmp_path / "b.mp4"
    _make_clip(clip1, 320, 240, 1.0, with_audio=True, fps=25)
    _make_clip(clip2, 480, 270, 1.2, with_audio=False, fps=30)

    out = tmp_path / "mixed.mp4"
    merge_videos(
        [str(clip1), str(clip2)],
        str(out),
        True,
        lambda _line: None,
        lambda _p, _m="": None,
        threading.Event(),
        render_settings=RenderSettings(video_codec="libx264"),
    )
    info = probe(out)
    assert info.width == 320 and info.height == 240
    assert info.has_audio
    assert abs(info.duration - 2.2) < 0.3


@needs_ffmpeg
def test_tools_page_split_layer_and_preview(qapp, home, tmp_path):
    from PyQt6 import QtCore

    from reviewtrans.ui.pages.tools import ToolsPage
    from reviewtrans.ui.state import AppState

    clip1 = tmp_path / "v1.mp4"
    clip2 = tmp_path / "v2.mp4"
    _make_clip(clip1, 320, 180, 1.2)
    _make_clip(clip2, 320, 180, 1.5)

    state = AppState(SettingsStore())
    page = ToolsPage(state)
    page.setAttribute(QtCore.Qt.WidgetAttribute.WA_DontShowOnScreen)
    page.resize(1200, 800)
    page.show()
    qapp.processEvents()

    page.add_paths([str(clip1), str(clip2)])
    qapp.processEvents()

    assert page.list.count() == 2
    assert page.list.currentRow() == 0
    assert page.merge_doc.width == 320 and page.merge_doc.height == 180
    assert "v1.mp4" in page.preview_name.text()
    assert not page.reencode_note.isVisible()

    page.layer_panel.add_bottom_blur()
    qapp.processEvents()
    assert len(page.merge_doc.layers) == 1
    assert page.reencode_note.isVisible()

    page.list.setCurrentRow(1)
    qapp.processEvents()
    assert "v2.mp4" in page.preview_name.text()

    page.clear_list()
    qapp.processEvents()
    assert page.list.count() == 0
    assert page._preview_path == ""

    page.shutdown()
    page.close()
