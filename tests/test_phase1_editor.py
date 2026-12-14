import os
import threading
import time
from pathlib import Path
from unittest.mock import Mock

import pytest
from PyQt6 import QtWidgets

from reviewtrans.core.backups import snapshots
from reviewtrans.core.config import ProviderProfile, SettingsStore
from reviewtrans.core.models import Segment, STATE_DONE, STATE_STALE
from reviewtrans.core.paths import find_tool
from reviewtrans.core.pipeline import asr, runner, tts
from reviewtrans.core.pipeline.runner import VideoPipeline
from reviewtrans.core.proc import probe, run_checked
from reviewtrans.ui.jobs import DONE
from reviewtrans.ui.pages import editor, projects
from reviewtrans.ui.state import AppState


@pytest.fixture
def page(home, tmp_path, qapp, monkeypatch):
    state = AppState(SettingsStore())
    state.settings.player_backend = "qt"
    state.create_project(tmp_path, "Test")
    doc = state.store.add_video(state.project, "none.mp4")
    doc.width, doc.height, doc.duration, doc.has_audio = 160, 120, 8, False
    state.store.save_video(doc)
    state.store.save_segments(doc.id, [
        Segment(id=i, start=i * 2, end=i * 2 + 1, source=s, text="old " + s)
        for i, s in enumerate("ABC", 1)
    ])
    window = QtWidgets.QMainWindow()
    widget = editor.EditorPage(state, window)
    window.setCentralWidget(widget)
    monkeypatch.setattr(widget, "schedule_remix", lambda *a, **kw: None)
    widget.open_video(doc.id)
    yield widget
    state.jobs.shutdown()
    widget.shutdown()
    qapp.processEvents()
    window.close()


@pytest.mark.parametrize("change", ["delete", "insert", "split", "merge", "edit", "delete_target"])
@pytest.mark.parametrize("kind", ["translate", "tts"])
def test_delayed_results_follow_same_unmodified_segment(page, monkeypatch, change, kind):
    callback = Mock()
    monkeypatch.setattr(editor, "run_background", callback)
    monkeypatch.setattr(page.state, "track_video_task", Mock())
    monkeypatch.setattr(page, "segment_action", Mock())
    a, b, c = page.segments
    if kind == "translate":
        page._translate_selected([b])
        result = {2: "new B"}
    else:
        page._tts_selected([b])
        result = ({2: ("new.wav", 1, "new", "")}, 0)
    if change == "delete":
        page.segments.remove(a)
        page._renumber()
    elif change == "delete_target":
        page.segments.remove(b)
        page._renumber()
    elif change == "insert":
        page._insert_after(a)
    elif change == "split":
        page._split(b)
    elif change == "merge":
        page._merge([a, b])
    else:
        b.text = "edited by user"
    callback.call_args.args[1](result)
    applied = [s for s in page.segments if s.text == "new B" or s.tts_file == "new.wav"]
    assert applied == ([b] if change in ("delete", "insert") else [])
    assert c.text == "old C" and not c.tts_file
    if change == "edit":
        assert b.text == "edited by user"
    if not applied:
        assert "Bỏ qua" in page.window().statusBar().currentMessage()


@pytest.mark.parametrize("stage", [STATE_DONE, STATE_STALE])
def test_recognize_requires_confirmation_and_preserves_failed_import(page, tmp_path, monkeypatch, stage):
    doc = page.doc
    doc.set_stage("asr", stage)
    doc.source_mode = "srt"
    srt = tmp_path / "new.srt"
    doc.srt_path = str(srt)
    page.mark_dirty()
    jobs = []
    monkeypatch.setattr(page.state.jobs, "add", lambda j: jobs.append(j) or j)
    monkeypatch.setattr(editor, "confirm", lambda *_: False)
    page.run_steps(["asr"])
    assert not jobs
    page.run_steps(["asr", "translate"])
    assert jobs.pop().steps == ["translate"]
    monkeypatch.setattr(editor, "confirm", lambda *_: True)
    page.run_steps(["asr"])
    job = jobs.pop()
    assert job.force_asr and snapshots(page.state.store)
    pipe = VideoPipeline(page._ctx(), doc.id)
    pipe.force_asr = job.force_asr
    with pytest.raises(FileNotFoundError):
        pipe.run(job.steps)
    srt.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        pipe.run(job.steps)
    assert page.state.store.load_segments(doc.id)[1].text == "old B"
    srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nNew text\n", encoding="utf-8")
    pipe.run(job.steps)
    assert page.state.store.load_segments(doc.id)[0].source == "New text"


