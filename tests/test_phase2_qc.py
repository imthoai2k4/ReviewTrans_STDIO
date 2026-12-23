from collections import Counter
from array import array
from dataclasses import replace
from pathlib import Path
import subprocess
from unittest.mock import Mock
import wave

import pytest
from PyQt6 import QtCore, QtTest, QtWidgets

from reviewtrans.core import models
from reviewtrans.core.config import ProviderProfile, SettingsStore
from reviewtrans.core.models import GlossaryEntry, Segment
from reviewtrans.core.paths import find_tool
from reviewtrans.core.pipeline import RunContext, qc, runner, translate, tts
from reviewtrans.core.proc import MediaInfo, StopRequested, run_checked
from reviewtrans.ui.pages.editor import EditorPage
from reviewtrans.ui.state import AppState
from reviewtrans.ui.widgets.qc import QCDialog


def voice(ctx, doc, line, name="ok.wav", duration=1.8):
    folder = ctx.store.tts_dir(doc.id)
    with wave.open(str(folder / name), "wb") as stream:
        stream.setparams((1, 2, 8000, 0, "NONE", ""))
        stream.writeframes(b"\x00\x10\x00\xf0" * round(duration * 4000))
    profile = ctx.settings.tts_profiles[0]
    return replace(line, tts_file=name, tts_duration=duration,
                   tts_key=tts.segment_key(line, profile, "sample", doc.audio.speed))


@pytest.fixture
def batch(home, tmp_path, monkeypatch, qapp):
    state = AppState(SettingsStore())
    state.settings.player_backend = "qt"
    state.create_project(tmp_path, "QC")
    profile = ProviderProfile(kind="piper_local", options={"voice": "sample"})
    state.settings.tts_profiles = [profile]
    state.settings.default_tts_profile = profile.id
    ctx = RunContext(state.store, state.project, state.settings)
    store = ctx.store
    media = MediaInfo(duration=10, width=320, height=240, has_video=True, has_audio=False)
    monkeypatch.setattr(qc, "probe", lambda path: media)
    docs = []
    for name in "ABCD":
        path = tmp_path / f"{name}.mp4"
        if name != "D":
            path.write_bytes(b"test")
        docs.append(store.add_video(ctx.project, str(path), media))
    a, b, c, d = docs
    b.tracks.dub = False
    c.audio.use_gap = False
    c.audio.max_speed = 1.2
    store.save_video(b)
    store.save_video(c)
    line = Segment(1, 0, 2, "快走", "Đi thôi")
    store.save_segments(a.id, [voice(ctx, a, line)])
    store.save_segments(b.id, [
        replace(line, text=""), Segment(2, 1.5, 3, "师父", "Xin chào 师父"),
        Segment(3, 9, 11, "我", "Tôi"),
    ])
    store.save_segments(c.id, [
        line, replace(voice(ctx, c, replace(line, id=2, start=2, end=4), "old.wav"), text="Đổi rồi"),
        voice(ctx, c, replace(line, id=3, start=5, end=6)),
    ])
    yield state, ctx, [doc.id for doc in docs]
    state.jobs.shutdown()


def test_scan_counts_per_video_no_writes_or_synthesis(batch, monkeypatch):
    state, ctx, ids = batch
    monkeypatch.setattr(tts, "run_tts", lambda *a, **kw: pytest.fail("Unexpected synthesis"))
    monkeypatch.setattr(translate, "make_translator", lambda *a: pytest.fail("Unexpected translation"))

    def tree():
        return {p: p.stat().st_mtime_ns for p in ctx.store.root.rglob("*")}

    before = tree()
    reports = qc.scan(ctx, ids)
    assert tree() == before
    assert [r.blocked for r in reports] == [False, False, False, True]
    assert [Counter(i.kind for i in r.issues) for r in reports] == [
        {}, {"Chưa dịch": 1, "Chồng phụ đề": 2, "Còn chữ nguồn": 1, "Ngoài video": 1},
        {"Thiếu giọng": 1, "Giọng cũ": 1, "Vượt tốc độ": 1}, {"Thiếu video nguồn": 1},
    ]
    for vid in ids[1:3]:
        doc = ctx.store.load_video(vid)
        ctx.store.save_segments(vid, [voice(ctx, doc, Segment(1, 0, 2, "快走", "Đi thôi"))])
    assert [len(r.issues) for r in qc.scan(ctx, ids)] == [0, 0, 0, 1]


