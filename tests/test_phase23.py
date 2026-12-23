"""Rút gọn không cần gọi dịch vụ bên ngoài."""
import json
import math
import shutil
import wave
from array import array
from dataclasses import replace

import pytest
from PyQt6 import QtCore, QtWidgets

from reviewtrans.core.audio_quality import inspect_wav
from reviewtrans.core.config import ProviderProfile, SettingsStore, default_settings
from reviewtrans.core.models import Character, ProjectContext, Segment, VideoDoc, clone
from reviewtrans.core.pipeline import RunContext, qc, shorten, translate, tts
from reviewtrans.core.pipeline.mix import plan_clips
from reviewtrans.core.pipeline.runner import VideoPipeline
from reviewtrans.core.proc import MediaInfo
from reviewtrans.core.providers.translate.base import LLMTranslator
from reviewtrans.core.store import ProjectStore
from reviewtrans.ui.pages import editor, projects
from reviewtrans.ui.state import AppState
from reviewtrans.ui.widgets import provider_field
from reviewtrans.ui.widgets.shorten import ShortenDialog

LONG = "Anh nhất định phải rời khỏi nơi này ngay lập tức."
SHORT = "Anh phải đi ngay."


@pytest.fixture
def audio(monkeypatch):
    calls = []
    lengths = {LONG: 2.6, SHORT: 1.12}

    class FakeVoice:
        voice = "test"

        def list_voices(self, language):
            return [("test", "Test")]

        def synthesize(self, text, voice, speed, base, stop):
            calls.append(text)
            duration = lengths.get(text, 1.0)
            if not duration:
                raise RuntimeError("Không có âm thanh")
            path = base.with_suffix(".wav")
            with wave.open(str(path), "wb") as f:
                f.setparams((1, 2, 8000, 0, "NONE", ""))
                f.writeframes(array("h", (int(8000 * math.sin(i * 0.4))
                                           for i in range(round(8000 * duration)))).tobytes())
            return path

    monkeypatch.setattr(tts, "create_tts", lambda _: FakeVoice())
    monkeypatch.setattr(editor, "create_tts", tts.create_tts)
    monkeypatch.setattr(provider_field, "create_tts", tts.create_tts)
    monkeypatch.setattr(tts, "_convert_to_wav", lambda src, dst, ctx: shutil.copyfile(src, dst))
    monkeypatch.setattr(tts, "probe", lambda path: MediaInfo(duration=inspect_wav(path).duration, has_audio=True))
    return calls, lengths


@pytest.fixture
def example(home, tmp_path, audio):
    store, project = ProjectStore.create(tmp_path, "Fit")
    project.auto_shorten = True
    project.instructions = "PROJECT-ONLY"
    doc = store.add_video(project, "file.mp4")
    doc.width, doc.height, doc.duration = 320, 240, 90
    doc.audio.max_speed = 1.25
    store.save_video(doc)
    settings = default_settings()
    settings.tts_profiles[0].kind = "openai_speech"
    settings.translate_profiles[0].options = {"request_interval": 0}
    return RunContext(store, project, settings), doc


def test_schedule_and_qc_agree_on_origin_and_recovery(example):
    ctx, doc = example
    lines = [Segment(i, i-1, i, text="A", tts_file="a.wav", tts_duration=d)
             for i, d in enumerate([2.25, 1.1, 0.35, 0.5], 1)]
    doc.audio.use_gap = False
    a, b, c, d = plan_clips(doc, lines)
    assert a.too_long and a.excess == pytest.approx(.8)
    assert b.needed > b.limit and not b.too_long and b.delayed_by == c.delayed_by == 1
    assert d.delay == 0
    issues, _ = qc.check_lines(ctx, doc, lines, ProjectContext(), deep=False)
    assert [issue.segment.id for issue in issues if issue.kind == "Vượt tốc độ"] == [1]
    assert all("#1" in issue.detail for issue in issues if issue.kind == "Giọng bị trễ")
    assert "Cần rút gọn" in editor.format_duration_status(a.segment, clip=a)[0]
    assert "Trễ" in editor.format_duration_status(b.segment, clip=b)[0]


def test_gap_natural_mode_last_line_and_overlap():
    doc = VideoDoc(duration=3)
    doc.audio.max_speed = 1.1
    a = Segment(1, 0, 1, tts_file="first", tts_duration=1.5)
    b = Segment(2, 2, 2.5, tts_file="last", tts_duration=1.3)
    x, y = plan_clips(doc, [b, a])
    assert not x.too_long and x.tempo == 1 and y.too_long
    assert "Vừa khớp" in editor.format_duration_status(a, clip=x)[0]
    doc.audio.use_gap = False
    assert plan_clips(doc, [a, b])[0].too_long
    doc.audio.fit_mode = "natural"
    assert not plan_clips(doc, [a, b])[0].too_long
    a.tts_duration = 2.2
    x, y = plan_clips(doc, [a, b])
    assert x.too_long and x.tempo == 1 and y.delay == 0
    a.end = 2.1
    x = plan_clips(doc, [a, b])[0]
    assert x.timing_conflict and not x.too_long