def test_recover_from_ui_with_missing_voice(page, monkeypatch):
    state = page.state
    page.segments[0].locked = True
    page.segments[0].tts_file = "missing.wav"
    page.mark_dirty()
    assert state.backup_project()
    page.segments[0].text = "new"
    page.mark_dirty()
    page.save_now()
    notifications = []
    monkeypatch.setattr(projects, "info", lambda parent, msg: notifications.append(msg))
    monkeypatch.setattr(projects, "confirm", lambda *_: True)
    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda parent, title, text, items, *a: (items[-1], True))
    listing = projects.ProjectList(state)
    listing._backups()
    assert page.segments[0].text == "old A" and page.segments[0].locked
    assert "câu #1" in notifications[-1]
    listing.close()


def test_editor_cannot_overwrite_corrupt_segments(page):
    path = page.state.store.video_dir(page.doc.id) / "segments.json"
    path.write_bytes(b"[")
    errors = []
    page.state.storageError.connect(errors.append)
    page.mark_dirty()
    page.save_now()
    assert page.dirty and "segments.json" in errors[0]
    assert not page.state.enqueue([page.doc.id], ["translate"])
    assert path.read_bytes() == b"["


@pytest.mark.parametrize("answer", ["keep", "clear"])
def test_change_source_even_when_new_file_is_older(page, tmp_path, monkeypatch, answer):
    if not find_tool("ffmpeg") or not find_tool("ffprobe"):
        pytest.skip("Cần FFmpeg")
    sources = []
    for width, duration in [(160, 2), (320, 4)]:
        path = tmp_path / f"{width}.mp4"
        run_checked([str(find_tool("ffmpeg")), "-v", "error", "-f", "lavfi", "-i",
                     f"color=s={width}x120:r=25:d={duration}", "-f", "lavfi", "-i",
                     f"sine=duration={duration}", "-c:v", "libx264", "-c:a", "aac", str(path)], "Tạo mẫu")
        sources.append(path)
    first, second = sources
    os.utime(second, (1000000000, 1000000000))
    page.doc.source_path = str(first)
    page.doc.duration = 2
    page.mark_dirty()
    page.save_now()
    ctx = page._ctx()
    assert probe(asr.extract_audio(ctx, page.doc)).duration == pytest.approx(2, abs=0.05)
    mix = ctx.store.cache_dir(page.doc.id) / "mix.wav"
    mix.write_bytes(b"old")
    errors = []
    monkeypatch.setattr(editor, "error", lambda parent, msg: errors.append(msg))
    monkeypatch.setattr(page.backend, "load", Mock())
    monkeypatch.setattr(page.state, "track_video_task", Mock())
    monkeypatch.setattr(editor, "run_background", lambda work, done: done(work(Mock(), threading.Event())))
    monkeypatch.setattr(editor, "processing_choice", lambda *_: answer)
    page.video_panel.source.set_value(str(tmp_path / "invalid.mp4"), emit=True)
    assert errors and page.doc.source_path == str(first) and mix.exists()
    page.video_panel.source.set_value(str(second), emit=True)
    doc = ctx.store.load_video(page.doc.id)
    assert (doc.width, doc.height, doc.duration, doc.has_audio) == (320, 120, 4, True)
    assert page.timeline.doc.duration == 4 and len(page.timeline.peaks) > 0
    assert not mix.exists() and ctx.store.load_project().videos[0].source_path == str(second)
    assert bool(ctx.store.load_segments(doc.id)) == (answer == "keep")
    assert probe(asr.extract_audio(ctx, doc)).duration == pytest.approx(4, abs=0.05)
    ctx.settings.render.video_codec = "libx264"
    ctx.settings.render.hwaccel_decode = False
    pipe = VideoPipeline(ctx, doc.id)
    pipe.run(["render"])
    assert probe(Path(pipe.doc.last_output)).duration == pytest.approx(4, abs=0.04)


