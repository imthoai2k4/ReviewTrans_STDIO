"""Standalone Piper narration. No project, video timing or online TTS profile."""
from __future__ import annotations

import hashlib
import re
import tempfile
import unicodedata
import wave
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from . import piper
from .model_cache import MODEL_REVISION
from .pipeline.tts import synthesis_text
from .proc import StopRequested, call_interruptibly, require_tool, run_checked

_END = re.compile(r"""(?<![.!?…])[.!?…]+[”’"')\]]*(?=\s|$)""")
_ABBR = re.compile(r"(?:^|[\s.])(?:TS|ThS|PGS|GS|BS|TP|Th|Mr|Mrs|Dr|Ms)\.$")
MAX_CHARS = 140
_CLAUSE = re.compile(r"(?<=[,;:—–]) ")
_LINK = re.compile(r" (?=(?:nhưng|vì|khi|nếu|nên|rồi|để|và|trong khi|sau đó|tuy nhiên)\s)", re.I)


@dataclass(frozen=True)
class SpeechOptions:
    voice: str = piper.DEFAULT_VOICE
    speed: float = 1.0
    sentence_ms: int = 150
    paragraph_ms: int = 500
    noise_scale: float = 0.5
    noise_w_scale: float = 0.4


@dataclass(frozen=True)
class Piece:
    text: str
    pause_before: int
    continuation: bool = False


def split_text(text: str, options: SpeechOptions) -> list[Piece]:
    """Treat line breaks as paragraphs and bound even unpunctuated requests."""
    pieces = []
    for line in unicodedata.normalize("NFC", text).splitlines():
        line = " ".join(line.split())
        start = 0
        pause = options.paragraph_ms if pieces else 0
        for match in _END.finditer(line):
            if match.end() < len(line) and _ABBR.search(line, max(start, match.end() - 6), match.end()):
                continue
            sentence = line[start:match.end()].strip()
            start = match.end()
            if any(c.isalnum() for c in sentence):
                pieces.extend(_bounded(sentence, pause))
                pause = options.sentence_ms
        tail = line[start:].strip()
        if any(c.isalnum() for c in tail):
            pieces.extend(_bounded(tail, pause))
    return pieces


def _bounded(sentence: str, pause: int):
    start = 0
    # Reserve one character for punctuation supplied only to Piper.
    limit = MAX_CHARS - 1
    while len(sentence) - start > limit:
        # Leave room for a meaningful final phrase instead of one or two words.
        end = min(start + limit, len(sentence) - 30)
        begin = start + MAX_CHARS // 2
        cut = next((pos for pattern in (_CLAUSE, _LINK) for pos in range(end, begin - 1, -1)
                    if pattern.match(sentence, pos)), -1)
        if cut < 0:
            cut = sentence.rfind(" ", start, end + 1)
        if cut <= start:
            cut = sentence.rfind(" ", start, start + limit + 1)
        if cut <= start:
            cut = start + limit
        yield Piece(sentence[start:cut], pause if not start else 0, bool(start))
        start = cut + int(sentence[cut] == " ")
    if start < len(sentence):
        yield Piece(sentence[start:], pause if not start else 0, bool(start))


def read_text(path: Path) -> str:
    data = path.read_bytes()
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        return data.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ValueError("Hãy lưu tệp TXT theo mã UTF-8 hoặc UTF-16 rồi mở lại.") from exc


def _check(stop):
    if stop.is_set():
        raise StopRequested()


def _clip(folder, text, options, progress, stop):
    key = (f"{MODEL_REVISION}|{options.voice}|{options.speed}|"
           f"{options.noise_scale}|{options.noise_w_scale}|{text}")
    cached = folder / (hashlib.sha256(key.encode()).hexdigest() + ".wav")
    if cached.is_file():
        return cached
    piper.wait_for_video(stop, lambda: progress("Đang chờ Piper lồng tiếng video…"))
    pending = folder / f"{uuid4().hex}.tmp"

    def prepare(pct, message):
        if pct < 100 and not stop.is_set():
            progress(message)

    try:
        call_interruptibly(
            lambda: piper.worker.synthesize(
                text, options.voice, options.speed, pending, stop, progress=prepare,
                noise_scale=options.noise_scale, noise_w_scale=options.noise_w_scale,
            ),
            stop, discard=lambda path: path.unlink(missing_ok=True),
        )
        with wave.open(str(pending), "rb") as wav:
            if wav.getnframes() == 0 or wav.getsampwidth() != 2:
                raise ValueError("Piper trả về âm thanh rỗng hoặc sai định dạng.")
        pending.replace(cached)
    finally:
        pending.unlink(missing_ok=True)
    return cached


def render(pieces: list[Piece], options: SpeechOptions, folder: Path, progress, stop) -> Path:
    """Stream PCM to a fresh file. Cache complete clips only for this session."""
    if not pieces:
        raise ValueError("Hãy nhập nội dung cần đọc.")
    target = folder / f"speech-{uuid4().hex}.wav"
    total = len(pieces)
    try:
        # Open the writer only after the first successful request. Otherwise
        # wave.close() can hide the original error with a missing-header error.
        with ExitStack() as stack:
            writer = None
            for i, piece in enumerate(pieces):
                _check(stop)
                pct = i * 100 / total
                progress(pct, f"Đang tạo đoạn {i + 1}/{total}")
                # Do not impose a sentence-ending cadence at an internal split.
                continues = i + 1 < total and pieces[i + 1].continuation
                text = piece.text + "," if continues and piece.text[-1].isalnum() else synthesis_text(piece.text)
                path = _clip(folder, text, options, lambda msg: progress(pct, msg), stop)
                with wave.open(str(path), "rb") as wav:
                    params = wav.getparams()[:3]
                    channels, width, rate = params
                    if writer is None:
                        writer = stack.enter_context(wave.open(str(target), "wb"))
                        writer.setparams(wav.getparams())
                    elif writer.getparams()[:3] != params:
                        raise ValueError("Các đoạn âm thanh khác định dạng.")
                    silence = round(rate * piece.pause_before / 1000)
                    writer.writeframesraw(bytes(silence * channels * width))
                    while block := wav.readframes(65536):
                        _check(stop)
                        writer.writeframesraw(block)
            _check(stop)
    except Exception:
        target.unlink(missing_ok=True)
        raise
    progress(100, f"Đã tạo {total}/{total} đoạn")
    return target


def export_audio(source: Path, target: Path, bitrate: int, progress, stop) -> Path:
    """Replace the destination only after conversion/copy succeeded."""
    suffix = target.suffix.lower()
    if suffix not in (".mp3", ".wav"):
        raise ValueError("Chọn định dạng WAV hoặc MP3.")
    _check(stop)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=suffix, delete=False) as stream:
        staging = Path(stream.name)
    try:
        if suffix == ".mp3":
            progress(0, "Đang mã hoá MP3…")
            # Piper's 22.05 kHz would limit MP3 to 160 kbps (MPEG-2).
            run_checked([str(require_tool("ffmpeg")), "-v", "error", "-y", "-i", str(source),
                         "-ar", "44100", "-c:a", "libmp3lame", "-b:a", f"{bitrate}k", str(staging)],
                        "Xuất MP3", stop_event=stop)
        else:
            size = source.stat().st_size
            with source.open("rb") as src, staging.open("wb") as dest:
                while block := src.read(1024 * 1024):
                    _check(stop)
                    dest.write(block)
                    progress(src.tell() * 100 / size, "Đang lưu WAV…")
        _check(stop)
        staging.replace(target)
    finally:
        staging.unlink(missing_ok=True)
    return target
