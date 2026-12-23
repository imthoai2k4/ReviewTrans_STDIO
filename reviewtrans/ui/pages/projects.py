from __future__ import annotations

import csv
import time
from pathlib import Path

from PyQt6 import QtCore, QtGui, QtWidgets

from ...core.backups import restore, snapshots
from ...core.batch_presets import BatchPresets
from ...core.config import ASR_ENGINES, LLM_KINDS
from ...core.context_merge import apply_suggestions, merge_context_edits
from ...core.encoding import mode_label
from ...core.langs import SOURCE_LANGUAGES, TARGET_LANGUAGES, display_name
from ...core.models import STAGE_LABELS, STAGES, BatchSettings, Character, GlossaryEntry, ProjectContext, clone
from ...core.pipeline import RunContext
from ...core.pipeline.runner import STEP_LABELS
from ...core.proc import probe
from ...core.providers.tts import create_tts
from ...core.resolve import resolve
from ...core.srt import format_clock
from ...core.store import ProjectStore
from ..icons import icon
from ..jobs import run_background
from ..state import AppState
from ..theme import STATE_COLORS, TEXT_DIM, WARNING
from ..widgets.batch_settings import BatchSettingsDialog, aspect_warning
from ..widgets.common import (
    VIDEO_FILTER,
    ComboBox,
    PathEdit,
    confirm,
    error,
    form_layout,
    hint,
    info,
    media_picker,
    open_path,
    push_button,
    scroll_wrap,
    title_label,
    tool_button,
)
from ..widgets.run_preview import confirm_run
from ..widgets.qc import show_qc
from ..widgets.provider_field import ProviderField
from ..widgets.style_editor import POSITIONS

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".ts", ".m4v"}
STATE_SYMBOL = {"done": "●", "stale": "◐", "error": "✕", "running": "▶", "none": "○"}


class NewProjectDialog(QtWidgets.QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Project mới")
        self.setMinimumWidth(380)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("Tên project (ví dụ tên phim):"))
        self.name_edit = QtWidgets.QLineEdit()
        layout.addWidget(self.name_edit)
        has_default = bool(settings.default_instructions.strip())
        self.auto_fill = QtWidgets.QCheckBox(
            "Tự điền chỉ dẫn thêm mặc định"
            if has_default
            else "Tự điền chỉ dẫn thêm mặc định (chưa có mẫu mặc định)"
        )
        self.auto_fill.setEnabled(has_default)
        self.auto_fill.setChecked(has_default and settings.auto_fill_instructions)
        layout.addWidget(self.auto_fill)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        ok_button = buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok)
        ok_button.setText("Tạo")
        ok_button.setEnabled(False)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        self.name_edit.textChanged.connect(lambda text: ok_button.setEnabled(bool(text.strip())))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.name_edit.setFocus()