def cache_voices(page):
    profile = ProviderProfile(kind="piper_local", options={"voice": "voice"})
    page.state.settings.tts_profiles = [profile]
    page.state.settings.default_tts_profile = profile.id
    for s in page.segments:
        s.tts_file = f"{s.id}.wav"
        s.tts_duration = 1
        s.tts_key = tts.segment_key(s, profile, "voice", page.doc.audio.speed)
        (page.state.store.tts_dir(page.doc.id) / s.tts_file).touch()
    page.mark_dirty()
    return profile


@pytest.mark.parametrize("answer", ["skip", "regenerate"])
def test_editor_queue_prompts_only_for_changed_voice(page, qapp, monkeypatch, answer):
    profile = cache_voices(page)
    page.segments[1].text = "new B"
    requests, created, mixed = [], [], []

    def decide(request):
        requests.append(request)
        request.answer = answer
        request.finished.set()

    def synth(ctx, doc, segments, targets, **kwargs):
        created.extend(s.id for s in targets)
        for s in targets:
            s.tts_key = tts.segment_key(s, profile, "voice", doc.audio.speed)
            s.tts_file = "new.wav"
        return len(targets), 0

    page.state.jobs.choiceRequested.connect(decide)
    monkeypatch.setattr(tts, "run_tts", synth)
    monkeypatch.setattr(runner, "run_mix", lambda ctx, doc, segments: mixed.extend(s.tts_file for s in segments))
    monkeypatch.setattr(runner, "run_render", lambda *a: "out.mp4")
    page.run_steps(["mix", "render"])
    job, = page.state.jobs.jobs
    deadline = time.monotonic() + 8
    while page.state.jobs.is_busy() and time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.005)
    assert job.state == DONE, job.logs
    assert len(requests) == 1 and requests[0].kind == "voice"
    assert mixed == ["1.wav", "new.wav" if answer == "regenerate" else "", "3.wav"]
    assert created == ([2] if answer == "regenerate" else [])


def test_blank_translation_voice_and_speed(page):
    cache_voices(page)
    ctx = page._ctx()
    a, b, c = page.segments
    a.text = ""
    b.voice = "other"
    assert [s.tts_file for s in tts.voices_for_mix(ctx, page.doc, page.segments)] == ["", "", "3.wav"]
    page.doc.audio.speed = 1.5
    assert tts.stale_voices(ctx, page.doc, page.segments) == [a, b, c]
    page.doc.tracks.dub = False
    assert not tts.stale_voices(ctx, page.doc, page.segments)


def test_cancel_stale_voice_does_not_invoke_provider(page, monkeypatch):
    cache_voices(page)
    page.segments[0].text = "changed"
    ctx = page._ctx()
    ctx.choose = lambda *_: ""
    synth = Mock()
    monkeypatch.setattr(tts, "run_tts", synth)
    with pytest.raises(tts.StopRequested):
        tts.voices_for_mix(ctx, page.doc, page.segments, save=Mock())
    synth.assert_not_called()


def test_bulk_clear_creates_one_snapshot(page):
    page.segment_action("clear_text", [1, 3])
    assert len(snapshots(page.state.store)) == 1
    assert [s.text for s in page.segments] == ["", "old B", ""]
