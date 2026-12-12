from __future__ import annotations

import shutil
import tempfile
import time
from pathlib import Path

from PyQt6 import QtCore, QtWidgets

from ...core.config import RenderSettings
from ...core.encoding import audio_args, dimensions, encode_passes, fps_filter, mux_args, rate_for, retry_bitrate, video_args
from ...core.hardware import EncoderConfig, load_cached, probe_encoder, resolve_encoder
from ...core.models import Layer, VideoDoc, clone
from ...core.pipeline.mix import filter_script_args
from ...core.pipeline.render import apply_layer_filters
from ...core.proc import MediaInfo, parse_progress_time, probe, require_tool, run
from ...core.raster import image_size, render_text_layer_png
from ..icons import icon
from ..jobs import FunctionThread, run_background
from ..player.qt_backend import QtCanvas, QtPlayerBackend
from ..state import AppState
from ..theme import TEXT_DIM
from ..widgets.common import VIDEO_FILTER, LogView, error, hint, media_picker, open_path, push_button, title_label, tool_button
from ..widgets.layer_panel import LayerPanel


def _concat_line(path: Path) -> str:
    normalized = str(path).replace("\\", "/").replace("'", "'\\''")
    return f"file '{normalized}'"


def _fmt_time(seconds: float) -> str:
    total = max(0, int(seconds))
    mins, secs = divmod(total, 60)
    hrs, mins = divmod(mins, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}" if hrs else f"{mins:02d}:{secs:02d}"


def _pick_merge_encoder(render: RenderSettings, ffmpeg: Path, log, excluded: set[str] | None = None) -> EncoderConfig:
    if render.codec in ("libx264", "libx265"):
        return resolve_encoder(render.codec, None)[0]
    info = load_cached()
    skip = set() if excluded is None else set(excluded)
    while True:
        encoder, note = resolve_encoder(render.codec, info, skip)
        if note:
            log(note)
        if not encoder.hardware:
            return encoder
        executable = Path(encoder.ffmpeg) if encoder.ffmpeg else ffmpeg
        ok, message = probe_encoder(executable, encoder)
        if ok:
            log(f"Mã hoá bằng GPU: {encoder.codec} ({encoder.device})")
            return encoder
        log(f"{encoder.codec} chạy thử lỗi: {message}")
        skip.add(encoder.codec)


