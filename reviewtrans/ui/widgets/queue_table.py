from __future__ import annotations

from PyQt6 import QtCore, QtGui, QtWidgets

from ..theme import TEXT, TEXT_DIM


class QueueHeader(QtWidgets.QHeaderView):
    """Ô chọn tất cả nằm trong tiêu đề cột, hỗ trợ chọn một phần."""

    def __init__(self, parent=None):
        super().__init__(QtCore.Qt.Orientation.Horizontal, parent)
        self.check_all = QtWidgets.QCheckBox(self.viewport())
        self.check_all.setTristate(True)
        self.check_all.setAccessibleName("Chọn tất cả video đang hiển thị")
        self.check_all.setToolTip("Chọn hoặc bỏ chọn tất cả video đang hiển thị.")
        self.sectionResized.connect(self._position_checkbox)
        self.sectionMoved.connect(self._position_checkbox)
        self.geometriesChanged.connect(self._position_checkbox)
        self.setHighlightSections(False)
        self.setMinimumHeight(36)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_checkbox()

    def _position_checkbox(self, *_args) -> None:
        size = self.check_all.sizeHint()
        x = self.sectionViewportPosition(0) + (self.sectionSize(0) - size.width()) // 2
        self.check_all.setGeometry(x, (self.height() - size.height()) // 2, size.width(), size.height())


class QueueTable(QtWidgets.QTableWidget):
    """Bảng hàng đợi có hướng dẫn khi trống, vẫn giữ tiêu đề cột."""

    def __init__(self, parent=None):
        super().__init__(0, 10, parent)
        self.empty_title = "Hàng đợi đang trống"
        self.empty_detail = "Chọn video từ project để bắt đầu xử lý."
        header = QueueHeader(self)
        self.setHorizontalHeader(header)
        self.horizontalScrollBar().valueChanged.connect(header._position_checkbox)

    def set_empty_state(self, title: str, detail: str) -> None:
        self.empty_title, self.empty_detail = title, detail
        self.viewport().update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if any(not self.isRowHidden(row) for row in range(self.rowCount())):
            return
        painter = QtGui.QPainter(self.viewport())
        center = self.viewport().rect().center()
        font = self.font()
        font.setBold(True)
        if font.pixelSize() > 0:
            font.setPixelSize(font.pixelSize() + 2)
        else:
            font.setPointSize(font.pointSize() + 2)
        painter.setFont(font)
        painter.setPen(QtGui.QColor(TEXT))
        painter.drawText(
            QtCore.QRect(24, center.y() - 40, self.viewport().width() - 48, 32),
            QtCore.Qt.AlignmentFlag.AlignCenter, self.empty_title,
        )
        painter.setFont(self.font())
        painter.setPen(QtGui.QColor(TEXT_DIM))
        painter.drawText(
            QtCore.QRect(24, center.y(), self.viewport().width() - 48, 56),
            QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.TextFlag.TextWordWrap,
            self.empty_detail,
        )
        painter.end()
