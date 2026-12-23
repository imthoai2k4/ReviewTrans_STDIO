from __future__ import annotations

import time

from PyQt6 import QtCore, QtGui, QtWidgets

from ...core.pipeline.runner import STEP_LABELS, ordered_steps
from ...core.resolve import resolve
from ..jobs import CANCELLED, DONE, ERROR, JOB_STATE_LABELS, PAUSED, PAUSING, PENDING, RUNNING, STOPPED, Job
from ..state import AppState
from ..theme import ACCENT, BORDER, DANGER, PANEL_2, SUCCESS, TEXT, TEXT_DIM, WARNING
from ..widgets.common import hint, info, push_button, title_label
from ..widgets.queue_run import QueueRunDialog
from ..widgets.queue_table import QueueTable
from ..widgets.qc import show_qc

COLORS = {
    PENDING: TEXT_DIM, RUNNING: ACCENT, DONE: SUCCESS, ERROR: DANGER,
    STOPPED: WARNING, CANCELLED: TEXT_DIM, PAUSING: WARNING, PAUSED: WARNING,
}

FILTERS = {
    "all": ("Tất cả", None, ACCENT),
    "running": ("Đang chạy", {RUNNING, PAUSING}, ACCENT),
    "pending": ("Chờ", {PENDING}, TEXT_DIM),
    "paused": ("Đã dừng", {PAUSED, STOPPED, CANCELLED}, WARNING),
    "error": ("Lỗi", {ERROR}, DANGER),
    "done": ("Xong", {DONE}, SUCCESS),
}


