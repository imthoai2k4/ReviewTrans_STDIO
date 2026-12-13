import time
import wave
from dataclasses import replace
from threading import Event

import pytest

from reviewtrans.core import piper, text_to_speech as speech
from reviewtrans.core.config import SettingsStore
from reviewtrans.core.proc import StopRequested
from reviewtrans.core.text_to_speech import SpeechOptions, export_audio, render, split_text


def test_split_vietnamese_and_bound_long_input():
    opts = SpeechOptions(sentence_ms=100, paragraph_ms=700)
    parts = split_text('TS. An ở TP. HCM. “Giá 1.25 triệu!”\r\n\nNgày 13.12.2026', opts)
    assert [(p.text, p.pause_before) for p in parts] == [
        ("TS. An ở TP. HCM.", 0), ("“Giá 1.25 triệu!”", 100), ("Ngày 13.12.2026", 700)]
    assert not split_text("… !!!\n ", opts)
    long = "rất dài, " * 200 + "x" * 1100
    parts = split_text(long, opts)
    assert all(len(p.text) <= speech.MAX_CHARS and not p.pause_before for p in parts)
    assert sum(not p.continuation for p in parts) == 1
    assert "".join(p.text.replace(" ", "") for p in parts) == long.replace(" ", "")


def test_long_clauses_keep_natural_boundaries(tmp_path, calls):
    first = "Khi đi qua khu rừng rộng lớn anh nhận ra con đường trước mắt đã thay đổi rất nhiều"
    second = "anh vẫn nhớ rõ từng khúc quanh dẫn về ngôi làng nhỏ bên dòng sông."
    opts = SpeechOptions()
    for joiner in (", ", "; ", " nhưng "):
        line = first + joiner + second
        parts = split_text(line, opts)
        assert len(parts) == 2 and parts[1].continuation
        assert parts[0].text == first + (joiner[0] if joiner[0] != " " else "")
        assert " ".join(p.text for p in parts) == line
    render(parts, opts, tmp_path, lambda *_: None, Event())
    assert calls[0][0] == first + ","
    assert calls[1][0] == "nhưng " + second
    assert all(len(request[0]) <= 140 for request in calls)


@pytest.fixture
def calls(monkeypatch):
    requests = []

    def synthesize(text, voice, speed, target, stop, **kwargs):
        requests.append((text, voice, speed, kwargs["noise_scale"], kwargs["noise_w_scale"]))
        with wave.open(str(target), "wb") as wav:
            wav.setparams((1, 2, 1000, 0, "NONE", ""))
            wav.writeframes(b"\x01\x01" * 100)
        return target

    monkeypatch.setattr(piper.worker, "synthesize", synthesize)
    return requests


def test_cache_and_pause_lengths(tmp_path, calls):
    def make(text, opts=SpeechOptions()):
        path = render(split_text(text, opts), opts, tmp_path, lambda *_: None, Event())
        with wave.open(str(path)) as wav:
            return wav.getnframes()

    text = "Một. Hai.\nMột."
    assert make(text) == 300 + 150 + 500
    assert len(calls) == 2
    opts = SpeechOptions(sentence_ms=200, paragraph_ms=0)
    assert make(text, opts) == 500
    assert len(calls) == 2
    make("Một. Ba.\nMột.")
    assert len(calls) == 3
    make(text, replace(opts, speed=1.25))
    make(text, replace(opts, voice="banmai"))
    assert len(calls) == 7
    assert calls[0][-2:] == (0.5, 0.4)
    make(text, replace(opts, noise_scale=0.6))
    make(text, replace(opts, noise_w_scale=0.7))
    assert len(calls) == 11
    assert calls[-1][-2:] == (0.5, 0.7)


def test_worker_keeps_video_voice_defaults(tmp_path, monkeypatch):
    worker = piper.PiperWorker()
    requests = []

    def request(payload, *args):
        requests.append(payload)
        return {"wav": ""}

    monkeypatch.setattr(worker, "_request", request)
    args = ("Xin chào.", piper.DEFAULT_VOICE, 1.0, tmp_path / "test.wav")
    worker.synthesize(*args, noise_scale=0.5, noise_w_scale=0.4)
    worker.synthesize(*args)
    assert requests[0] == dict(requests[1], noise_scale=0.5, noise_w_scale=0.4)
    assert "noise_scale" not in requests[1] and "noise_w_scale" not in requests[1]


