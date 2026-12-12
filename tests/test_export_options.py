import json
import subprocess
from pathlib import Path

import pytest

from reviewtrans.core.batch_presets import BatchPresets
from reviewtrans.core.config import AppSettings, RenderSettings, SettingsStore, builtin_presets
from reviewtrans.core.encoding import dimensions, fps_filter, rate_for, retry_bitrate, video_args
from reviewtrans.core.models import BatchSettings, Layer, Segment, from_dict, to_dict
from reviewtrans.core.paths import find_tool
from reviewtrans.core.pipeline import RunContext, render
from reviewtrans.core.proc import probe, run_checked
from reviewtrans.core.store import ProjectStore
from reviewtrans.ui.widgets.run_preview import summarize_run


def test_size_budget_and_limits():
    s = RenderSettings(mode="source", source_percent=85, audio_bitrate="128k", retry_oversize=True)
    rate = rate_for(s, 100, 20_000_000)
    assert rate.target == 17_000_000 and rate.kbps == 1218
    assert rate_for(s, 50, 20_000_000, fraction=0.5).kbps == rate.kbps
    assert rate_for(s, 100, 20_000_000, audio=False).kbps == rate.kbps + 128
    assert retry_bitrate(s, rate, 18_000_000) == 0
    assert 0 < retry_bitrate(s, rate, 20_000_000) < rate.kbps
    s.mode, s.target_mb, s.min_bitrate = "size", 1, 500
    assert rate_for(s, 100, 0).kbps == 500
    assert rate_for(s, 100, 0).limited
    s.max_bitrate = 400
    with pytest.raises(ValueError):
        rate_for(s, 100, 0)
    s.mode, s.bitrate, s.max_bitrate = "cbr", 1500, 0
    assert rate_for(s, 100, 0).kbps == 1500
    assert "-minrate" in video_args(s, "libx265", 1500)


def test_frame_and_gpu_options():
    s = RenderSettings(resolution="720", fps="cap30", mode="vbr", max_bitrate=4000, two_pass=True)
    assert dimensions(s, 1080, 1920) == (720, 1280)
    assert dimensions(s, 640, 360) == (640, 360)
    assert dimensions(s, 1440, 1080) == (960, 720)
    assert fps_filter(s, 25) == "" and fps_filter(s, 60) == "fps=30"
    for codec, expected in [("hevc_nvenc", "fullres"), ("h264_qsv", "medium"),
                            ("h264_amf", "vbr_peak"), ("h264_mf", "pc_vbr")]:
        args = video_args(s, codec, 1000)
        assert expected in args and "4000k" in args and "1000k" in args
        assert "-cq" not in args and "-crf" not in args
    s.video_codec, s.prefer_gpu = "auto_hevc", False
    assert s.codec == "libx265"


def test_settings_and_batch_export_roundtrip(qapp, home, tmp_path, monkeypatch):
    from reviewtrans.ui.pages import projects
    from reviewtrans.ui.pages.settings import SettingsPage
    from reviewtrans.ui.state import AppState
    from reviewtrans.ui.widgets.batch_settings import BatchSettingsDialog

    state = AppState(SettingsStore())
    page = SettingsPage(state)
    page.render_panel.mode.set_value("vbr")
    page.render_panel.bitrate.setValue(1456)
    page.commit()
    assert SettingsStore().settings.render.bitrate == 1456
    old = from_dict(BatchSettings, {"original_volume": 5})
    d = BatchSettingsDialog(old, builtin_presets(), app_render=state.settings.render)
    assert d.settings().render is None and d.render_panel.bitrate.value() == 1456
    d.tab_buttons[3].click()
    d.apply_render.click()
    d.render_panel.quick.click()
    d.render_panel.container.set_value("mkv")
    d.render_panel.source_percent.setValue(85)
    config = d.settings()
    assert config.render.mode == "source" and config.render.audio_bitrate == "128k"
    assert from_dict(BatchSettings, to_dict(config)) == config
    lib = BatchPresets()
    preset = lib.save(config, "Dọc")
    lib.set_default(preset.preset_id)
    assert BatchPresets().default() == preset
    tab = projects.VideosTab(state)
    state.create_project(tmp_path, "S01")
    state.store.add_video(state.project, "1.mp4")
    state.save_project()
    tab.batch_enabled.click()
    seen = []
    monkeypatch.setattr(state.jobs, "_start_next", lambda: None)
    monkeypatch.setattr(projects, "confirm_run", lambda _, ctx, *args: seen.append(ctx.settings.render) or True)
    tab.run(False)
    state.project.batch_settings.render.source_percent = 120
    assert seen[0] == preset.render and state.jobs.jobs[0].batch_settings.render == preset.render
    from reviewtrans.ui import jobs
    observed = []
    monkeypatch.setattr(jobs.VideoPipeline, "run", lambda obj, *args, **kwargs: observed.append(obj.ctx.settings.render))
    jobs._JobThread(state.jobs, state.jobs.jobs[0]).run()
    assert observed == [preset.render]
    assert state.settings.render.mode == "vbr"
    d.reject()
    tab.close()
    page.close()