class ProjectList(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self._entries: list[tuple[Path, str, int, float]] = []
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addWidget(title_label("Project", "Mỗi project chứa nhiều video dùng chung ngữ cảnh."))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(push_button("Tạo mới", self.create, "add", "Primary"))
        row.addWidget(push_button("Mở…", self.open_dialog, "open"))
        layout.addLayout(row)
        layout.addWidget(push_button("Sao lưu / Khôi phục…", lambda: self._backups()))
        state.storageError.connect(lambda text: error(self, text, "Lỗi dữ liệu project"))
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Tìm project…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_filter)
        layout.addWidget(self.search)
        self.list = QtWidgets.QListWidget()
        self.list.setSpacing(2)
        self.list.setAlternatingRowColors(True)
        self.list.itemDoubleClicked.connect(self._open_item)
        self.list.itemClicked.connect(self._open_item)
        self.list.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._menu)
        layout.addWidget(self.list, 1)
        footer = QtWidgets.QHBoxLayout()
        self.count_label = hint("")
        footer.addWidget(self.count_label, 1)
        footer.addWidget(tool_button("refresh", "Làm mới danh sách project", self.refresh))
        layout.addLayout(footer)
        state.projectOpened.connect(self.refresh)
        state.projectChanged.connect(self._mark_current)
        self.refresh()

    def refresh(self) -> None:
        settings = self.state.settings
        paths: list[Path] = []
        for raw in settings.recent_projects:
            path = Path(raw)
            if ProjectStore.is_project_dir(path) and path not in paths:
                paths.append(path)
        root = settings.projects_root_path()
        if root.exists():
            for child in sorted(root.iterdir()):
                if child.is_dir() and ProjectStore.is_project_dir(child) and child not in paths:
                    paths.append(child)
        self._entries.clear()
        for path in paths:
            try:
                project = ProjectStore(path).load_project()
            except OSError:
                self._entries.append((path, f"⚠ {path.name} · Lỗi dữ liệu", 0, 0))
                continue
            self._entries.append((path, project.name, len(project.videos), project.updated_at))
        self._apply_filter()

    def _format_item(self, name: str, count: int, updated_at: float) -> str:
        return f"{name}\n{count} video · {time.strftime('%d/%m/%Y', time.localtime(updated_at))}"

    def _apply_filter(self) -> None:
        query = self.search.text().strip().lower()
        self.list.clear()
        shown = 0
        for path, name, count, updated_at in self._entries:
            if query and query not in name.lower() and query not in str(path).lower():
                continue
            item = QtWidgets.QListWidgetItem(icon("folder"), self._format_item(name, count, updated_at))
            item.setData(QtCore.Qt.ItemDataRole.UserRole, str(path))
            item.setToolTip(str(path))
            self.list.addItem(item)
            shown += 1
        total = len(self._entries)
        self.count_label.setText(f"{shown}/{total} project" if query else f"{total} project")
        self._mark_current()

    def _mark_current(self) -> None:
        current = str(self.state.store.root) if self.state.store else ""
        for row in range(self.list.count()):
            item = self.list.item(row)
            item_path = Path(item.data(QtCore.Qt.ItemDataRole.UserRole))
            is_current = bool(current) and item_path == Path(current)
            font = item.font()
            font.setBold(is_current)
            item.setFont(font)
            if is_current and self.state.project:
                item.setText(self._format_item(
                    self.state.project.name,
                    len(self.state.project.videos),
                    self.state.project.updated_at,
                ))
                self.list.setCurrentItem(item)

    def create(self) -> None:
        dialog = NewProjectDialog(self.state.settings, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        name = dialog.name_edit.text().strip()
        if not name:
            return
        try:
            self.state.create_project(
                self.state.settings.projects_root_path(),
                name,
                apply_default_instructions=dialog.auto_fill.isChecked(),
            )
        except OSError as exc:
            error(self, str(exc))

    def open_dialog(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Chọn thư mục project", str(self.state.settings.projects_root_path()))
        if folder:
            self._open(folder)

    def _open_item(self, item: QtWidgets.QListWidgetItem) -> None:
        path = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if self.state.store and Path(path) == self.state.store.root:
            return
        self._open(path)

    def _open(self, path: str) -> None:
        try:
            self.state.open_project(path)
        except (OSError, FileNotFoundError) as exc:
            error(self, str(exc))

    def _backups(self, path=None) -> None:
        state = self.state
        store = ProjectStore(path) if path else state.store
        if store is None:
            info(self, "Chọn project hoặc nhấp chuột phải vào project cần khôi phục.")
            return
        current = state.store and state.store.root == store.root
        choices = snapshots(store)
        if not current and not choices:
            info(self, "Project này chưa có bản sao. Mở project để tạo bản sao mới.")
            return
        create = "Tạo bản sao mới"
        labels = [time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(p.stat().st_mtime))
                  + f" · {p.name}" for p in choices]
        action, ok = QtWidgets.QInputDialog.getItem(
            self, "Sao lưu / Khôi phục",
            f"{store.root.name} · Giữ tối đa 10 mốc, 128 MiB.\n"
            "Gồm cấu hình project, ngữ cảnh và câu thoại. Không gồm video, giọng đọc, ảnh hay nhạc.\n"
            "Chọn mốc để khôi phục toàn bộ project.",
            ([create] if current else []) + labels, 0, False,
        )
        if not ok:
            return
        if action == create:
            if state.backup_project():
                info(self, "Đã lưu bản sao trong thư mục backups của project.")
            return
        if not confirm(self, "Khôi phục project", f"Thay thế dữ liệu của {store.root.name} bằng mốc {action}?\n"
                       "Nội dung chưa lưu sẽ bị thay thế. Các tệp nguồn không thay đổi."):
            return
        if state.project_busy(store.root):
            error(self, "Hãy chờ tác vụ của project kết thúc hoặc hủy tác vụ trước khi khôi phục.")
            return
        if not current and not state.flush():
            return
        try:
            missing = restore(store, choices[labels.index(action)])
            state.open_project(store.root, restored=True)
        except (OSError, ValueError) as exc:
            error(self, str(exc))
            return
        message = "Đã khôi phục project."
        if missing:
            message += "\nCần tạo lại lồng tiếng cho các câu thiếu tệp:\n" + "\n".join(missing)
        info(self, message)

    def _menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if not item:
            return
        path = item.data(QtCore.Qt.ItemDataRole.UserRole)
        menu = QtWidgets.QMenu(self)
        menu.addAction("Mở thư mục", lambda: open_path(path))
        menu.addAction("Sao lưu / Khôi phục…", lambda: self._backups(path))
        menu.addAction("Đổi tên project…", lambda: self._rename(path))
        menu.addSeparator()
        menu.addAction("Bỏ khỏi danh sách gần đây", lambda: self._forget(path))
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def _rename(self, path: str) -> None:
        try:
            store = ProjectStore.open(path)
            project = store.load_project()
        except (OSError, FileNotFoundError) as exc:
            error(self, str(exc))
            return
        new_name, ok = QtWidgets.QInputDialog.getText(self, "Đổi tên project", "Tên project mới:", text=project.name)
        new_name = new_name.strip()
        if not ok or not new_name or new_name == project.name:
            return
        if self.state.store and Path(path) == self.state.store.root and self.state.project:
            self.state.project.name = new_name
            self.state.save_project()
        else:
            project.name = new_name
            store.save_project(project)
        self.refresh()

    def _forget(self, path: str) -> None:
        settings = self.state.settings
        settings.recent_projects = [p for p in settings.recent_projects if Path(p) != Path(path)]
        self.state.save_settings()
        self.refresh()


class VideosTab(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.setAcceptDrops(True)
        self._selection_project: Path | None = None
        self._deleting = False
        self._removed_ids: set[str] = set()
        self._video_picker: QtWidgets.QFileDialog | None = None
        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(6)

        tools = QtWidgets.QHBoxLayout()
        tools.addWidget(push_button("Thêm video…", self.add_videos, "add", "Primary"))
        tools.addWidget(push_button("Mở trong Editor", self.open_editor, "editor"))
        tools.addWidget(push_button("Nhận dạng lại…", self.recognize_again, "mic"))
        tools.addWidget(tool_button("up", "Lên (tập trước)", lambda: self.move(-1)))
        tools.addWidget(tool_button("down", "Xuống (tập sau)", lambda: self.move(1)))
        self.remove_button = tool_button("delete", "Xoá các video đã chọn khỏi project", self.remove)
        tools.addWidget(self.remove_button)
        tools.addStretch()
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Lọc tên video…")
        self.search.setClearButtonEnabled(True)
        self.search.setMaximumWidth(220)
        self.search.textChanged.connect(self._apply_filter)
        tools.addWidget(self.search)
        layout.addLayout(tools)

        select_bar = QtWidgets.QHBoxLayout()
        self.select_all_button = push_button("Chọn tất cả", self.select_all)
        self.clear_selection_button = push_button("Bỏ chọn", self.clear_selection)
        self.select_unfinished_button = push_button("Chọn chưa xong", lambda: self._select_matching(lambda m: not m["done"]))
        self.select_error_button = push_button("Chọn bị lỗi", lambda: self._select_matching(lambda m: bool(m["error_stages"])))
        select_bar.addWidget(self.select_all_button)
        select_bar.addWidget(self.clear_selection_button)
        select_bar.addWidget(self.select_unfinished_button)
        select_bar.addWidget(self.select_error_button)
        qc = push_button("QC", lambda: show_qc(self, state, self.selected_ids(), batch=True))
        qc.setToolTip("Kiểm tra các tập đã chọn trước khi xuất. Không chọn tập nào để kiểm tra cả project.")
        select_bar.addWidget(qc)
        select_bar.addStretch()
        self.selection_summary = hint("")
        select_bar.addWidget(self.selection_summary)
        layout.addLayout(select_bar)

        self.table = QtWidgets.QTableWidget(0, 5 + len(STAGES))
        self.table.setHorizontalHeaderLabels(["Chọn", "#", "Tên video", "Thời lượng", "Câu"] + [STAGE_LABELS[s] for s in STAGES])
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(0, 55)
        self.table.setColumnWidth(1, 42)
        self.table.setColumnWidth(3, 82)
        self.table.setColumnWidth(4, 58)
        self.table.doubleClicked.connect(self._open_row)
        self.table.itemChanged.connect(self._on_check_changed)
        self.table.itemSelectionChanged.connect(self._update_selection_summary)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        shortcut = QtGui.QShortcut(QtGui.QKeySequence.StandardKey.SelectAll, self.table)
        shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.activated.connect(self.select_all)
        layout.addWidget(self.table, 1)
        self.delete_status = hint("")
        self.delete_status.hide()
        layout.addWidget(self.delete_status)
        layout.addWidget(hint("Kéo thả file video hoặc chuột phải vào dòng để thao tác nhanh. Thứ tự trong danh sách = thứ tự tập cập nhật ngữ cảnh."))

        run_box = QtWidgets.QGroupBox("Chạy hàng loạt")
        batch_layout = QtWidgets.QVBoxLayout(run_box)
        settings_row = QtWidgets.QHBoxLayout()
        self.batch_toggle = tool_button("up", "Thu gọn / mở rộng phần chọn bước", self._toggle_batch_panel, checkable=True, text="Thu gọn")
        settings_row.addWidget(self.batch_toggle)
        self.batch_enabled = QtWidgets.QCheckBox("Áp dụng cài đặt chung")
        self.batch_enabled.setToolTip("Lần đầu bật sẽ nạp mẫu mặc định nếu có. Bật lại sẽ dùng cài đặt đã lưu của project.")
        self.batch_enabled.toggled.connect(self._toggle_batch_settings)
        settings_row.addWidget(self.batch_enabled)
        settings_row.addWidget(push_button("Cài đặt chung…", self.edit_batch_settings, "settings"))
        self.batch_summary = hint("")
        self.batch_summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        settings_row.addWidget(self.batch_summary, 1)
        settings_row.addWidget(push_button("Chạy video đã chọn", lambda: self.run(selected=True), "run"))
        settings_row.addWidget(push_button("Chạy tất cả video", lambda: self.run(selected=False), "run", "Primary"))
        batch_layout.addLayout(settings_row)
        self.batch_warning = hint("")
        self.batch_warning.setStyleSheet(f"color: {WARNING}")
        self.batch_warning.hide()
        batch_layout.addWidget(self.batch_warning)

        self.batch_steps_widget = QtWidgets.QWidget()
        run_layout = QtWidgets.QHBoxLayout(self.batch_steps_widget)
        run_layout.setContentsMargins(0, 0, 0, 0)
        self.step_checks: dict[str, QtWidgets.QCheckBox] = {}
        for step in ["asr", "translate", "context", "tts", "mix", "render"]:
            check = QtWidgets.QCheckBox(STEP_LABELS[step])
            check.setChecked(True)
            self.step_checks[step] = check
            run_layout.addWidget(check)
        run_layout.addStretch()
        self.only_missing = QtWidgets.QCheckBox("Chỉ phần còn thiếu")
        self.only_missing.setChecked(True)
        self.only_missing.setToolTip("Bỏ chọn để dịch/lồng tiếng lại toàn bộ (trừ câu đã khoá)")
        run_layout.addWidget(self.only_missing)
        batch_layout.addWidget(self.batch_steps_widget)
        layout.addWidget(run_box)

        state.projectOpened.connect(self.refresh)
        state.projectChanged.connect(self.refresh)
        state.videoChanged.connect(lambda _vid: self._refresh_timer.start())
        state.jobs.videoLocksChanged.connect(lambda: self._refresh_timer.start())
        self._refresh_timer = QtCore.QTimer(self, singleShot=True, interval=700, timeout=self.refresh)
        self._update_selection_summary()

    def _toggle_batch_panel(self, collapsed: bool) -> None:
        self.batch_steps_widget.setVisible(not collapsed)
        self.batch_toggle.setIcon(icon("down" if collapsed else "up"))
        self.batch_toggle.setText("Mở rộng" if collapsed else "Thu gọn")

    def refresh(self) -> None:
        if self._removed_ids:
            removed, self._removed_ids = self._removed_ids, set()
            self._remove_table_rows(removed)
            return
        project, store = self.state.project, self.state.store
        root = store.root if store else None
        same_project = root == self._selection_project
        checked = set(self.checked_ids()) if same_project else set()
        selected = set(self._selected_rows()) if same_project else set()
        self._selection_project = root
        self.table.setUpdatesEnabled(False)
        blocker = QtCore.QSignalBlocker(self.table)
        try:
            self.table.setRowCount(0)
            if project and store:
                self.table.setRowCount(len(project.videos))
                for row, ref in enumerate(project.videos):
                    check = QtWidgets.QTableWidgetItem()
                    check.setData(QtCore.Qt.ItemDataRole.UserRole, ref.id)
                    check.setFlags(check.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                    check.setCheckState(QtCore.Qt.CheckState.Checked if ref.id in checked else QtCore.Qt.CheckState.Unchecked)
                    self.table.setItem(row, 0, check)
                    try:
                        doc = store.load_video(ref.id)
                        count = len(store.load_segments(ref.id))
                    except OSError:
                        self.table.setItem(row, 2, QtWidgets.QTableWidgetItem(ref.name))
                        continue
                    meta = {
                        "ratio": doc.width / doc.height if doc.width and doc.height else 0,
                        "source": doc.source_path,
                        "output": doc.last_output,
                        "error_stages": [s for s in STAGES if doc.stage(s) == "error"],
                        "done": doc.stage("render") == "done",
                    }
                    cells = [str(row + 1), doc.name, format_clock(doc.duration), str(count)]
                    for col, text in enumerate(cells, start=1):
                        item = QtWidgets.QTableWidgetItem(text)
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, ref.id)
                        if col == 1:
                            item.setData(QtCore.Qt.ItemDataRole.UserRole + 1, meta)
                        if col in (1, 3, 4):
                            item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                        if col == 2:
                            item.setToolTip(doc.source_path)
                        self.table.setItem(row, col, item)
                    for offset, stage in enumerate(STAGES):
                        state = doc.stage(stage)
                        item = QtWidgets.QTableWidgetItem(f"{STATE_SYMBOL.get(state, '○')} {self._state_text(state)}")
                        item.setForeground(QtGui.QColor(STATE_COLORS.get(state, TEXT_DIM)))
                        item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                        if doc.stage_errors.get(stage):
                            item.setToolTip(doc.stage_errors[stage])
                        self.table.setItem(row, 5 + offset, item)
                    if ref.id in selected:
                        self.table.selectionModel().select(
                            self.table.model().index(row, 0),
                            QtCore.QItemSelectionModel.SelectionFlag.Select | QtCore.QItemSelectionModel.SelectionFlag.Rows,
                        )
        finally:
            blocker.unblock()
            self.table.setUpdatesEnabled(True)
        self._refresh_batch_settings()
        self._apply_filter()
        self._update_selection_summary()

    def _row_meta(self, row: int) -> dict:
        item = self.table.item(row, 1)
        data = item.data(QtCore.Qt.ItemDataRole.UserRole + 1) if item else None
        return data if isinstance(data, dict) else {"source": "", "output": "", "error_stages": [], "done": False}

    def _apply_filter(self) -> None:
        query = self.search.text().strip().lower()
        for row in range(self.table.rowCount()):
            name_item = self.table.item(row, 2)
            name = name_item.text().lower() if name_item else ""
            self.table.setRowHidden(row, bool(query) and query not in name)

    def _remove_table_rows(self, removed: set[str]) -> None:
        # Giữ dữ liệu các hàng còn lại, kể cả phụ đề dài đã đọc từ đĩa.
        with QtCore.QSignalBlocker(self.table):
            end = self.table.rowCount()
            for row in range(end - 1, -2, -1):
                if row >= 0 and self.table.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole) in removed:
                    continue
                if end > row + 1:
                    self.table.model().removeRows(row + 1, end - row - 1)
                end = row
            for row in range(self.table.rowCount()):
                number = self.table.item(row, 1)
                if number is not None:
                    number.setText(str(row + 1))
        self._refresh_batch_settings()
        self._update_selection_summary()

    @staticmethod
    def _state_text(state: str) -> str:
        return {"done": "xong", "stale": "cũ", "error": "lỗi", "running": "đang chạy", "none": "—"}.get(state, state)

    def _selected_rows(self) -> list[str]:
        ids = []
        for index in sorted(self.table.selectionModel().selectedRows(), key=lambda index: index.row()):
            item = self.table.item(index.row(), 0)
            if item:
                ids.append(item.data(QtCore.Qt.ItemDataRole.UserRole))
        return ids

    def checked_ids(self) -> list[str]:
        return [
            item.data(QtCore.Qt.ItemDataRole.UserRole)
            for row in range(self.table.rowCount())
            if (item := self.table.item(row, 0)) and item.checkState() == QtCore.Qt.CheckState.Checked
        ]

    def selected_ids(self) -> list[str]:
        return self.checked_ids() or self._selected_rows()

    def _select_matching(self, predicate) -> None:
        blocker = QtCore.QSignalBlocker(self.table)
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and not self.table.isRowHidden(row) and predicate(self._row_meta(row)):
                item.setCheckState(QtCore.Qt.CheckState.Checked)
            elif item:
                item.setCheckState(QtCore.Qt.CheckState.Unchecked)
        blocker.unblock()
        self._update_selection_summary()

    def select_all(self) -> None:
        self._select_matching(lambda _meta: True)

    def clear_selection(self) -> None:
        blocker = QtCore.QSignalBlocker(self.table)
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item:
                item.setCheckState(QtCore.Qt.CheckState.Unchecked)
        blocker.unblock()
        self._update_selection_summary()

    def _on_check_changed(self, item: QtWidgets.QTableWidgetItem) -> None:
        if item.column() == 0:
            self.table.clearSelection()
            self._update_selection_summary()

    def _update_selection_summary(self) -> None:
        checked = self.checked_ids()
        rows = self._selected_rows()
        total = self.table.rowCount()
        count = len(checked) if checked else len(rows)
        if checked:
            self.selection_summary.setText(f"Đã chọn {count}/{total} video")
            self.selection_summary.setToolTip("Đang thao tác theo các ô đã tích.")
        elif rows:
            self.selection_summary.setText(f"Đã chọn {count}/{total} video (bôi đen)")
            self.selection_summary.setToolTip("Đang thao tác theo dòng bôi đen (tích ô để chọn nhiều video rời nhau).")
        else:
            self.selection_summary.setText(f"Đã chọn 0/{total} video")
            self.selection_summary.setToolTip("")
        self.remove_button.setEnabled(bool(count) and not self._deleting)

    def _table_menu(self, pos: QtCore.QPoint) -> None:
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        item = self.table.item(row, 0)
        if not item:
            return
        clicked_id = item.data(QtCore.Qt.ItemDataRole.UserRole)
        if clicked_id not in self.selected_ids():
            self.table.selectRow(row)
        ids = self.selected_ids() or [clicked_id]
        meta = self._row_meta(row)
        menu = QtWidgets.QMenu(self)
        if len(ids) == 1:
            menu.addAction("Mở trong Editor", self.open_editor)
            out_path = meta.get("output") or ""
            open_out = menu.addAction("Mở file đã xuất", lambda: open_path(out_path))
            open_out.setEnabled(bool(out_path and Path(out_path).exists()))
            src_path = meta.get("source") or ""
            open_src = menu.addAction("Mở thư mục video gốc", lambda: open_path(str(Path(src_path).parent)))
            open_src.setEnabled(bool(src_path and Path(src_path).exists()))
            menu.addSeparator()
        failed_steps = self._failed_steps_for(ids)
        if failed_steps:
            menu.addAction(
                f"Chạy lại bước lỗi ({', '.join(STEP_LABELS[s] for s in failed_steps)})",
                lambda: self._run_steps_for(ids, failed_steps, only_missing=False),
            )
        menu.addAction("Nhận dạng lại…", self.recognize_again)
        if len(ids) == 1:
            menu.addSeparator()
            menu.addAction("Đưa lên (tập trước)", lambda: self.move(-1))
            menu.addAction("Đưa xuống (tập sau)", lambda: self.move(1))
        menu.addSeparator()
        menu.addAction("Xoá khỏi project", self.remove)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _failed_steps_for(self, ids: list[str]) -> list[str]:
        target = set(ids)
        errored: set[str] = set()
        for row in range(self.table.rowCount()):
            item = self.table.item(row, 0)
            if item and item.data(QtCore.Qt.ItemDataRole.UserRole) in target:
                errored.update(self._row_meta(row).get("error_stages") or ())
        if not errored:
            return []
        steps: list[str] = []
        for step in ["asr", "translate", "context", "tts", "mix", "render"]:
            stage_key = "translate" if step == "context" else step
            if stage_key in errored and step not in steps:
                steps.append(step)
        return steps

    def _run_steps_for(self, ids: list[str], steps: list[str], *, only_missing: bool) -> None:
        project, store = self.state.project, self.state.store
        if not project or not store or not ids or not steps:
            return
        self.state.flushRequested.emit()
        settings = self.state.settings_store.snapshot()
        batch = clone(project.batch_settings) if self.batch_enabled.isChecked() else None
        if batch and batch.enabled:
            if batch.render is not None:
                settings.render = batch.render
            else:
                batch.render = settings.render
        ctx = RunContext(store, project, settings)
        if not confirm_run(self, ctx, ids, steps, only_missing):
            return
        if self.state.store is not store or self.state.project is not project:
            return
        self.state.enqueue(
            ids, steps, only_missing=only_missing,
            batch_settings=batch,
        )
        self.state.navigateRequested.emit("queue")

    def add_videos(self) -> None:
        if self._video_picker is not None:
            return
        dialog = media_picker(self, "Chọn video", VIDEO_FILTER, multiple=True)
        if self.state.settings.last_project:
            dialog.setDirectory(self.state.settings.last_project)
        self._video_picker = dialog
        dialog.filesSelected.connect(self.add_paths)

        def finished(_result) -> None:
            self._video_picker = None

        dialog.finished.connect(finished)
        dialog.open()

    def add_paths(self, paths: list[str]) -> None:
        project, store = self.state.project, self.state.store
        if not project or not store:
            error(self, "Hãy tạo hoặc mở một project trước.")
            return
        paths = [p for p in paths if Path(p).suffix.lower() in VIDEO_EXTS or Path(p).is_file()]
        if not paths:
            return
        self.window().statusBar().showMessage(f"Đang đọc thông tin {len(paths)} video…")

        def work(_progress, _stop):
            infos = []
            for path in sorted(paths, key=_natural_key):
                try:
                    infos.append((path, probe(path)))
                except Exception:  # noqa: BLE001
                    infos.append((path, None))
            return infos

        def done(infos) -> None:
            project = self.state.project
            if self.state.store is not store or project is None:
                return
            was_empty = not project.videos
            for path, info in infos:
                store.add_video(project, path, info)
            self.state.save_project()
            self.window().statusBar().showMessage(f"Đã thêm {len(infos)} video", 4000)
            if was_empty and infos:
                self.state.openVideoRequested.emit(project.videos[0].id)

        run_background(work, done, lambda msg: error(self, msg))

    def move(self, direction: int) -> None:
        project = self.state.project
        ids = self.selected_ids()
        if not project or len(ids) != 1:
            return
        index = next(i for i, v in enumerate(project.videos) if v.id == ids[0])
        target = index + direction
        if 0 <= target < len(project.videos):
            project.videos[index], project.videos[target] = project.videos[target], project.videos[index]
            self.state.save_project()
            self.table.selectRow(target)

    def remove(self) -> None:
        project, store = self.state.project, self.state.store
        ids = self.selected_ids()
        if not project or not store or not ids or self._deleting:
            return
        keys = {(str(store.root), video_id) for video_id in ids}
        if not keys.isdisjoint(self.state.jobs.locked_videos()):
            error(self, "Có video đang chạy trong hàng đợi.")
            return
        if not confirm(self, "Xoá video", f"Xoá {len(ids)} video khỏi project? (File video gốc không bị xoá, dữ liệu dịch/lồng tiếng sẽ mất.)"):
            return
        # Hộp xác nhận chạy vòng lặp Qt: kiểm tra lại vì hàng đợi có thể vừa nhận việc.
        if self.state.store is not store or self.state.project is not project:
            return
        if not keys.isdisjoint(self.state.jobs.locked_videos()):
            error(self, "Có video đang chờ, đang chạy hoặc đã dừng trong hàng đợi.")
            return
        if not self.state.backup_project():
            return
        try:
            removed = store.remove_videos(project, ids, delete_files=False)
        except (OSError, ValueError) as exc:
            error(self, f"Không xoá được video: {exc}")
            return
        self.state.videosAboutToBeRemoved.emit(removed)
        releases = self.state.take_video_releases(store, removed)
        tasks = self.state.stop_video_tasks(store, removed)
        self._deleting = True
        self.state.deleting.add(store.root)
        self.delete_status.setText(f"Đang xoá dữ liệu {len(removed)} video…")
        self.delete_status.show()
        self._removed_ids = set(removed)
        self.state.projectChanged.emit()

        def cleanup(progress, _stop):
            # Chờ tác vụ nghe thử/TTS nhả file ở luồng nền, không chặn giao diện.
            for task in tasks:
                task.wait()
            failures = []
            for index, video_id in enumerate(removed, start=1):
                release = releases.get(video_id)
                if release is not None:
                    try:
                        release.result(timeout=5)
                    except Exception as exc:  # noqa: BLE001 - lỗi player
                        failures.append(str(exc) or "Trình phát chưa nhả file video.")
                        continue
                # mpv xác nhận lệnh stop trước khi Windows nhả mọi handle.
                deadline = time.monotonic() + (1.0 if release is not None else 0.0)
                while True:
                    try:
                        store.delete_video_files(video_id)
                        break
                    except PermissionError as exc:
                        if time.monotonic() >= deadline:
                            failures.append(str(exc))
                            break
                        time.sleep(0.05)
                    except (OSError, ValueError) as exc:
                        failures.append(str(exc))
                        break
                progress(index * 100.0 / max(1, len(removed)), f"Đã dọn {index}/{len(removed)} video")
            return failures

        def done(failures) -> None:
            self.state.deleting.discard(store.root)
            self._deleting = False
            self._update_selection_summary()
            if failures:
                self.delete_status.setText(f"Đã bỏ {len(removed)} video; còn {len(failures)} thư mục chưa dọn được.")
                self.delete_status.setToolTip("\n".join(failures))
            else:
                self.delete_status.setText(f"Đã xoá {len(removed)} video. File video gốc được giữ nguyên.")

        def failed(message) -> None:
            self.state.deleting.discard(store.root)
            self._deleting = False
            self._update_selection_summary()
            self.delete_status.setText(f"Đã bỏ video khỏi project; chưa dọn xong dữ liệu: {message}")

        run_background(cleanup, done, failed, lambda _pct, msg: self.delete_status.setText(msg))

    def open_editor(self) -> None:
        ids = self.selected_ids()
        if ids:
            self.state.openVideoRequested.emit(ids[0])
            self.state.navigateRequested.emit("editor")

    def _open_row(self, index: QtCore.QModelIndex) -> None:
        item = self.table.item(index.row(), 0)
        if item:
            self.state.openVideoRequested.emit(item.data(QtCore.Qt.ItemDataRole.UserRole))
            self.state.navigateRequested.emit("editor")

    def recognize_again(self) -> None:
        project, store = self.state.project, self.state.store
        ids = self.selected_ids()
        if not project or not store or not ids:
            error(self, "Chọn video cần nhận dạng lại.")
            return
        if any(self.state.is_video_locked(vid) for vid in ids):
            error(self, "Có video đã chọn đang trong hàng đợi.")
            return
        selected = set(ids)
        names = [ref.name for ref in project.videos if ref.id in selected]
        detail = ", ".join(names[:5]) + ("…" if len(names) > 5 else "")
        if not confirm(self, "Nhận dạng lại", f"Nhận dạng lại {len(ids)} video ({detail})?\n"
                       "Danh sách câu hiện tại, kể cả câu đã sửa, bản dịch và liên kết lồng tiếng, sẽ được thay thế."):
            return
        if self.state.store is not store or self.state.project is not project:
            return
        if any(self.state.is_video_locked(v) for v in ids):
            error(self, "Có video đã chọn vừa được thêm vào hàng đợi.")
            return
        self.state.enqueue(ids, ["asr"], force_asr=True)
        self.state.navigateRequested.emit("queue")

    def run(self, selected: bool) -> None:
        project = self.state.project
        if not project:
            return
        ids = self.selected_ids() if selected else [v.id for v in project.videos]
        steps = [s for s, check in self.step_checks.items() if check.isChecked()]
        if not ids or not steps:
            error(self, "Chọn ít nhất một video và một bước.")
            return
        self._run_steps_for(ids, steps, only_missing=self.only_missing.isChecked())

    def _video_ratios(self) -> list[float]:
        return [ratio for row in range(self.table.rowCount()) if (ratio := self._row_meta(row).get("ratio"))]

    def _refresh_batch_settings(self) -> None:
        project = self.state.project
        settings = project.batch_settings if project else None
        enabled = bool(settings and settings.enabled)
        self.batch_enabled.blockSignals(True)
        self.batch_enabled.setChecked(enabled)
        self.batch_enabled.blockSignals(False)
        self.batch_warning.hide()
        if not enabled:
            self.batch_summary.setText("Dùng cài đặt riêng của từng video trong Editor.")
            return
        audio = "Tắt âm gốc" if settings.original_mode == "mute" else f"Âm gốc {settings.original_volume}%"
        if settings.original_mode == "duck":
            audio += " · tự giảm theo TTS"
        subtitles = (
            f"Phụ đề {dict(POSITIONS).get(settings.style.position, settings.style.position).lower()}"
            f" · {settings.style.font_family} {settings.style.font_size:g}px"
            if settings.subtitles else "Ẩn phụ đề mới đã dịch"
        )
        layers = (
            f"  |  {sum(1 for layer in settings.layers if layer.enabled)} layer"
            if settings.apply_layers else ""
        )
        source = f"Từ mẫu “{settings.preset_name}”  |  " if settings.preset_name else ""
        export = f"  |  {settings.render.container.upper()} · {mode_label(settings.render)}" if settings.render else ""
        self.batch_summary.setText(f"{source}{audio}  |  {subtitles}{layers}{export}")
        if settings.preset_id or settings.apply_layers:
            warning = aspect_warning(settings.preview_aspect, self._video_ratios())
            self.batch_warning.setText(warning)
            self.batch_warning.setVisible(bool(warning))

    def _toggle_batch_settings(self, enabled: bool) -> None:
        project = self.state.project
        if not project:
            return
        if project.batch_settings is None:
            if not enabled:
                return
            try:
                project.batch_settings = BatchPresets().default() or BatchSettings.from_template(project.template)
            except (OSError, ValueError) as exc:
                self._refresh_batch_settings()
                error(self, f"Không nạp được mẫu mặc định. Mở Cài đặt chung để cấu hình riêng.\n{exc}")
                return
        project.batch_settings.enabled = enabled
        self.state.save_project()

    def edit_batch_settings(self) -> None:
        project = self.state.project
        if not project:
            return
        settings = project.batch_settings or BatchSettings.from_template(project.template)
        dialog = BatchSettingsDialog(settings, self.state.settings.subtitle_presets, self,
                                     ratios=self._video_ratios(), app_render=self.state.settings.render)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            project.batch_settings = dialog.settings()
            self.state.save_project()

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QtGui.QDropEvent) -> None:  # noqa: N802
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        self.add_paths(paths)


