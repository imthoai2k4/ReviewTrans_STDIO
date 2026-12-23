from __future__ import annotations

import json

import pytest
from PyQt6 import QtCore, QtGui, QtWidgets

from reviewtrans.core.config import ProviderProfile, SettingsStore
from reviewtrans.core.context import (
    MAX_SUMMARY_CHARS, context_before_video, context_block, merge_update,
)
from reviewtrans.core.context_merge import apply_suggestions
from reviewtrans.core.geometry import wrap_text
from reviewtrans.core.models import Character, GlossaryEntry, ProjectContext, Segment, clone, from_dict, to_dict
from reviewtrans.core.pipeline import RunContext
from reviewtrans.core.pipeline import translate as pipeline
from reviewtrans.core.providers import ProviderError
from reviewtrans.core.providers.translate.base import IncompleteTranslation, LLMTranslator, TranslateJob, parse_items
from reviewtrans.core.raster import wrap_to_width
from reviewtrans.core.store import ProjectStore
from reviewtrans.ui.pages.projects import ContextTab
from reviewtrans.ui.state import AppState


@pytest.fixture
def context_run(home, tmp_path, monkeypatch):
    settings = SettingsStore().settings
    store, project = ProjectStore.create(tmp_path, "Quality")
    docs = [store.add_video(project, f"ep{i}.mp4") for i in (1, 2)]
    profile = ProviderProfile(kind="openai", options={"request_interval": 0})
    calls = []
    responses = []

    class LLM(LLMTranslator):
        def _call(self, system, prompt, key):
            calls.append(prompt)
            result = responses.pop(0) if responses else {"summary": "Diễn biến đã xác nhận."}
            return json.dumps(result() if callable(result) else result, ensure_ascii=False)

    monkeypatch.setattr(pipeline, "context_llm", lambda *_args: LLM(profile))
    return RunContext(store=store, project=project, settings=settings), docs, calls, responses


@pytest.mark.parametrize("count", [20, 50])
def test_project_instructions_only_sent_for_translation(context_run, monkeypatch, count):
    ctx, (doc, _), _, _ = context_run
    ctx.project.instructions = "Giữ lối xưng hô riêng của project XYZ."
    ctx.settings.translate_batch_size = 50
    ctx.store.save_context(ProjectContext(style_notes="Phim cổ trang."))
    lines = [Segment(id=i, source=f"原文{i}") for i in range(1, count + 1)]
    requests = []

    class RecordingLLM(LLMTranslator):
        def _call(self, system, prompt, key):
            requests.append(system + "\n" + prompt)
            if self.purpose == "context":
                return json.dumps({"summary": "Tập đầu."})
            return json.dumps([{"id": s.id, "text": f"Bản dịch {s.id}"} for s in lines])

    profile = ProviderProfile(kind="gemini", options={"request_interval": 0})
    monkeypatch.setattr(pipeline, "make_translator", lambda *_: RecordingLLM(profile))
    monkeypatch.setattr(pipeline, "context_llm", lambda *_: RecordingLLM(profile))
    pipeline.run_translate(ctx, doc, lines)
    pipeline.update_context(ctx, doc, lines)

    translation, update = requests
    assert ctx.project.instructions in translation
    assert ctx.project.instructions not in update
    assert "Phim cổ trang." in update
    assert lines[-1].source in update and f"Bản dịch {count}" in update