def merge_videos(
    paths: list[str],
    output: str,
    reencode: bool,
    log,
    progress,
    stop,
    *,
    layers: list[Layer] | None = None,
    render_settings: RenderSettings | None = None,
) -> str:
    ffmpeg = require_tool("ffmpeg")
    infos: list[MediaInfo] = [probe(p) for p in paths]
    total = sum(info.duration for info in infos)
    active_layers = [layer for layer in (layers or []) if layer.enabled]
    must_reencode = reencode or bool(active_layers)

    out_path = Path(output).absolute()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".merging_", dir=out_path.parent))
    staged = work / ("output" + out_path.suffix)
    second = work / ("retry" + out_path.suffix)
    try:
        if not must_reencode:
            concat = work / "list.txt"
            concat.write_text("\n".join(_concat_line(Path(p)) for p in paths) + "\n", encoding="utf-8")
            command = [
                str(ffmpeg), "-y", "-hide_banner", "-nostats", "-progress", "pipe:1",
                "-f", "concat", "-safe", "0", "-i", str(concat), "-c", "copy", str(staged),
            ]
        else:
            render = render_settings or RenderSettings()
            encoder = _pick_merge_encoder(render, ffmpeg, log)
            encoder_bin = Path(encoder.ffmpeg) if encoder.ffmpeg else ffmpeg
            width, height = next(((i.width, i.height) for i in infos if i.width > 0 and i.height > 0), (1920, 1080))
            width, height = dimensions(render, width, height)
            fps_values = {round(i.fps, 2) for i in infos if i.fps > 0}
            fps = fps_filter(render, max(fps_values, default=0))
            if not fps and len(fps_values) > 1:
                fps = f"fps={infos[0].fps or 30.0:.3f}"
            fps_suffix = f",{fps}" if fps else ""
            any_audio = any(i.has_audio for i in infos)
            rate = rate_for(render, total, sum(Path(path).stat().st_size for path in paths), any_audio)

            command = [
                str(encoder_bin), "-y", "-hide_banner", "-nostats", "-progress", "pipe:1",
                *encoder.pre_args,
            ]
            inputs: list[str] = []
            parts: list[str] = []
            for idx, (path, info) in enumerate(zip(paths, infos)):
                command += ["-i", str(Path(path).absolute())]
                inputs.append(path)
                sw, sh = width, height
                if render.no_upscale and info.width and info.height:
                    sw, sh = min(width, info.width), min(height, info.height)
                fit = ":force_original_aspect_ratio=decrease:force_divisible_by=2" if render.keep_aspect else ""
                parts.append(
                    f"[{idx}:v]scale={sw}:{sh}{fit},"
                    f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p{fps_suffix}[cv{idx}]"
                )
                if any_audio:
                    if info.has_audio:
                        parts.append(
                            f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:"
                            f"channel_layouts=stereo,asetpts=PTS-STARTPTS[ca{idx}]"
                        )
                    else:
                        parts.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={max(0.1, info.duration):.3f}[ca{idx}]")

            if any_audio:
                stream_refs = "".join(f"[cv{i}][ca{i}]" for i in range(len(paths)))
                parts.append(f"{stream_refs}concat=n={len(paths)}:v=1:a=1[vcat][aout]")
            else:
                stream_refs = "".join(f"[cv{i}]" for i in range(len(paths)))
                parts.append(f"{stream_refs}concat=n={len(paths)}:v=1:a=0[vcat]")

            counter = 0

            def next_label() -> str:
                nonlocal counter
                counter += 1
                return f"[mv{counter}]"

            current = apply_layer_filters(
                active_layers, "[vcat]", width, height, total, work, command, inputs, parts, next_label,
                image_size_fn=image_size, text_raster_fn=render_text_layer_png, label_prefix="m",
            )
            parts.append(f"{current}{encoder.tail}[vout]")
            command += filter_script_args(work, "merge_graph.txt", ";".join(parts))
            command += ["-map", "[vout]"]
            if any_audio:
                command += ["-map", "[aout]", *audio_args(render)]
            else:
                command += ["-an"]
            command += ["-c:v", encoder.codec]

        def on_line(line: str) -> None:
            if line.startswith("out_time=") and total > 0:
                progress(min(99.0, parse_progress_time(line.split("=", 1)[1]) * 100 / total), "")
            elif "=" not in line:
                log(line)

        def execute(target: Path, kbps: int) -> bool:
            passes = [command]
            if must_reencode:
                args = command + video_args(render, encoder.codec, kbps) + encoder.args + mux_args(target) + [str(target)]
                passes = encode_passes(args, render, encoder.codec)
            for cmd in passes:
                log("$ " + " ".join(cmd))
                if run(cmd, log=None, stop_event=stop, line_cb=on_line, cwd=work if must_reencode else None) != 0:
                    return False
            return target.is_file() and target.stat().st_size > 0

        if not execute(staged, rate.kbps if must_reencode else 0):
            raise RuntimeError("Ghép video thất bại (thử bật “Mã hoá lại” nếu các video khác định dạng).")
        if must_reencode and (lower := retry_bitrate(render, rate, staged.stat().st_size)):
            log(f"Video ghép vượt ngưỡng. Nén lại từ nguồn ở {lower} kbps.")
            if execute(second, lower) and second.stat().st_size < staged.stat().st_size:
                second.replace(staged)
        staged.replace(out_path)
        return str(out_path)
    finally:
        shutil.rmtree(work, ignore_errors=True)


class DropList(QtWidgets.QListWidget):
    filesDropped = QtCore.pyqtSignal(list)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDropMode.InternalMove)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            super().dragMoveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802
        if event.mimeData().hasUrls():
            self.filesDropped.emit([u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()])
            event.acceptProposedAction()
        else:
            super().dropEvent(event)


