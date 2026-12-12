from __future__ import annotations

from PyQt6 import QtCore, QtWidgets

from ...core.paths import fonts_dir, user_data_dir
from ...core import model_cache, piper
from ...core.pipeline.funasr import funasr_models_dir, install_funasr, models_ready, runtime_dir, runtime_info, runtime_python
from ...core.pipeline.resources import (
    download_ffmpeg,
    download_libmpv,
    tool_status,
)
from ...core.store import ProjectStore
from ..jobs import run_background
from ..state import AppState
from ..theme import DANGER, SUCCESS, TEXT_DIM
from ..widgets.common import ComboBox, confirm, error, hint, human_size, open_path, push_button, title_label

OPTIONAL = set()
TOOLS = [
    ("ffmpeg", "FFmpeg + FFprobe", "Bắt buộc: tách âm, trộn âm, xuất video.", download_ffmpeg),
    ("libmpv", "libmpv (player)", "Player mượt, seek chính xác, xem trước blur thật. Không có sẽ dùng Qt Multimedia.", download_libmpv),
]


class ResourcesPage(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.threads = []
        self._closing = False
        self._piper_thread = self._paraformer_thread = None
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        content = QtWidgets.QWidget()
        scroll.setWidget(content)
        outer.addWidget(scroll)
        layout = QtWidgets.QVBoxLayout(content)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addWidget(title_label("Tài nguyên", "Tải và quản lý công cụ, model nhận dạng giọng nói, dung lượng cache."))
        self.data_path_label = hint(f"Thư mục dữ liệu và tài nguyên: {user_data_dir()}")
        self.data_path_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.data_path_label)

        tools_box = QtWidgets.QGroupBox("Công cụ")
        grid = QtWidgets.QGridLayout(tools_box)
        self.tool_labels: dict[str, QtWidgets.QLabel] = {}
        self.tool_progress: dict[str, QtWidgets.QProgressBar] = {}
        for row, (key, name, desc, fn) in enumerate(TOOLS):
            title = QtWidgets.QLabel(f"<b>{name}</b><br><span style='color:#9aa0a8'>{desc}</span>")
            title.setWordWrap(True)
            status = QtWidgets.QLabel()
            status.setWordWrap(True)
            status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            progress = QtWidgets.QProgressBar()
            progress.setRange(0, 100)
            progress.setVisible(False)
            button = push_button("Tải / cập nhật", lambda _=False, k=key, f=fn: self.download_tool(k, f), "download")
            grid.addWidget(title, row, 0)
            grid.addWidget(status, row, 1)
            grid.addWidget(progress, row, 2)
            grid.addWidget(button, row, 3)
            self.tool_labels[key] = status
            self.tool_progress[key] = progress
        grid.setColumnStretch(0, 3)
        grid.setColumnStretch(1, 2)
        layout.addWidget(tools_box)

        models_box = QtWidgets.QGroupBox("Kho model · Hugging Face")
        models_layout = QtWidgets.QVBoxLayout(models_box)
        models_layout.addWidget(hint(
            "Model thiếu sẽ được tải khi cần và giữ lại để dùng offline. "
            "Kho private: mỗi máy dùng token có quyền đọc kho hoặc phiên hf auth login đã lưu."
        ))
        auth_row = QtWidgets.QHBoxLayout()
        self.hf_token = QtWidgets.QLineEdit()
        self.hf_token.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        self.hf_token.setPlaceholderText("Token Hugging Face có quyền đọc kho model")
        auth_row.addWidget(self.hf_token, 1)
        self.hf_connect = push_button("Kết nối", self.connect_models, "link")
        auth_row.addWidget(self.hf_connect)
        models_layout.addLayout(auth_row)
        self.hf_status = hint(f"Kho: {model_cache.MODEL_REPO}")
        models_layout.addWidget(self.hf_status)
        piper_row = QtWidgets.QHBoxLayout()
        self.piper_status = QtWidgets.QLabel()
        self.piper_status.setWordWrap(True)
        piper_row.addWidget(self.piper_status, 1)
        self.piper_install = push_button("Cài bộ chạy Piper", self.install_piper, "download")
        piper_row.addWidget(self.piper_install)
        self.piper_voice = ComboBox(list(piper.VOICES.items()))
        profile = state.settings.find_tts(state.settings.default_tts_profile)
        if not profile or profile.kind != "piper_local":
            profile = next((p for p in state.settings.tts_profiles if p.kind == "piper_local"), None)
        voice = profile.option("voice", piper.DEFAULT_VOICE) if profile else piper.DEFAULT_VOICE
        self.piper_voice.set_value(voice if voice in piper.VOICES else piper.DEFAULT_VOICE)
        self.piper_voice.currentIndexChanged.connect(self.refresh_piper)
        piper_row.addWidget(self.piper_voice)
        self.piper_button = push_button("Tải / kiểm tra giọng", self.download_piper, "download")
        piper_row.addWidget(self.piper_button)
        self.piper_cancel = push_button("Dừng", lambda: self._piper_thread.stop_event.set())
        self.piper_cancel.setEnabled(False)
        piper_row.addWidget(self.piper_cancel)
        models_layout.addLayout(piper_row)
        self.piper_progress = QtWidgets.QProgressBar()
        self.piper_progress.setVisible(False)
        models_layout.addWidget(self.piper_progress)
        layout.addWidget(models_box)

        paraformer_box = QtWidgets.QGroupBox("Paraformer-zh · Nhận dạng tiếng Trung")
        paraformer_layout = QtWidgets.QVBoxLayout(paraformer_box)
        paraformer_layout.addWidget(hint(
            "Paraformer-zh + FSMN-VAD + CT-Punc + CAM++: nhận dạng và chia lời thoại theo khoảng nghỉ, giọng nói. "
            "Cài một lần trong app; cần Internet và tối thiểu 8 GiB trống cho CPU hoặc 16 GiB cho CUDA, "
            "gồm dung lượng tạm. Không giữ cache tải pip. "
            "Bản portable lưu bộ nhận dạng và model trong data cạnh app. "
            "Tự động ưu tiên CUDA nếu driver NVIDIA phù hợp."
        ))
        self.paraformer_paths = QtWidgets.QLabel()
        self.paraformer_paths.setWordWrap(True)
        self.paraformer_paths.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        paraformer_layout.addWidget(self.paraformer_paths)
        paraformer_row = QtWidgets.QHBoxLayout()
        self.paraformer_status = QtWidgets.QLabel()
        self.paraformer_status.setWordWrap(True)
        paraformer_row.addWidget(self.paraformer_status, 1)
        self.paraformer_device = ComboBox([("auto", "Tự động CPU / CUDA"), ("cuda", "NVIDIA CUDA"), ("cpu", "CPU")])
        paraformer_row.addWidget(self.paraformer_device)
        self.paraformer_button = push_button("Cài bộ nhận dạng + tải model", self.install_paraformer, "download")
        paraformer_row.addWidget(self.paraformer_button)
        self.paraformer_cancel = push_button("Dừng", lambda: self._paraformer_thread.stop_event.set())
        self.paraformer_cancel.setEnabled(False)
        paraformer_row.addWidget(self.paraformer_cancel)
        paraformer_layout.addLayout(paraformer_row)
        self.paraformer_progress = QtWidgets.QProgressBar()
        self.paraformer_progress.setVisible(False)
        paraformer_layout.addWidget(self.paraformer_progress)
        layout.addWidget(paraformer_box)

        layout.addStretch(1)
        storage = QtWidgets.QGroupBox("Lưu trữ")
        storage_layout = QtWidgets.QHBoxLayout(storage)
        self.cache_label = QtWidgets.QLabel()
        storage_layout.addWidget(self.cache_label, 1)
        storage_layout.addWidget(push_button("Tính dung lượng cache", self.compute_cache, "refresh"))
        storage_layout.addWidget(push_button("Dọn cache project (giữ lồng tiếng)", self.clear_cache, "delete"))
        storage_layout.addWidget(push_button("Thư mục dữ liệu", lambda: open_path(str(user_data_dir())), "folder"))
        storage_layout.addWidget(push_button("Thư mục font", lambda: open_path(str(fonts_dir())), "folder"))
        layout.addWidget(storage)

        self.refresh()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.refresh()

    def refresh(self) -> None:
        self.refresh_piper()
        self.paraformer_paths.setText(
            f"Nơi cài bộ nhận dạng: {runtime_dir()}\nNơi lưu model: {funasr_models_dir()}")
        python = runtime_python()
        info = runtime_info()
        ready = python.is_file() and bool(info.get("torch_version")) and models_ready()
        backend = f"CUDA {info['cuda_version']}" if info.get("cuda_version") else "CPU"
        if info.get("cuda_available") and info.get("gpu"):
            backend += f" · {info['gpu']}"
        self.paraformer_status.setText(
            f"Đã có 4 model · PyTorch {info.get('torch_version', '?')} · {backend}"
            if ready else "Chưa cài đủ bộ nhận dạng / model")
        self.paraformer_status.setStyleSheet(f"color: {SUCCESS if ready else TEXT_DIM};")
        status = tool_status()
        for key, _name, _desc, _fn in TOOLS:
            if key == "ffmpeg":
                ok = bool(status["ffmpeg"] and status["ffprobe"])
                text = status["ffmpeg"] if ok else "Chưa có"
            else:
                ok = bool(status[key])
                text = status[key] or "Chưa có"
            label = self.tool_labels[key]
            optional = key in OPTIONAL and not ok
            label.setText(("✓ " if ok else "– " if optional else "✕ ") + (text if not optional else "Chưa tải (tuỳ chọn)"))
            label.setStyleSheet(f"color: {SUCCESS if ok else TEXT_DIM if optional else DANGER};")
    def _background(self, *args, **kwargs):
        thread = run_background(*args, **kwargs)
        self.threads.append(thread)
        return thread

    def shutdown(self) -> None:
        self._closing = True
        for thread in self.threads:
            thread.stop_event.set()

    def refresh_piper(self, *_args) -> None:
        if self._piper_thread is not None and self._piper_thread.isRunning():
            return
        missing = not piper.worker.runtime_present()
        self.piper_install.setVisible(missing)
        if missing:
            self.piper_status.setText(piper.runtime_hint())
            self.piper_status.setStyleSheet(f"color: {DANGER};")
            return
        voice = self.piper_voice.value() or piper.DEFAULT_VOICE
        ready = model_cache.cache.ready([f"piper/{voice}"], bundled=piper.worker.root / "voices")
        self.piper_status.setText("Giọng đã sẵn sàng offline" if ready else "Giọng sẽ được chuẩn bị khi sử dụng")
        self.piper_status.setStyleSheet(f"color: {SUCCESS if ready else TEXT_DIM};")

    def connect_models(self) -> None:
        token = self.hf_token.text()
        self.hf_token.clear()
        self.hf_connect.setEnabled(False)
        self.hf_status.setText("Đang kiểm tra quyền truy cập kho model…")

        def finish(message=""):
            if self._closing:
                return
            self.hf_connect.setEnabled(True)
            self.hf_status.setText(message or "Đã kết nối. Thông tin đăng nhập được lưu trên máy này.")
            if not message:
                self.download_piper()

        self._background(lambda _progress, stop: model_cache.connect(token, stop),
                         lambda _result: finish(), finish)

    def download_piper(self) -> None:
        voice = self.piper_voice.value() or piper.DEFAULT_VOICE

        def prepare(progress, stop):
            if not piper.worker.runtime_present():
                piper.install_runtime(progress, stop)
            return model_cache.cache.ensure([f"piper/{voice}"], progress, stop,
                                           bundled=piper.worker.root / "voices", force=True)

        self._prepare_piper(prepare)

    def install_piper(self) -> None:
        self._prepare_piper(piper.install_runtime)

    def _prepare_piper(self, prepare) -> None:
        if self._closing or not self.piper_button.isEnabled():
            return
        self.piper_install.setEnabled(False)
        self.piper_button.setEnabled(False)
        self.piper_voice.setEnabled(False)
        self.piper_cancel.setEnabled(True)
        self.piper_progress.setValue(0)
        self.piper_progress.setVisible(True)

        def finish(message=""):
            if self._closing:
                return
            self._piper_thread = None
            self.piper_install.setEnabled(True)
            self.piper_button.setEnabled(True)
            self.piper_voice.setEnabled(True)
            self.piper_cancel.setEnabled(False)
            self.piper_progress.setVisible(False)
            self.refresh_piper()
            if message:
                self.piper_status.setText(message)

        self._piper_thread = self._background(
            prepare, lambda _result: finish(), finish,
            lambda pct, msg: (self.piper_progress.setValue(int(pct)), self.piper_status.setText(msg)),
        )

    def install_paraformer(self) -> None:
        self.paraformer_button.setEnabled(False)
        self.paraformer_device.setEnabled(False)
        self.paraformer_cancel.setEnabled(True)
        self.paraformer_progress.setVisible(True)
        self.paraformer_progress.setValue(0)

        def finish(message: str) -> None:
            if self._closing:
                return
            self.paraformer_button.setEnabled(True)
            self.paraformer_device.setEnabled(True)
            self.paraformer_cancel.setEnabled(False)
            self.paraformer_progress.setVisible(False)
            self.refresh()
            if message:
                error(self, message, "Cài Paraformer thất bại")

        def progress(pct, message) -> None:
            self.paraformer_progress.setValue(int(pct))
            self.paraformer_status.setText(message)

        device = self.paraformer_device.value()
        self._paraformer_thread = self._background(lambda progress, stop: install_funasr(progress, stop, device=device),
                       lambda _result: finish(""), finish, progress)

    def download_tool(self, key: str, fn) -> None:
        bar = self.tool_progress[key]
        bar.setVisible(True)
        bar.setValue(0)

        def done(_result) -> None:
            bar.setVisible(False)
            self.refresh()
            note = " Khởi động lại ứng dụng để dùng player libmpv." if key == "libmpv" else ""
            self.window().statusBar().showMessage(f"Đã tải xong {key}.{note}", 8000)

        def fail(message: str) -> None:
            bar.setVisible(False)
            error(self, message, f"Tải {key} thất bại")

        self._background(lambda progress, stop: fn(progress, stop), done, fail, lambda pct, _m: bar.setValue(int(pct)))


    def compute_cache(self) -> None:
        store = self.state.store
        if not store:
            self.cache_label.setText("Mở một project để xem dung lượng cache.")
            return
        self._background(
            lambda _p, _s: store.cache_size(),
            lambda size: self.cache_label.setText(f"Cache project “{store.root.name}”: {human_size(size)}"),
        )

    def clear_cache(self) -> None:
        store: ProjectStore | None = self.state.store
        if not store:
            return
        if not confirm(self, "Dọn cache", "Xoá file tạm (âm thanh tách, bản trộn, file render) của project hiện tại? File lồng tiếng từng câu được giữ lại."):
            return
        store.clear_cache(keep_tts=True)
        self.compute_cache()