def test_cancel_while_video_owns_voice(tmp_path, calls):
    stop = Event()
    opts = SpeechOptions()

    def progress(pct, message):
        if "chờ" in message:
            stop.set()

    with piper.video_priority(), pytest.raises(StopRequested):
        render(split_text("Xin chào.", opts), opts, tmp_path, progress, stop)
    assert not calls and not list(tmp_path.iterdir())


def test_cancel_does_not_publish_partial_result(tmp_path, calls):
    stop = Event()
    opts = SpeechOptions()

    def progress(pct, message):
        if pct >= 50:
            stop.set()

    with pytest.raises(StopRequested):
        render(split_text("Một. Hai.", opts), opts, tmp_path, progress, stop)
    assert len(calls) == 1
    assert not list(tmp_path.glob("speech-*"))
    assert not list(tmp_path.glob("*.tmp"))


def test_export_preserves_existing_file_on_failure(tmp_path, monkeypatch):
    src = tmp_path / "source.wav"
    src.write_bytes(b"audio")
    mp3 = tmp_path / "Giọng nói.mp3"
    mp3.write_bytes(b"old")
    monkeypatch.setattr(speech, "require_tool", lambda _: "ffmpeg")

    def fail(command, *args, **kwargs):
        assert "320k" in command and "44100" in command
        raise RuntimeError("encoder")

    monkeypatch.setattr(speech, "run_checked", fail)
    with pytest.raises(RuntimeError, match="encoder"):
        export_audio(src, mp3, 320, lambda *_: None, Event())
    assert mp3.read_bytes() == b"old"
    assert set(tmp_path.iterdir()) == {src, mp3}
    out = export_audio(src, tmp_path / "test.wav", 192, lambda *_: None, Event())
    assert out.read_bytes() == src.read_bytes()


def test_standalone_page_preview_export_and_settings(home, qapp, calls, monkeypatch):
    from PyQt6 import QtGui
    from reviewtrans.ui.main_window import MainWindow
    from reviewtrans.ui.state import AppState

    monkeypatch.setattr(MainWindow, "_startup", lambda self: None)
    state = AppState(SettingsStore())
    state.settings.tts_profiles.clear()
    window = MainWindow(state)
    window.buttons["speech"].click()
    page = window.pages["speech"]
    assert window.stack.currentWidget() is page
    assert not state.project

    def wait():
        deadline = time.monotonic() + 5
        while page.thread and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        assert not page.thread, page.status.text()

    try:
        path = home / "Văn bản.txt"
        path.write_text("Một. Hai. Ba.", encoding="utf-8-sig")
        page._load(str(path))
        window.navigate("tools")
        window.navigate("speech")
        assert page.text.toPlainText() == "Một. Hai. Ba."
        page.listen.click()
        wait()
        assert [x[0] for x in calls] == ["Một.", "Hai."]
        assert not page.save.isEnabled()
        page.generate.click()
        wait()
        assert page.full.is_file() and page.save.isEnabled() and len(calls) == 3
        cursor = page.text.textCursor()
        cursor.setPosition(10)
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.End, QtGui.QTextCursor.MoveMode.KeepAnchor)
        page.text.setTextCursor(cursor)
        page.listen.click()
        wait()
        with wave.open(str(page.preview)) as wav:
            assert wav.getnframes() == 100
        assert not page.save.isEnabled()
        page.restore.click()
        page._export(str(home / "out.wav"))
        wait()
        assert page.saved.read_bytes() == page.full.read_bytes()
        page.format.set_value("mp3")
        assert page.save.isEnabled() and page.bitrate.isEnabled()
        page.speed.setValue(1.25)
        assert not page.save.isEnabled()
        assert not state.settings.tts_profiles
    finally:
        window.close()
    assert not page.folder.exists()
    assert SettingsStore().settings.window_state["speech"]["speed"] == 1.25
