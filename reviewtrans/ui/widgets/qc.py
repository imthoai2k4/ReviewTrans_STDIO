"""Bảng kiểm tra không khóa Editor, giữ phạm vi lô để kiểm tra lại."""
from __future__ import annotations

from collections import Counter
from math import isfinite

from PyQt6 import QtCore, QtGui, QtWidgets

from ...core.models import clone
from ...core.pipeline import RunContext
from ...core.pipeline.qc import Report, scan
from ...core.srt import format_clock
from ..jobs import run_background
from ..theme import DANGER, WARNING
from .common import ComboBox, hint, info, push_button


class _Issues(QtCore.QAbstractTableModel):
    columns = ("Mức độ", "Tập", "Câu", "Thời điểm", "Loại", "Chi tiết")

    def __init__(self, parent):
        super().__init__(parent)
        self.rows = []

    def set_rows(self, rows):
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()):
        return len(self.rows)

    def columnCount(self, parent=QtCore.QModelIndex()):
        return len(self.columns)

    def headerData(self, section, orientation, role):
        if role == QtCore.Qt.ItemDataRole.DisplayRole and orientation == QtCore.Qt.Orientation.Horizontal:
            return self.columns[section]

    def data(self, index, role):
        report, issue = self.rows[index.row()]
        s = issue.segment
        if role == QtCore.Qt.ItemDataRole.ForegroundRole and index.column() == 0:
            return QtGui.QColor(DANGER if issue.blocking else WARNING)
        if role == QtCore.Qt.ItemDataRole.ToolTipRole:
            return f"{report.source}\n{issue.detail}"
        if role == QtCore.Qt.ItemDataRole.DisplayRole:
            return ("Dừng xuất" if issue.blocking else "Cảnh báo", report.name, str(s.id) if s else "—",
                    format_clock(s.start) if s and isfinite(s.start) else "—", issue.kind, issue.detail)[index.column()]


class QCDialog(QtWidgets.QDialog):
    def __init__(self, state, ids, batch, parent=None):
        super().__init__(parent)
        self.state = state
        self.store = state.store
        self.ids = list(dict.fromkeys(ids))
        self.batch = batch
        self.reports: list[Report] = []
        self.task = None
        self.setWindowTitle("QC · Kiểm tra trước khi xuất")
        self.setWindowFlag(QtCore.Qt.WindowType.WindowMinimizeButtonHint)
        self.resize(970, 530)
        layout = QtWidgets.QVBoxLayout(self)
        self.summary = QtWidgets.QLabel()
        self.summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        filters = QtWidgets.QHBoxLayout()
        self.video = ComboBox()
        self.kind = ComboBox()
        filters.addWidget(self.video, 1)
        filters.addWidget(self.kind, 1)
        self.rescan = push_button("Kiểm tra lại cả lô", self.start, "refresh")
        filters.addWidget(self.rescan)
        layout.addLayout(filters)
        self.table = QtWidgets.QTableView()
        self.model = _Issues(self)
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QtWidgets.QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QTableView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, w in enumerate((100, 160, 60, 100, 180)):
            self.table.setColumnWidth(i, w)
        layout.addWidget(self.table)
        layout.addWidget(hint("Nhấp dòng để mở trong Editor. Kiểm tra lại sau khi sửa. "
                              "Dung lượng chỉ là ước tính, CRF/CQ chưa tính được kích thước video."))
        buttons = QtWidgets.QHBoxLayout()
        self.all_button = push_button("Kiểm tra toàn project", self._all)
        buttons.addWidget(self.all_button)
        buttons.addStretch()
        buttons.addWidget(push_button("Đóng", self.reject))
        layout.addLayout(buttons)
        self.table.clicked.connect(self._open)
        self.video.currentIndexChanged.connect(self._filter_video)
        self.kind.currentIndexChanged.connect(self._filter_kind)
        state.projectOpened.connect(self.reject)
        self.finished.connect(self._stop)
        self.finished.connect(self.deleteLater)

    def _stop(self):
        if self.task:
            self.task.stop_event.set()
            self.task = None

    def _all(self):
        self.ids = [v.id for v in self.state.project.videos]
        self.start()

    def start(self):
        if self.task or self.store is not self.state.store or not self.state.flush():
            return
        project = clone(self.state.project)
        current = {v.id for v in project.videos}
        self.ids = [vid for vid in self.ids if vid in current]
        if not self.ids:
            self.summary.setText("Các tập đã chọn không còn trong project.")
            self.model.set_rows([])
            return
        ctx = RunContext(self.store, project, self.state.settings_store.snapshot())
        ids, batch = self.ids.copy(), self.batch
        self.reports = []
        self.model.set_rows([])
        self.summary.setText("Đang đọc dữ liệu và kiểm tra giọng…")
        for widget in (self.video, self.kind, self.rescan, self.all_button):
            widget.setEnabled(False)

        def work(progress, stop):
            ctx.progress, ctx.stop_event = progress, stop
            return scan(ctx, ids, batch=batch)

        self.task = run_background(work, self._ready, self._failed, self._progress)
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.task.stop_and_wait)

    def _progress(self, _value, message):
        if self.task:
            self.summary.setText(message)

    def _failed(self, message):
        if self.task:
            self._ready([])
            self.summary.setText(message)

    def _ready(self, reports):
        if not self.task:
            return
        self.task = None
        self.reports = reports
        for widget in (self.video, self.kind, self.rescan, self.all_button):
            widget.setEnabled(True)
        items = [("", f"Tất cả ({len(reports)} tập)")]
        for i, r in enumerate(reports, 1):
            items.append((r.video_id, f"{i}. {r.name} · {len(r.issues)} mục"))
        self.video.set_items(items)
        self._filter_video()

    def _filter_video(self):
        vid = self.video.value()
        reports = [r for r in self.reports if not vid or r.video_id == vid]
        rows = [(r, issue) for r in reports for issue in r.issues]
        counts = Counter(i.kind for _, i in rows)
        kinds = [(k, f"{k} ({v})") for k, v in counts.most_common()]
        self.kind.set_items([("", f"Tất cả loại ({len(rows)})"), *kinds])
        errors = sum(i.blocking for _, i in rows)
        lines = len({(r.video_id, i.segment.id) for r, i in rows if i.segment})
        self.summary.setText(f"{len(reports)} tập   ·   {sum(r.blocked for r in reports)} tập cần dừng   ·   "
                             f"{errors} lỗi   ·   {len(rows) - errors} cảnh báo   ·   {lines} câu liên quan")
        self._filter_kind()

    def _filter_kind(self):
        vid, kind = self.video.value(), self.kind.value()
        self.model.set_rows([(r, i) for r in self.reports if not vid or r.video_id == vid
                             for i in r.issues if not kind or i.kind == kind])

    def _open(self, index):
        if not index.isValid() or self.store is not self.state.store or not self.state.flush():
            return
        report, issue = self.model.rows[index.row()]
        if not any(v.id == report.video_id for v in self.state.project.videos):
            self.summary.setText("Tập đã bị xóa. Hãy kiểm tra lại.")
            return
        self.state.openVideoRequested.emit(report.video_id)
        if issue.segment:
            self.state.focusIssueRequested.emit(report.video_id, report.source, issue.segment)
        self.showMinimized()


def show_qc(parent, state, ids, *, batch=False):
    if not (state.store and state.project and state.project.videos):
        info(parent, "Hãy mở project có video để kiểm tra.")
        return
    scope = ids or [v.id for v in state.project.videos]
    dialog = QCDialog(state, scope, batch, parent.window())
    dialog.show()
    dialog.start()
