"""Nghe thử trên bản sao. Editor chỉ nhận WAV được người dùng chọn."""
from __future__ import annotations

from PyQt6 import QtCore, QtWidgets

from ...core.models import Segment, VideoDoc
from ...core.pipeline import RunContext, shorten
from ...core.pipeline.mix import plan_clips
from ..jobs import run_background
from .common import hint, push_button


def timing(doc: VideoDoc, lines: list[Segment], index: int, omitted: set[int]) -> str:
    clips = plan_clips(doc, lines, omit=omitted)
    i = next((i for i, c in enumerate(clips) if c.segment is lines[index]), None)
    if i is None:
        return "Chưa có giọng hợp lệ."
    c = clips[i]
    available = max(0.0, c.slot_end - c.start)
    parts = [f"WAV {c.segment.tts_duration:.2f} s", f"phát {c.tempo:.2f}×",
             f"khe {available:.2f} s", f"WAV tối đa {available * c.limit:.2f} s"]
    if c.excess > 0.001:
        parts.append(f"vượt {c.excess:.2f} s")
    if i + 1 < len(clips):
        parts.append(f"câu sau trễ {clips[i + 1].delay:.2f} s")
    return " · ".join(parts)


class ShortenDialog(QtWidgets.QDialog):
    def __init__(self, parent, state, player, ctx: RunContext, doc: VideoDoc, lines: list[Segment],
                 index: int, omitted: set[int]):
        super().__init__(parent)
        self.state, self.player, self.ctx = state, player, ctx
        self.doc, self.lines, self.index, self.omitted = doc, lines, index, omitted
        self.original = lines[index]
        self.draft = None
        self.task = None
        self.cancelling = False
        self.setWindowTitle(f"Rút gọn câu #{self.original.id}")
        self.resize(580, 430)
        layout = QtWidgets.QVBoxLayout(self)
        source = hint(self.original.source)
        source.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(source)
        layout.addWidget(QtWidgets.QLabel("Bản dịch hiện tại"))
        before = QtWidgets.QPlainTextEdit(self.original.text)
        before.setReadOnly(True)
        layout.addWidget(before)
        layout.addWidget(hint(timing(doc, lines, index, omitted)))
        layout.addWidget(push_button("Nghe bản hiện tại", lambda: self.listen(self.original), "play"))
        layout.addWidget(QtWidgets.QLabel("Bản rút gọn"))
        self.edit = QtWidgets.QPlainTextEdit(shorten.pending(self.original) or self.original.text)
        layout.addWidget(self.edit)
        self.status = hint("Viết gọn rồi tạo giọng thử. TTS trực tuyến có thể tính phí.")
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        row = QtWidgets.QHBoxLayout()
        self.generate = push_button("Tạo giọng thử", self.start, "speaker")
        self.play = push_button("Nghe bản ngắn", lambda: self.listen(self.draft), "play")
        self.apply = push_button("Áp dụng", self.accept, kind="Primary")
        for button in (self.generate, self.play, self.apply, push_button("Hủy", self.reject)):
            button.setAutoDefault(False)
            row.addWidget(button)
        layout.addLayout(row)
        self.edit.textChanged.connect(self.refresh)
        self.refresh()

    def listen(self, seg: Segment):
        path = self.ctx.store.tts_dir(self.doc.id) / seg.tts_file
        self.player.setSource(QtCore.QUrl.fromLocalFile(str(path)))
        self.player.play()

    def stop_audio(self):
        self.player.stop()
        self.player.setSource(QtCore.QUrl())

    def refresh(self):
        text = self.edit.toPlainText().strip()
        ready = bool(self.draft and self.draft.text == text)
        self.edit.setReadOnly(self.task is not None)
        self.generate.setEnabled(bool(text and not self.task and not ready and text != self.original.text.strip()))
        self.play.setEnabled(ready and not self.task)
        self.apply.setEnabled(ready and not self.task)
        if ready:
            lines = self.lines.copy()
            lines[self.index] = self.draft
            self.status.setText(timing(self.doc, lines, self.index, self.omitted))
        elif self.task:
            self.status.setText("Đang tạo giọng thử…")
        else:
            self.status.setText("Viết gọn rồi tạo giọng thử. TTS trực tuyến có thể tính phí.")

    def start(self):
        text = self.edit.toPlainText().strip()
        self.stop_audio()
        if self.draft:
            shorten.discard(self.ctx, self.doc, self.draft)
            self.draft = None

        def work(progress, stop):
            self.ctx.progress, self.ctx.stop_event = progress, stop
            return shorten.preview(self.ctx, self.doc, self.original, text)

        self.task = run_background(work, self.ready, self.failed)
        QtWidgets.QApplication.instance().aboutToQuit.connect(self.task.stop_and_wait)
        self.state.track_video_task(self.ctx.store, self.doc.id, self.task)
        self.refresh()

    def ready(self, draft):
        self.task = None
        self.draft = draft
        if self.cancelling:
            self.reject()
            return
        self.refresh()

    def failed(self, message):
        self.task = None
        if self.cancelling:
            self.reject()
            return
        self.refresh()
        self.status.setText(message)

    def done(self, result):
        self.stop_audio()
        if self.task:
            self.cancelling = True
            self.task.stop_event.set()
            # Đợi callback trước khi đóng để thu hồi cả WAV vừa hoàn tất lúc nhấn Hủy.
            self.status.setText("Đang hủy…")
            self.setEnabled(False)
            return
        if result != self.DialogCode.Accepted and self.draft:
            shorten.discard(self.ctx, self.doc, self.draft)
            self.draft = None
        super().done(result)
