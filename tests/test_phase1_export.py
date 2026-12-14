from pathlib import Path

import pytest

from reviewtrans.core.config import AppSettings
from reviewtrans.core.models import Segment
from reviewtrans.core.paths import find_tool
from reviewtrans.core.pipeline import RunContext
from reviewtrans.core.pipeline.output import destinations, publish
from reviewtrans.core.pipeline.render import run_render
from reviewtrans.core.pipeline.runner import VideoPipeline
from reviewtrans.core.proc import probe, probe_data, run_checked
from reviewtrans.core.store import ProjectStore


@pytest.fixture
def media(home, tmp_path):
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg or not find_tool("ffprobe"):
        pytest.skip("Cần FFmpeg và FFprobe")
    store, project = ProjectStore.create(tmp_path, "Film")
    ctx = RunContext(store, project, AppSettings())
    ctx.settings.render.video_codec = "libx264"
    ctx.settings.render.hwaccel_decode = False

    def make(folder, duration, audio=None):
        src = tmp_path / folder / "tap.mp4"
        src.parent.mkdir()
        args = [str(ffmpeg), "-v", "error", "-f", "lavfi", "-i", f"color=s=160x120:r=25:d={duration}"]
        if audio:
            args += ["-f", "lavfi", "-i", f"sine=duration={audio}", "-c:a", "aac"]
        run_checked([*args, "-c:v", "libx264", str(src)], "Video mẫu")
        doc = store.add_video(project, str(src), probe(src))
        doc.tracks.subtitles = False
        store.save_video(doc)
        store.save_segments(doc.id, [Segment(id=1, start=0, end=1, text=folder)])
        return doc

    return ctx, make


def video_duration(path):
    return float(next(s["duration"] for s in probe_data(path)["streams"] if s["codec_type"] == "video"))


def test_duplicate_outputs_and_reexport(media):
    ctx, make = media
    docs = [make("A", 2), make("B", 4)]
    outputs = []
    for doc in docs:
        VideoPipeline(ctx, doc.id).run(["render"])
        outputs.append(Path(ctx.store.load_video(doc.id).last_output))
    assert outputs[0] != outputs[1]
    for out, text, duration in zip(outputs, "AB", [2, 4]):
        assert video_duration(out) == pytest.approx(duration, abs=0.04)
        assert out.with_suffix(".srt").read_text(encoding="utf-8").strip().endswith(text)
    a = ctx.store.load_video(docs[0].id)
    ctx.choose = lambda *_: "copy"
    assert run_render(ctx, a, [], None) not in outputs
    ctx.choose = lambda *_: "replace"
    assert run_render(ctx, a, [Segment(text="New")], None) == outputs[0]
    assert "New" in outputs[0].with_suffix(".srt").read_text(encoding="utf-8")


def test_no_overwrite_original_or_existing_srt(media):
    ctx, make = media
    doc = make("A", 2)
    src = Path(doc.source_path)
    original = src.read_bytes()
    ctx.project.output_dir = str(src.parent)
    ctx.choose = lambda *_: "replace"
    with pytest.raises(ValueError):
        run_render(ctx, doc, [], None, output=src)
    out = run_render(ctx, doc, [], None)
    assert out != src and src.read_bytes() == original
    ctx.project.output_dir = ""
    srt = ctx.store.output_dir(ctx.project) / "tap.srt"
    srt.write_bytes(b"original")
    doc.srt_path = str(srt)
    result = run_render(ctx, doc, [], None)
    assert srt.read_bytes() == b"original" and result.with_suffix(".srt") != srt


def test_change_during_render_preserves_both_files(media, tmp_path):
    ctx, make = media
    doc = make("A", 2)
    targets = destinations(ctx, doc, None, False)
    video, sub = targets
    sub.write_bytes(b"outside change")
    with pytest.raises(FileExistsError):
        publish(tmp_path, targets)
    assert not video.exists() and sub.read_bytes() == b"outside change"


@pytest.mark.parametrize("duration,audio,preview,expected", [
    (5, 1, False, 5), (3, None, False, 3), (20, 1, True, 15),
])
def test_full_duration_with_short_or_missing_audio(media, duration, audio, preview, expected):
    ctx, make = media
    doc = make("A", duration, audio)
    out = run_render(ctx, doc, [], None, start=2 if preview else 0, length=15 if preview else None)
    assert video_duration(out) == pytest.approx(expected, abs=0.04)
    assert probe(out).duration == pytest.approx(expected, abs=0.04)


def test_keep_longer_dub(media):
    ctx, make = media
    doc = make("A", 2)
    voice = ctx.store.tts_dir(doc.id) / "long.wav"
    run_checked([str(find_tool("ffmpeg")), "-v", "error", "-f", "lavfi", "-i", "sine=duration=3", str(voice)], "TTS")
    doc.audio.use_gap = False
    seg = Segment(id=1, start=0, end=3, text="A", tts_file=voice.name, tts_duration=3)
    out = run_render(ctx, doc, [seg], None)
    assert video_duration(out) == pytest.approx(3, abs=0.04)


def test_stale_voice_is_inaudible_even_with_previous_mix(media):
    import subprocess

    ctx, make = media
    doc = make("A", 2)
    voice = ctx.store.tts_dir(doc.id) / "old.wav"
    ffmpeg = str(find_tool("ffmpeg"))
    run_checked([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "sine=duration=2", str(voice)], "Giọng cũ")
    seg = Segment(id=1, start=0, end=2, text="new", tts_file=voice.name, tts_key="old", tts_duration=2)
    out = run_render(ctx, doc, [seg], voice)
    pcm = subprocess.check_output([ffmpeg, "-v", "error", "-i", str(out), "-map", "0:a", "-f", "s16le", "-"])
    assert pcm and not any(pcm)
    assert seg.tts_file == voice.name and voice.exists()