def test_timing_scripts_and_locked_names(batch):
    _, ctx, ids = batch
    doc = ctx.store.load_video(ids[0])
    context = ctx.store.load_context()
    context.glossary.append(GlossaryEntry(source="明", target="明", locked=True))
    a = Segment(1, 0, 1, "明", "Anh 明", tts_file="one.wav", tts_duration=1.5)
    b = Segment(2, 2, 3, "来", "Đến", tts_file="two.wav", tts_duration=1)

    def kinds(lines):
        return Counter(i.kind for i in qc.check_lines(ctx, doc, lines, context, deep=False)[0])

    doc.audio.max_speed = 1.1
    assert not kinds([b, a])
    doc.audio.use_gap = False
    assert kinds([a, b]) == {"Vượt tốc độ": 1}
    doc.audio.fit_mode = "natural"
    assert kinds([replace(a, tts_duration=2.7), b]) == {"Chồng giọng": 2}
    doc.tracks.dub = False
    ctx.project.target_language = "ja"
    assert kinds([replace(a, text="今日", end=8), b, Segment(3, 4, 5)]) == {"Chồng phụ đề": 3}
    assert kinds([replace(a, end=0)]) == {"Sai thời gian": 1}


def test_bad_audio_corrupt_json_and_output_error_are_local(batch, tmp_path):
    _, ctx, ids = batch
    (ctx.store.tts_dir(ids[0]) / "ok.wav").write_bytes(b"bad audio")
    bad = ctx.store.video_dir(ids[1]) / "segments.json"
    bad.write_text("[")
    ctx.project.output_dir = str(tmp_path / "A.mp4")
    a, b, c, d = qc.scan(ctx, ids)
    assert {i.kind for i in a.issues} == {"Lỗi giọng", "Đường dẫn không ghi được"}
    assert a.blocked and b.blocked and c.blocked and d.blocked
    assert bad.read_text() == "["
    ctx.stop_event.set()
    with pytest.raises(StopRequested):
        qc.scan(ctx, ids)


def test_estimate_warns_but_only_no_free_space_stops_export(batch, monkeypatch, tmp_path):
    _, ctx, ids = batch
    usage = Mock(free=100)
    monkeypatch.setattr(qc.shutil, "disk_usage", lambda folder: usage)
    report, = qc.scan(ctx, ids[:1])
    assert not report.blocked and [i.kind for i in report.issues] == ["Dung lượng trống"]
    usage.free = 0
    report, = qc.scan(ctx, ids[:1])
    assert report.blocked
    doc = ctx.store.load_video(ids[0])
    with pytest.raises(ValueError, match="Dung lượng trống"):
        qc.check_export(ctx, doc, [], tmp_path)


def test_fast_export_checks_without_audio_scan_or_network(batch, monkeypatch, tmp_path):
    _, ctx, ids = batch
    doc = ctx.store.load_video(ids[0])
    monkeypatch.setattr(qc, "audio_quality_error", lambda *a: pytest.fail("Unexpected WAV scan"))
    ctx.log = Mock()
    lines = ctx.store.load_segments(doc.id)
    qc.check_export(ctx, doc, [*lines, Segment(2, 4, 6, "未译")], tmp_path)
    assert "Chưa dịch (1)" in ctx.log.call_args.args[0]
    with pytest.raises(ValueError, match="Sai thời gian"):
        qc.check_export(ctx, doc, [Segment(2, 6, 4)], tmp_path)


def test_segment_schema_is_reused_without_sharing_content(monkeypatch):
    models._field_types.cache_clear()
    hints = Mock(wraps=models.get_type_hints)
    monkeypatch.setattr(models, "get_type_hints", hints)
    first = models.from_dict(Segment, {"id": "1", "text": "first", "start": "2.5", "locked": True})
    second = models.from_dict(Segment, {"id": "2", "start": "bad", "extra": "ignored"})
    assert first == Segment(id=1, text="first", start=2.5, locked=True)
    assert second == Segment(id=2)
    hints.assert_called_once_with(Segment)


def test_translation_only_does_not_run_qc_or_read_wavs(batch, monkeypatch):
    _, ctx, ids = batch
    fake = Mock(max_batch=200, uses_context=True, profile=ctx.settings.translate_profiles[0], model="sample")
    fake.thinking_mode.return_value = ""
    fake.translate.side_effect = lambda lines, job: ["Đã dịch"] * len(lines)
    monkeypatch.setattr(translate, "make_translator", lambda *a: fake)
    for name in ("scan", "check_lines", "audio_quality_error", "probe"):
        monkeypatch.setattr(qc, name, lambda *a, **kw: pytest.fail("Unexpected QC during translation"))
    ctx.store.save_segments(ids[0], [Segment(i, i, i + 1, "你好") for i in range(1, 601)])
    runner.VideoPipeline(ctx, ids[0]).run(["translate"])
    assert [len(c.args[0]) for c in fake.translate.call_args_list] == [200, 200, 200]