class ToolsPage(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.thread: FunctionThread | None = None
        self.started = 0.0
        self.merge_doc = VideoDoc()
        self._video_picker: QtWidgets.QFileDialog | None = None
        self._preview_path = ""
        self._preview_duration = 0.0
        self._seeking = False

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.addWidget(title_label("Công cụ", "Ghép nhiều video thành một (ví dụ ghép các tập đã xuất)."))

        box = QtWidgets.QGroupBox("Ghép video")
        box_layout = QtWidgets.QVBoxLayout(box)

        # ---- Nửa trên chia đôi: Trái = LayerPanel, Phải = Preview nhỏ + Danh sách video
        main_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        main_split.setChildrenCollapsible(False)

        left_panel = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 4, 0)
        left_layout.setSpacing(6)
        left_layout.addWidget(hint("Layer (Logo / Chữ / Vùng che) — áp dụng chung lên video ghép."))
        self.layer_panel = LayerPanel()
        self.layer_panel.set_document(self.merge_doc)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(self.layer_panel)
        left_layout.addWidget(scroll, 1)
        main_split.addWidget(left_panel)

        right_split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        right_split.setChildrenCollapsible(False)

        preview_box = QtWidgets.QWidget()
        preview_layout = QtWidgets.QVBoxLayout(preview_box)
        preview_layout.setContentsMargins(4, 0, 0, 4)
        preview_layout.setSpacing(4)

        self.preview_backend = QtPlayerBackend()
        self.preview_canvas = QtCanvas(self.preview_backend)
        self.preview_canvas.setMinimumSize(280, 160)
        self.preview_canvas.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding,
        )
        self.preview_canvas.set_document(self.merge_doc, [])
        preview_layout.addWidget(self.preview_canvas, 1)

        ctrl_row = QtWidgets.QHBoxLayout()
        ctrl_row.setContentsMargins(0, 0, 0, 0)
        self.play_button = tool_button("play", "Phát / Tạm dừng xem trước", self.preview_backend.toggle)
        ctrl_row.addWidget(self.play_button)
        self.seek_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.seek_slider.setRange(0, 1000)
        self.seek_slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.seek_slider.sliderReleased.connect(self._on_seek_released)
        self.seek_slider.sliderMoved.connect(self._on_seek_moved)
        ctrl_row.addWidget(self.seek_slider, 1)
        self.time_label = QtWidgets.QLabel("00:00 / 00:00")
        self.time_label.setStyleSheet(f"color: {TEXT_DIM};")
        ctrl_row.addWidget(self.time_label)
        preview_layout.addLayout(ctrl_row)

        self.preview_name = QtWidgets.QLabel("Chọn một video bên dưới để xem trước các tuỳ chỉnh.")
        self.preview_name.setStyleSheet(f"color: {TEXT_DIM}; font-size: 11px;")
        preview_layout.addWidget(self.preview_name)
        right_split.addWidget(preview_box)

        list_box = QtWidgets.QWidget()
        list_layout = QtWidgets.QVBoxLayout(list_box)
        list_layout.setContentsMargins(4, 4, 0, 0)
        list_layout.setSpacing(6)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(push_button("Thêm video…", self.add, "add"))
        row.addWidget(push_button("Thêm video đã xuất của project", self.add_project_outputs, "folder"))
        row.addWidget(tool_button("up", "Lên", lambda: self.move(-1)))
        row.addWidget(tool_button("down", "Xuống", lambda: self.move(1)))
        row.addWidget(tool_button("delete", "Xoá", self.remove))
        row.addWidget(push_button("Xoá hết", self.clear_list))
        row.addStretch()
        list_layout.addLayout(row)
        self.list = DropList()
        self.list.filesDropped.connect(self.add_paths)
        self.list.currentRowChanged.connect(self._on_video_selected)
        list_layout.addWidget(self.list, 1)
        list_layout.addWidget(hint("Kéo thả để thêm hoặc sắp xếp. Chọn video để xem trước; video cùng codec/độ phân giải (không bật layer) có thể ghép nhanh."))
        right_split.addWidget(list_box)
        right_split.setSizes([280, 240])

        main_split.addWidget(right_split)
        main_split.setSizes([450, 580])
        box_layout.addWidget(main_split, 1)

        out_row = QtWidgets.QHBoxLayout()
        self.output = QtWidgets.QLineEdit()
        self.output.setPlaceholderText("File đầu ra .mp4 hoặc .mkv")
        out_row.addWidget(self.output, 1)
        out_row.addWidget(push_button("Chọn…", self.pick_output, "open"))
        self.reencode = QtWidgets.QCheckBox("Mã hoá lại (chậm, nhưng ghép được video khác định dạng)")
        self.reencode.setToolTip("Dùng cài đặt xuất video của ứng dụng cho toàn bộ phim ghép. Ghép nhanh giữ nguyên các luồng gốc.")
        out_row.addWidget(self.reencode)
        self.reencode_note = QtWidgets.QLabel()
        self.reencode_note.setStyleSheet(f"color: {TEXT_DIM}; font-size: 11px;")
        self.reencode_note.hide()
        out_row.addWidget(self.reencode_note)
        box_layout.addLayout(out_row)

        run_row = QtWidgets.QHBoxLayout()
        self.run_button = push_button("Ghép", self.toggle, "merge", "Primary")
        run_row.addWidget(self.run_button)
        self.progress = QtWidgets.QProgressBar()
        run_row.addWidget(self.progress, 1)
        self.elapsed = QtWidgets.QLabel()
        run_row.addWidget(self.elapsed)
        box_layout.addLayout(run_row)

        self.log = LogView()
        self.log.setMaximumHeight(120)
        box_layout.addWidget(self.log)
        layout.addWidget(box, 1)

        self.timer = QtCore.QTimer(self, interval=1000, timeout=self._tick)
        self._connect_preview()

    def _connect_preview(self) -> None:
        b = self.preview_backend
        b.positionChanged.connect(self._on_preview_position)
        b.durationChanged.connect(self._on_preview_duration)
        b.playingChanged.connect(lambda playing: self.play_button.setIcon(icon("pause" if playing else "play")))
        b.errorOccurred.connect(lambda msg: self.preview_name.setText(f"Không xem trước được: {msg}"))

        ev = self.preview_canvas.events
        ev.layerSelected.connect(self._select_layer)
        ev.layerMoving.connect(self.layer_panel.reload_geometry)
        ev.layerEdited.connect(self._on_canvas_layer_edited)

        self.layer_panel.layersChanged.connect(self._on_layers_changed)
        self.layer_panel.layerChanged.connect(self._on_layer_edited)
        self.layer_panel.layerSelected.connect(self._select_layer)

    def _select_layer(self, layer_id: str) -> None:
        self.preview_canvas.select_layer(layer_id)
        if self.layer_panel.current_id() != layer_id:
            self.layer_panel.select(layer_id)

    def _on_canvas_layer_edited(self, layer_id: str) -> None:
        self.layer_panel.reload_geometry(layer_id)
        self.layer_panel.sync_item(layer_id)
        self.preview_canvas.update()

    def _on_layer_edited(self, layer_id: str) -> None:
        self.layer_panel.sync_item(layer_id)
        self.preview_canvas.invalidate_images()
        self.preview_canvas.update()
        self._update_reencode_hint()

    def _on_layers_changed(self) -> None:
        self.preview_canvas.invalidate_images()
        self.preview_canvas.update()
        self._update_reencode_hint()

    def _update_reencode_hint(self) -> None:
        has_active = any(layer.enabled for layer in self.merge_doc.layers)
        self.reencode_note.setText("Có layer bật → tự động mã hoá lại" if has_active else "")
        self.reencode_note.setVisible(has_active)

    def _on_video_selected(self, row: int) -> None:
        item = self.list.item(row) if row >= 0 else None
        path = item.data(QtCore.Qt.ItemDataRole.UserRole) if item else ""
        if not path or not Path(path).exists():
            self._clear_preview()
            return
        if path == self._preview_path:
            return
        self._preview_path = path
        try:
            info = probe(path)
        except Exception:  # noqa: BLE001
            info = MediaInfo()
        self.merge_doc.width = info.width or 1920
        self.merge_doc.height = info.height or 1080
        self.merge_doc.duration = info.duration or 0.0
        self._preview_duration = info.duration or 0.0
        self.preview_canvas.set_time(0.0)
        self.layer_panel.current_time = 0.0
        self.preview_canvas.update()
        self.preview_backend.load(path)
        self.preview_name.setText(f"Đang xem trước: {Path(path).name}")
        self._update_time_label(0.0)

    def _clear_preview(self) -> None:
        self._preview_path = ""
        self._preview_duration = 0.0
        self.merge_doc.duration = 0.0
        self.preview_backend.unload()
        self.preview_canvas.set_time(0.0)
        self.layer_panel.current_time = 0.0
        self.seek_slider.setValue(0)
        self.time_label.setText("00:00 / 00:00")
        self.preview_name.setText("Chọn một video bên dưới để xem trước các tuỳ chỉnh.")

    def _on_preview_duration(self, seconds: float) -> None:
        if seconds > 0:
            self._preview_duration = seconds
            if self.merge_doc.duration <= 0:
                self.merge_doc.duration = seconds
            self._update_time_label(self.preview_backend.position())

    def _on_preview_position(self, seconds: float) -> None:
        self.preview_canvas.set_time(seconds)
        self.layer_panel.current_time = seconds
        if not self._seeking and self._preview_duration > 0:
            self.seek_slider.blockSignals(True)
            self.seek_slider.setValue(int(min(1000, max(0, seconds * 1000 / self._preview_duration))))
            self.seek_slider.blockSignals(False)
        self._update_time_label(seconds)

    def _on_seek_moved(self, value: int) -> None:
        if self._preview_duration > 0:
            seconds = value / 1000.0 * self._preview_duration
            self._update_time_label(seconds)
            self.preview_backend.seek(seconds)

    def _on_seek_released(self) -> None:
        self._seeking = False
        if self._preview_duration > 0:
            self.preview_backend.seek(self.seek_slider.value() / 1000.0 * self._preview_duration)

    def _update_time_label(self, seconds: float) -> None:
        self.time_label.setText(f"{_fmt_time(seconds)} / {_fmt_time(self._preview_duration)}")

    def paths(self) -> list[str]:
        return [self.list.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def add(self) -> None:
        if self._video_picker is not None:
            return
        dialog = media_picker(self, "Chọn video", VIDEO_FILTER, multiple=True)
        self._video_picker = dialog
        dialog.filesSelected.connect(self.add_paths)

        def finished(_result) -> None:
            self._video_picker = None

        dialog.finished.connect(finished)
        dialog.open()

    def add_paths(self, paths: list[str]) -> None:
        was_empty = self.list.count() == 0
        for path in paths:
            item = QtWidgets.QListWidgetItem(Path(path).name)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            self.list.addItem(item)
        if paths and not self.output.text():
            first = Path(paths[0])
            ext = "mkv" if self.state.settings.render.container == "mkv" else "mp4"
            self.output.setText(str(first.with_name(f"{first.stem}_ghep.{ext}")))
        if was_empty and self.list.count() > 0:
            self.list.setCurrentRow(0)

    def add_project_outputs(self) -> None:
        store, project = self.state.store, self.state.project
        if not (store and project):
            error(self, "Chưa mở project.")
            return
        paths = []
        for ref in project.videos:
            doc = store.load_video(ref.id)
            if doc.last_output and Path(doc.last_output).exists():
                paths.append(doc.last_output)
        if not paths:
            error(self, "Project chưa có video nào đã xuất.")
            return
        self.add_paths(paths)

    def move(self, direction: int) -> None:
        row = self.list.currentRow()
        target = row + direction
        if row < 0 or not 0 <= target < self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(target, item)
        self.list.setCurrentRow(target)

    def remove(self) -> None:
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        if self.list.count() == 0:
            self._clear_preview()

    def clear_list(self) -> None:
        self.list.clear()
        self._clear_preview()

    def pick_output(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Lưu video ghép", self.output.text(), "MP4 (*.mp4);;MKV (*.mkv)",
            options=QtWidgets.QFileDialog.Option.DontUseNativeDialog,
        )
        if path:
            self.output.setText(path)

    def toggle(self) -> None:
        if self.thread is not None:
            self.thread.stop_event.set()
            return
        paths = self.paths()
        output = self.output.text().strip()
        if len(paths) < 2 or not output:
            error(self, "Cần ít nhất 2 video và đường dẫn đầu ra.")
            return
        self.preview_backend.pause()
        if self._preview_path:
            try:
                if Path(output).resolve() == Path(self._preview_path).resolve():
                    self._clear_preview()
            except OSError:
                pass
        self.log.clear()
        self.progress.setValue(0)
        self.run_button.setText("Dừng")
        self.started = time.time()
        self.timer.start()
        reencode = self.reencode.isChecked()
        layers = [clone(layer) for layer in self.merge_doc.layers if layer.enabled]
        render_settings = self.state.settings.render

        def work(progress, stop):
            return merge_videos(
                paths, output, reencode, lambda line: progress(-1, line), progress, stop,
                layers=layers, render_settings=render_settings,
            )

        def on_progress(pct: float, message: str) -> None:
            if pct < 0:
                self.log.append_line(message)
            else:
                self.progress.setValue(int(pct))

        def finish(result) -> None:
            self._done()
            self.progress.setValue(100)
            self.log.append_line(f"Xong: {result}")
            open_path(str(Path(result).parent))

        def fail(message: str) -> None:
            self._done()
            self.log.append_line(message)
            if message != "Đã dừng":
                error(self, message)

        self.thread = run_background(work, finish, fail, on_progress)

    def _done(self) -> None:
        self.thread = None
        self.timer.stop()
        self.run_button.setText("Ghép")

    def _tick(self) -> None:
        self.elapsed.setText(time.strftime("%M:%S", time.gmtime(time.time() - self.started)))

    def hideEvent(self, event) -> None:  # noqa: N802
        self.preview_backend.pause()
        super().hideEvent(event)

    def shutdown(self) -> None:
        self.preview_backend.close()
