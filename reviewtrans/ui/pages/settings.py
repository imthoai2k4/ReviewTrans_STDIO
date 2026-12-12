from __future__ import annotations

from PyQt6 import QtCore, QtWidgets

from ...core import hardware
from ...core.config import ASR_ENGINES, DEFAULT_TRANSLATE_BATCH_SIZE, MAX_TRANSLATE_BATCH_SIZE, asr_thread_count
from ...core.langs import SOURCE_LANGUAGES, TARGET_LANGUAGES, display_name
from ..jobs import run_background
from ..state import AppState
from ..theme import SUCCESS, TEXT_DIM
from ..widgets.common import ComboBox, PathEdit, SpinBox, form_layout, hint, push_button, scroll_wrap, title_label
from ..widgets.render_settings import RenderPanel


class SettingsPage(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self._loading = False
        self._committing = False
        inner = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(inner)
        layout.addWidget(title_label("Cài đặt", "Cài đặt chung của ứng dụng."))

        general = QtWidgets.QGroupBox("Chung")
        form = form_layout()
        general.setLayout(form)
        self.projects_root = PathEdit("dir")
        self.source_lang = ComboBox([(c, display_name(c)) for c in SOURCE_LANGUAGES])
        self.target_lang = ComboBox([(c, display_name(c)) for c in TARGET_LANGUAGES])
        self.player = ComboBox([("auto", "Tự động (libmpv nếu có)"), ("mpv", "libmpv"), ("qt", "Qt Multimedia")])
        form.addRow("Thư mục chứa project", self.projects_root)
        form.addRow("Ngôn ngữ gốc mặc định", self.source_lang)
        form.addRow("Ngôn ngữ đích mặc định", self.target_lang)
        form.addRow("Player", self.player)
        layout.addWidget(general)

        instructions_box = QtWidgets.QGroupBox("Chỉ dẫn dịch mặc định")
        form = form_layout()
        instructions_box.setLayout(form)
        self.default_instructions = QtWidgets.QPlainTextEdit()
        self.default_instructions.setPlaceholderText(
            "Chỉ dẫn thêm cho LLM, ví dụ: giữ nguyên tên chiêu thức Hán Việt; văn phong review hài hước…"
        )
        self.default_instructions.setMinimumHeight(90)
        self.default_instructions.setMaximumHeight(160)
        self.auto_fill_instructions = QtWidgets.QCheckBox("Tự điền chỉ dẫn này khi tạo project mới")
        form.addRow("Chỉ dẫn thêm", self.default_instructions)
        form.addRow("", self.auto_fill_instructions)
        layout.addWidget(instructions_box)

        processing = QtWidgets.QGroupBox("Xử lý")
        form = form_layout()
        processing.setLayout(form)
        self.asr_engine = ComboBox(ASR_ENGINES)
        self.threads = SpinBox(0, 64, 0)
        self.threads.setSpecialValueText(f"Tự động ({asr_thread_count(0)})")
        self.asr_device = ComboBox(hardware.ASR_DEVICES)
        self.batch = SpinBox(5, MAX_TRANSLATE_BATCH_SIZE, DEFAULT_TRANSLATE_BATCH_SIZE, " câu")
        self.tts_concurrency = SpinBox(0, 16, 0, " luồng")
        self.tts_concurrency.setSpecialValueText("0 — Gửi tuần tự")
        form.addRow("Bộ nhận dạng mặc định", self.asr_engine)
        form.addRow("Nhận dạng chạy trên", self.asr_device)
        form.addRow("Số luồng CPU nhận dạng", self.threads)
        form.addRow("Số câu mỗi lần dịch", self.batch)
        form.addRow("Luồng TTS song song", self.tts_concurrency)
        layout.addWidget(processing)
        layout.addWidget(hint(
            "Paraformer dành cho tiếng Trung/Anh; tải bộ nhận dạng trong Tài nguyên. "
            "Paraformer dùng PyTorch CPU/CUDA; tự động ưu tiên CUDA nếu khả dụng."
        ))

        render = QtWidgets.QGroupBox("Xuất video")
        self.render_panel = RenderPanel()
        QtWidgets.QVBoxLayout(render).addWidget(self.render_panel)
        layout.addWidget(render)

        accel = QtWidgets.QGroupBox("Tăng tốc phần cứng")
        accel_layout = QtWidgets.QVBoxLayout(accel)
        self.hw_status = QtWidgets.QLabel("Chưa dò phần cứng.")
        self.hw_status.setWordWrap(True)
        self.hw_status.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.hw_status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        accel_layout.addWidget(self.hw_status)
        row = QtWidgets.QHBoxLayout()
        self.hw_button = push_button("Dò lại phần cứng", lambda: self.detect_hardware(force=True), "refresh")
        row.addWidget(self.hw_button)
        row.addStretch()
        accel_layout.addLayout(row)
        accel_layout.addWidget(hint(
            "Ứng dụng chạy thử bộ mã hoá GPU trước khi dùng và tự đổi bộ mã hoá nếu xuất thất bại."
        ))
        layout.addWidget(accel)
        layout.addWidget(hint("Đổi player cần khởi động lại ứng dụng."))
        layout.addStretch()
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        outer.addWidget(scroll_wrap(inner))

        self.save_timer = QtCore.QTimer(self, singleShot=True, interval=500, timeout=self.commit)
        for widget in (self.source_lang, self.target_lang, self.player, self.asr_device, self.asr_engine):
            widget.currentIndexChanged.connect(self._schedule_save)
        for widget in (self.threads, self.batch, self.tts_concurrency):
            widget.valueChanged.connect(self._schedule_save)
        self.render_panel.changed.connect(self._schedule_save)
        self.projects_root.changed.connect(self._schedule_save)
        self.default_instructions.textChanged.connect(self._schedule_save)
        self.auto_fill_instructions.toggled.connect(self._schedule_save)
        state.flushRequested.connect(self._flush)
        state.settingsChanged.connect(self._on_settings_changed)
        self.load()
        self._detecting = False
        self.show_hardware(hardware.load_cached())

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if hardware.load_cached() is None:
            self.detect_hardware()
        else:
            self.show_hardware(hardware.load_cached())

    def hideEvent(self, event) -> None:  # noqa: N802
        self._flush()
        super().hideEvent(event)

    def _flush(self) -> None:
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.commit()

    def detect_hardware(self, force: bool = False) -> None:
        if self._detecting:
            return
        self._detecting = True
        self.hw_button.setEnabled(False)
        self.hw_status.setText("Đang dò GPU và chạy thử các bộ mã hoá…")

        def finish(info) -> None:
            self._detecting = False
            self.hw_button.setEnabled(True)
            self.show_hardware(info)

        def fail(message: str) -> None:
            self._detecting = False
            self.hw_button.setEnabled(True)
            self.hw_status.setText(f"Dò phần cứng lỗi: {message}")

        run_background(lambda _p, _s: hardware.detect(force=force), finish, fail)

    def show_hardware(self, info) -> None:
        if info is None:
            return
        dim = f"color:{TEXT_DIM}"
        gpus = "<br>".join(f"• {g.label} — {hardware.VENDOR_LABELS.get(g.vendor, g.vendor)}" for g in info.gpus) or "• Không thấy GPU"
        if info.cuda_version:
            gpus += f"<br><span style='{dim}'>Driver NVIDIA {info.nvidia_driver}, CUDA {info.cuda_version}</span>"
        encoders = ", ".join(f"<b style='color:{SUCCESS}'>{c}</b>" for c in info.encoders) or "không có (dùng CPU)"
        chosen, note = hardware.resolve_encoder(self.state.settings.render.codec, info)
        self.hw_status.setText(
            f"<b>GPU</b><br>{gpus}<br><br>"
            f"<b>Mã hoá video bằng GPU:</b> {encoders}<br>"
            f"<span style='{dim}'>Xuất video sẽ dùng: {chosen.codec}{(' (' + chosen.device + ')') if chosen.device else ''}"
            f"{(' — ' + note) if note and not note.startswith('Tự động') else ''}</span><br><br>"
        )

    def _schedule_save(self, *_args) -> None:
        if not self._loading:
            self.save_timer.start()

    def _on_settings_changed(self) -> None:
        if not self._committing and not self.save_timer.isActive():
            self.load()

    def load(self) -> None:
        s = self.state.settings
        self._loading = True
        self.projects_root.set_value(str(s.projects_root_path()))
        self.source_lang.set_value(s.default_source_language)
        self.target_lang.set_value(s.default_target_language)
        self.player.set_value(s.player_backend)
        if self.default_instructions.toPlainText() != s.default_instructions:
            self.default_instructions.setPlainText(s.default_instructions)
        self.auto_fill_instructions.setChecked(s.auto_fill_instructions)
        self.asr_engine.set_value(s.default_asr_engine)
        self.threads.setValue(s.asr_threads)
        self.asr_device.set_value(s.asr_device)
        self.batch.setValue(s.translate_batch_size)
        self.tts_concurrency.setValue(s.tts_concurrency)
        self.render_panel.load(s.render)
        self._loading = False

    def commit(self) -> None:
        if self._loading:
            return
        self.save_timer.stop()
        s = self.state.settings
        s.projects_root = self.projects_root.value()
        s.default_source_language = self.source_lang.value()
        s.default_target_language = self.target_lang.value()
        s.player_backend = self.player.value()
        s.default_instructions = self.default_instructions.toPlainText().strip()
        s.auto_fill_instructions = self.auto_fill_instructions.isChecked()
        s.default_asr_engine = self.asr_engine.value()
        s.asr_threads = self.threads.value()
        s.asr_device = self.asr_device.value()
        s.translate_batch_size = self.batch.value()
        s.tts_concurrency = self.tts_concurrency.value()
        s.render = self.render_panel.settings()
        self._committing = True
        try:
            self.state.save_settings()
        finally:
            self._committing = False
        self.show_hardware(hardware.load_cached())
