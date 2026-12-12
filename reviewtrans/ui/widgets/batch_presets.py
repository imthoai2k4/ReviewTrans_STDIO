from __future__ import annotations

from collections.abc import Callable

from PyQt6 import QtCore, QtWidgets

from ...core.batch_presets import BatchPresets
from ...core.models import BatchSettings, clone
from ..theme import WARNING
from .common import ComboBox, confirm, error, hint, push_button


class BatchPresetBar(QtWidgets.QWidget):
    """Các thao tác thư viện được lưu riêng với nút lưu project."""

    def __init__(self, read: Callable[[], BatchSettings], load: Callable[[BatchSettings], None]):
        super().__init__()
        self.read, self.load = read, load
        self.original = read()
        self.baseline = self.original
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("Mẫu hàng loạt"))
        self.combo = ComboBox()
        self.combo.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(16)
        self.combo.setToolTip("Chọn mẫu để nạp âm thanh, phụ đề và layer vào cả ba tab.")
        row.addWidget(self.combo, 1)
        self.create_button = push_button("Lưu mẫu mới…", self._create)
        self.update_button = push_button("Cập nhật mẫu", self._update)
        self.manage = push_button("Quản lý")
        menu = QtWidgets.QMenu(self.manage)
        menu.addAction("Nạp lại bản đã lưu", self._reload)
        menu.addAction("Đổi tên…", self._rename)
        menu.addAction("Nhân bản mẫu…", self._duplicate)
        menu.addSeparator()
        menu.addAction("Xóa mẫu…", self._delete)
        self.manage.setMenu(menu)
        for button in (self.create_button, self.update_button, self.manage):
            button.setAutoDefault(False)
            row.addWidget(button)
        layout.addLayout(row)
        status = QtWidgets.QHBoxLayout()
        status.setSpacing(16)
        self.default_check = QtWidgets.QCheckBox("Mặc định cho project mới")
        self.default_check.setToolTip("Tự nạp bản mẫu đã lưu khi bật cài đặt chung lần đầu. Mỗi project giữ bản sao riêng.")
        status.addWidget(self.default_check)
        self.note = hint("")
        self.note.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        status.addWidget(self.note, 1)
        layout.addLayout(status)
        try:
            self.library = BatchPresets()
        except (OSError, ValueError) as exc:
            self.note.setStyleSheet(f"color: {WARNING}")
            self.note.setText(f"Không đọc được thư viện mẫu. {exc}")
            self.setEnabled(False)
            return
        self.active = self.original.preset_id if self.original.preset_id in self.library.items else ""
        self._refresh()
        self.combo.currentIndexChanged.connect(self._choose)
        self.default_check.clicked.connect(self._set_default)

    def _refresh(self, message: str = "") -> None:
        items = [("", "Cài đặt riêng của project")]
        for key, preset in self.library.items.items():
            mark = "★ " if key == self.library.default_id else ""
            items.append((key, f"{mark}{preset.preset_name}  ·  {preset.preview_aspect}"))
        self.combo.set_items(items, keep=False)
        with QtCore.QSignalBlocker(self.combo):
            self.combo.set_value(self.active)
        for control in (self.update_button, self.manage, self.default_check):
            control.setEnabled(bool(self.active))
        self.default_check.setChecked(bool(self.active) and self.active == self.library.default_id)
        if not message and self.active and self.read() != self.library.items[self.active]:
            message = "Project có chỉnh sửa riêng. Chọn Quản lý → Nạp lại bản đã lưu để lấy cấu hình từ mẫu."
        self.note.setText(message or (
            "Chọn “Cập nhật mẫu” để lưu thay đổi cho các project sau."
            if self.active else "Chọn “Lưu mẫu mới” để dùng lại âm thanh, phụ đề và layer ở project khác."
        ))

    def _replace(self, settings: BatchSettings) -> None:
        self.load(clone(settings))
        self.baseline = self.read()

    def _choose(self) -> None:
        key = self.combo.value()
        if self.read() != self.baseline and not confirm(
            self, "Đổi mẫu", "Bỏ các chỉnh sửa chưa lưu trong cả ba tab để nạp cấu hình khác?"
        ):
            self._refresh()
            return
        self.active = key
        self._replace(self.library.get(key) if key else self.original)
        self._refresh()

    def _reload(self) -> None:
        if confirm(self, "Nạp lại mẫu", "Thay nội dung cả ba tab bằng bản mẫu đã lưu gần nhất?"):
            self._replace(self.library.get(self.active))
            self._refresh()

    def _save(self, settings: BatchSettings, name: str, key: str = "") -> None:
        try:
            saved = self.library.save(settings, name, key)
        except (ValueError, OSError) as exc:
            error(self, str(exc), "Không thể lưu mẫu")
            return
        self.active = saved.preset_id
        self._replace(saved)
        self._refresh("Đã lưu mẫu và ảnh. Chọn “Lưu và dùng khi chạy” để áp dụng cho project này.")

    def _create(self) -> None:
        name, ok = QtWidgets.QInputDialog.getText(self, "Lưu mẫu mới", "Tên mẫu hàng loạt")
        if ok:
            self._save(self.read(), name)

    def _update(self) -> None:
        name = self.library.items[self.active].preset_name
        if confirm(self, "Cập nhật mẫu", f"Ghi đè mẫu “{name}” bằng cài đặt của cả ba tab? Các project khác vẫn giữ bản riêng."):
            self._save(self.read(), name, self.active)

    def _duplicate(self) -> None:
        preset = self.library.get(self.active)
        name, ok = QtWidgets.QInputDialog.getText(self, "Nhân bản mẫu", "Tên bản sao", text=preset.preset_name + " (bản sao)")
        if ok:
            try:
                self.library.save(preset, name)
            except (ValueError, OSError) as exc:
                error(self, str(exc))
                return
            self._refresh("Đã nhân bản mẫu đã lưu. Chọn bản sao trong danh sách để sử dụng.")

    def _rename(self) -> None:
        old = self.library.items[self.active].preset_name
        name, ok = QtWidgets.QInputDialog.getText(self, "Đổi tên mẫu", "Tên mới", text=old)
        if ok:
            try:
                self.library.rename(self.active, name)
            except (ValueError, OSError) as exc:
                error(self, str(exc))
                return
            self._refresh("Đã đổi tên mẫu.")

    def _delete(self) -> None:
        name = self.library.items[self.active].preset_name
        if not confirm(self, "Xóa mẫu", f"Xóa “{name}” khỏi thư viện? Cài đặt đang chỉnh và ảnh của các project vẫn được giữ."):
            return
        try:
            self.library.delete(self.active)
        except OSError as exc:
            error(self, str(exc))
            return
        self.active = ""
        self._refresh("Đã xóa mẫu. Các thông số đang chỉnh vẫn được giữ.")

    def _set_default(self, checked: bool) -> None:
        if checked and self.read() != self.library.items[self.active] and not confirm(
            self, "Đặt mẫu mặc định",
            "Cấu hình đang chỉnh khác với bản đã lưu. Dùng bản đã lưu làm mặc định? "
            "Để dùng các thay đổi mới, hãy chọn “Cập nhật mẫu” trước."
        ):
            self._refresh()
            return
        try:
            self.library.set_default(self.active if checked else "")
        except (ValueError, OSError) as exc:
            self._refresh()
            error(self, str(exc))
            return
        self._refresh("Đã đặt bản đã lưu làm mặc định cho project mới." if checked else "Đã bỏ mẫu mặc định.")
