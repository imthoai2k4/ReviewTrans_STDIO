from __future__ import annotations

import json

from reviewtrans.core.config import SettingsStore
from reviewtrans.ui.pages.projects import ProjectSettingsTab
from reviewtrans.ui.pages.settings import SettingsPage
from reviewtrans.ui.state import AppState


def test_default_instructions_persistence_and_create_project(home, tmp_path):
    store = SettingsStore()
    assert store.settings.default_instructions == ""
    assert store.settings.auto_fill_instructions is True

    store.settings.default_instructions = "Giữ nguyên tên chiêu thức Hán Việt."
    store.save()

    reloaded = SettingsStore(store.path)
    assert reloaded.settings.default_instructions == "Giữ nguyên tên chiêu thức Hán Việt."
    assert reloaded.settings.auto_fill_instructions is True

    state = AppState(reloaded)
    state.create_project(tmp_path / "projects", "P1")
    assert state.project is not None
    assert state.project.instructions == "Giữ nguyên tên chiêu thức Hán Việt."
    assert state.project.translate_profile == ""
    assert state.project.tts_profile == ""
    assert state.project.context_profile == ""
    assert state.project.context_auto_update is True

    state.create_project(tmp_path / "projects", "P2", apply_default_instructions=False)
    assert state.project is not None
    assert state.project.instructions == ""

    state.settings.auto_fill_instructions = False
    state.save_settings()
    state.create_project(tmp_path / "projects", "P3")
    assert state.project is not None
    assert state.project.instructions == ""


def test_settings_migration_keeps_defaults_for_missing_instruction_fields(home):
    path = home / "legacy_settings.json"
    path.write_text(json.dumps({"default_source_language": "zh"}), encoding="utf-8")
    store = SettingsStore(path)
    assert store.settings.default_instructions == ""
    assert store.settings.auto_fill_instructions is True


def test_settings_page_and_project_tab_sync_default_instructions(qapp, home, tmp_path, monkeypatch):
    from reviewtrans.ui.pages import projects as projects_module

    monkeypatch.setattr(projects_module, "info", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(projects_module, "confirm", lambda *_args, **_kwargs: True)

    state = AppState(SettingsStore())
    settings_page = SettingsPage(state)
    project_tab = ProjectSettingsTab(state)

    state.create_project(tmp_path / "projects", "P1")
    assert project_tab.instructions.toPlainText() == ""

    # Lưu chỉ dẫn từ Cấu hình project để áp dụng chung cho project mới
    project_tab.instructions.setPlainText("Phong cách tiên hiệp cổ trang")
    project_tab._apply_as_default()
    assert state.settings.default_instructions == "Phong cách tiên hiệp cổ trang"
    assert state.settings.auto_fill_instructions is True
    assert settings_page.default_instructions.toPlainText() == "Phong cách tiên hiệp cổ trang"
    assert settings_page.auto_fill_instructions.isChecked() is True

    # Project mới tạo tự động nhận chỉ dẫn mặc định
    state.create_project(tmp_path / "projects", "P2")
    assert state.project.instructions == "Phong cách tiên hiệp cổ trang"
    assert project_tab.instructions.toPlainText() == "Phong cách tiên hiệp cổ trang"

    # Chỉnh trên trang Cài đặt và tắt tự điền -> đồng bộ sang Cấu hình project
    settings_page.default_instructions.setPlainText("Prompt mới dùng chung")
    settings_page.auto_fill_instructions.setChecked(False)
    settings_page.commit()
    assert project_tab.auto_fill_default.isChecked() is False

    # Project mới không tự điền khi đã tắt, nhưng có thể bấm nút "Điền từ mặc định"
    state.create_project(tmp_path / "projects", "P3")
    assert state.project.instructions == ""
    project_tab._fill_from_default()
    assert state.project.instructions == "Prompt mới dùng chung"
    assert project_tab.instructions.toPlainText() == "Prompt mới dùng chung"

    # Bật lại "Tự điền khi tạo project mới" ngay tại tab Cấu hình project
    project_tab.auto_fill_default.setChecked(True)
    assert state.settings.auto_fill_instructions is True
    assert settings_page.auto_fill_instructions.isChecked() is True


def test_new_project_dialog_respects_auto_fill_checkbox(qapp, home, tmp_path, monkeypatch):
    from PyQt6 import QtWidgets

    from reviewtrans.ui.pages.projects import NewProjectDialog, ProjectList

    state = AppState(SettingsStore())
    state.settings.projects_root = str(tmp_path / "projects")
    state.settings.default_instructions = "Prompt dùng chung"
    state.settings.auto_fill_instructions = True
    state.save_settings()

    project_list = ProjectList(state)
    actions = iter([("Phim có prompt", True), ("Phim không prompt", False)])

    def fake_exec(dialog):
        name, check = next(actions)
        assert dialog.auto_fill.isEnabled() and dialog.auto_fill.isChecked() is True
        dialog.name_edit.setText(name)
        dialog.auto_fill.setChecked(check)
        return QtWidgets.QDialog.DialogCode.Accepted

    monkeypatch.setattr(NewProjectDialog, "exec", fake_exec)

    project_list.create()
    assert state.project is not None and state.project.name == "Phim có prompt"
    assert state.project.instructions == "Prompt dùng chung"

    project_list.create()
    assert state.project is not None and state.project.name == "Phim không prompt"
    assert state.project.instructions == ""