def _natural_key(path: str):
    import re

    return [int(part) if part.isdigit() else part.lower() for part in re.split(r"(\d+)", Path(path).name)]


class _VoiceDelegate(QtWidgets.QStyledItemDelegate):
    """ComboBox chọn nhanh giọng TTS (vẫn cho phép nhập tự do) cho bảng nhân vật."""

    def __init__(self, voices_provider, parent=None):
        super().__init__(parent)
        self._voices_provider = voices_provider

    def createEditor(self, parent, _option, _index):  # noqa: N802
        combo = ComboBox(parent=parent)
        combo.setEditable(True)
        combo.set_items([("", "(theo mặc định)")] + self._voices_provider(), keep=False)
        return combo

    def setEditorData(self, editor, index) -> None:  # noqa: N802
        value = str(index.data(QtCore.Qt.ItemDataRole.EditRole) or "")
        pos = editor.findData(value)
        if pos >= 0:
            editor.setCurrentIndex(pos)
        else:
            editor.setEditText(value)

    def setModelData(self, editor, model, index) -> None:  # noqa: N802
        data = editor.currentData()
        if isinstance(data, str) and editor.currentText() == editor.itemText(editor.currentIndex()):
            value = data
        else:
            value = editor.currentText().strip()
        model.setData(index, value, QtCore.Qt.ItemDataRole.EditRole)