def test_context_cache_content_changes_force_and_old_episode_order(context_run):
    ctx, (first, second), calls, responses = context_run
    lines = [Segment(id=1, source="甲", text="Giáp")]
    second_lines = clone(lines)
    responses.append({"summary": "Tập đầu.", "core_summary": "Thông tin nền."})
    pipeline.update_context(ctx, first, lines)
    pipeline.update_context(ctx, first, lines)
    assert len(calls) == 1
    responses.append({"summary": "Tập sau."})
    pipeline.update_context(ctx, second, second_lines)
    lines[0].text = "Giáp đã sửa"
    responses.append({"summary": "Tập đầu đã sửa."})
    pipeline.update_context(ctx, first, lines)
    saved = ctx.store.load_context()
    assert saved.summary == "Tập sau." and saved.summary_video_id == second.id
    assert len(saved.episodes) == 2
    assert next(ep for ep in saved.episodes if ep.video_id == first.id).summary == "Tập đầu đã sửa."
    assert context_before_video(saved, first.id, [first.id, second.id]).summary == ""
    responses.append({"summary": "Tập đầu đã sửa."})
    pipeline.update_context(ctx, first, lines, force=True)
    assert len(calls) == 4
    assert ctx.store.load_context().summary == "Tập sau."
    responses.append({"summary": "Tập sau đã xét ngữ cảnh sửa đổi."})
    pipeline.update_context(ctx, second, second_lines)
    assert len(calls) == 5
    assert ctx.store.load_context().summary == "Tập sau đã xét ngữ cảnh sửa đổi."
    assert ctx.store.load_context().core_summary == "Thông tin nền."
    assert "Tập đầu đã sửa." in calls[-1]
    assert from_dict(ProjectContext, to_dict(saved)) == saved


def test_auto_update_preserves_concurrent_manual_fields_and_additions(context_run):
    ctx, (doc, _), _calls, responses = context_run

    def during_request():
        def manual(context):
            context.summary = "Nội dung người dùng vừa chốt."
            context.characters.append(Character(source="手动", target="Tên chỉnh tay", locked=True))
            return context
        ctx.store.update_context(manual)
        return {"summary": "Nội dung AI dựa trên bản cũ.", "glossary": [{"source": "宗门", "target": "tông môn", "evidence": [7]}]}

    responses.append(during_request)
    pipeline.update_context(ctx, doc, [Segment(id=7, source="宗门", text="tông môn")])
    saved = ctx.store.load_context()
    assert saved.summary == "Nội dung người dùng vừa chốt."
    assert saved.characters[0].target == "Tên chỉnh tay"
    assert saved.glossary[0].target == "tông môn"
    assert saved.revision >= 2


def test_oversize_summary_is_rewritten_without_saving_a_cutoff(context_run):
    ctx, (doc, _), calls, responses = context_run
    responses.extend([{"summary": "nguyên vẹn " * 500}, {"summary": "Tóm tắt hoàn chỉnh.", "core_summary": "Sự kiện nền."}])
    pipeline.update_context(ctx, doc, [Segment(id=1, source="甲", text="Giáp")])
    assert len(calls) == 2
    saved = ctx.store.load_context()
    assert saved.summary == "Tóm tắt hoàn chỉnh."
    assert saved.core_summary == "Sự kiện nền."
    assert "never by cutting characters" in calls[1]


def test_invalid_repair_keeps_old_context_and_does_not_mark_processed(context_run):
    ctx, (doc, _), _calls, responses = context_run
    old = ProjectContext(summary="Giữ nguyên nội dung này.")
    ctx.store.save_context(old)
    responses.extend([{"summary": "x" * (MAX_SUMMARY_CHARS + 1)}] * 2)
    with pytest.raises(ProviderError, match="không hợp lệ"):
        pipeline.update_context(ctx, doc, [Segment(id=1, source="甲", text="Giáp")])
    assert ctx.store.load_context() == old


def test_long_episode_sends_every_line_in_contiguous_chunks(context_run):
    ctx, (doc, _), calls, _responses = context_run
    lines = [Segment(id=i, source=f"line-{i}", text=f"translated-{i}") for i in range(1201)]
    pipeline.update_context(ctx, doc, lines)
    sent = []
    for prompt in calls:
        text = prompt.split("EPISODE LINES (JSON, in chronological order):\n")[1].split("\n\nReturn")[0]
        chunk = [json.loads(line) for line in text.splitlines()]
        assert len(chunk) <= 600
        sent.extend(item["id"] for item in chunk)
    assert sent == list(range(1201))


@pytest.mark.parametrize("bad", [{"summary": {}}, {"characters": "wrong"}, {"glossary": [3]}, {"characters": [{"source": "x", "evidence": ["1"]}]}])
def test_context_schema_rejects_before_mutation(bad):
    context = ProjectContext(summary="Original.")
    with pytest.raises(ValueError):
        merge_update(context, bad, "ep")
    assert context == ProjectContext(summary="Original.")


