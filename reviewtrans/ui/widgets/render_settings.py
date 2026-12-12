from __future__ import annotations

from PyQt6 import QtCore, QtWidgets

from ...core.encoding import FPS, MODES, RESOLUTIONS
from ...core.hardware import CODECS
from ...core.models import RenderSettings
from .common import ComboBox, DoubleSpinBox, SpinBox, form_layout, hint, push_button

SPEEDS = [
    ("ultrafast", "Rất nhanh · ultrafast"), ("superfast", "superfast"), ("veryfast", "veryfast"),
    ("faster", "faster"), ("fast", "Nhanh · fast"), ("medium", "Cân bằng · medium"),
    ("slow", "Chất lượng cao · slow"), ("slower", "Nén tối ưu · slower"),
]


class RenderPanel(QtWidgets.QWidget):
    changed = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__()
        self._loading = False
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        quick = QtWidgets.QHBoxLayout()
        self.tip = hint("")
        quick.addWidget(self.tip, 1)
        self.quick = push_button("Gần dung lượng gốc", self._quick)
        self.quick.setAutoDefault(False)
        self.quick.setToolTip("Chọn H.265 tự động, 100% dung lượng gốc, AAC 128 kbps, giữ khung hình và FPS. Đặt lại các tùy chọn xuất khác.")
        quick.addWidget(self.quick)
        layout.addLayout(quick)
        cols = QtWidgets.QHBoxLayout()
        layout.addLayout(cols)
        left, right = QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()
        cols.addLayout(left, 1)
        cols.addLayout(right, 1)

        def section(column, title):
            box = QtWidgets.QGroupBox(title)
            form = form_layout()
            box.setLayout(form)
            column.addWidget(box)
            return form

        self.rate_form = form = section(left, "Nén và dung lượng")
        self.mode = ComboBox(list(MODES.items()))
        self.crf = SpinBox(1, 51, 20)
        self.source_percent = SpinBox(1, 500, 100, " %")
        self.target_mb = DoubleSpinBox(0.1, 100000, 20, 1, 2, " MB")
        self.bitrate = SpinBox(32, 500000, 2000, " kbps")
        self.min_bitrate = SpinBox(0, 500000, 0, " kbps")
        self.max_bitrate = SpinBox(0, 500000, 0, " kbps")
        self.min_bitrate.setSpecialValueText("Tự động")
        self.max_bitrate.setSpecialValueText("Tự động")
        self.min_bitrate.setToolTip("Mức sàn cho bitrate trung bình. Đặt cao có thể làm tệp vượt dung lượng mục tiêu.")
        self.max_bitrate.setToolTip("Giới hạn bitrate đỉnh. Đặt 0 để bộ mã hóa tự chọn.")
        self.two_pass = QtWidgets.QCheckBox("Mã hóa 2 lượt nếu hỗ trợ")
        self.two_pass.setToolTip("x264/x265 chạy hai lượt trên toàn video. NVENC dùng multipass toàn độ phân giải theo khung hình. Các GPU khác dùng một lượt.")
        self.retry_oversize = QtWidgets.QCheckBox("Nén lại một lần nếu vượt ngưỡng")
        self.tolerance = SpinBox(0, 100, 10, " %")
        self.tolerance.setToolTip("Ví dụ mục tiêu 20 MB và ngưỡng 10% sẽ nén lại khi vượt 22 MB.")
        for label, control in [
            ("Chế độ", self.mode), ("CRF / CQ", self.crf), ("So với bản gốc", self.source_percent),
            ("Mỗi video", self.target_mb), ("Bitrate video", self.bitrate), ("Bitrate tối thiểu", self.min_bitrate),
            ("Bitrate tối đa", self.max_bitrate), ("", self.two_pass), ("", self.retry_oversize),
            ("Cho phép vượt", self.tolerance),
        ]:
            form.addRow(label, control)

        form = section(left, "Bộ mã hóa")
        self.video_codec = ComboBox(CODECS)
        self.video_codec.setMinimumContentsLength(16)
        self.video_codec.setSizeAdjustPolicy(QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset = ComboBox(SPEEDS)
        self.preset.setToolTip("Tốc độ được quy đổi theo bộ mã hóa. NVENC dùng P1 (rất nhanh), P3 (nhanh), P5 (cân bằng), P6 (chất lượng cao) hoặc P7 (nén tối ưu).")
        self.prefer_gpu = QtWidgets.QCheckBox("Ưu tiên GPU khi chọn tự động")
        self.hwaccel_decode = QtWidgets.QCheckBox("Thử giải mã nguồn bằng GPU")
        form.addRow("Codec", self.video_codec)
        form.addRow("Tốc độ", self.preset)
        form.addRow("", self.prefer_gpu)
        form.addRow("", self.hwaccel_decode)
        left.addStretch()

        self.frame_form = form = section(right, "Khung hình và định dạng")
        self.container = ComboBox([("mp4", "MP4"), ("mkv", "MKV")])
        self.resolution = ComboBox([("source", "Giữ nguyên")] + [
            (k, f"{k}p  ·  {w} × {h}") for k, (w, h) in RESOLUTIONS.items()
        ] + [("custom", "Tùy chỉnh")])
        self.resolution.setToolTip("Các mức 480p–2160p tự đảo chiều cho video dọc. Khi giữ tỷ lệ, video nằm vừa trong kích thước đã chọn.")
        self.width_px = SpinBox(16, 16384, 1920, " px")
        self.height_px = SpinBox(16, 16384, 1080, " px")
        self.keep_aspect = QtWidgets.QCheckBox("Giữ tỷ lệ khung hình")
        self.no_upscale = QtWidgets.QCheckBox("Không phóng lớn video gốc")
        self.fps = ComboBox(list(FPS.items()))
        form.addRow("Định dạng", self.container)
        form.addRow("Độ phân giải", self.resolution)
        form.addRow("Chiều rộng", self.width_px)
        form.addRow("Chiều cao", self.height_px)
        form.addRow("", self.keep_aspect)
        form.addRow("", self.no_upscale)
        form.addRow("FPS", self.fps)

        form = section(right, "Âm thanh đầu ra")
        self.audio_codec = ComboBox([("aac", "AAC"), ("libmp3lame", "MP3")])
        self.audio_bitrate = ComboBox([(f"{b}k", f"{b} kbps") for b in (64, 80, 96, 112, 128, 160, 192, 224, 256, 320)])
        self.audio_channels = ComboBox([(2, "Stereo"), (1, "Mono")])
        self.sample_rate = ComboBox([(n, f"{n} Hz") for n in (48000, 44100, 32000)])
        form.addRow("Codec", self.audio_codec)
        form.addRow("Bitrate", self.audio_bitrate)
        form.addRow("Kênh", self.audio_channels)
        form.addRow("Tần số lấy mẫu", self.sample_rate)
        right.addStretch()
        layout.addStretch()

        self.controls = {name: getattr(self, {"width": "width_px", "height": "height_px"}.get(name, name))
                         for name in RenderSettings.__dataclass_fields__}
        for widget in self.controls.values():
            if isinstance(widget, ComboBox):
                widget.currentIndexChanged.connect(self._change)
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.toggled.connect(self._change)
            else:
                widget.setKeyboardTracking(False)
                widget.valueChanged.connect(self._change)
        self.load(RenderSettings())

    def _quick(self):
        self.load(RenderSettings(video_codec="auto_hevc", mode="source", audio_bitrate="128k", retry_oversize=True))
        self.changed.emit()

    def load(self, settings: RenderSettings):
        self._loading = True
        for name, widget in self.controls.items():
            value = getattr(settings, name)
            if isinstance(widget, ComboBox):
                widget.set_value(value)
            elif isinstance(widget, QtWidgets.QCheckBox):
                widget.setChecked(value)
            else:
                widget.setValue(value)
        self._loading = False
        self._refresh()

    def settings(self) -> RenderSettings:
        return RenderSettings(**{
            key: widget.isChecked() if isinstance(widget, QtWidgets.QCheckBox) else widget.value()
            for key, widget in self.controls.items()
        })

    def _change(self, *_):
        if self._loading:
            return
        self._refresh()
        self.changed.emit()

    def _refresh(self):
        mode = self.mode.value()
        size = mode in ("source", "size")
        self.tip.setText({
            "source": "Tính riêng từng tập theo dung lượng gốc, thời lượng xuất và âm thanh. Dung lượng thực tế có thể chênh lệch.",
            "size": "Cùng một mục tiêu MB cho mỗi tập. Video dài sẽ có bitrate thấp hơn.",
            "quality": "CRF/CQ thấp hơn thường cho hình rõ hơn và tệp lớn hơn. Dung lượng thay đổi theo nội dung.",
            "vbr": "Đặt bitrate trung bình. Cảnh phức tạp có thể dùng nhiều dữ liệu hơn, đến mức tối đa đã chọn.",
            "cbr": "Giữ bitrate video gần mức cố định. Dung lượng tăng theo thời lượng.",
        }.get(mode, ""))
        for widget, show in (
            (self.crf, mode == "quality"), (self.source_percent, mode == "source"),
            (self.target_mb, mode == "size"), (self.bitrate, mode in ("vbr", "cbr")),
            (self.min_bitrate, size), (self.max_bitrate, size or mode == "vbr"),
            (self.retry_oversize, size), (self.tolerance, size and self.retry_oversize.isChecked()),
            (self.two_pass, size or mode == "vbr"),
        ):
            self.rate_form.setRowVisible(widget, show)
        floor = max(32, self.min_bitrate.value()) if size else self.bitrate.value()
        if (size or mode == "vbr") and 0 < self.max_bitrate.value() < floor:
            with QtCore.QSignalBlocker(self.max_bitrate):
                self.max_bitrate.setValue(floor)
        codec = self.video_codec.value()
        self.prefer_gpu.setEnabled(codec in ("auto", "auto_hevc"))
        self.preset.setEnabled(not codec.endswith("_mf"))
        self.two_pass.setEnabled(codec in ("auto", "auto_hevc", "libx264", "libx265") or codec.endswith("_nvenc"))
        resolution = self.resolution.value()
        for spin in (self.width_px, self.height_px):
            self.frame_form.setRowVisible(spin, resolution == "custom")
        for check in (self.keep_aspect, self.no_upscale):
            self.frame_form.setRowVisible(check, resolution != "source")
