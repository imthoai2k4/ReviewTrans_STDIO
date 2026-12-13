from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PyQt6 import QtCore, QtMultimedia, QtWidgets

from ...core import piper
from ...core.paths import temp_dir
from ...core.text_to_speech import SpeechOptions, export_audio, read_text, render, split_text
from ..icons import icon
from ..jobs import FunctionThread, run_background
from ..state import AppState
from ..theme import DANGER, SUCCESS, TEXT_DIM
from ..widgets.common import (
    ComboBox, DoubleSpinBox, SpinBox, error, form_layout, hint, media_picker, open_path,
    push_button, title_label, tool_button,
)


def _time(seconds: int) -> str:
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return (f"{hours}:" if hours else "") + f"{minutes:02d}:{sec:02d}"


class _TextInput(QtWidgets.QPlainTextEdit):
    fileDropped = QtCore.pyqtSignal(str)

    def canInsertFromMimeData(self, source):  # noqa: N802
        if source.hasUrls():
            urls = source.urls()
            return len(urls) == 1 and urls[0].toLocalFile().lower().endswith(".txt")
        return super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):  # noqa: N802
        if source.hasUrls():
            if self.canInsertFromMimeData(source):
                self.fileDropped.emit(source.urls()[0].toLocalFile())
        else:
            super().insertFromMimeData(source)