def test_evidence_canonical_names_and_explicit_review():
    context = ProjectContext(
        characters=[Character(source="林凡", target="Lâm Phàm", locked=True)],
        glossary=[GlossaryEntry(source="宗门", target="tông môn")],
    )
    merge_update(context, {
        "characters": [{"source": "林凡", "target": "Lin Fan", "evidence": [1]}],
        "glossary": [{"source": "宗门", "target": "môn phái", "evidence": [1]},
                     {"source": "幻想", "target": "tên bịa", "evidence": [1]},
                     {"source": "别名推测", "target": "tên suy đoán", "aliases": ["宗门"], "evidence": [1]},
                     {"source": "林凡", "target": "tên mâu thuẫn", "evidence": [1]}],
    }, "ep", segments=[Segment(id=1, source="林凡进入宗门")])
    assert context.characters[0].target == "Lâm Phàm"
    assert [(g.source, g.target) for g in context.glossary] == [("宗门", "tông môn")]
    assert len(context.suggestions) == 1 and context.suggestions[0].evidence == [1]
    stale = clone(context)
    stale.glossary[0].target = "người dùng đã sửa tiếp"
    assert apply_suggestions(stale, [0], accept=True) == 0
    context.glossary[0].locked = True
    assert apply_suggestions(context, [0], accept=True) == 0
    context.glossary[0].locked = False
    assert apply_suggestions(context, [0], accept=True) == 1
    assert context.glossary[0].target == "môn phái" and not context.suggestions
    assert "tông môn → môn phái" in context.changelog[-1].message


def test_relevant_context_keeps_speaker_aliases_main_roles_and_complete_instructions():
    instructions = "Quy tắc riêng phải giữ nguyên, không cắt từ."
    context = ProjectContext(
        core_summary="Các quan hệ quan trọng.", summary="Diễn biến gần đây.",
        characters=[Character(source="甲", target="Giáp", aliases=["đại huynh"]),
                    Character(source="乙", target="Ất", role="Nam chính"),
                    Character(source="丙", target="Bính")],
        glossary=[GlossaryEntry(source="宗门", target="tông môn"), GlossaryEntry(source="无关", target="không liên quan")],
    )
    block = context_block(context, instructions, texts=["đại huynh vào 宗门"], speakers=["甲"])
    assert "甲 => Giáp" in block and "乙 => Ất" in block
    assert "丙 => Bính" not in block and "无关" not in block
    assert "宗门 => tông môn" in block and instructions in block
    assert context.core_summary in block and context.summary in block


def test_ui_saves_only_manual_changes_and_keeps_background_additions(qapp, home, tmp_path):
    state = AppState(SettingsStore())
    state.create_project(tmp_path, "Concurrent UI")
    context = ProjectContext(characters=[Character(source="甲", target="Giáp", note="ghi chú ẩn", aliases=["A"], evidence_lines=[2])])
    state.store.save_context(context)
    tab = ContextTab(state)
    tab.load()
    try:
        tab.summary.setPlainText("Tóm tắt sửa tay.")
        def worker(latest):
            latest.glossary.append(GlossaryEntry(source="宗门", target="tông môn", auto=True))
            latest.characters[0].role = "Vai trò AI vừa bổ sung"
            return latest
        state.store.update_context(worker)
        state.contextChanged.emit()
        saved = state.store.load_context()
        assert saved.summary == "Tóm tắt sửa tay."
        assert saved.glossary[0].target == "tông môn"
        assert saved.characters[0].note == "ghi chú ẩn" and saved.characters[0].aliases == ["A"]
        assert saved.characters[0].role == "Vai trò AI vừa bổ sung"
        assert tab.glossary.rowCount() == 1
        assert tab.collect() == saved
    finally:
        tab.save_timer.stop()
        tab.close()
        state.jobs.shutdown()


