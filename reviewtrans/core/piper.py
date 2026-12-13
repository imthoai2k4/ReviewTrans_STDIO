"""Own the local Piper process and serialize access to its resident voice."""
from __future__ import annotations

import atexit
import base64
import json
import queue
import subprocess
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import piper_runtime
from .paths import exe_dir, resource_path
from .model_cache import cache
from .proc import StopRequested, subprocess_kwargs
from .providers import ProviderError

DEFAULT_VOICE = "ngochuyennew"
VOICES = {DEFAULT_VOICE: "Ngọc Huyền New", "banmai": "Ban Mai", "maiphuong": "Mai Phương"}


def voice_id(name: str) -> str:
    if name in ("", "giong_mau_01"):
        return DEFAULT_VOICE
    if name not in VOICES:
        raise ProviderError(f"Piper không có giọng {name!r}. Hãy chọn lại giọng trong project.")
    return name


def runtime_hint() -> str:
    return "Thiếu bộ chạy Piper. Ứng dụng sẽ tự tải khi dùng hoặc bạn có thể cài ngay trong Tài nguyên."


def install_runtime(progress, stop):
    worker.check_runtime(restore=True, progress=progress, stop=stop)


class _Session:
    def __init__(self, root: Path):
        python = root / "runtime" / "python.exe"
        if not python.is_file():
            raise ProviderError(runtime_hint())
        # A restored Python runtime may contain an older copy of the request handler.
        script = resource_path("piper_local/worker.py")
        self.process = subprocess.Popen(
            [str(python), "-I", "-B", "-X", "utf8", "-u", str(script)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            encoding="utf-8", errors="replace", **subprocess_kwargs(),
        )
        self.replies = queue.Queue()
        threading.Thread(target=self._read, daemon=True, name="piper-output").start()

    def _read(self):
        detail = ""
        with self.process.stdout as stream:
            for line in stream:
                try:
                    reply = json.loads(line)
                except ValueError:
                    detail = line.strip()[-500:]
                    continue
                if isinstance(reply, dict) and "ok" in reply:
                    self.replies.put(reply)
        self.replies.put({"ok": False, "error": f"Worker Piper đã thoát. {detail}"})

    def send(self, request):
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()

    def close(self, graceful):
        try:
            if graceful and self.process.poll() is None:
                self.send({"command": "shutdown"})
                self.process.wait(timeout=1)
        except (OSError, subprocess.TimeoutExpired):
            pass
        finally:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait()
            self.process.stdin.close()


class PiperWorker:
    def __init__(self, root: Path | None = None):
        self.root = root or exe_dir() / "piper_local"
        self._serial = threading.Lock()
        self._state = threading.Lock()
        self._closed = False
        self._stop = threading.Event()
        self._session: _Session | None = None

    def runtime_present(self) -> bool:
        return piper_runtime.find(self.root) is not None

    def _request(self, request, stop=None, progress=lambda *_: None, *, restore=True):
        with self._serial:
            if stop is not None and stop.is_set():
                raise StopRequested()
            if self._stop.is_set():
                raise StopRequested()
            download_stop = _DownloadStop(stop, self._stop)
            runtime = piper_runtime.find(self.root)
            if runtime is None:
                if not restore:
                    raise ProviderError(runtime_hint())
                runtime = piper_runtime.restore(progress, download_stop)
            if request["command"] != "ping":
                folder = cache.ensure([f"piper/{request['voice']}"], progress, download_stop,
                                      bundled=self.root / "voices")
                request = dict(request, models_dir=str(folder.resolve()))
            with self._state:
                if self._closed:
                    raise StopRequested()
                if self._session and self._session.process.poll() is not None:
                    self._session.close(False)
                    self._session = None
                if self._session is None:
                    self._session = _Session(runtime)
                session = self._session
            try:
                session.send(request)
                deadline = time.monotonic() + 180
                while True:
                    if time.monotonic() >= deadline:
                        raise ProviderError("Piper quá thời gian chờ.")
                    try:
                        reply = session.replies.get(timeout=0.1)
                        break
                    except queue.Empty:
                        continue
            except (OSError, ValueError, ProviderError):
                with self._state:
                    if self._session is session:
                        session.close(False)
                        self._session = None
                raise
            # The pipeline stops waiting immediately via call_interruptibly.
            # Drain the current reply so the next job reuses the loaded voice.
            if stop is not None and stop.is_set():
                raise StopRequested()
            if not reply["ok"]:
                raise ProviderError(f"Piper: {reply['error']}")
            return reply

    def preload(self, voice=DEFAULT_VOICE, progress=lambda *_: None, stop=None):
        self._request({"command": "load", "voice": voice_id(voice)}, stop, progress)

    def check_runtime(self, *, restore=False, progress=lambda *_: None, stop=None):
        # Kiểm tra bộ cài (self-check) phải phát hiện runtime thiếu mà không tải mạng.
        self._request({"command": "ping"}, stop, progress, restore=restore)

    def synthesize(self, text, voice, speed, target, stop=None, *, progress=lambda *_: None,
                   noise_scale=None, noise_w_scale=None):
        request = {"command": "synthesize", "voice": voice_id(voice), "speed": speed, "text": text}
        if noise_scale is not None:
            request["noise_scale"] = noise_scale
        if noise_w_scale is not None:
            request["noise_w_scale"] = noise_w_scale
        reply = self._request(request, stop, progress)
        target.write_bytes(base64.b64decode(reply["wav"], validate=True))
        return target

    def shutdown(self):
        # An active request may be waiting for native inference. Kill it
        # without waiting on the request lock, and prevent queued restarts.
        self._stop.set()
        with self._state:
            self._closed = True
            session, self._session = self._session, None
        if session:
            session.close(not self._serial.locked())


class _DownloadStop:
    def __init__(self, *events):
        self.events = events

    def is_set(self):
        return any(event is not None and event.is_set() for event in self.events)


worker = PiperWorker()
atexit.register(worker.shutdown)

# A video can have several requests in flight and short gaps between them.
# Let it keep the resident voice until its entire batch has finished.
_video_lock = threading.Condition()
_video_batches = 0


@contextmanager
def video_priority():
    global _video_batches
    with _video_lock:
        _video_batches += 1
    try:
        yield
    finally:
        with _video_lock:
            _video_batches -= 1
            _video_lock.notify_all()


def wait_for_video(stop, waiting):
    with _video_lock:
        if _video_batches:
            waiting()
        while _video_batches:
            if stop.is_set():
                raise StopRequested()
            _video_lock.wait(0.1)
