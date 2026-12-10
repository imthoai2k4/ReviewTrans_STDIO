from __future__ import annotations

from pathlib import Path

from PyQt6 import QtCore, QtWidgets

from reviewtrans.core.config import SettingsStore
from reviewtrans.core.models import Character, GlossaryEntry, ProjectContext
from reviewtrans.ui.pages import projects as projects_module
from reviewtrans.ui.pages.projects import ContextTab, ProjectList, ProjectsPage, VideosTab
from reviewtrans.ui.state import AppState


def test_project_list_search_and_rename(qapp, home, tmp_path, monkeypatch):
    state = AppState(SettingsStore())
    root = tmp_path / "projects"
    state.settings.projects_root = str(root)
    state.save_settings()
    state.create_project(root, "Tiên Nghịch")
    first_root = str(state.store.root)
    state.create_project(root, "Đấu Phá Thương Khung")

    plist = ProjectList(state)
    assert plist.list.count() == 2
    assert plist.count_label.text() == "2 project"

    plist.search.setText("Tiên")
    assert plist.list.count() == 1
    assert plist.count_label.text() == "1/2 project"

    plist.search.clear()
    assert plist.list.count() == 2

    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *_a, **_kw: ("Tiên Nghịch (Sửa)", True))
    plist._rename(first_root)
    assert any("Tiên Nghịch (Sửa)" in plist.list.item(i).text() for i in range(plist.list.count()))


def test_videos_tab_filter_quick_selection_and_batch_collapse(qapp, home, tmp_path):
    state = AppState(SettingsStore())
    state.create_project(tmp_path / "projects", "Series")
    for idx in range(3):
        p = tmp_path / f"tap_{idx + 1}.mp4"
        p.write_bytes(b"v")
        doc = state.store.add_video(state.project, str(p))
        if idx == 0:
            doc.stages["render"] = "done"
        elif idx == 1:
            doc.stages["translate"] = "error"
        state.store.save_video(doc)

    tab = VideosTab(state)
    tab.refresh()
    assert tab.table.rowCount() == 3

    # Lọc chỉ hiện tap_2
    tab.search.setText("tap_2")
    assert tab.table.isRowHidden(0) is True
    assert tab.table.isRowHidden(1) is False
    assert tab.table.isRowHidden(2) is True

    tab.select_all()
    assert tab.checked_ids() == [state.project.videos[1].id]

    tab.search.clear()
    tab.select_unfinished_button.click()
    assert tab.checked_ids() == [state.project.videos[1].id, state.project.videos[2].id]

    tab.select_error_button.click()
    assert tab.checked_ids() == [state.project.videos[1].id]
    assert tab._failed_steps_for(tab.checked_ids()) == ["translate", "context"]

    # Thu gọn/mở rộng khối chọn bước chạy hàng loạt
    assert tab.batch_steps_widget.isVisibleTo(tab) is True
    tab.batch_toggle.click()
    assert tab.batch_steps_widget.isHidden() is True
    tab.batch_toggle.click()
    assert tab.batch_steps_widget.isHidden() is False


def test_context_tab_subtabs_search_lock_and_csv(qapp, home, tmp_path, monkeypatch):
    monkeypatch.setattr(projects_module, "info", lambda *_a, **_kw: None)

    state = AppState(SettingsStore())
    state.create_project(tmp_path / "projects", "ContextTest")
    ctx = ProjectContext(
        characters=[
            Character(source="林凡", target="Lâm Phàm", role="Nam chính"),
            Character(source="苏雪", target="Tô Tuyết", role="Nữ chính"),
        ],
        glossary=[
            GlossaryEntry(source="宗门", target="tông môn", note="tổ chức", locked=True),
            GlossaryEntry(source="灵石", target="linh thạch", note="tiền tệ", locked=False),
        ],
    )
    state.save_context(ctx)

    tab = ContextTab(state)
    tab.load()
    assert tab.subtab_buttons[1].text() == "Nhân vật (2)"
    assert tab.subtab_buttons[2].text() == "Thuật ngữ (2)"

    # Chuyển sang tab Nhân vật & lọc
    tab.subtab_buttons[1].click()
    assert tab.subtabs.currentIndex() == 1
    tab.char_search.setText("Tô Tuyết")
    assert tab.characters.isRowHidden(0) is True
    assert tab.characters.isRowHidden(1) is False

    # Khoá/mở khoá dòng nhân vật
    tab.characters.selectRow(1)
    tab._toggle_lock_rows(tab.characters, 6)
    assert tab._checked(tab.characters, 1, 6)[0] is True

    # Xuất và nhập CSV cho Glossary (giữ nguyên mục đã khoá, cập nhật mục chưa khoá, thêm mục mới)
    csv_path = tmp_path / "glossary.csv"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *_a, **_kw: (str(csv_path), "CSV (*.csv)"))
    tab._export_glossary_csv()
    assert csv_path.exists()

    csv_path.write_text(
        "Gốc,Dịch,Ghi chú,Khoá\n"
        "宗门,môn phái mới,ghi đè thử,1\n"
        "灵石,linh thạch thượng phẩm,cập nhật,1\n"
        "丹药,đan dược,vật phẩm,1\n",
        encoding="utf-8-sig",
    )
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(csv_path), "CSV (*.csv)"))
    tab._import_glossary_csv()

    collected = tab.collect()
    by_src = {g.source: g for g in collected.glossary}
    assert by_src["宗门"].target == "tông môn"  # đã khoá → không bị ghi đè
    assert by_src["灵石"].target == "linh thạch thượng phẩm"  # chưa khoá → được cập nhật
    assert by_src["丹药"].target == "đan dược"
    assert tab.subtab_buttons[2].text() == "Thuật ngữ (3)"


def test_projects_page_header_meta_updates(qapp, home, tmp_path):
    state = AppState(SettingsStore())
    page = ProjectsPage(state)
    state.create_project(tmp_path / "projects", "Phim Bộ")
    p = tmp_path / "ep1.mp4"
    p.write_bytes(b"v")
    doc = state.store.add_video(state.project, str(p))
    doc.stages["render"] = "done"
    state.store.save_video(doc)
    state.save_project()

    subtitle = page.header.findChild(QtWidgets.QLabel, "Subtitle")
    assert subtitle is not None
    assert "1 video" in subtitle.text()
    assert "Đã xuất 1/1" in subtitle.text()