def test_active_cell_edit_is_not_discarded_when_context_arrives(qapp, home, tmp_path):
    from PyQt6 import QtTest
    state = AppState(SettingsStore())
    state.create_project(tmp_path, "Active editor")
    state.store.save_context(ProjectContext(characters=[Character(source="甲", target="Original")]))
    tab = ContextTab(state)
    tab.load()
    tab.subtab_buttons[1].click()
    tab.show()
    tab.characters.editItem(tab.characters.item(0, 1))
    qapp.processEvents()
    editor = tab.characters.findChild(QtWidgets.QLineEdit)
    assert editor is not None
    editor.setText("Manual name")
    def worker(context):
        context.glossary.append(GlossaryEntry(source="宗门", target="tông môn"))
        return context
    state.store.update_context(worker)
    state.contextChanged.emit()
    assert tab._pending_external and editor.text() == "Manual name"
    QtTest.QTest.keyClick(editor, QtCore.Qt.Key.Key_Return)
    qapp.processEvents()
    tab.save()
    saved = state.store.load_context()
    assert saved.characters[0].target == "Manual name"
    assert saved.glossary[0].source == "宗门"
    tab.save_timer.stop()
    tab.close()
    state.jobs.shutdown()


@pytest.mark.parametrize("raw", [
    '[{"id":1,"text":"a"},{"id":1,"text":"b"}]',
    '[{"id":1,"text":"a"},{"id":3,"text":"b"}]',
    '[{"id":true,"text":"a"},{"id":2,"text":"b"}]',
    '[{"id":1,"text":null},{"id":2,"text":"b"}]',
    '[{"id":1,"text":""},{"id":2,"text":"b"}]',
    '[{"id":1,"text":"a"},{"id":2,"text":"b"},{"id":3,"text":"extra"}]',
    'a\nb',
])
def test_strict_translation_rejects_missing_duplicate_or_shifted_ids(raw):
    assert parse_items(raw, 2, strict=True) is None


def test_truncated_batches_split_with_speaker_duration_and_neighbour_context():
    calls = []
    class LLM(LLMTranslator):
        def _call(self, system, prompt, key):
            items = json.loads(prompt.split("Items (JSON):\n")[1].split("\n\nReturn")[0])
            calls.append((system, prompt, items))
            if len(items) > 1:
                raise IncompleteTranslation("length")
            return json.dumps([{"id": 1, "text": "VI:" + items[0]["text"]}])
    llm = LLM(ProviderProfile(options={"request_interval": 0}))
    job = TranslateJob(context_text="Chỉ xuất tiếng Việt.", speakers=["Giáp", "Ất"], durations=[1, 2], following=["câu sau"])
    assert llm.translate(["a", "b"], job) == ["VI:a", "VI:b"]
    singles = [items[0] for _system, _prompt, items in calls if len(items) == 1]
    assert [(i["speaker"], i["duration_seconds"]) for i in singles] == [("Giáp", 1), ("Ất", 2)]
    assert all(system.rfind("APPLICATION OUTPUT CONTRACT") > system.find("Chỉ xuất tiếng Việt") for system, _prompt, _items in calls)
    assert "a => VI:a" in calls[-1][1]


def test_invalid_single_translation_never_falls_back_to_unstructured_text():
    class LLM(LLMTranslator):
        def _call(self, *_args):
            return 'This is an incomplete response'
    with pytest.raises(ProviderError, match="không lưu"):
        LLM(ProviderProfile(options={"request_interval": 0})).translate(["source"], TranslateJob())


def test_pipeline_does_not_zip_or_save_partial_batch(context_run, monkeypatch):
    ctx, (doc, _), _calls, _responses = context_run
    class ShortTranslator:
        uses_context = False
        max_batch = 200
        profile = ProviderProfile(kind="test")
        model = "fake"
        def translate(self, lines, job):
            return ["only one"]
    monkeypatch.setattr(pipeline, "make_translator", lambda *_args: ShortTranslator())
    segments = [Segment(id=1, source="a", text="old-a"), Segment(id=2, source="b", text="old-b")]
    with pytest.raises(ProviderError):
        pipeline.translate_segments(ctx, doc, segments, segments)
    assert [s.text for s in segments] == ["old-a", "old-b"]