@pytest.mark.parametrize("count", [20, 40, 50])
@pytest.mark.parametrize("enabled", [False, True])
def test_two_requests_auto_reuse_and_restore(example, audio, monkeypatch, count, enabled):
    ctx, doc = example
    ctx.project.auto_shorten = enabled
    store = ctx.store
    requests = []
    sentences = [Segment(i, (i-1)*1.5, i*1.5-.2, source=f"原文{i}") for i in range(1, count+1)]
    store.save_segments(doc.id, sentences)

    class Fake(LLMTranslator):
        def _call(self, system, prompt, key):
            requests.append(system + prompt)
            if self.purpose == "context":
                return json.dumps({"summary": "Tập một.", "shortened": [
                    {"id": 1, "text": SHORT}, {"id": 2, "text": "Chào."}]})
            return json.dumps([{"id": s.id, "text": LONG if s.id == 1 else "Xin chào."} for s in sentences])

    monkeypatch.setattr(translate, "create_translator", Fake)
    VideoPipeline(ctx, doc.id).run(["translate", "context", "tts"])
    first, second = requests
    assert "PROJECT-ONLY" in first and "PROJECT-ONLY" not in second
    assert ('"shortened"' in second) == enabled
    assert len(audio[0]) == count + int(enabled)
    saved = store.load_segments(doc.id)
    assert saved[0].text == (SHORT if enabled else LONG)
    assert saved[1].text == "Xin chào." and not saved[1].shortening
    VideoPipeline(ctx, doc.id).run(["context", "tts"])
    assert len(requests) == 2 and len(audio[0]) == count + int(enabled)
    if enabled:
        old = shorten.restored(saved[0])
        assert old.text == LONG and tts.tts_path(ctx, doc, old)
        assert old.tts_file != saved[0].tts_file and not shorten.restored(replace(saved[0], locked=True))
        assert not shorten.restored(replace(saved[0], text="Edited"))
        saved[0] = old
        store.save_segments(doc.id, saved)
        VideoPipeline(ctx, doc.id).run(["context", "tts"])
        assert len(requests) == 2 and len(audio[0]) == count + 1


@pytest.mark.parametrize("invalid", [None, {}, [], [{"id": 1, "text": SHORT}]*2,
                                     [{"id": True, "text": SHORT}], [{"id": 1, "text": []}],
                                     [{"id": 54, "text": SHORT}], [{"id": 1, "text": " "}]])
def test_bad_optional_response_is_ignored(invalid):
    assert not shorten.alternatives({"shortened": invalid}, {1: 1.2})


@pytest.mark.parametrize("bad", ["Nam có 100 đồng.", "Nam không có 20 đồng.", "Không có 100 đồng.", "???"])
def test_keep_name_numbers_and_negation(bad):
    context = ProjectContext(characters=[Character(source="南", target="Nam")])
    assert not shorten.preserves_details("Nam nhất định không thể có 100 đồng.", bad, context, "vi")


@pytest.mark.parametrize("reason", ["locked", "fits", "old", "error", "still_long", "no_dub", "off"])
def test_do_not_replace_good_voice_or_repeat_trials(example, audio, reason):
    ctx, doc = example
    calls, lengths = audio
    s = Segment(1, 0, 1.3, "原文", LONG)
    doc.audio.use_gap = False
    lines = [s]
    shorten.remember(lines, {1: SHORT}, ProjectContext(), "vi")
    if reason == "locked":
        s.locked = True
    if reason == "fits":
        lengths[LONG] = 1.6
    if reason == "old":
        s.source = "Changed"
    if reason == "error":
        lengths[SHORT] = 0
    if reason == "still_long":
        lengths[SHORT] = 2.1
    if reason == "no_dub":
        doc.tracks.dub = False
    if reason == "off":
        ctx.project.auto_shorten = False
    assert tts.run_tts(ctx, doc, lines) == (1, 0)
    old = s.tts_file
    for _ in range(2):
        assert not shorten.auto_shorten(ctx, doc, lines)
    assert calls.count(SHORT) == int(reason in ("error", "still_long"))
    assert s.tts_file == old and s.text == LONG and tts.tts_path(ctx, doc, s)
    assert [p.name for p in ctx.store.tts_dir(doc.id).glob("*.wav")] == [old]