class QueuePage(QtWidgets.QWidget):
    CHECK, NUMBER, PROJECT, VIDEO, STEP, STATUS, PROGRESS, MESSAGE, ELAPSED, ACTIONS = range(10)

    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.queue = state.jobs
        self._filter = "all"
        self._compact_table = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(14, 14, 14, 10)
        layout.setSpacing(10)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(title_label("Hàng đợi xử lý", "Theo dõi từng tập và tiếp tục từ bước đang dừng. Các video được xử lý lần lượt."), 1)
        self.queue_status = QtWidgets.QLabel()
        header.addWidget(self.queue_status)
        layout.addLayout(header)

        toolbar = QtWidgets.QHBoxLayout()
        self.run_all_button = push_button("Chạy tất cả video…", lambda: self._run_project(True), "run", "Primary")
        self.run_selected_button = push_button("Chọn video để chạy…", lambda: self._run_project(False), "run")
        toolbar.addWidget(self.run_all_button)
        toolbar.addWidget(self.run_selected_button)
        qc = push_button("QC", self._check_quality)
        qc.setToolTip("Kiểm tra các tập đã chọn hoặc toàn bộ project đang mở")
        toolbar.addWidget(qc)
        toolbar.addStretch()
        self.stop_button = push_button("Tạm dừng", self.queue.pause, "stop")
        self.stop_button.setToolTip("Dừng video hiện tại và giữ toàn bộ hàng đợi để tiếp tục sau.")
        self.resume_button = push_button("Tiếp tục", self.queue.resume, "play")
        self.resume_button.setToolTip("Tiếp tục bước đang dừng, rồi lần lượt xử lý các video còn lại.")
        self.queue_control = QtWidgets.QStackedWidget()
        for button in (self.stop_button, self.resume_button):
            self.queue_control.addWidget(button)
        self.queue_control.setSizePolicy(QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Fixed)
        self.queue_control.setFixedHeight(max(self.stop_button.sizeHint().height(), self.resume_button.sizeHint().height()))
        toolbar.addWidget(self.queue_control)
        self.clear_finished_button = push_button("Dọn việc đã kết thúc", self._clear, "refresh")
        self.clear_finished_button.setToolTip("Toàn bộ hàng đợi: gỡ các việc đã xong, lỗi, dừng hoặc huỷ; giữ dữ liệu project.")
        toolbar.addWidget(self.clear_finished_button)
        layout.addLayout(toolbar)
        state.projectOpened.connect(self._update_run_buttons)
        state.projectChanged.connect(self._update_run_buttons)
        self._update_run_buttons()

        filters = QtWidgets.QHBoxLayout()
        filters.setSpacing(6)
        self.filter_group = QtWidgets.QButtonGroup(self)
        self.filter_group.setExclusive(True)
        self.filter_buttons: dict[str, QtWidgets.QPushButton] = {}
        for key, (label, _states, color) in FILTERS.items():
            button = QtWidgets.QPushButton(label)
            button.setCheckable(True)
            button.setMinimumHeight(36)
            button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            button.setStyleSheet(
                f"QPushButton {{ padding: 6px 12px; border: 1px solid {BORDER}; border-radius: 6px; color: {TEXT_DIM}; }}"
                f"QPushButton:hover {{ border-color: {color}; color: {TEXT}; }}"
                f"QPushButton:checked {{ background: {PANEL_2}; border-color: {color}; color: {color}; font-weight: 600; }}"
            )
            button.clicked.connect(lambda _checked=False, value=key: self._set_filter(value))
            self.filter_group.addButton(button)
            self.filter_buttons[key] = button
            filters.addWidget(button)
        self.filter_buttons["all"].setChecked(True)
        self.filter_buttons["paused"].setToolTip("Video đã tạm dừng, dừng hoặc huỷ.")
        filters.addStretch()
        self.visible_summary = hint("")
        filters.addWidget(self.visible_summary)
        layout.addLayout(filters)

        self.table = QueueTable()
        self.table.setHorizontalHeaderLabels(["", "#", "Project", "Video", "Bước hiện tại", "Trạng thái", "Tiến độ", "Thông báo", "Thời gian", "Thao tác"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setStyleSheet("QTableWidget::item { padding: 5px; }")
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        header_view = self.table.horizontalHeader()
        header_view.setMinimumSectionSize(36)
        header_view.setDefaultAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        header_view.setSectionResizeMode(self.VIDEO, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(self.MESSAGE, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for column, width in ((self.CHECK, 42), (self.NUMBER, 40), (self.PROJECT, 94), (self.STEP, 190),
                              (self.STATUS, 100), (self.PROGRESS, 110), (self.ELAPSED, 90), (self.ACTIONS, 176)):
            self.table.setColumnWidth(column, width)
        self.select_all_button = header_view.check_all
        self.select_all_button.clicked.connect(self._toggle_select_all)
        self.table.itemSelectionChanged.connect(self._update_controls)
        self.table.itemChanged.connect(self._on_check_changed)
        self.table.cellDoubleClicked.connect(self._show_message)
        self.table.horizontalHeaderItem(self.MESSAGE).setToolTip("Di chuột hoặc nhấp đúp vào thông báo để xem đầy đủ.")
        self.table.viewport().installEventFilter(self)
        self.table.setContextMenuPolicy(QtCore.Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        for key, callback in (
            (QtGui.QKeySequence.StandardKey.SelectAll, self.select_all),
            (QtGui.QKeySequence.StandardKey.Delete, self._remove_selected),
        ):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), self.table)
            shortcut.setContext(QtCore.Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        layout.addWidget(self.table, 1)

        footer = QtWidgets.QHBoxLayout()
        self.selection_summary = hint("")
        footer.addWidget(self.selection_summary)
        self.clear_selection_button = push_button("Bỏ chọn", self.clear_selection)
        self.remove_button = push_button("Xoá đã chọn", self._remove_selected, "delete", "Danger")
        footer.addWidget(self.clear_selection_button)
        footer.addWidget(self.remove_button)
        footer.addStretch()
        self.selection_hint = hint("Tích ô đầu dòng hoặc giữ Ctrl / Shift để chọn nhiều video.")
        self.selection_hint.setWordWrap(False)
        footer.addWidget(self.selection_hint)
        layout.addLayout(footer)

        self.rows: dict[int, int] = {}
        self.bars: dict[int, QtWidgets.QProgressBar] = {}
        self.queue.jobAdded.connect(self._add_job)
        self.queue.jobsRemoved.connect(self._remove_rows)
        self.queue.jobChanged.connect(self._update_job)
        self.queue.videoLocksChanged.connect(self._update_recovery_actions)
        self.queue.pausedChanged.connect(self._update_controls)
        self.queue.busyChanged.connect(self._update_controls)
        for job in self.queue.jobs:
            self._add_job(job)
        self._refresh_overview()
        self._update_column_layout()
        self.timer = QtCore.QTimer(self, interval=1000, timeout=self._tick)
        self.timer.start()

    def _add_job(self, job: Job) -> None:
        blocker = QtCore.QSignalBlocker(self.table)
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.rows[job.id] = row
        for col, text in enumerate(["", str(job.id), job.project_name, job.video_name, "", "", "", "", "", ""]):
            item = QtWidgets.QTableWidgetItem(text)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, job.id)
            item.setToolTip(text)
            if col == self.CHECK:
                item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(QtCore.Qt.CheckState.Unchecked)
            if col == self.VIDEO:
                item.setText(f"{job.video_name}\n{job.project_name}" if self._compact_table else job.video_name)
                item.setToolTip(f"{job.video_name}\nProject: {job.project_name}")
                font = item.font()
                font.setBold(True)
                item.setFont(font)
            self.table.setItem(row, col, item)
        bar = QtWidgets.QProgressBar()
        bar.setRange(0, 1000)
        bar.setFormat("%p%")
        bar.setFixedHeight(18)
        bar.setAccessibleName(f"Tiến độ video {job.video_name}")
        self.bars[job.id] = bar
        cell = QtWidgets.QWidget()
        cell.setObjectName("QueueProgressCell")
        cell.setStyleSheet("QWidget#QueueProgressCell { background: transparent; }")
        cell.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        cell_layout = QtWidgets.QVBoxLayout(cell)
        cell_layout.setContentsMargins(8, 0, 8, 0)
        cell_layout.addWidget(bar)
        self.table.setCellWidget(row, self.PROGRESS, cell)
        blocker.unblock()
        self._update_job(job)

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if watched is self.table.viewport() and event.type() == QtCore.QEvent.Type.Resize and hasattr(self, "rows"):
            self._update_column_layout()
        return super().eventFilter(watched, event)

    def _update_column_layout(self) -> None:
        compact = self.table.viewport().width() < 1180
        if compact == self._compact_table:
            return
        self._compact_table = compact
        self.table.setColumnHidden(self.NUMBER, compact)
        self.table.setColumnHidden(self.PROJECT, compact)
        self.table.setColumnWidth(self.ACTIONS, 104 if compact else 176)
        self.table.horizontalHeaderItem(self.VIDEO).setText("Video / Project" if compact else "Video")
        for job in self.queue.jobs:
            row = self.rows.get(job.id)
            if row is not None:
                self.table.item(row, self.VIDEO).setText(f"{job.video_name}\n{job.project_name}" if compact else job.video_name)
                self._update_recovery_action(job)

    def _set_filter(self, key: str) -> None:
        if key not in FILTERS:
            return
        self._filter = key
        self.filter_buttons[key].setChecked(True)
        self.clear_selection()
        self._refresh_overview()

    def _visible_jobs(self) -> list[Job]:
        return [job for job in self.queue.jobs if (row := self.rows.get(job.id)) is not None and not self.table.isRowHidden(row)]

    def _refresh_overview(self) -> None:
        states = FILTERS[self._filter][1]
        blocker = QtCore.QSignalBlocker(self.table)
        for job in self.queue.jobs:
            row = self.rows.get(job.id)
            if row is None:
                continue
            hidden = states is not None and job.state not in states
            self.table.setRowHidden(row, hidden)
            if hidden:
                self.table.item(row, self.CHECK).setCheckState(QtCore.Qt.CheckState.Unchecked)
                self.table.selectionModel().select(
                    self.table.model().index(row, self.CHECK),
                    QtCore.QItemSelectionModel.SelectionFlag.Deselect | QtCore.QItemSelectionModel.SelectionFlag.Rows,
                )
        blocker.unblock()
        for key, (label, grouped, _color) in FILTERS.items():
            count = sum(grouped is None or job.state in grouped for job in self.queue.jobs)
            self.filter_buttons[key].setText(f"{label}  ·  {count}")
            self.filter_buttons[key].setAccessibleName(f"{label}: {count} video")
        visible = len(self._visible_jobs())
        self.visible_summary.setText(f"Hiển thị {visible}/{len(self.queue.jobs)} video")
        if self.queue.jobs:
            self.table.set_empty_state(
                "Không có video ở trạng thái này",
                "Chọn Tất cả hoặc một trạng thái khác để xem các video trong hàng đợi.",
            )
        else:
            self.table.set_empty_state("Hàng đợi đang trống", "Chọn video từ project để bắt đầu xử lý.")
        self._update_controls()

    def _update_controls(self, *_args) -> None:
        paused = self.queue.is_paused()
        self.stop_button.setEnabled(
            not paused
            and any(j.state in (PENDING, RUNNING, PAUSING, PAUSED) for j in self.queue.jobs)
        )
        self.resume_button.setEnabled(paused)
        self.queue_control.setCurrentWidget(self.resume_button if paused else self.stop_button)
        active = any(j.state in (RUNNING, PAUSING) for j in self.queue.jobs)
        if paused:
            status = "Đang dừng hàng đợi" if active else "Hàng đợi đã tạm dừng"
        else:
            status = "Đang xử lý" if active else "Sẵn sàng"
        self.queue_status.setText("● " + status)
        self.queue_status.setStyleSheet(f"color: {WARNING if paused else ACCENT if active else TEXT_DIM};")
        self.clear_finished_button.setEnabled(any(
            job.state not in (PENDING, RUNNING, PAUSING, PAUSED) and self.queue.can_remove(job)
            for job in self.queue.jobs
        ))
        selected = self._selected_jobs()
        visible = self._visible_jobs()
        blocked = any(not self.queue.can_remove(job) for job in selected)
        self.remove_button.setVisible(bool(selected))
        self.remove_button.setEnabled(bool(selected) and not blocked)
        self.remove_button.setText(f"Xoá đã chọn ({len(selected)})")
        self.remove_button.setToolTip(
            "Dừng video đang chạy và chờ dừng hẳn trước khi xoá."
            if blocked else "Gỡ các video đã chọn khỏi hàng đợi, giữ file video và dữ liệu project."
        )
        self.select_all_button.setEnabled(bool(visible))
        blocker = QtCore.QSignalBlocker(self.select_all_button)
        check_state = (
            QtCore.Qt.CheckState.Checked if selected and len(selected) == len(visible)
            else QtCore.Qt.CheckState.PartiallyChecked if selected else QtCore.Qt.CheckState.Unchecked
        )
        self.select_all_button.setCheckState(check_state)
        blocker.unblock()
        self.clear_selection_button.setVisible(bool(selected))
        self.clear_selection_button.setEnabled(bool(selected))
        self.selection_summary.setText(f"Đã chọn {len(selected)}/{len(visible)} video")
        if blocked:
            self.selection_hint.setText("Tạm dừng video đang chạy và chờ dừng hẳn trước khi xoá.")
            self.selection_hint.setStyleSheet(f"color: {WARNING}; font-size: 12px;")
        else:
            self.selection_hint.setText(
                "Chỉ gỡ khỏi hàng đợi; giữ file video và dữ liệu project." if selected
                else "Tích ô đầu dòng hoặc giữ Ctrl / Shift để chọn nhiều video.",
            )
            self.selection_hint.setStyleSheet(f"color: {TEXT_DIM}; font-size: 12px;")

    def _update_job(self, job: Job) -> None:
        row = self.rows.get(job.id)
        if row is None:
            return
        state_item = self.table.item(row, self.STATUS)
        state_text = JOB_STATE_LABELS.get(job.state, job.state)
        color = COLORS.get(job.state, TEXT_DIM)
        state_item.setText("● " + state_text)
        state_item.setForeground(QtGui.QColor(color))
        state_item.setToolTip(job.error)
        step_item = self.table.item(row, self.STEP)
        step_item.setText(self._step_text(job))
        step_item.setToolTip(job.steps_label)
        message = job.error or job.message or ("Đang chờ đến lượt" if job.state == PENDING else state_text)
        message_item = self.table.item(row, self.MESSAGE)
        message_item.setText(" ".join(message.split()))
        message_item.setToolTip(message)
        message_item.setForeground(QtGui.QColor(DANGER if job.state == ERROR else TEXT_DIM))
        bar = self.bars[job.id]
        bar.setValue(int(job.progress * 10))
        bar.setToolTip(f"{job.progress:.0f}% · {self._step_text(job)}")
        if bar.property("queueState") != job.state:
            bar.setProperty("queueState", job.state)
            bar.setStyleSheet(
                f"QProgressBar {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 4px; color: {TEXT}; text-align: center; font-size: 11px; }}"
                f"QProgressBar::chunk {{ background: {color}; border-radius: 3px; }}"
            )
        self.table.item(row, self.ELAPSED).setText(self._elapsed(job))
        self._update_recovery_action(job)
        self._refresh_overview()

    @staticmethod
    def _step_text(job: Job) -> str:
        steps = ordered_steps(job.steps)
        if not steps:
            return "—"
        if job.state == DONE:
            return f"Hoàn tất · {len(steps)}/{len(steps)}"
        if job.step in steps:
            return f"{STEP_LABELS[job.step]} · {steps.index(job.step) + 1}/{len(steps)}"
        return f"Chưa bắt đầu · 0/{len(steps)}"

    def _update_run_buttons(self) -> None:
        has_videos = bool(self.state.project and self.state.project.videos)
        for button in (self.run_selected_button, self.run_all_button):
            button.setEnabled(has_videos)
            button.setToolTip("Chọn từ video của project đang mở." if has_videos else "Mở project có video để chạy.")

    def _check_quality(self):
        store = self.state.store
        ids = [j.video_id for j in self._selected_jobs() if store and j.project_root == str(store.root)]
        show_qc(self, self.state, ids, batch=True)

    def _run_project(self, all_videos: bool) -> None:
        project, store = self.state.project, self.state.store
        if not (project and store):
            return
        root = str(store.root)
        selected_ids = {job.video_id for job in self._selected_jobs() if job.project_root == root}
        latest = {job.video_id: job for job in self.queue.jobs if job.project_root == root}
        failed = {vid: job for vid, job in latest.items() if self.queue.can_retry_failed(job)}
        videos = [video for video in project.videos if not self.state.is_video_locked(video.id)]
        if not videos:
            info(self, "Các video của project đã có trong hàng đợi.")
            return
        dialog = QueueRunDialog(project.name, videos, selected_ids, failed, all_videos, self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        if self.state.store is not store:
            return

        steps, only_missing = dialog.steps(), dialog.only_missing.isChecked()
        batch_settings = project.batch_settings if project.batch_settings and project.batch_settings.enabled else None
        pending = []
        for video_id in dialog.video_ids():
            if self.state.is_video_locked(video_id):
                continue
            job = failed.get(video_id)
            if job is not None:
                self._retry_failed(job)
            else:
                pending.append(video_id)
        if pending:
            self.state.enqueue(pending, steps, only_missing=only_missing, batch_settings=batch_settings,
                               skip_existing_asr=only_missing)

    def _update_recovery_actions(self) -> None:
        for job in self.queue.jobs:
            if job.state == ERROR:
                self._update_recovery_action(job)

    def _update_recovery_action(self, job: Job) -> None:
        row = self.rows.get(job.id)
        if row is None:
            return
        col = self.table.columnCount() - 1
        button = self.table.cellWidget(row, col)
        if job.state != ERROR:
            if button is not None:
                self.table.removeCellWidget(row, col)
            return
        if button is None:
            button = QtWidgets.QToolButton()
            button.clicked.connect(lambda: self._retry_failed(job))
            if job.step == "translate":
                menu = QtWidgets.QMenu(button)
                menu.addAction("Đổi API và dịch tiếp…", lambda: self._change_api_and_retry(job))
                button.setMenu(menu)
                button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.MenuButtonPopup)
            self.table.setCellWidget(row, col, button)
        button.setText(("Tiếp tục" if self._compact_table else "Tiếp tục từ bước lỗi") if job.step else "Thử lại")
        button.setToolTip(job.error)
        button.setEnabled(self.queue.can_retry_failed(job))

    def _retry_failed(self, job: Job, profile_id: str = "") -> None:
        if self.state.store and str(self.state.store.root) == job.project_root:
            if not self.state.flush():
                return
            self.state.save_project()
            if self.state.save_failed:
                return
        self.queue.retry_failed(job, profile_id)

    def _change_api_and_retry(self, job: Job) -> None:
        if not self.queue.can_retry_failed(job):
            return
        store = self.state.store if self.state.store and str(self.state.store.root) == job.project_root else None
        if store:
            doc = store.load_video(job.video_id)
            current = resolve(self.state.settings, "translate", self.state.project, doc).profile
        else:
            current = None
        choices = [profile for profile in self.state.settings.translate_profiles if profile != current]
        if not choices:
            info(self, "Thêm một cấu hình dịch khác ở trang API rồi thử lại.")
            return
        names = [f"{i}. {profile.name} · {profile.model or profile.kind}" for i, profile in enumerate(choices, 1)]
        name, ok = QtWidgets.QInputDialog.getItem(
            self, "Đổi API và dịch tiếp", "API dịch mới cho video này", names, 0, False,
        )
        if ok:
            self._retry_failed(job, choices[names.index(name)].id)

    def _tick(self) -> None:
        current = self.queue.current()
        if current:
            row = self.rows.get(current.id)
            if row is not None:
                self.table.item(row, self.ELAPSED).setText(self._elapsed(current))

    @staticmethod
    def _elapsed(job: Job) -> str:
        seconds = int(job.elapsed())
        return time.strftime("%H:%M:%S", time.gmtime(seconds)) if seconds else ""

    def _selected_jobs(self) -> list[Job]:
        checked = {
            item.data(QtCore.Qt.ItemDataRole.UserRole)
            for row in range(self.table.rowCount())
            if not self.table.isRowHidden(row)
            and (item := self.table.item(row, self.CHECK)) and item.checkState() == QtCore.Qt.CheckState.Checked
        }
        ids = checked or {
            self.table.item(index.row(), self.CHECK).data(QtCore.Qt.ItemDataRole.UserRole)
            for index in self.table.selectionModel().selectedRows()
            if not self.table.isRowHidden(index.row())
        }
        return [job for job in self.queue.jobs if job.id in ids]

    def _toggle_select_all(self, _checked=False) -> None:
        if self.select_all_button.checkState() == QtCore.Qt.CheckState.Unchecked:
            self.clear_selection()
        else:
            self.select_all()

    def select_all(self) -> None:
        blocker = QtCore.QSignalBlocker(self.table)
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            self.table.item(row, self.CHECK).setCheckState(
                QtCore.Qt.CheckState.Unchecked if self.table.isRowHidden(row) else QtCore.Qt.CheckState.Checked,
            )
        blocker.unblock()
        self._update_controls()

    def clear_selection(self) -> None:
        blocker = QtCore.QSignalBlocker(self.table)
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            self.table.item(row, self.CHECK).setCheckState(QtCore.Qt.CheckState.Unchecked)
        blocker.unblock()
        self._update_controls()

    def _on_check_changed(self, item: QtWidgets.QTableWidgetItem) -> None:
        if item.column() == self.CHECK:
            self.table.clearSelection()
            self._update_controls()

    def _show_message(self, row: int, column: int) -> None:
        if column not in (self.MESSAGE, self.STATUS):
            return
        item = self.table.item(row, self.CHECK)
        job_id = item.data(QtCore.Qt.ItemDataRole.UserRole) if item else None
        job = next((job for job in self.queue.jobs if job.id == job_id), None)
        if job and (job.error or job.message):
            info(self, job.error or job.message, f"Thông báo — {job.video_name}")

    def _menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        job_id = self.table.item(index.row(), 0).data(QtCore.Qt.ItemDataRole.UserRole)
        if job_id not in {job.id for job in self._selected_jobs()}:
            self.clear_selection()
            self.table.selectRow(index.row())
        self.table.setCurrentCell(index.row(), index.column(), QtCore.QItemSelectionModel.SelectionFlag.NoUpdate)
        job = next((job for job in self.queue.jobs if job.id == job_id), None)
        if not job:
            return
        menu = QtWidgets.QMenu(self)
        if job.state == PENDING:
            menu.addAction("Huỷ", lambda: self.queue.cancel(job))
        if job.state == RUNNING:
            menu.addAction("Tạm dừng hàng đợi", self.queue.pause)
        if job.state == PAUSED:
            menu.addAction("Tiếp tục", self.queue.resume)
        if job.state == ERROR:
            action = menu.addAction("Tiếp tục từ bước lỗi" if job.step else "Thử lại", lambda: self._retry_failed(job))
            action.setEnabled(self.queue.can_retry_failed(job))
        if job.state in (STOPPED, CANCELLED, DONE):
            menu.addAction("Chạy lại", lambda: self.queue.retry(job))
        remove_action = menu.addAction("Xoá đã chọn khỏi hàng đợi", self._remove_selected)
        remove_action.setEnabled(self.remove_button.isEnabled())
        menu.addAction("Chép log", lambda: QtWidgets.QApplication.clipboard().setText("\n".join(job.logs)))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _clear(self) -> None:
        self.queue.clear_finished()

    def _remove_selected(self) -> None:
        selected = self._selected_jobs()
        if selected and all(self.queue.can_remove(job) for job in selected):
            self.queue.remove([job.id for job in selected])

    def _remove_rows(self, job_ids: list[int]) -> None:
        removed = set(job_ids)
        blocker = QtCore.QSignalBlocker(self.table)
        for row in reversed(range(self.table.rowCount())):
            job_id = self.table.item(row, 0).data(QtCore.Qt.ItemDataRole.UserRole)
            if job_id in removed:
                self.table.removeRow(row)
                self.bars.pop(job_id, None)
        self.rows = {self.table.item(r, 0).data(QtCore.Qt.ItemDataRole.UserRole): r for r in range(self.table.rowCount())}
        blocker.unblock()
        self._refresh_overview()
