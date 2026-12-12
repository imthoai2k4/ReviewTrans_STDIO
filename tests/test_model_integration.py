from __future__ import annotations

import importlib.util
import json
import queue
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from reviewtrans.core import piper, piper_runtime
from reviewtrans.core.pipeline import funasr
from reviewtrans.core.proc import StopRequested, ToolMissing


def fake_bundle(root):
    for name in piper_runtime.REQUIRED:
        (root / name).parent.mkdir(exist_ok=True, parents=True)
        (root / name).write_bytes(b"runtime")


def test_piper_prepares_selected_voice_and_sends_cache_path_to_resident_worker(tmp_path, monkeypatch):
    root = tmp_path / "app/piper_local"
    fake_bundle(root)
    folder = tmp_path / "user-data/models/piper"
    ensure = Mock(return_value=folder)
    monkeypatch.setattr(piper.cache, "ensure", ensure)
    sent = []

    class Session:
        def __init__(self, _root):
            self.process = SimpleNamespace(poll=lambda: None)
            self.replies = queue.Queue()

        def send(self, request):
            sent.append(request)
            self.replies.put({"ok": True})

        def close(self, _graceful):
            pass

    monkeypatch.setattr(piper, "_Session", Session)
    worker = piper.PiperWorker(root)
    try:
        worker.preload("banmai")
        assert ensure.call_args.args[0] == ["piper/banmai"]
        assert ensure.call_args.kwargs["bundled"] == root / "voices"
        assert sent[-1]["models_dir"] == str(folder.resolve())
        worker.check_runtime()
        assert sent[-1] == {"command": "ping"}
        assert ensure.call_count == 1  # A packaging probe never fetches a private model.
    finally:
        worker.shutdown()


def test_closing_piper_cancels_download_before_launching_child(tmp_path, monkeypatch):
    root = tmp_path / "piper_local"
    fake_bundle(root)
    worker = piper.PiperWorker(root)

    def ensure(_ids, _progress, stop, **_kwargs):
        worker.shutdown()
        assert stop.is_set()
        raise StopRequested()

    monkeypatch.setattr(piper.cache, "ensure", ensure)
    session = Mock()
    monkeypatch.setattr(piper, "_Session", session)
    with pytest.raises(StopRequested):
        worker.preload()
    session.assert_not_called()


def test_cached_asr_runtime_only_ensures_models_without_running_pip(tmp_path, monkeypatch):
    python = tmp_path / "runtime/python.exe"
    python.parent.mkdir()
    python.write_bytes(b"runtime")
    monkeypatch.setattr(funasr, "runtime_python", lambda: python)
    monkeypatch.setattr(funasr, "runtime_info", lambda: {"torch_version": "2.8.0"})
    monkeypatch.setattr(funasr, "torch_flavor", lambda _device: "cpu")
    worker = Mock(side_effect=AssertionError("An installed runtime must not run pip offline"))
    monkeypatch.setattr(funasr, "_worker", worker)
    ensure = Mock(return_value=tmp_path / "models/funasr")
    monkeypatch.setattr(funasr, "ensure_funasr_models", ensure)
    assert funasr.install_funasr(device="cpu") == python
    ensure.assert_called_once()
    worker.assert_not_called()


def test_recognition_on_fresh_machine_installs_runtime_then_downloads_and_uses_cache(tmp_path, monkeypatch):
    from reviewtrans.core.config import AppSettings
    from reviewtrans.core.models import VideoDoc
    from reviewtrans.core.pipeline import RunContext
    from reviewtrans.core.store import ProjectStore

    store, project = ProjectStore.create(tmp_path, "new-machine")
    context = RunContext(store=store, project=project, settings=AppSettings())
    doc = VideoDoc(duration=2)
    command = Mock(side_effect=[ToolMissing("missing"), ["python", "worker.py"]])
    monkeypatch.setattr(funasr, "worker_command", command)
    order = []
    monkeypatch.setattr(funasr, "install_funasr", lambda *a, **k: order.append("runtime"))
    root = tmp_path / "persistent/models/funasr"

    def ensure(*_args):
        order.append("models")
        return root

    def transcribe(command, _config, audio, output, *_args, **_kwargs):
        assert command[command.index("--models") + 1] == str(root)
        output.write_text(json.dumps({"result": {"sentence_info": []}}), "utf-8")

    monkeypatch.setattr(funasr, "ensure_funasr_models", ensure)
    monkeypatch.setattr(funasr._FUNASR_WORKER, "transcribe", transcribe)
    assert funasr.run_paraformer(context, doc, tmp_path / "input.wav") == []
    assert order == ["runtime", "models"]


def test_packaging_omits_model_weights_but_retains_espeak_voices(tmp_path):
    spec = importlib.util.spec_from_file_location("model_packaging", Path(__file__).parents[1] / "scripts/build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    source, target = tmp_path / "source/piper_local", tmp_path / "dist/piper_local"
    (source / "voices").mkdir(parents=True)
    (source / "voices/ngochuyennew.onnx").write_bytes(b"weights")
    (source / "runtime/espeak-ng-data/voices").mkdir(parents=True)
    (source / "runtime/espeak-ng-data/voices/vi").write_bytes(b"phonemizer voice")
    (source / "worker.py").write_text("worker", "utf-8")
    build.copy_piper_runtime(source, target)
    assert not (target / "voices").exists()
    assert (target / "runtime/espeak-ng-data/voices/vi").read_bytes() == b"phonemizer voice"
    assert (target / "worker.py").is_file()