class SpeechPage(QtWidgets.QWidget):
    def __init__(self, state: AppState, parent=None):
        super().__init__(parent)
        self.state = state
        self.thread: FunctionThread | None = None
        self.folder: Path | None = None
        self.full: Path | None = None
        self.preview: Path | None = None
        self.saved: Path | None = None
        self.closing = False
        self.player = QtMultimedia.QMediaPlayer(self)
        self.audio = QtMultimedia.QAudioOutput(self)
        self.player.setAudioOutput(self.audio)

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(title_label("Văn bản thành giọng nói"), 1)
        self.engine = QtWidgets.QLabel()
        header.addWidget(self.engine)
        layout.addLayout(header)
        body = QtWidgets.QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self._input_box(), 1)
        body.addWidget(self._settings_box())
        layout.addLayout(body, 1)

        actions = QtWidgets.QHBoxLayout()
        self.listen = push_button("Nghe thử", lambda: self._generate(True), "volume")
        self.generate = push_button("Tạo giọng nói", lambda: self._generate(False), "mic", "Primary")
        self.stop = push_button("Dừng", self._stop, "stop")
        self.progress = QtWidgets.QProgressBar()
        self.progress.setValue(0)
        self.progress.setMaximumWidth(240)
        self.status = QtWidgets.QLabel()
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        for button in (self.listen, self.generate, self.stop):
            actions.addWidget(button)
        actions.addSpacing(8)
        actions.addWidget(self.status, 1)
        actions.addWidget(self.progress, 1)
        layout.addLayout(actions)
        layout.addWidget(self._player_box())

        self.stats_timer = QtCore.QTimer(self, interval=160, singleShot=True, timeout=self._counts)
        self.text.textChanged.connect(self._changed)
        self.voice.currentIndexChanged.connect(self._refresh_engine)
        for combo in (self.voice, self.format, self.bitrate):
            combo.currentIndexChanged.connect(self._preferences)
        for field in (self.speed, self.sentence, self.paragraph):
            field.valueChanged.connect(self._preferences)
        self._counts()
        self._controls()

    def _input_box(self):
        box = QtWidgets.QGroupBox("Nội dung văn bản")
        layout = QtWidgets.QVBoxLayout(box)
        self.text = _TextInput()
        self.text.setPlaceholderText("Nhập văn bản hoặc kéo tệp TXT vào đây…")
        self.text.setStyleSheet("QPlainTextEdit { font-size: 15px; padding: 10px; }")
        self.text.fileDropped.connect(self._load)
        row = QtWidgets.QHBoxLayout()
        self.open = push_button("Mở TXT…", self._pick_text, "open")
        self.paste = push_button("Dán", self.text.paste, "copy")
        self.clear = push_button("Xoá hết", lambda: self._replace(""), "delete")
        row.addWidget(self.open)
        row.addWidget(self.paste)
        row.addStretch()
        row.addWidget(self.clear)
        layout.addLayout(row)
        layout.addWidget(self.text, 1)
        self.stats = hint("")
        layout.addWidget(self.stats)
        return box

    def _settings_box(self):
        self.settings_box = box = QtWidgets.QGroupBox("Cấu hình giọng đọc")
        box.setFixedWidth(322)
        layout = QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(14, 22, 14, 14)
        layout.setSpacing(12)
        prefs = self.state.settings.window_state.get("speech", {})
        self.voice = ComboBox(list(piper.VOICES.items()))
        profile = self.state.settings.find_tts(self.state.settings.default_tts_profile)
        default = profile.option("voice", "") if profile and profile.kind == "piper_local" else ""
        self.voice.set_value(prefs.get("voice", default))
        self.speed = DoubleSpinBox(0.5, 2.0, prefs.get("speed", 1.0), 0.05, 2, "×")
        self.slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.slider.setRange(10, 40)
        self.slider.setValue(round(self.speed.value() * 20))
        self.slider.valueChanged.connect(lambda n: self.speed.setValue(n / 20))
        self.speed.valueChanged.connect(lambda n: self.slider.setValue(round(n * 20)))
        self.sentence = SpinBox(0, 2000, prefs.get("sentence_ms", 150), " ms")
        self.paragraph = SpinBox(0, 5000, prefs.get("paragraph_ms", 500), " ms")
        for spin in (self.sentence, self.paragraph):
            spin.setSingleStep(50)
        self.format = ComboBox([("wav", "WAV"), ("mp3", "MP3")])
        self.format.set_value(prefs.get("format", "wav"))
        self.bitrate = ComboBox([(str(n), f"{n} kbps") for n in (128, 192, 256, 320)])
        self.bitrate.set_value(prefs.get("bitrate", "192"))
        self.form = form = form_layout()
        form.setVerticalSpacing(12)
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        form.addRow("Giọng đọc", self.voice)
        speed_row = QtWidgets.QHBoxLayout()
        speed_row.addWidget(self.slider, 1)
        speed_row.addWidget(self.speed)
        form.addRow("Tốc độ", speed_row)
        form.addRow("Nghỉ giữa câu", self.sentence)
        form.addRow("Nghỉ giữa đoạn", self.paragraph)
        form.addRow("Định dạng", self.format)
        form.addRow("Chất lượng MP3", self.bitrate)
        layout.addLayout(form)
        layout.addWidget(hint("Xuống dòng để ngắt đoạn. Bôi đen phần muốn nghe thử. Nếu không chọn, app sẽ đọc hai câu đầu."))
        layout.addStretch()
        return box

    def _player_box(self):
        self.result = box = QtWidgets.QGroupBox("Kết quả")
        row = QtWidgets.QHBoxLayout(box)
        self.play = tool_button("play", "Phát / Tạm dừng", self._toggle)
        self.seek = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.seek.setRange(0, 0)
        self.time = QtWidgets.QLabel("00:00 / 00:00")
        self.restore = push_button("Bản đầy đủ", lambda: self._source(self.full))
        self.save = push_button("Lưu âm thanh…", self._pick_output, "save")
        self.show_folder = tool_button("folder", "Mở thư mục đầu ra", lambda: open_path(str(self.saved.parent)))
        row.addWidget(self.play)
        row.addWidget(self.seek, 1)
        row.addWidget(self.time)
        row.addWidget(self.restore)
        row.addWidget(self.save)
        row.addWidget(self.show_folder)
        self.seek.sliderMoved.connect(self.player.setPosition)
        self.player.positionChanged.connect(self._position)
        self.player.durationChanged.connect(self._duration)
        self.player.playbackStateChanged.connect(
            lambda _: self.play.setIcon(icon("pause" if self.player.isPlaying() else "play")))
        self.player.errorOccurred.connect(lambda _code, msg: self._message(0, f"Không phát được âm thanh. {msg}", True))
        return box

    def _position(self, ms):
        if not self.seek.isSliderDown():
            self.seek.setValue(ms)
        self.time.setText(f"{_time(ms // 1000)} / {_time(self.seek.maximum() // 1000)}")

    def _duration(self, ms):
        self.seek.setMaximum(ms)
        self._position(self.player.position())

    def _toggle(self):
        if self.player.isPlaying():
            self.player.pause()
        else:
            self.player.play()

    def _source(self, path):
        self.player.stop()
        self.player.setSource(QtCore.QUrl.fromLocalFile(str(path)) if path else QtCore.QUrl())
        self._duration(0)
        self.result.setTitle("Nghe thử" if path and path == self.preview else "Kết quả")
        self._controls()

    def _controls(self):
        idle = self.thread is None
        self.settings_box.setEnabled(idle)
        self.form.setRowVisible(self.bitrate, self.format.value() == "mp3")
        self.text.setReadOnly(not idle)
        for control in (self.open, self.paste, self.clear):
            control.setEnabled(idle)
        for control in (self.listen, self.generate):
            control.setEnabled(idle and not self.text.document().isEmpty())
        self.stop.setEnabled(not idle)
        playable = not self.player.source().isEmpty()
        self.play.setEnabled(playable and idle)
        self.seek.setEnabled(playable and idle)
        showing_full = self.full is not None and self.player.source() == QtCore.QUrl.fromLocalFile(str(self.full))
        self.restore.setVisible(self.full is not None and not showing_full)
        self.restore.setEnabled(idle)
        self.save.setEnabled(idle and showing_full)
        self.show_folder.setEnabled(self.saved is not None)

    def _options(self):
        return SpeechOptions(self.voice.value(), self.speed.value(), self.sentence.value(), self.paragraph.value())

    def _preferences(self):
        opts = self._options()
        self.state.settings.window_state["speech"] = {
            "voice": opts.voice, "speed": opts.speed, "sentence_ms": opts.sentence_ms,
            "paragraph_ms": opts.paragraph_ms, "format": self.format.value(), "bitrate": self.bitrate.value(),
        }
        if self.sender() in (self.format, self.bitrate):
            self._controls()
        else:
            self._changed()

    def _refresh_engine(self):
        ready = piper.worker.runtime_present() and piper.cache.ready(
            [f"piper/{self.voice.value()}"], bundled=piper.worker.root / "voices")
        self.engine.setText("●  Piper Local  ·  Sẵn sàng offline" if ready else "Piper Local  ·  Sẽ chuẩn bị giọng khi dùng")
        self.engine.setStyleSheet(f"color: {SUCCESS if ready else TEXT_DIM};")

    def _counts(self):
        text = self.text.toPlainText()
        opts = self._options()
        pieces = split_text(text, opts)
        count = sum(not p.continuation for p in pieces)
        estimate = len(text.split()) / (4 * opts.speed) + sum(p.pause_before for p in pieces) / 1000
        seconds = max(1, round(estimate)) if pieces else 0
        self.stats.setText(f"{len(text):,} ký tự   ·   {count} câu   ·   Ước tính {_time(seconds)}")

    def _changed(self):
        if self.full or self.preview:
            self._source(None)
            self._remove(self.full)
            self._remove(self.preview)
            self.full = self.preview = None
        self._message(0, "")
        self._controls()
        self.stats_timer.start()

    @staticmethod
    def _remove(path):
        if path:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # Qt may hold the previous file briefly. Retry at shutdown.

    def _pick_text(self):
        dialog = media_picker(self, "Mở văn bản", "Văn bản (*.txt)")
        dialog.fileSelected.connect(self._load)
        dialog.open()

    def _load(self, name):
        try:
            self._replace(read_text(Path(name)))
        except (ValueError, OSError) as exc:
            error(self, str(exc))

    def _replace(self, text):
        # Keep the previous draft available via Ctrl+Z.
        self.text.selectAll()
        self.text.insertPlainText(text)
        self.text.setFocus()

    def _generate(self, preview):
        options = self._options()
        selection = self.text.textCursor().selection().toPlainText().strip() if preview else ""
        pieces = split_text(selection or self.text.toPlainText(), options)
        if not pieces:
            self._message(0, "Hãy nhập nội dung cần đọc.", True)
            return
        if preview and not selection:
            sentences = 0
            for i, piece in enumerate(pieces):
                if not piece.continuation:
                    sentences += 1
                    if sentences > 2:
                        pieces = pieces[:i]
                        break
        if self.folder is None:
            try:
                self.folder = Path(tempfile.mkdtemp(prefix="speech_", dir=temp_dir()))
            except OSError as exc:
                error(self, str(exc))
                return
        folder = self.folder

        def done(path):
            old = self.preview if preview else self.full
            if preview:
                self.preview = path
            else:
                self.full = path
            self._source(path)
            self._remove(old)
            if preview and self.isVisible():
                self.player.play()
            self._message(100, "Đã tạo bản nghe thử" if preview else f"Hoàn tất · {len(pieces)} đoạn")

        self._run(lambda progress, stop: render(pieces, options, folder, progress, stop), done)

    def _pick_output(self):
        ext = self.format.value()
        dialog = media_picker(self, "Lưu âm thanh", f"{ext.upper()} (*.{ext})")
        dialog.setAcceptMode(QtWidgets.QFileDialog.AcceptMode.AcceptSave)
        dialog.setFileMode(QtWidgets.QFileDialog.FileMode.AnyFile)
        dialog.setDefaultSuffix(ext)
        if self.saved:
            dialog.setDirectory(str(self.saved.parent))
        dialog.selectFile(f"Giong-doc.{ext}")
        dialog.fileSelected.connect(self._export)
        dialog.open()

    def _export(self, name):
        target = Path(name)
        if target.suffix.lower() != "." + self.format.value():
            error(self, "Đuôi tệp phải trùng với định dạng đã chọn.")
            return
        source = self.full
        bitrate = int(self.bitrate.value())

        def done(path):
            self.saved = path
            self._message(100, f"Đã lưu {path.name}")

        self._run(lambda progress, stop: export_audio(source, target, bitrate, progress, stop), done)

    def _message(self, pct, text, failed=False):
        self.progress.setValue(int(pct))
        self.status.setStyleSheet(f"color: {DANGER if failed else TEXT_DIM};")
        self.status.setText(text)
        self.status.setToolTip(text)

    def _run(self, work, done):
        self.player.stop()
        self._message(0, "Đang chuẩn bị…")

        def finish(value, failed=False):
            if self.closing:
                return
            self.thread = None
            if failed:
                self._message(0, value, value != "Đã dừng")
            else:
                done(value)
            self._controls()
            self._refresh_engine()

        self.thread = run_background(work, finish, lambda msg: finish(msg, True), self._message)
        self._controls()

    def _stop(self):
        if self.thread:
            self.thread.stop_event.set()
            self.stop.setEnabled(False)
            self._message(0, "Đang dừng…")

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._refresh_engine()

    def hideEvent(self, event):  # noqa: N802
        self.player.pause()
        super().hideEvent(event)

    def shutdown(self):
        self.closing = True
        if self.thread:
            self.thread.stop_event.set()
            self.thread.wait()
        self._source(None)
        if self.folder:
            shutil.rmtree(self.folder, ignore_errors=True)
