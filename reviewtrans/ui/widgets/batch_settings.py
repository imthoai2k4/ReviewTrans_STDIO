from __future__ import annotations

from PyQt6 import QtCore, QtGui, QtWidgets

from ...core.models import BatchSettings, RenderSettings, Segment, SubtitleStyle, VideoDoc, clone
from ..player.canvas import OverlayMixin
from ..theme import WARNING
from .audio_panel import ORIGINAL_MODES
from .batch_presets import BatchPresetBar
from .common import ColorButton, ComboBox, DoubleSpinBox, FontCombo, SpinBox, form_layout, hint, scroll_wrap
from .layer_panel import LayerPanel
from .render_settings import RenderPanel
from .style_editor import POSITIONS, StylePreview


class LayerBackdropCanvas(OverlayMixin, QtWidgets.QWidget):
    """Khung xem trước Layer trên nền gradient giả lập (không cần nạp video)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.init_overlay()
        self.setMinimumSize(280, 180)
        self._backdrop: QtGui.QImage | None = None
        self._backdrop_size = QtCore.QSize()

    def _get_backdrop(self, size: QtCore.QSize) -> QtGui.QImage:
        w = max(1, size.width())
        h = max(1, size.height())
        if self._backdrop is None or self._backdrop_size != QtCore.QSize(w, h):
            image = QtGui.QImage(w, h, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
            painter = QtGui.QPainter(image)
            gradient = QtGui.QLinearGradient(QtCore.QPointF(0, 0), QtCore.QPointF(w, h))
            gradient.setColorAt(0.0, QtGui.QColor("#3b6ea8"))
            gradient.setColorAt(0.5, QtGui.QColor("#d7b98e"))
            gradient.setColorAt(1.0, QtGui.QColor("#355e3b"))
            painter.fillRect(0, 0, w, h, gradient)
            painter.end()
            self._backdrop = image
            self._backdrop_size = QtCore.QSize(w, h)
        return self._backdrop

    def sizeHint(self) -> QtCore.QSize:  # noqa: N802
        return QtCore.QSize(440, 260)

    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.fillRect(self.rect(), QtGui.QColor("#101114"))
        vr = self.video_rect()
        backdrop = self._get_backdrop(vr.size().toSize())
        painter.drawImage(vr, backdrop)
        self.paint_overlays(painter, backdrop, vr)
        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        self.overlay_mouse_press(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self.overlay_mouse_move(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self.overlay_mouse_release(event)


ASPECTS = {"16:9": (1920, 1080), "9:16": (1080, 1920), "1:1": (1080, 1080), "4:3": (1440, 1080)}


def aspect_warning(aspect: str, ratios: list[float]) -> str:
    w, h = ASPECTS.get(aspect, ASPECTS["16:9"])
    count = sum(abs(ratio / (w / h) - 1) > 0.03 for ratio in ratios)
    return f"{count} video khác tỷ lệ {aspect}. Kiểm tra vị trí logo, vùng che và phụ đề trước khi chạy." if count else ""


class BatchSettingsDialog(QtWidgets.QDialog):
    """Các cài đặt chính của Editor cho một lượt chạy hàng loạt."""

    def __init__(self, settings: BatchSettings, presets: list[SubtitleStyle], parent=None, *, ratios=None, app_render=None):
        super().__init__(parent)
        self.setWindowTitle("Cài đặt chung cho video")
        screen = self.screen().availableGeometry()
        self.resize(min(1060, screen.width() - 32), min(760, screen.height() - 64))
        self._app_render = clone(app_render or RenderSettings())
        self._ratios = ratios or []
        self._settings = clone(settings)
        self._presets = clone(presets)
        self._style = clone(settings.style)
        self._layer_doc = VideoDoc(layers=clone(settings.layers), width=1920, height=1080, duration=60.0)
        self._layer_count = len(self._layer_doc.layers)
        self._loading = False

        layout = QtWidgets.QVBoxLayout(self)
        self.aspect_note = hint("")
        self.aspect_note.setStyleSheet(f"color: {WARNING}")
        layout.addWidget(self.aspect_note)

        # ---- Chuyển tab
        nav_row = QtWidgets.QHBoxLayout()
        nav_row.setSpacing(8)
        nav_row.addStretch()
        self.tab_group = QtWidgets.QButtonGroup(self)
        self.tab_group.setExclusive(True)
        self.tab_buttons: list[QtWidgets.QPushButton] = []
        for idx, title in enumerate(("Cài đặt Âm Thanh", "Cài đặt Phụ đề", "Cài đặt Layer", "Xuất video")):
            btn = QtWidgets.QPushButton(title)
            btn.setObjectName("SegTab")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, i=idx: self.stack.setCurrentIndex(i))
            self.tab_group.addButton(btn, idx)
            self.tab_buttons.append(btn)
            nav_row.addWidget(btn)
        nav_row.addStretch()
        layout.addLayout(nav_row)

        self.stack = QtWidgets.QStackedWidget()
        layout.addWidget(self.stack, 1)

        # ---- Tab 1: Cài đặt Âm Thanh
        audio_page = QtWidgets.QWidget()
        audio_page_layout = QtWidgets.QVBoxLayout(audio_page)
        audio_page_layout.setContentsMargins(0, 6, 0, 0)
        audio_box = QtWidgets.QGroupBox("Âm thanh video gốc")
        audio = QtWidgets.QHBoxLayout(audio_box)
        self.original_mode = ComboBox(ORIGINAL_MODES)
        self.original_mode.set_value(settings.original_mode)
        self.original_volume = SpinBox(0, 200, settings.original_volume, " %")
        self.original_volume.setToolTip(
            "0% tắt tiếng, 100% bằng bản gốc, tối đa 200%. "
            "10% giảm âm gốc 40 dB, 100% bằng bản gốc. Âm lượng TTS được chỉnh riêng."
        )
        audio.addWidget(QtWidgets.QLabel("Chế độ"))
        audio.addWidget(self.original_mode, 1)
        audio.addWidget(QtWidgets.QLabel("Âm lượng"))
        audio.addWidget(self.original_volume)
        audio_page_layout.addWidget(audio_box)
        audio_page_layout.addWidget(hint(
            "0% tắt tiếng, 100% giữ nguyên âm lượng video gốc. "
            "Chế độ tự giảm sẽ hạ âm gốc khi có giọng đọc TTS."
        ))
        audio_page_layout.addStretch()
        self.stack.addWidget(audio_page)

        # ---- Tab 2: Cài đặt Phụ đề
        sub_page = QtWidgets.QWidget()
        sub_layout = QtWidgets.QVBoxLayout(sub_page)
        sub_layout.setContentsMargins(0, 6, 0, 0)
        self.hide_subtitles = QtWidgets.QCheckBox("Ẩn phụ đề mới đã dịch")
        self.hide_subtitles.setChecked(not settings.subtitles)
        sub_layout.addWidget(self.hide_subtitles)
        sub_layout.addWidget(hint(
            "Bật để không chèn phụ đề mới vào video xuất ra. Vẫn dịch và tạo giọng đọc như bình thường; "
            "không xóa phụ đề có sẵn trong hình ảnh video gốc."
        ))
        columns = QtWidgets.QHBoxLayout()
        self.style_box = QtWidgets.QGroupBox("Kiểu và vị trí phụ đề")
        form = form_layout()
        self.style_box.setLayout(form)
        self.preset = ComboBox([("", "Tùy chỉnh")] + [(str(i), p.name) for i, p in enumerate(presets)])
        self.position = ComboBox(POSITIONS)
        self.margin_v = DoubleSpinBox(0, 45, 7, 0.5, 1, " %")
        self.font = FontCombo()
        self.size = DoubleSpinBox(8, 300, 56, 1, 0, " px")
        self.bold = QtWidgets.QCheckBox("Chữ đậm")
        self.color = ColorButton()
        self.outline_enabled = QtWidgets.QCheckBox("Bật viền chữ")
        self.outline_enabled.setToolTip("Bỏ chọn để tắt viền chữ của phụ đề.")
        self.bg_enabled = QtWidgets.QCheckBox("Bật hộp nền sau chữ")
        self.bg_opacity = SpinBox(0, 100, 60, " %")
        self.bg_opacity.setToolTip("0% trong suốt hoàn toàn, 100% đục hoàn toàn.")
        form.addRow("Mẫu phụ đề", self.preset)
        form.addRow("Vị trí", self.position)
        form.addRow("Lề dọc", self.margin_v)
        form.addRow("Phông chữ", self.font)
        form.addRow("Cỡ chữ (ở 1080p)", self.size)
        form.addRow("Màu chữ", self.color)
        form.addRow("", self.bold)
        form.addRow("", self.outline_enabled)
        form.addRow("", self.bg_enabled)
        form.addRow("Độ đục hộp nền", self.bg_opacity)
        columns.addWidget(self.style_box, 1)

        preview_box = QtWidgets.QGroupBox("Xem trước phụ đề")
        preview_layout = QtWidgets.QVBoxLayout(preview_box)
        self.preview = StylePreview()
        self._preview_text = self.preview.text
        self.preview.setMinimumWidth(280)
        preview_layout.addWidget(self.preview, 1)
        preview_layout.addWidget(hint("Cỡ chữ và lề tự co giãn theo độ phân giải video."))
        columns.addWidget(preview_box, 1)
        sub_layout.addLayout(columns, 1)
        sub_layout.addWidget(hint("Các tùy chọn chi tiết khác vẫn chỉnh trong Editor."))
        self.stack.addWidget(sub_page)

        # ---- Tab 3: Cài đặt Layer
        layer_page = QtWidgets.QWidget()
        layer_page_layout = QtWidgets.QVBoxLayout(layer_page)
        layer_page_layout.setContentsMargins(0, 6, 0, 0)

        self.apply_layers = QtWidgets.QCheckBox("Áp dụng layer chung cho tất cả video khi chạy hàng loạt")
        self.apply_layers.setChecked(settings.apply_layers)
        layer_page_layout.addWidget(self.apply_layers)
        layer_page_layout.addWidget(hint(
            "Khi bật, bộ layer này sẽ được áp cho tất cả video ở bước xuất video (tắt để giữ nguyên layer riêng của từng video)."
        ))

        layer_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        layer_split.setChildrenCollapsible(False)

        self.layer_panel = LayerPanel(show_playhead_buttons=False)
        self.layer_panel.set_document(self._layer_doc)
        layer_scroll = QtWidgets.QScrollArea()
        layer_scroll.setWidgetResizable(True)
        layer_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        layer_scroll.setWidget(self.layer_panel)
        layer_split.addWidget(layer_scroll)

        layer_preview_box = QtWidgets.QGroupBox("Xem trước layer")
        lp_layout = QtWidgets.QVBoxLayout(layer_preview_box)
        lp_bar = QtWidgets.QHBoxLayout()
        self.preview_aspect = ComboBox([
            ("16:9", "16:9 (Ngang)"), ("9:16", "9:16 (Dọc)"), ("1:1", "1:1 (Vuông)"), ("4:3", "4:3"),
        ])
        self.preview_aspect.set_value(settings.preview_aspect)
        self.show_sample_sub = QtWidgets.QCheckBox("Hiện kèm phụ đề mẫu")
        self.show_sample_sub.setChecked(True)
        lp_bar.addWidget(QtWidgets.QLabel("Khung"))
        lp_bar.addWidget(self.preview_aspect)
        lp_bar.addStretch()
        lp_bar.addWidget(self.show_sample_sub)
        lp_layout.addLayout(lp_bar)

        self.layer_preview = LayerBackdropCanvas()
        self.layer_preview.set_document(self._layer_doc, [Segment(id=1, start=0.0, end=60.0, text=self._preview_text)])
        self.layer_preview.set_time(1.0)
        lp_layout.addWidget(self.layer_preview, 1)
        lp_layout.addWidget(hint("Kéo ảnh hoặc chữ sát mép. Giữ Alt khi kéo để cho phép cắt bớt nội dung."))
        layer_split.addWidget(layer_preview_box)
        layer_split.setSizes([430, 460])
        layer_page_layout.addWidget(layer_split, 1)
        self.stack.addWidget(layer_page)

        export_page = QtWidgets.QWidget()
        export_layout = QtWidgets.QVBoxLayout(export_page)
        export_layout.setContentsMargins(0, 6, 0, 0)
        self.apply_render = QtWidgets.QCheckBox("Lưu cấu hình xuất riêng cho project và mẫu này")
        self.apply_render.setChecked(settings.render is not None)
        export_layout.addWidget(self.apply_render)
        export_layout.addWidget(hint("Bỏ tích để dùng cài đặt xuất của ứng dụng. Thiết lập riêng chỉ áp dụng khi chạy hàng loạt từ Project."))
        self.render_panel = RenderPanel()
        self.render_panel.load(settings.render or self._app_render)
        self.render_panel.setEnabled(self.apply_render.isChecked())
        self.apply_render.toggled.connect(self.render_panel.setEnabled)
        export_layout.addWidget(scroll_wrap(self.render_panel), 1)
        self.stack.addWidget(export_page)

        # ---- Nút Lưu / Huỷ
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setText("Lưu và dùng khi chạy")
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("Hủy")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.tab_buttons[0].setChecked(True)
        self.stack.setCurrentIndex(0)

        self._load_style()
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self.position.currentIndexChanged.connect(self._edit_style)
        self.margin_v.valueChanged.connect(self._edit_style)
        self.font.currentFontChanged.connect(self._edit_style)
        self.size.valueChanged.connect(self._edit_style)
        self.bold.toggled.connect(self._edit_style)
        self.color.colorChanged.connect(self._edit_style)
        self.outline_enabled.toggled.connect(self._edit_style)
        self.bg_enabled.toggled.connect(self._edit_style)
        self.bg_opacity.valueChanged.connect(self._edit_style)
        self.original_mode.currentIndexChanged.connect(self._update_controls)
        self.hide_subtitles.toggled.connect(self._update_controls)

        self.preview_aspect.currentIndexChanged.connect(self._on_aspect_changed)
        self.show_sample_sub.toggled.connect(self._sync_layer_preview_subtitles)
        self.apply_layers.toggled.connect(self._update_controls)

        ev = self.layer_preview.events
        ev.layerSelected.connect(self._select_layer)
        ev.layerMoving.connect(self.layer_panel.reload_geometry)
        ev.layerEdited.connect(self._on_canvas_layer_edited)
        self.layer_panel.layersChanged.connect(self._on_layers_changed)
        self.layer_panel.layerChanged.connect(self._on_layer_edited)
        self.layer_panel.layerSelected.connect(self._select_layer)

        self._on_aspect_changed()
        self._update_controls()
        self.preset_bar = BatchPresetBar(self._form_settings, self._load_batch_settings)
        layout.insertWidget(0, self.preset_bar)

    def _load_batch_settings(self, settings: BatchSettings) -> None:
        self._settings = settings
        self.apply_render.setChecked(settings.render is not None)
        self.render_panel.load(settings.render or self._app_render)
        self.original_mode.set_value(settings.original_mode)
        self.original_volume.setValue(settings.original_volume)
        self.hide_subtitles.setChecked(not settings.subtitles)
        self._style = clone(settings.style)
        self.apply_layers.setChecked(settings.apply_layers)
        self._layer_doc.layers = clone(settings.layers)
        self._layer_count = len(settings.layers)
        self.layer_panel.set_document(self._layer_doc)
        self._select_layer(self.layer_panel.current_id())
        self.preview_aspect.set_value(settings.preview_aspect)
        self._load_style()

    def _select_layer(self, layer_id: str) -> None:
        self.layer_preview.select_layer(layer_id)
        if self.layer_panel.current_id() != layer_id:
            self.layer_panel.select(layer_id)

    def _on_canvas_layer_edited(self, layer_id: str) -> None:
        self.layer_panel.reload_geometry(layer_id)
        self.layer_panel.sync_item(layer_id)
        self.layer_preview.update()

    def _on_layer_edited(self, layer_id: str) -> None:
        self.layer_panel.sync_item(layer_id)
        self.layer_preview.invalidate_images()
        self.layer_preview.update()

    def _on_layers_changed(self) -> None:
        new_count = len(self._layer_doc.layers)
        if new_count > self._layer_count:
            self.apply_layers.setChecked(True)
        self._layer_count = new_count
        self.layer_preview.invalidate_images()
        self.layer_preview.update()

    def _on_aspect_changed(self, *_args) -> None:
        aspect = self.preview_aspect.value()
        self._layer_doc.width, self._layer_doc.height = ASPECTS[aspect]
        warning = aspect_warning(aspect, self._ratios)
        self.aspect_note.setText(warning)
        self.aspect_note.setVisible(bool(warning))
        self.layer_preview.invalidate_images()
        self.layer_preview.update()

    def _sync_layer_preview_subtitles(self) -> None:
        self._layer_doc.style = clone(self._style)
        self._layer_doc.tracks.subtitles = self.show_sample_sub.isChecked() and not self.hide_subtitles.isChecked()
        self.layer_preview.invalidate_images()
        self.layer_preview.update()

    def _load_style(self) -> None:
        self._loading = True
        style = self._style
        self.position.set_value(style.position)
        self.margin_v.setValue(style.margin_v)
        self.font.set_value(style.font_family)
        self.size.setValue(style.font_size)
        self.bold.setChecked(style.bold)
        self.color.set_value(style.text_color)
        self._outline_width = style.outline_width if style.outline_width > 0 else SubtitleStyle().outline_width
        self.outline_enabled.setChecked(style.outline_width > 0)
        self.bg_enabled.setChecked(style.bg_enabled)
        self.bg_opacity.setValue(style.bg_opacity)
        index = next((str(i) for i, preset in enumerate(self._presets) if preset == style), "")
        self.preset.set_value(index)
        self.preview.set_style(style)
        self._loading = False
        self._update_controls()

    def _apply_preset(self, *_args) -> None:
        if self._loading or not self.preset.value():
            return
        self._style = clone(self._presets[int(self.preset.value())])
        self._load_style()

    def _edit_style(self, *_args) -> None:
        if self._loading:
            return
        style = self._style
        style.position = self.position.value()
        style.margin_v = self.margin_v.value()
        style.font_family = self.font.value()
        style.font_size = self.size.value()
        style.bold = self.bold.isChecked()
        style.text_color = self.color.value()
        style.outline_width = self._outline_width if self.outline_enabled.isChecked() else 0
        style.bg_enabled = self.bg_enabled.isChecked()
        style.bg_opacity = self.bg_opacity.value()
        self.preset.set_value("")
        self.preview.set_style(style)
        self._update_controls()

    def _update_controls(self, *_args) -> None:
        self.original_volume.setEnabled(self.original_mode.value() != "mute")
        show_subtitles = not self.hide_subtitles.isChecked()
        self.style_box.setEnabled(show_subtitles)
        self.preview.text = self._preview_text if show_subtitles else ""
        self.preview.update()
        self.bg_opacity.setEnabled(self.bg_enabled.isChecked())
        self._sync_layer_preview_subtitles()

    def _form_settings(self) -> BatchSettings:
        settings = clone(self._settings)
        settings.enabled = True
        settings.original_mode = self.original_mode.value()
        settings.original_volume = self.original_volume.value()
        settings.subtitles = not self.hide_subtitles.isChecked()
        settings.style = clone(self._style)
        settings.apply_layers = self.apply_layers.isChecked()
        settings.layers = clone(self._layer_doc.layers)
        settings.preview_aspect = self.preview_aspect.value()
        settings.render = self.render_panel.settings() if self.apply_render.isChecked() else None
        return settings

    def settings(self) -> BatchSettings:
        settings = self._form_settings()
        bar = self.preset_bar
        if bar.isEnabled():
            settings.preset_id = bar.active
            settings.preset_name = bar.library.items[bar.active].preset_name if bar.active else ""
        return settings