@pytest.mark.parametrize("change", ["unchanged", "time", "voice", "music", "source", "mix", "missing", "pause"])
def test_resume_only_remixes_changed_inputs(batch, monkeypatch, change):
    _, ctx, ids = batch
    store, vid = ctx.store, ids[0]
    doc = store.load_video(vid)
    music = store.root / "music.wav"
    music.write_bytes(b"music")
    doc.audio.bgm_path = str(music)
    store.save_video(doc)
    target = store.cache_dir(vid) / "mix.wav"
    mix = Mock(side_effect=lambda *args: target.write_bytes(b"mixed"))
    monkeypatch.setattr(runner, "run_mix", mix)
    failure = StopRequested if change == "pause" else RuntimeError
    monkeypatch.setattr(runner, "run_render", Mock(side_effect=[failure(), "out.mp4"]))
    first = runner.VideoPipeline(ctx, vid)
    with pytest.raises(failure):
        first.run(["render"])
    assert first.checkpoint.completed_steps == {"mix"}
    if change == "time":
        line, = store.load_segments(vid)
        store.save_segments(vid, [replace(line, start=0.1)])
    elif change == "voice":
        (store.tts_dir(vid) / "ok.wav").write_bytes(b"other")
    elif change == "source":
        Path(doc.source_path).write_bytes(b"updated source")
    elif change == "music":
        music.write_bytes(b"new music")
    elif change == "mix":
        target.write_bytes(b"outside change")
    elif change == "missing":
        target.unlink()
    retry = runner.VideoPipeline(ctx, vid)
    retry.checkpoint = first.checkpoint
    retry.run(["render"], start_at="" if change == "pause" else "render")
    assert mix.call_count == (1 if change in ("unchanged", "pause") else 2)
    assert retry.doc.stage("mix") == retry.doc.stage("render") == "done"


def test_render_retry_matches_new_voice_and_subtitles(batch):
    _, ctx, ids = batch
    ffmpeg = find_tool("ffmpeg")
    if not ffmpeg or not find_tool("ffprobe"):
        pytest.skip("Cần FFmpeg và FFprobe")
    store, vid = ctx.store, ids[0]
    doc = store.load_video(vid)
    doc.tracks.subtitles = False
    doc.duration = 2
    store.save_video(doc)
    ctx.settings.render.video_codec = "libx264"
    ctx.settings.render.hwaccel_decode = False

    def make(spec, target):
        run_checked([str(ffmpeg), "-v", "error", "-y", "-f", "lavfi", "-i", spec, str(target)], "Tạo mẫu")

    make("color=s=320x240:r=25:d=2", doc.source_path)
    def tone(hz, text):
        s = Segment(1, 0, 1.5, "原", text, tts_duration=1.5, tts_file=f"{hz}.wav")
        make(f"sine=frequency={hz}:duration=1.5", store.tts_dir(vid) / s.tts_file)
        s.tts_key = tts.segment_key(s, ctx.settings.tts_profiles[0], "sample", doc.audio.speed)
        store.save_segments(vid, [s])

    tone(440, "old")
    ctx.project.output_dir = doc.source_path
    first = runner.VideoPipeline(ctx, vid)
    with pytest.raises(OSError):
        first.run(["render"])
    assert first.doc.stage("mix") == "done" and first.doc.stage("render") == "error"
    ctx.project.output_dir = ""
    tone(880, "new")
    retry = runner.VideoPipeline(ctx, vid)
    retry.doc.mark_stale_from("mix")
    retry.checkpoint = first.checkpoint
    retry.run(["render"], start_at="render")
    out = Path(retry.doc.last_output)
    assert out.with_suffix(".srt").read_text(encoding="utf-8").strip().endswith("new")
    data = subprocess.check_output([str(ffmpeg), "-v", "error", "-ss", "0.25", "-i", str(out),
                                    "-t", "1", "-ac", "1", "-ar", "16000", "-f", "s16le", "-"])
    samples = array("h", data)
    assert sum(a <= 0 < b for a, b in zip(samples, samples[1:])) == pytest.approx(880, abs=3)


def test_dialog_opens_right_episode_and_clears_filters(batch, qapp, monkeypatch):
    state, ctx, ids = batch
    window = QtWidgets.QMainWindow()
    editor = EditorPage(state, window)
    window.setCentralWidget(editor)
    monkeypatch.setattr(editor, "schedule_remix", lambda *args, **kwargs: None)
    monkeypatch.setattr(editor, "_load_waveform", lambda: None)
    monkeypatch.setattr(editor.backend, "load", lambda *a: None)
    dialog = QCDialog(state, ids, True, window)
    try:
        editor.search.setText("absent")
        editor.status_filter.set_value("locked")
        dialog.show()
        dialog.start()
        for _ in range(300):
            QtTest.QTest.qWait(10)
            if not dialog.task:
                break
        assert "8 cảnh báo" in dialog.summary.text()
        dialog.video.set_value(ids[1])
        dialog.kind.set_value("Còn chữ nguồn")
        assert dialog.model.rowCount() == 1
        pos = dialog.table.visualRect(dialog.model.index(0, 1)).center()
        QtTest.QTest.mouseClick(dialog.table.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=pos)
        assert editor.doc.id == ids[1] and editor.table.selected_ids() == [2]
        assert editor.table.visible_count() == 3
        assert dialog.ids == ids
    finally:
        dialog.reject()
        editor.shutdown()
        window.close()
        qapp.processEvents()