def test_translation_of_missing_lines_keeps_separate_groups_and_speakers(context_run, monkeypatch):
    ctx, (doc, _), _calls, _responses = context_run
    captured = []
    class LLM(LLMTranslator):
        def _call(self, system, prompt, key):
            items = json.loads(prompt.split("Items (JSON):\n")[1].split("\n\nReturn")[0])
            captured.append((items, prompt))
            return json.dumps([{"id": item["id"], "text": "VI:" + item["text"]} for item in items])
    monkeypatch.setattr(pipeline, "make_translator", lambda *_args: LLM(ProviderProfile(options={"request_interval": 0})))
    segments = [Segment(id=i, source=f"s{i}", text=f"keep{i}" if i % 2 == 0 else "", speaker=f"speaker{i}") for i in range(5)]
    pipeline.run_translate(ctx, doc, segments)
    assert [len(items) for items, _prompt in captured] == [1, 1]
    assert [items[0]["speaker"] for items, _prompt in captured] == ["speaker1", "speaker3"]
    assert [s.text for s in segments] == ["keep0", "VI:s1", "keep2", "VI:s3", "keep4"]
    assert "s0 => keep0" in captured[0][1] and '"s2"' in captured[0][1]


def test_openai_length_stop_is_rejected_even_when_json_looks_complete(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    import openai
    from reviewtrans.core.providers.translate.llm import OpenAICompatTranslator
    client = Mock()
    client.chat.completions.create.return_value = SimpleNamespace(choices=[SimpleNamespace(
        finish_reason="length", message=SimpleNamespace(content='[{"id":1,"text":"unfinished"}]'),
    )])
    monkeypatch.setattr(openai, "OpenAI", lambda **_kwargs: client)
    llm = OpenAICompatTranslator(ProviderProfile(options={"request_interval": 0}))
    with pytest.raises(IncompleteTranslation):
        llm._call("system", "prompt", "test")


def test_wrap_keeps_vietnamese_words_intact_even_with_cjk(qapp):
    assert wrap_text("nghiêng", 2) == "nghiêng"
    text = "nghiêng mình chào 林凡 rồi quyết tâm tu luyện"
    assert wrap_text(text, 5).split() == text.split()
    assert "nghiêng" in wrap_text(text, 5).splitlines()
    font = QtGui.QFont("Arial", 12)
    lines = wrap_to_width("nghiêng mình", font, 8)
    assert lines == ["nghiêng", "mình"]
    assert wrap_to_width("MinhMinh修仙", font, 8) == ["MinhMinh修仙"]


def test_translation_srt_and_ass_preserve_each_cue_and_whole_words(context_run, monkeypatch):
    from reviewtrans.core.ass import build_ass
    from reviewtrans.core.models import SubtitleStyle
    from reviewtrans.core.srt import parse_srt, render_srt
    ctx, (doc, _), _calls, _responses = context_run
    translations = {"林凡决定修炼。": "Lâm Phàm quyết tâm tu luyện.", "他进入宗门。": "Chàng bước vào tông môn."}
    class LLM(LLMTranslator):
        def _call(self, system, prompt, key):
            items = json.loads(prompt.split("Items (JSON):\n")[1].split("\n\nReturn")[0])
            return json.dumps([{"id": i["id"], "text": translations[i["text"]]} for i in items], ensure_ascii=False)
    monkeypatch.setattr(pipeline, "make_translator", lambda *_args: LLM(ProviderProfile(options={"request_interval": 0})))
    segments = [Segment(id=i + 1, start=i * 2, end=i * 2 + 1.5, source=source) for i, source in enumerate(translations)]
    pipeline.run_translate(ctx, doc, segments)
    assert [s.text for s in segments] == list(translations.values())
    srt = render_srt((s.start, s.end, s.text) for s in segments)
    assert parse_srt(srt) == [(s.start, s.end, s.text) for s in segments]
    ass = build_ass(segments, SubtitleStyle(max_chars_per_line=3), 1920, 1080)
    assert "quyết" in ass and "luyện." in ass and "bước" in ass
    assert [s.text for s in segments] == list(translations.values())
