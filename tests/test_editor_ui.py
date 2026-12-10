from __future__ import annotations

from reviewtrans.core.config import SettingsStore, builtin_presets
from reviewtrans.core.models import Segment
from reviewtrans.ui.pages import editor as editor_module
from reviewtrans.ui.pages.editor import BUILTIN_PRESET_NAMES, EditorPage, SegmentInspector, format_duration_status
from reviewtrans.ui.state import AppState
from reviewtrans.ui.theme import DANGER, SUCCESS, TEXT_DIM, WARNING
from reviewtrans.ui.widgets.segment_table import SegmentTable


def test_segment_table_status_filters_and_search(qapp):
    table = SegmentTable()
    segs = [
        Segment(id=1, start=0.0, end=2.0, source="你好", text="Xin chào", tts_duration=1.5),
        Segment(id=2, start=2.0, end=4.0, source="谢谢", text="", tts_duration=0.0),
        Segment(id=3, start=4.0, end=6.0, source="快走", text="Đi nhanh lên nào", tts_duration=2.8, locked=True),
        Segment(id=4, start=6.0, end=8.0, source="再见", text="Tạm biệt", tts_duration=1.6),
    ]
    table.model_.set_segments(segs)
    table.model_.set_tts_status({1: "ok", 2: "missing", 3: "fast", 4: "stale"})

    assert table.visible_count() == 4

    table.set_status_filter("untranslated")
    assert [table.segment_at(table.proxy.index(r, 0)).id for r in range(table.visible_count())] == [2]

    table.set_status_filter("missing_tts")
    assert [table.segment_at(table.proxy.index(r, 0)).id for r in range(table.visible_count())] == [2, 4]

    table.set_status_filter("over_duration")
    assert [table.segment_at(table.proxy.index(r, 0)).id for r in range(table.visible_count())] == [3]

    table.set_status_filter("locked")
    assert [table.segment_at(table.proxy.index(r, 0)).id for r in range(table.visible_count())] == [3]

    table.set_status_filter("missing_tts")
    table.set_filter("Tạm")
    assert [table.segment_at(table.proxy.index(r, 0)).id for r in range(table.visible_count())] == [4]


def test_format_duration_status_and_inspector_debounce(qapp):
    ok_seg = Segment(id=1, start=0.0, end=2.0, text="Ngắn", tts_duration=1.8)
    warn_seg = Segment(id=2, start=0.0, end=2.0, text="Hơi dài một chút", tts_duration=2.4)
    bad_seg = Segment(id=3, start=0.0, end=2.0, text="Quá dài luôn rồi", tts_duration=3.2)
    raw_seg = Segment(id=4, start=0.0, end=2.0, text="Chưa TTS", tts_duration=0.0)

    txt, col = format_duration_status(ok_seg)
    assert "Vừa khớp" in txt and col == SUCCESS
    txt, col = format_duration_status(warn_seg)
    assert "Hơi dài" in txt and col == WARNING
    txt, col = format_duration_status(bad_seg)
    assert "Quá dài" in txt and col == DANGER
    txt, col = format_duration_status(raw_seg)
    assert "2.00s" in txt and "8 ký tự" in txt and col == TEXT_DIM

    inspector = SegmentInspector()
    emitted: list[tuple[int, str]] = []
    inspector.changed.connect(lambda seg, field: emitted.append((seg.id, field)))

    inspector.show_segment(raw_seg)
    inspector.text.setPlainText("Đã sửa nhanh")
    # Chưa flush ngay khi vừa gõ
    assert raw_seg.text == "Chưa TTS"
    assert emitted == []

    # Chuyển sang câu khác tự động flush câu cũ trước khi nạp câu mới
    inspector.show_segment(ok_seg)
    assert raw_seg.text == "Đã sửa nhanh"
    assert emitted == [(4, "text")]


def test_editor_filter_presets_and_shortcuts(qapp, home, tmp_path, monkeypatch):
    monkeypatch.setattr(editor_module, "confirm", lambda *_a, **_kw: True)

    state = AppState(SettingsStore())
    state.settings.player_backend = "qt"
    state.create_project(tmp_path / "projects", "EditorOpt")
    src = tmp_path / "ep1.mp4"
    src.write_bytes(b"v")
    doc = state.store.add_video(state.project, str(src))
    state.store.save_segments(doc.id, [
        Segment(id=1, start=0.0, end=2.0, source="a", text="A"),
        Segment(id=2, start=2.0, end=4.0, source="b", text="", locked=True),
    ])

    editor = EditorPage(state)
    try:
        editor.open_video(doc.id)
        assert editor.count_label.text() == "2 câu"

        # Lọc câu chưa dịch cập nhật count_label
        editor.status_filter.set_value("untranslated")
        assert editor.count_label.text() == "1/2 câu"
        editor.status_filter.set_value("all")
        assert editor.count_label.text() == "2 câu"

        # Preset mặc định không được xoá; preset tự lưu thì xoá được
        assert editor.preset_combo.itemText(0) in BUILTIN_PRESET_NAMES
        assert editor.delete_preset_btn.isEnabled() is False

        builtin_count = len(builtin_presets())
        monkeypatch.setattr(editor_module.QtWidgets.QInputDialog, "getText", lambda *_a, **_kw: ("Mẫu riêng", True))
        editor._save_preset()
        assert len(state.settings.subtitle_presets) == builtin_count + 1
        assert editor.preset_combo.currentText() == "Mẫu riêng"
        assert editor.delete_preset_btn.isEnabled() is True

        editor._delete_preset()
        assert len(state.settings.subtitle_presets) == builtin_count
        assert editor.delete_preset_btn.isEnabled() is False

        # Phím tắt thao tác trên câu đang chọn
        editor._on_segment_clicked(1, seek=False)
        called: list[tuple[str, list]] = []
        monkeypatch.setattr(editor, "segment_action", lambda action, ids: called.append((action, ids)))
        editor._action_on_active("listen")
        editor._action_on_active("translate")
        editor._action_on_active("tts")
        assert called == [("listen", [1]), ("translate", [1]), ("tts", [1])]

        # Badge tự elide khi cửa sổ hẹp (MainWindow ~1100px => Editor ~1000px)
        editor.resize(1000, 720)
        editor.show()
        qapp.processEvents()
        editor.provider_badge.setFullText(
            "Dịch: OpenRouterPrimaryAccount · claude-3.7-sonnet | TTS: OmniVoice-Custom-01"
        )
        assert "…" in editor.provider_badge.text()
        assert editor.provider_badge.width() >= 90
    finally:
        editor.close()
        editor.close_video(save=False, shutdown=True)
        editor.deleteLater()
        qapp.processEvents()