class ContextTab(QtWidgets.QWidget):
    GLOSSARY_COLS = ["Gốc", "Dịch", "Ghi chú", "Khoá"]
    CHAR_COLS = ["Tên gốc", "Tên dịch", "Giới tính", "Vai trò / quan hệ", "Cách xưng hô", "Giọng TTS", "Khoá"]

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self._loading = False
        self.dirty = False
        self._base_context = ProjectContext()
        self._pending_external = False
        self._voices: list[tuple[str, str]] = []
        self._voice_req = 0
        self.save_timer = QtCore.QTimer(self, singleShot=True, interval=700, timeout=self.save)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(8)
        layout.addWidget(hint(
            "Ngữ cảnh dùng chung cho mọi video trong project và được đưa vào prompt khi dịch bằng LLM. "
            "Sau mỗi video, LLM tự bổ sung nhân vật/thuật ngữ mới. Tích “Khoá” để giữ nguyên mục bạn đã chốt."
        ))

        nav_row = QtWidgets.QHBoxLayout()
        nav_row.setSpacing(6)
        self.subtab_group = QtWidgets.QButtonGroup(self)
        self.subtab_group.setExclusive(True)
        self.subtab_buttons: list[QtWidgets.QPushButton] = []
        for idx, label in enumerate(("Cốt truyện & Giọng văn", "Nhân vật (0)", "Thuật ngữ (0)")):
            btn = QtWidgets.QPushButton(label)
            btn.setObjectName("SegTab")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, i=idx: self.subtabs.setCurrentIndex(i))
            self.subtab_group.addButton(btn, idx)
            self.subtab_buttons.append(btn)
            nav_row.addWidget(btn)
        nav_row.addStretch()
        self.review_button = push_button("Đề xuất sửa (0)", self._review_suggestions)
        self.review_button.setToolTip("Xem căn cứ và chốt thay đổi tên, thuật ngữ đã dùng; AI không tự ghi đè.")
        nav_row.addWidget(self.review_button)
        self.subtab_buttons[0].setChecked(True)
        self.subtab_buttons[0].setMinimumWidth(210)
        layout.addLayout(nav_row)

        self.subtabs = QtWidgets.QStackedWidget()
        layout.addWidget(self.subtabs, 1)

        # ---- Subtab 0: Cốt truyện & Giọng văn + Nhật ký
        story_page = QtWidgets.QWidget()
        story_layout = QtWidgets.QVBoxLayout(story_page)
        story_layout.setContentsMargins(0, 4, 0, 0)
        story_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        story_split.setChildrenCollapsible(False)

        left_box = QtWidgets.QWidget()
        left = QtWidgets.QVBoxLayout(left_box)
        left.setContentsMargins(0, 0, 6, 0)
        left.addWidget(QtWidgets.QLabel("Thể loại / giọng văn"))
        self.style_notes = QtWidgets.QPlainTextEdit()
        self.style_notes.setPlaceholderText("Ví dụ: Tiên hiệp, giọng kể review hài hước, xưng “tôi”…")
        self.style_notes.setMaximumHeight(95)
        left.addWidget(self.style_notes)
        left.addWidget(QtWidgets.QLabel("Thông tin cốt lõi / quan hệ đã xác lập"))
        self.core_summary = QtWidgets.QPlainTextEdit()
        self.core_summary.setMaximumHeight(100)
        self.core_summary.setPlaceholderText("Các sự kiện nền tảng và quan hệ cần giữ xuyên suốt bộ phim.")
        left.addWidget(self.core_summary)
        left.addWidget(QtWidgets.QLabel("Tóm tắt diễn biến gần đây"))
        self.summary = QtWidgets.QPlainTextEdit()
        left.addWidget(self.summary, 1)
        story_split.addWidget(left_box)

        right_box = QtWidgets.QWidget()
        right = QtWidgets.QVBoxLayout(right_box)
        right.setContentsMargins(6, 0, 0, 0)
        log_header = QtWidgets.QHBoxLayout()
        log_header.addWidget(QtWidgets.QLabel("Nhật ký cập nhật tự động"))
        log_header.addStretch()
        log_header.addWidget(push_button("Xoá nhật ký", self._clear_changelog, "delete"))
        right.addLayout(log_header)
        self.changelog = QtWidgets.QListWidget()
        self.changelog.setAlternatingRowColors(True)
        self.changelog.setWordWrap(True)
        right.addWidget(self.changelog, 1)
        story_split.addWidget(right_box)
        story_split.setSizes([520, 380])
        story_layout.addWidget(story_split, 1)
        self.subtabs.addWidget(story_page)

        # ---- Subtab 1: Nhân vật
        char_page = QtWidgets.QWidget()
        char_layout = QtWidgets.QVBoxLayout(char_page)
        char_layout.setContentsMargins(0, 4, 0, 0)
        self.char_search = QtWidgets.QLineEdit()
        self.char_search.setPlaceholderText("Tìm nhân vật…")
        self.char_search.setClearButtonEnabled(True)
        self.char_search.setMaximumWidth(240)
        self.characters = self._table(self.CHAR_COLS)
        self.characters.setItemDelegateForColumn(5, _VoiceDelegate(lambda: self._voices, self.characters))
        char_tools = self._table_tools(
            self.characters, self._add_character, lock_col=6, search_edit=self.char_search,
        )
        char_layout.addLayout(char_tools)
        char_layout.addWidget(self.characters, 1)
        char_layout.addWidget(hint("Mẹo: nhấp đúp cột “Giọng TTS” để chọn giọng lồng tiếng riêng cho nhân vật."))
        self.subtabs.addWidget(char_page)

        # ---- Subtab 2: Thuật ngữ (Glossary)
        glossary_page = QtWidgets.QWidget()
        glossary_layout = QtWidgets.QVBoxLayout(glossary_page)
        glossary_layout.setContentsMargins(0, 4, 0, 0)
        self.glossary_search = QtWidgets.QLineEdit()
        self.glossary_search.setPlaceholderText("Tìm thuật ngữ…")
        self.glossary_search.setClearButtonEnabled(True)
        self.glossary_search.setMaximumWidth(240)
        self.glossary = self._table(self.GLOSSARY_COLS)
        glossary_tools = self._table_tools(
            self.glossary, self._add_glossary, lock_col=3, search_edit=self.glossary_search,
            extra_buttons=[
                ("Nhập CSV…", self._import_glossary_csv, "open"),
                ("Xuất CSV…", self._export_glossary_csv, "save"),
            ],
        )
        glossary_layout.addLayout(glossary_tools)
        glossary_layout.addWidget(self.glossary, 1)
        glossary_layout.addWidget(hint("Với Google/Microsoft, glossary được thay trực tiếp vào câu gốc trước khi dịch."))
        self.subtabs.addWidget(glossary_page)

        self.char_search.textChanged.connect(lambda: self._filter_table(self.characters, self.char_search.text(), range(5)))
        self.glossary_search.textChanged.connect(lambda: self._filter_table(self.glossary, self.glossary_search.text(), range(3)))
        self.style_notes.textChanged.connect(self._changed)
        self.summary.textChanged.connect(self._changed)
        self.core_summary.textChanged.connect(self._changed)
        self.characters.itemChanged.connect(self._changed)
        self.glossary.itemChanged.connect(self._changed)
        for table in (self.characters, self.glossary):
            table.itemDelegate().closeEditor.connect(self._editor_closed)
        state.projectOpened.connect(self.load)
        state.projectOpened.connect(self._refresh_voices)
        state.projectChanged.connect(self._refresh_voices)
        state.settingsChanged.connect(self._refresh_voices)
        state.contextChanged.connect(self._external_change)
        state.flushRequested.connect(self.save)

    def _table(self, columns: list[str]) -> QtWidgets.QTableWidget:
        table = QtWidgets.QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.verticalHeader().setVisible(False)
        table.setAlternatingRowColors(True)
        table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(len(columns) - 1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        table.setSortingEnabled(False)
        return table

    def _table_tools(
        self,
        table: QtWidgets.QTableWidget,
        add_fn,
        *,
        lock_col: int,
        search_edit: QtWidgets.QLineEdit,
        extra_buttons: list[tuple[str, object, str]] | None = None,
    ) -> QtWidgets.QHBoxLayout:
        row = QtWidgets.QHBoxLayout()
        row.addWidget(push_button("Thêm dòng", add_fn, "add"))
        row.addWidget(push_button("Xoá dòng đã chọn", lambda: self._remove_rows(table), "delete"))
        row.addWidget(push_button("Khoá / Mở khoá", lambda: self._toggle_lock_rows(table, lock_col), "lock"))
        for label, cb, icon_name in extra_buttons or ():
            row.addWidget(push_button(label, cb, icon_name))
        row.addStretch()
        row.addWidget(search_edit)
        return row

    def _filter_table(self, table: QtWidgets.QTableWidget, raw_query: str, cols) -> None:
        query = raw_query.strip().lower()
        for row in range(table.rowCount()):
            if not query:
                table.setRowHidden(row, False)
                continue
            matched = any(query in self._cell(table, row, c).lower() for c in cols)
            table.setRowHidden(row, not matched)

    def _toggle_lock_rows(self, table: QtWidgets.QTableWidget, lock_col: int) -> None:
        rows = sorted({index.row() for index in table.selectedIndexes()})
        if not rows:
            return
        all_locked = all(self._checked(table, r, lock_col)[0] for r in rows)
        target_state = QtCore.Qt.CheckState.Unchecked if all_locked else QtCore.Qt.CheckState.Checked
        with QtCore.QSignalBlocker(table):
            for row in rows:
                item = table.item(row, lock_col)
                if item is not None:
                    item.setCheckState(target_state)
        self._changed()

    def _refresh_voices(self) -> None:
        project = self.state.project
        if not project:
            self._voices = []
            return
        profile = resolve(self.state.settings, "tts", project).profile
        if profile is None:
            self._voices = []
            return
        self._voice_req += 1
        req_id = self._voice_req
        language = project.target_language

        def work(_progress, _stop):
            provider = create_tts(profile)
            return provider.list_voices(language) or [(provider.voice, provider.voice)]

        def done(voices) -> None:
            if req_id == self._voice_req:
                self._voices = [v for v in voices if v[0]]

        run_background(work, done, lambda _msg: None)

    def _update_counts(self) -> None:
        self.subtab_buttons[1].setText(f"Nhân vật ({self.characters.rowCount()})")
        self.subtab_buttons[2].setText(f"Thuật ngữ ({self.glossary.rowCount()})")

    def _clear_changelog(self) -> None:
        if not self.changelog.count() or not self.state.store:
            return
        if not confirm(self, "Xoá nhật ký", "Xoá lịch sử nhật ký cập nhật tự động của project này?"):
            return
        if not self.state.backup_project():
            return
        def clear(context):
            context.changelog = []
            return context
        self.state.store.update_context(clear)
        self.load()

    def _set_row(self, table: QtWidgets.QTableWidget, row: int, values: list[str], locked: bool, auto: bool) -> None:
        for col, value in enumerate(values):
            item = QtWidgets.QTableWidgetItem(value)
            if col == 0:
                item.setData(QtCore.Qt.ItemDataRole.UserRole, value)
            if auto and col == 0:
                item.setToolTip("Do LLM tự thêm")
                item.setForeground(QtGui.QColor("#9ec3ff"))
            table.setItem(row, col, item)
        check = QtWidgets.QTableWidgetItem()
        check.setFlags(QtCore.Qt.ItemFlag.ItemIsUserCheckable | QtCore.Qt.ItemFlag.ItemIsEnabled)
        check.setCheckState(QtCore.Qt.CheckState.Checked if locked else QtCore.Qt.CheckState.Unchecked)
        check.setData(QtCore.Qt.ItemDataRole.UserRole, auto)
        table.setItem(row, len(values), check)

    def load(self) -> None:
        context = self.state.load_context()
        self._base_context = clone(context)
        self._pending_external = False
        self._loading = True
        for widget, value in ((self.style_notes, context.style_notes), (self.summary, context.summary), (self.core_summary, context.core_summary)):
            if widget.toPlainText() != value:
                widget.setPlainText(value)
        self.characters.setRowCount(len(context.characters))
        for row, c in enumerate(context.characters):
            self._set_row(self.characters, row, [c.source, c.target, c.gender, c.role, c.addressing, c.voice], c.locked, c.auto)
        self.glossary.setRowCount(len(context.glossary))
        for row, g in enumerate(context.glossary):
            self._set_row(self.glossary, row, [g.source, g.target, g.note], g.locked, g.auto)
        self.changelog.clear()
        for log in reversed(context.changelog):
            self.changelog.addItem(f"{time.strftime('%d/%m %H:%M', time.localtime(log.time))} · {log.video}: {log.message}")
        self._loading = False
        self.dirty = False
        self.review_button.setText(f"Đề xuất sửa ({len(context.suggestions)})")
        self.review_button.setEnabled(bool(context.suggestions))
        self._update_counts()
        self._filter_table(self.characters, self.char_search.text(), range(5))
        self._filter_table(self.glossary, self.glossary_search.text(), range(3))

    def _external_change(self) -> None:
        if any(table.state() == QtWidgets.QAbstractItemView.State.EditingState for table in (self.characters, self.glossary)):
            self._pending_external = True
        elif self.dirty:
            self.save()
        else:
            self.load()

    def _editor_closed(self, *_args) -> None:
        if self._pending_external:
            QtCore.QTimer.singleShot(0, self._external_change)

    def _changed(self, *_args) -> None:
        if self._loading:
            return
        self.dirty = True
        self._update_counts()
        self.save_timer.start()

    def _cell(self, table, row, col) -> str:
        item = table.item(row, col)
        return item.text().strip() if item else ""

    def _checked(self, table, row, col) -> tuple[bool, bool]:
        item = table.item(row, col)
        if not item:
            return False, False
        return item.checkState() == QtCore.Qt.CheckState.Checked, bool(item.data(QtCore.Qt.ItemDataRole.UserRole))

    def collect(self) -> ProjectContext:
        context = clone(self._base_context)
        context.style_notes = self.style_notes.toPlainText().strip()
        context.summary = self.summary.toPlainText().strip()
        context.core_summary = self.core_summary.toPlainText().strip()
        old_characters = {c.source: c for c in context.characters}
        characters = []
        for row in range(self.characters.rowCount()):
            values = [self._cell(self.characters, row, c) for c in range(6)]
            if not any(values):
                continue
            locked, auto = self._checked(self.characters, row, 6)
            original = self.characters.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole)
            character = clone(old_characters.get(original, Character()))
            for key, value in zip(("source", "target", "gender", "role", "addressing", "voice"), values):
                setattr(character, key, value)
            character.locked, character.auto = locked, auto
            characters.append(character)
        context.characters = characters
        glossary = []
        old_glossary = {g.source: g for g in context.glossary}
        for row in range(self.glossary.rowCount()):
            values = [self._cell(self.glossary, row, c) for c in range(3)]
            if not values[0]:
                continue
            locked, auto = self._checked(self.glossary, row, 3)
            original = self.glossary.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole)
            entry = clone(old_glossary.get(original, GlossaryEntry()))
            entry.source, entry.target, entry.note = values
            entry.locked, entry.auto = locked, auto
            glossary.append(entry)
        context.glossary = glossary
        return context

    def save(self) -> None:
        self.save_timer.stop()
        if not self.dirty or not self.state.store:
            return
        if any(table.state() == QtWidgets.QAbstractItemView.State.EditingState for table in (self.characters, self.glossary)):
            self.save_timer.start()
            return
        edited = self.collect()
        try:
            self.state.store.update_context(lambda latest: merge_context_edits(latest, self._base_context, edited))
        except OSError as exc:
            self.state.report_error(exc)
            return
        self.dirty = False
        self.load()
        self.state.contextChanged.emit()

    def _review_suggestions(self) -> None:
        self.save()
        if not self.state.store:
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Đề xuất sửa ngữ cảnh — kiểm tra trước khi chốt")
        dialog.resize(1000, 480)
        layout = QtWidgets.QVBoxLayout(dialog)
        layout.addWidget(hint("Chỉ áp dụng mục còn mở khoá và chưa bị sửa tiếp. Các tên đang dùng được giữ nguyên cho đến khi bạn chốt."))
        table = QtWidgets.QTableWidget(0, 6)
        table.setHorizontalHeaderLabels(["Tên gốc", "Trường", "Đang dùng", "Đề xuất", "Tập", "Câu làm căn cứ"])
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        layout.addWidget(table)
        suggestions = []
        labels = {"target": "Tên dịch", "gender": "Giới tính", "role": "Vai trò", "addressing": "Xưng hô", "note": "Ghi chú"}

        def refresh():
            suggestions[:] = self.state.load_context().suggestions
            table.setRowCount(len(suggestions))
            for row, suggestion in enumerate(suggestions):
                values = [suggestion.source, labels.get(suggestion.field, suggestion.field), suggestion.before, suggestion.after,
                          suggestion.video, "\n".join(suggestion.excerpts) or ", ".join(str(i) for i in suggestion.evidence)]
                for column, value in enumerate(values):
                    item = QtWidgets.QTableWidgetItem(value)
                    item.setToolTip(value)
                    table.setItem(row, column, item)

        def resolve_selected(accept):
            chosen = [suggestions[row] for row in sorted({i.row() for i in table.selectedIndexes()})]
            if not chosen or not self.state.backup_project():
                return
            def update(context):
                indices = [i for i, suggestion in enumerate(context.suggestions) if suggestion in chosen]
                apply_suggestions(context, indices, accept=accept)
                return context
            self.state.store.update_context(update)
            refresh()
            self.load()
            self.state.contextChanged.emit()

        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(push_button("Chọn tất cả", table.selectAll))
        buttons.addWidget(push_button("Áp dụng đã chọn", lambda: resolve_selected(True), "save", "Primary"))
        buttons.addWidget(push_button("Bỏ đề xuất đã chọn", lambda: resolve_selected(False), "delete"))
        buttons.addStretch()
        buttons.addWidget(push_button("Đóng", dialog.accept))
        layout.addLayout(buttons)
        refresh()
        dialog.exec()

    def _add_character(self) -> None:
        self.char_search.clear()
        row = self.characters.rowCount()
        self.characters.insertRow(row)
        with QtCore.QSignalBlocker(self.characters):
            self._set_row(self.characters, row, [""] * 6, True, False)
        self._changed()
        self.characters.setCurrentCell(row, 0)
        self.characters.editItem(self.characters.item(row, 0))

    def _add_glossary(self) -> None:
        self.glossary_search.clear()
        row = self.glossary.rowCount()
        self.glossary.insertRow(row)
        with QtCore.QSignalBlocker(self.glossary):
            self._set_row(self.glossary, row, [""] * 3, True, False)
        self._changed()
        self.glossary.setCurrentCell(row, 0)
        self.glossary.editItem(self.glossary.item(row, 0))

    def _remove_rows(self, table: QtWidgets.QTableWidget) -> None:
        rows = sorted({index.row() for index in table.selectedIndexes()}, reverse=True)
        for row in rows:
            table.removeRow(row)
        if rows:
            self._changed()

    def _import_glossary_csv(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Nhập thuật ngữ từ CSV", "", "CSV (*.csv);;Tất cả (*.*)"
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8-sig", newline="") as fh:
                rows = list(csv.reader(fh))
        except (OSError, UnicodeError) as exc:
            error(self, f"Không đọc được file CSV: {exc}")
            return
        if not rows:
            info(self, "File CSV trống.")
            return
        if not self.state.backup_project():
            return
        first = [c.strip().lower() for c in rows[0]]
        if first and first[0] in {"gốc", "goc", "source", "term"}:
            rows = rows[1:]
        existing: dict[str, int] = {}
        for r in range(self.glossary.rowCount()):
            src = self._cell(self.glossary, r, 0)
            if src:
                existing[src] = r
        added = updated = skipped = 0
        with QtCore.QSignalBlocker(self.glossary):
            for raw in rows:
                if not raw:
                    continue
                src = raw[0].strip() if len(raw) > 0 else ""
                dst = raw[1].strip() if len(raw) > 1 else ""
                note = raw[2].strip() if len(raw) > 2 else ""
                lock_raw = raw[3].strip().lower() if len(raw) > 3 else ""
                locked = lock_raw not in {"0", "false", "no", "không", "khong"}
                if not src or not dst:
                    continue
                if src in existing:
                    row = existing[src]
                    is_locked, _auto = self._checked(self.glossary, row, 3)
                    if is_locked:
                        skipped += 1
                    else:
                        self._set_row(self.glossary, row, [src, dst, note], locked, False)
                        updated += 1
                else:
                    row = self.glossary.rowCount()
                    self.glossary.insertRow(row)
                    self._set_row(self.glossary, row, [src, dst, note], locked, False)
                    existing[src] = row
                    added += 1
        if added or updated:
            self.glossary_search.clear()
            self._changed()
        info(self, f"Đã thêm {added} mục, cập nhật {updated} mục, bỏ qua {skipped} mục đã khoá.")

    def _export_glossary_csv(self) -> None:
        default_name = "glossary.csv"
        if self.state.store:
            default_name = str(self.state.store.root / "glossary.csv")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Xuất thuật ngữ ra CSV", default_name, "CSV (*.csv);;Tất cả (*.*)"
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(self.GLOSSARY_COLS)
                for row in range(self.glossary.rowCount()):
                    src = self._cell(self.glossary, row, 0)
                    if not src:
                        continue
                    dst = self._cell(self.glossary, row, 1)
                    note = self._cell(self.glossary, row, 2)
                    locked, _auto = self._checked(self.glossary, row, 3)
                    writer.writerow([src, dst, note, "1" if locked else "0"])
        except OSError as exc:
            error(self, f"Không ghi được file CSV: {exc}")
            return
        info(self, f"Đã xuất {self.glossary.rowCount()} mục thuật ngữ ra:\n{path}")


class ProjectSettingsTab(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self._loading = False
        inner = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(inner)

        general = QtWidgets.QGroupBox("Chung")
        form = form_layout()
        general.setLayout(form)
        self.name = QtWidgets.QLineEdit()
        self.source_lang = ComboBox([(c, display_name(c)) for c in SOURCE_LANGUAGES])
        self.target_lang = ComboBox([(c, display_name(c)) for c in TARGET_LANGUAGES])
        self.output_dir = PathEdit("dir", placeholder="Mặc định: <project>/output")
        form.addRow("Tên project", self.name)
        form.addRow("Ngôn ngữ gốc", self.source_lang)
        form.addRow("Dịch sang", self.target_lang)
        form.addRow("Thư mục xuất", self.output_dir)
        layout.addWidget(general)

        translate = QtWidgets.QGroupBox("Dịch")
        form = form_layout()
        translate.setLayout(form)
        self.translate_field = ProviderField(state, "translate", "project")
        self.context_profile = ComboBox()
        self.auto_context = QtWidgets.QCheckBox("Tự cập nhật ngữ cảnh sau mỗi video (cần LLM)")
        self.auto_shorten = QtWidgets.QCheckBox("Tự rút gọn câu quá dài sau khi tạo giọng")
        self.auto_shorten.setToolTip(
            "Xin bản ngắn trong lượt cập nhật ngữ cảnh. Chỉ thử một lần cho câu gây trễ chưa khóa. "
            "Có thể tăng token và phí TTS trực tuyến. Hoàn tác từng câu trong Editor."
        )
        self.instructions = QtWidgets.QPlainTextEdit()
        self.instructions.setPlaceholderText("Chỉ dẫn thêm cho LLM, ví dụ: giữ nguyên tên chiêu thức Hán Việt; văn phong review hài hước…")
        self.instructions.setMaximumHeight(120)
        instructions_box = QtWidgets.QWidget()
        instructions_layout = QtWidgets.QVBoxLayout(instructions_box)
        instructions_layout.setContentsMargins(0, 0, 0, 0)
        instructions_layout.setSpacing(6)
        instructions_layout.addWidget(self.instructions)
        instructions_actions = QtWidgets.QHBoxLayout()
        instructions_actions.setContentsMargins(0, 0, 0, 0)
        self.fill_default_instructions = push_button("Điền từ mặc định", self._fill_from_default)
        self.fill_default_instructions.setToolTip("Điền chỉ dẫn dịch mặc định vào project hiện tại")
        self.apply_default_instructions = push_button("Áp dụng cho project mới", self._apply_as_default)
        self.apply_default_instructions.setToolTip("Lưu chỉ dẫn hiện tại làm mặc định để dùng chung cho các project mới tạo")
        self.auto_fill_default = QtWidgets.QCheckBox("Tự điền khi tạo project mới")
        instructions_actions.addWidget(self.fill_default_instructions)
        instructions_actions.addWidget(self.apply_default_instructions)
        instructions_actions.addWidget(self.auto_fill_default)
        instructions_actions.addStretch()
        instructions_layout.addLayout(instructions_actions)
        form.addRow("Provider · model", self.translate_field)
        form.addRow("LLM cập nhật ngữ cảnh", self.context_profile)
        form.addRow("", self.auto_context)
        form.addRow("", self.auto_shorten)
        form.addRow("Chỉ dẫn thêm", instructions_box)
        layout.addWidget(translate)

        tts = QtWidgets.QGroupBox("Lồng tiếng")
        form = form_layout()
        tts.setLayout(form)
        self.tts_field = ProviderField(state, "tts", "project")
        form.addRow("Provider · giọng", self.tts_field)
        layout.addWidget(tts)

        asr = QtWidgets.QGroupBox("Nhận dạng giọng nói")
        form = form_layout()
        asr.setLayout(form)
        self.asr_engine = ComboBox([("", "Theo cài đặt chung")] + ASR_ENGINES)
        form.addRow("Bộ nhận dạng", self.asr_engine)
        layout.addWidget(asr)
        layout.addWidget(hint(
            "Thứ tự ưu tiên provider: video (tab Provider trong Editor) > project (ở đây) > mặc định (trang API). "
            "Chọn “Mặc định (…)” để project đi theo provider mặc định."
        ))
        layout.addWidget(hint("Mẫu style/layer/âm thanh cho video mới: lưu từ Editor → “Chạy tất cả ▾” → “Lưu … làm mẫu project”."))
        layout.addStretch()
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll_wrap(inner))

        self.name.editingFinished.connect(self.commit)
        for combo in (self.source_lang, self.target_lang, self.context_profile, self.asr_engine):
            combo.currentIndexChanged.connect(self.commit)
        self.commit_timer = QtCore.QTimer(self, singleShot=True, interval=600, timeout=self.commit)
        self.auto_context.toggled.connect(self.commit)
        self.auto_shorten.toggled.connect(self.commit)
        self.output_dir.changed.connect(self.commit)
        self.instructions.textChanged.connect(self._commit_later)
        self.auto_fill_default.toggled.connect(self._on_auto_fill_toggled)
        state.flushRequested.connect(self._flush)
        state.projectOpened.connect(self.load)
        state.settingsChanged.connect(self.load)

    def _commit_later(self, *_args) -> None:
        if not self._loading:
            self.commit_timer.start()

    def _flush(self) -> None:
        if self.commit_timer.isActive():
            self.commit_timer.stop()
            self.commit()

    def load(self) -> None:
        project = self.state.project
        if not project:
            return
        settings = self.state.settings
        self._loading = True
        self.name.setText(project.name)
        self.source_lang.set_value(project.source_language)
        self.asr_engine.set_value(project.asr_engine)
        self.target_lang.set_value(project.target_language)
        self.output_dir.set_value(project.output_dir)
        self.context_profile.set_items(
            [("", "Dùng provider dịch (nếu là LLM)")]
            + [(p.id, p.name) for p in settings.translate_profiles if p.kind in LLM_KINDS],
            keep=False,
        )
        self.context_profile.set_value(project.context_profile)
        self.auto_context.setChecked(project.context_auto_update)
        self.auto_shorten.setChecked(project.auto_shorten)
        if self.instructions.toPlainText() != project.instructions:
            self.instructions.setPlainText(project.instructions)
        self.auto_fill_default.setChecked(settings.auto_fill_instructions)
        self._loading = False

    def _on_auto_fill_toggled(self, checked: bool) -> None:
        if self._loading:
            return
        self._flush()
        self.state.settings.auto_fill_instructions = checked
        self.state.save_settings()

    def _fill_from_default(self) -> None:
        default_text = self.state.settings.default_instructions.strip()
        if not default_text:
            info(self, "Chưa có chỉ dẫn mặc định. Hãy nhập chỉ dẫn rồi bấm \"Áp dụng cho project mới\" hoặc cấu hình trong Cài đặt.")
            return
        current = self.instructions.toPlainText().strip()
        if current and current != default_text:
            if not confirm(self, "Điền chỉ dẫn mặc định", "Thay thế nội dung chỉ dẫn hiện tại bằng chỉ dẫn mặc định?"):
                return
        self.instructions.setPlainText(default_text)
        self.commit()

    def _apply_as_default(self) -> None:
        self.commit()
        text = self.instructions.toPlainText().strip()
        if not text:
            if not self.state.settings.default_instructions.strip():
                info(self, "Ô chỉ dẫn thêm đang trống. Hãy nhập prompt trước khi áp dụng cho project mới.")
                return
            if not confirm(self, "Xoá chỉ dẫn mặc định", "Ô chỉ dẫn đang trống. Xoá chỉ dẫn mặc định hiện có?"):
                return
        self.state.settings.default_instructions = text
        if text:
            self.state.settings.auto_fill_instructions = True
        self.state.save_settings()
        if text:
            info(self, "Đã lưu chỉ dẫn hiện tại làm mặc định. Các project mới tạo sẽ tự động được điền chỉ dẫn này.")
        else:
            info(self, "Đã xoá chỉ dẫn mặc định.")

    def commit(self, *_args) -> None:
        project = self.state.project
        if self._loading or not project:
            return
        self.commit_timer.stop()
        project.name = self.name.text().strip() or project.name
        project.source_language = self.source_lang.value()
        project.asr_engine = self.asr_engine.value()
        project.target_language = self.target_lang.value()
        project.output_dir = self.output_dir.value()
        project.context_profile = self.context_profile.value() or ""
        project.context_auto_update = self.auto_context.isChecked()
        project.auto_shorten = self.auto_shorten.isChecked()
        project.instructions = self.instructions.toPlainText().strip()
        self.state.save_project()

class ProjectsPage(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        splitter = QtWidgets.QSplitter()
        splitter.setChildrenCollapsible(False)
        self.list = ProjectList(state)
        self.list.setMinimumWidth(240)
        splitter.addWidget(self.list)
        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(8, 0, 0, 0)
        header = QtWidgets.QHBoxLayout()
        self.header = title_label("Chưa mở project", " ")
        header.addWidget(self.header, 1)
        self.open_output = push_button("Thư mục xuất", self._open_output, "export")
        self.open_folder = push_button("Mở thư mục", lambda: state.store and open_path(str(state.store.root)), "folder")
        header.addWidget(self.open_output)
        header.addWidget(self.open_folder)
        right_layout.addLayout(header)
        self.tabs = QtWidgets.QTabWidget()
        self.videos = VideosTab(state)
        self.context = ContextTab(state)
        self.settings = ProjectSettingsTab(state)
        self.tabs.addTab(self.videos, "Video")
        self.tabs.addTab(self.context, "Ngữ cảnh chung")
        self.tabs.addTab(self.settings, "Cấu hình project")
        right_layout.addWidget(self.tabs, 1)
        self.placeholder = QtWidgets.QLabel("Tạo project mới hoặc chọn một project bên trái.")
        self.placeholder.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.placeholder.setStyleSheet(f"color: {TEXT_DIM}; font-size: 15px;")
        right_layout.addWidget(self.placeholder, 1)
        splitter.addWidget(right)
        splitter.setSizes([280, 920])
        layout.addWidget(splitter)
        state.projectOpened.connect(self._update)
        state.projectChanged.connect(self._update)
        self._meta_timer = QtCore.QTimer(self, singleShot=True, interval=700, timeout=self._update)
        state.videoChanged.connect(lambda _vid: self._meta_timer.start())
        self._update()

    def _open_output(self) -> None:
        if self.state.store and self.state.project:
            open_path(str(self.state.store.output_dir(self.state.project)))

    def _update(self) -> None:
        project, store = self.state.project, self.state.store
        has = project is not None
        self.tabs.setVisible(has)
        self.open_folder.setVisible(has)
        self.open_output.setVisible(has)
        self.placeholder.setVisible(not has)
        title = self.header.findChild(QtWidgets.QLabel, "Title")
        subtitle = self.header.findChild(QtWidgets.QLabel, "Subtitle")
        if title:
            title.setText(project.name if project else "Chưa mở project")
        if subtitle:
            if project and store:
                done = 0
                for ref in project.videos:
                    try:
                        if store.load_video(ref.id).stage("render") == "done":
                            done += 1
                    except OSError:
                        pass
                subtitle.setText(
                    f"{len(project.videos)} video · "
                    f"{display_name(project.source_language)} → {display_name(project.target_language)} · "
                    f"Đã xuất {done}/{len(project.videos)}"
                )
            else:
                subtitle.setText("")
