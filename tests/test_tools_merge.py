from __future__ import annotations

import subprocess
import threading
from pathlib import Path

import pytest

from reviewtrans.core.config import RenderSettings, SettingsStore
from reviewtrans.core.models import Layer
from reviewtrans.core.paths import find_tool
from reviewtrans.core.proc import StopRequested, probe, run_checked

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
    assert len([line for line in logs if line.startswith("$ ")]) == 1
    assert any("-c copy" in line for line in logs)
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
@pytest.mark.parametrize("reencode,container", [(False, "mp4"), (True, "mp4"), (False, "mkv"), (True, "mkv")])
def test_merge_without_output_extension(tmp_path, home, reencode, container):
    from reviewtrans.ui.pages.tools import merge_videos

    clip = tmp_path / "ep.mp4"
    _make_clip(clip, 160, 120, 1)
    output = tmp_path / "S08"
    result = merge_videos(
        [str(clip)] * 2, str(output), reencode, lambda *_: None, lambda *_: None, threading.Event(),
        render_settings=RenderSettings(video_codec="libx264", container=container),
    )
    assert Path(result) == output.with_suffix(f".{container}")
    assert not output.exists()
    info = probe(result)
    assert info.has_audio and info.duration == pytest.approx(2, abs=0.1)


def test_merge_output_validation(tmp_path):
    from reviewtrans.ui.pages.tools import _merge_output_path

    source = tmp_path / "ep.mp4"
    source.touch()
    assert _merge_output_path("S08.MKV", "mp4") == Path("S08.MKV")
    with pytest.raises(ValueError, match="video nguồn"):
        _merge_output_path(str(source.with_suffix("")), "mp4", [str(source)])
    with pytest.raises(ValueError, match="tên video"):
        _merge_output_path(str(tmp_path), "mp4")
    with pytest.raises(ValueError, match="mp4"):
        _merge_output_path("S08.txt", "mp4")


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


def _frames(path: Path) -> list[str]:
    """Compare decoded pixels independently of MP4 timing and in-band headers."""
    result = subprocess.run([
        str(find_tool("ffmpeg")), "-v", "error", "-xerror", "-i", str(path),
        "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "framemd5", "-",
    ], check=True, capture_output=True, text=True)
    assert not result.stderr
    return [line.split(",")[-1].strip() for line in result.stdout.splitlines() if not line.startswith("#")]


def _auto(paths, out, codec="libx264"):
    from reviewtrans.ui.pages.tools import merge_videos
    logs = []
    merge_videos([str(p) for p in paths], str(out), False, logs.append, lambda *_: None, threading.Event(),
                 render_settings=RenderSettings(video_codec=codec, prefer_gpu=False, preset="veryfast"))
    return logs


@needs_ffmpeg
def test_auto_merge_majority_size_fps_and_missing_audio(tmp_path, home):
    small, normal = tmp_path / "tập '1'.mp4", tmp_path / "normal.mp4"
    _make_clip(small, 160, 120, 1, with_audio=False, fps=30)
    _make_clip(normal, 320, 240, 1)
    out = tmp_path / "joined.mp4"
    logs = _auto([small, normal, normal], out)
    info = probe(out)
    assert (info.width, info.height, info.fps, info.has_audio) == (320, 240, 25, True)
    assert info.duration == pytest.approx(3, abs=0.1)
    assert any("Giữ nguyên hình 2/3" in line for line in logs)
    encodes = [line for line in logs if "-c:v libx264" in line]
    assert encodes and all(str(small) in line and "-maxrate" in line for line in encodes)
    assert _frames(out)[25:] == _frames(normal) * 2