@pytest.fixture
def clip(tmp_path, home):
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg or not find_tool("ffprobe"):
        pytest.skip("cần ffmpeg và ffprobe")
    source = tmp_path / "source.mp4"
    run_checked([str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=50:duration=4",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=4", "-c:v", "libx264",
                 "-c:a", "aac", "-shortest", str(source)], "tạo tập thử")
    store, project = ProjectStore.create(tmp_path, "Encode")
    doc = store.add_video(project, str(source), probe(source))
    return RunContext(store, project, AppSettings()), doc


@pytest.mark.parametrize("codec,container", [("libx264", "mkv"), ("libx265", "mp4")])
def test_real_two_pass(clip, qapp, codec, container):
    ctx, doc = clip
    doc.layers = [Layer(type="blur", blur_mode="fill", fill_color="#ff0000", x=0, y=0, w=0.1, h=0.1)]
    ctx.settings.render = RenderSettings(
        video_codec=codec, container=container, mode="size", target_mb=0.24, bitrate=600,
        audio_bitrate="96k", audio_channels=1, sample_rate=44100, fps="cap30",
        resolution="custom", width=320, height=180, preset="fast", two_pass=True,
    )
    summary = summarize_run(ctx, [doc.id], ["render"], True)
    assert "320×180" in summary and "0.24 MB" in summary
    out = render.run_render(ctx, doc, [Segment(id=1, start=0.1, end=3.9, text="Phim")], None)
    info = probe(out)
    assert out.suffix == "." + container
    assert (info.width, info.height, round(info.fps)) == (320, 180, 30)
    assert abs(info.duration - 4) < 0.2
    assert out.stat().st_size == pytest.approx(240000, rel=0.3)
    streams = json.loads(subprocess.check_output([
        str(find_tool("ffprobe")), "-v", "error", "-print_format", "json", "-show_streams", str(out),
    ]))["streams"]
    audio = next(st for st in streams if st["codec_type"] == "audio")
    assert audio["channels"] == 1 and audio["sample_rate"] == "44100"
    # Vùng màu đỏ phải phủ đúng 10% chiều rộng và chiều cao mới.
    rgb = subprocess.check_output([str(find_tool("ffmpeg")), "-v", "error", "-i", str(out),
                                   "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
    offset = 3 * (12 * 320 + 28)
    assert rgb[offset] > 180 and rgb[offset + 1] < 80 and rgb[offset + 2] < 80


@pytest.mark.parametrize("mode", ["source", "vbr", "cbr"])
def test_real_rate_modes(clip, mode):
    ctx, doc = clip
    ctx.settings.render = RenderSettings(
        video_codec="libx264", mode=mode, source_percent=85, audio_bitrate="128k", audio_codec="libmp3lame",
        bitrate=600, max_bitrate=1200, fps="24000/1001", retry_oversize=True, preset="fast",
    )
    out = render.run_render(ctx, doc, [], None)
    info = probe(out)
    assert info.fps == pytest.approx(23.976, abs=0.05) and info.has_audio
    target = rate_for(ctx.settings.render, doc.duration, Path(doc.source_path).stat().st_size)
    assert out.stat().st_size == pytest.approx(target.estimated, rel=0.35)


def test_merge_two_pass(clip, tmp_path):
    import threading
    from reviewtrans.ui.pages.tools import merge_videos
    _, doc = clip
    out = tmp_path / "test.mkv"
    settings = RenderSettings(video_codec="libx264", mode="size", target_mb=0.5, two_pass=True,
                              resolution="custom", width=320, height=180, fps="25")
    merge_videos([doc.source_path] * 2, str(out), True, lambda *_: None, lambda *_: None,
                 threading.Event(), render_settings=settings)
    info = probe(out)
    assert info.has_audio and (info.width, info.height, info.fps) == (320, 180, 25)
    assert out.stat().st_size == pytest.approx(500000, rel=0.3)


def test_retry_oversize_exactly_once_from_source(clip, monkeypatch):
    ctx, doc = clip
    ctx.settings.render = RenderSettings(video_codec="libx264", mode="size", target_mb=0.25, retry_oversize=True)
    calls = []
    def fake_run(command, **kwargs):
        calls.append(command)
        Path(command[-1]).write_bytes(b"x" * (400000 if len(calls) == 1 else 300000))
        return 0
    monkeypatch.setattr(render, "run", fake_run)
    result = render.run_render(ctx, doc, [], Path(doc.source_path))
    assert len(calls) == 2 and result.stat().st_size == 300000
    assert all(cmd[cmd.index("-i") + 1] == doc.source_path for cmd in calls)
    rates = [int(cmd[cmd.index("-b:v") + 1][:-1]) for cmd in calls]
    assert rates[1] < rates[0]