@pytest.fixture
def page(home, tmp_path, qapp, monkeypatch, audio):
    state = AppState(SettingsStore())
    state.settings.player_backend = "qt"
    state.settings.tts_profiles = [ProviderProfile(kind="openai_speech")]
    state.settings.default_tts_profile = state.settings.tts_profiles[0].id
    state.create_project(tmp_path, "UI")
    doc = state.store.add_video(state.project, "none.mp4")
    doc.width, doc.height, doc.duration = 320, 240, 8
    doc.audio.max_speed = 1.25
    state.store.save_video(doc)
    window = QtWidgets.QMainWindow()
    widget = editor.EditorPage(state, window)
    window.setCentralWidget(widget)
    monkeypatch.setattr(widget, "schedule_remix", lambda *a, **kw: None)
    lines = [Segment(1, 0, 1.2, "原文", LONG), Segment(2, 1.5, 3, "你好", "Xin chào.")]
    tts.run_tts(widget._ctx(), doc, lines)
    state.store.save_segments(doc.id, lines)
    widget.open_video(doc.id)
    widget._on_segment_clicked(1, seek=False)
    widget._refresh_tts_status()
    yield widget
    state.jobs.shutdown()
    widget.shutdown()
    qapp.processEvents()
    window.close()


@pytest.mark.parametrize("apply", [False, True])
def test_editor_preview_cancel_apply_and_undo(page, audio, monkeypatch, apply):
    calls, _ = audio
    original = clone(page.segments)
    page.status_filter.set_value("shorten")
    assert page.table.visible_count() == 1
    errors = []
    monkeypatch.setattr(editor, "info", lambda *args: errors.append(args[1]))
    def try_dialog(self):
        self.edit.setPlainText(SHORT)
        self.start()
        timer = QtCore.QTimer(self)
        def check():
            if self.task is None:
                timer.stop()
                if self.apply.isEnabled() and apply:
                    self.accept()
                else:
                    self.reject()
        timer.timeout.connect(check)
        timer.start(20)
        timeout = QtCore.QTimer(self, singleShot=True, interval=5000, timeout=self.reject)
        timeout.start()
        return QtWidgets.QDialog.exec(self)

    monkeypatch.setattr(ShortenDialog, "exec", try_dialog)
    page.segment_action("shorten", [1])
    assert not errors and calls.count(SHORT) == 1
    assert len(list(page.state.store.tts_dir(page.doc.id).glob("*.wav"))) == 2 + int(apply)
    if apply:
        assert page.segments[0].text == SHORT
        assert page.table.visible_count() == 0
        page.status_filter.set_value("shortened")
        assert page.table.visible_count() == 1
        page.segment_action("undo_shorten", [1])
    assert not errors and calls.count(SHORT) == 1
    assert page.segments == original == page.state.store.load_segments(page.doc.id)


def test_checkbox_persists_and_old_projects_default_off(page):
    tab = projects.ProjectSettingsTab(page.state)
    tab.load()
    assert not tab.auto_shorten.isChecked()
    tab.auto_shorten.setChecked(True)
    assert page.state.store.load_project().auto_shorten
    tab.close()


def test_follow_delay_clears_filters(page):
    page._on_segment_clicked(2, seek=False)
    assert not page.segment_panel.go_cause.isHidden()
    page.search.setText("Xin chào")
    page.segment_panel.go_cause.click()
    assert page._selected_segment == 1 and not page.search.text()


def test_measure_previous_episode_matching_voice_only(example):
    ctx, first = example
    samples = [Segment(i, text="Xin chào.") for i in range(1, 4)]
    tts.run_tts(ctx, first, samples)
    ctx.store.save_segments(first.id, samples)
    second = ctx.store.add_video(ctx.project, "second.mp4")
    second.duration = 1
    second.audio.max_speed = 1.25
    lines = [Segment(1, 0, 1, "原文", "Đi ngay đi.")]
    assert shorten.predict(ctx, second, lines, ProjectContext()) == {1: 1.25}
    lines[0].voice = "other"
    assert not shorten.predict(ctx, second, lines, ProjectContext())


def test_locked_and_old_data_cannot_be_overwritten(example):
    ctx, doc = example
    original = [Segment(1, text=LONG)]
    current = [replace(original[0], locked=True)]
    ctx.store.save_segments(doc.id, current)
    assert not ctx.store.save_if_unchanged(doc.id, original, [Segment(1, text=SHORT)])
    assert ctx.store.load_segments(doc.id) == current