@needs_ffmpeg
def test_auto_merge_only_repairs_audio_and_time_base(tmp_path, home):
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    _make_clip(a, 320, 240, 1)
    run_checked([str(find_tool("ffmpeg")), "-v", "error", "-i", str(a),
                 "-c:v", "copy", "-video_track_timescale", "90000", "-ar", "48000", "-ac", "2", str(b)], "remux")
    out = tmp_path / "sound.mp4"
    logs = _auto([a, b, a], out)
    assert any("-c:v copy -c:a aac" in line for line in logs)
    assert not any("-c:v lib" in line for line in logs)
    assert _frames(out) == _frames(a) * 3
    assert probe(out).duration == pytest.approx(3, abs=0.12)


@needs_ffmpeg
def test_auto_merge_hevc_switches_and_restores_headers(tmp_path, home):
    from reviewtrans.core.smart_merge import inspect_clip
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    run_checked([str(find_tool("ffmpeg")), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=25:d=1",
                 "-c:v", "libx265", "-x265-params", "pools=2:log-level=error:bframes=0", str(a)], "HEVC")
    _make_clip(b, 160, 120, 1, with_audio=False)
    out = tmp_path / "hevc.mp4"
    logs = _auto([a, b, a], out)
    assert inspect_clip(out).video == inspect_clip(a).video
    assert any("-c:v libx265" in line and str(b) in line for line in logs)
    assert any("hevc_mp4toannexb" in line for line in logs)
    frames = _frames(out)
    assert len(frames) == 75
    assert frames[:25] == frames[-25:] == _frames(a)


@needs_ffmpeg
def test_auto_merge_different_hevc_headers_without_reencoding(tmp_path, home):
    from reviewtrans.core.smart_merge import inspect_clip
    a, b = tmp_path / "a.mp4", tmp_path / "b.mp4"
    for clip, refs in [(a, 1), (b, 4)]:
        run_checked([str(find_tool("ffmpeg")), "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=256x144:r=25:d=1",
                     "-c:v", "libx265", "-x265-params", f"pools=2:log-level=error:ref={refs}", str(clip)], "HEVC")
    assert inspect_clip(a).headers != inspect_clip(b).headers
    out = tmp_path / "output.mp4"
    logs = _auto([a, b, a], out)
    assert not any("-c:v lib" in line for line in logs)
    assert any("hevc_mp4toannexb" in line for line in logs)
    assert _frames(out) == _frames(a) + _frames(b) + _frames(a)


@needs_ffmpeg
def test_auto_merge_failure_or_stop_preserves_output(tmp_path, home):
    from reviewtrans.ui.pages.tools import merge_videos
    a = tmp_path / "source.mp4"
    _make_clip(a, 320, 240, 1)
    out = tmp_path / "existing.mp4"
    out.write_bytes(b"existing")
    with pytest.raises(RuntimeError, match="missing.mp4"):
        _auto([a, tmp_path / "missing.mp4"], out)
    stop = threading.Event()
    with pytest.raises(StopRequested):
        merge_videos([str(a)] * 2, str(out), False, lambda *_: None, lambda *_: stop.set(), stop)
    assert out.read_bytes() == b"existing"
    assert not list(tmp_path.glob(".merging_*"))


def test_tools_merge_save_filter_and_manual_name(qapp, home, tmp_path, monkeypatch):
    from reviewtrans.ui.pages import tools
    from reviewtrans.ui.state import AppState

    page = tools.ToolsPage(AppState(SettingsStore()))
    name = tmp_path / "S08"
    monkeypatch.setattr(tools.QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **kw: (str(name), "MKV (*.mkv)"))
    page.pick_output()
    assert page.output.text() == str(name.with_suffix(".mkv"))

    existing = name.with_suffix(".mp4")
    existing.touch()
    page.output.setText(str(name))
    monkeypatch.setattr(page, "paths", lambda: ["a.mp4", "b.mp4"])
    prompts = []
    monkeypatch.setattr(tools, "confirm", lambda parent, title, text: prompts.append(text))
    page.toggle()
    assert page.output.text() == str(existing)
    assert str(existing) in prompts[0]
    assert page.thread is None
    page.shutdown()
    page.close()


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
