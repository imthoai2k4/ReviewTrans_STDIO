import json
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from reviewtrans.core.config import ProviderProfile, SettingsStore, default_settings
from reviewtrans.core.models import to_dict
from reviewtrans.core.model_cache import cache
from reviewtrans.core.piper import DEFAULT_VOICE, VOICES, PiperWorker, voice_id
from reviewtrans.core.providers.tts import create_tts


ROOT = Path(__file__).resolve().parents[1]
with_runtime = pytest.mark.skipif(
    not (ROOT / "piper_local/runtime/python.exe").is_file()
    or not all(cache.ready([f"piper/{voice}"], bundled=ROOT / "piper_local/voices")
               or (ROOT / "piper_local/voices" / f"{voice}.onnx").is_file() for voice in VOICES),
    reason="Cần runtime Windows và đủ ba giọng offline; test không tự tải model private",
)


def test_migrate_known_local_api_in_place(tmp_path):
    settings = default_settings()
    local = ProviderProfile(kind="openai_speech", base_url="http://127.0.0.1:5000/v1",
                            model="ngochuyennew", options={"voice": "giong_mau_01"})
    remote = ProviderProfile(kind="openai_speech", base_url="https://example.com/v1", model="omnivoice")
    settings.tts_profiles = [local, remote]
    settings.default_tts_profile = local.id
    settings.settings_version = 5
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(to_dict(settings)), encoding="utf-8")
    for _ in range(2):
        loaded = SettingsStore(path).settings
        provider = create_tts(loaded.find_tts(loaded.default_tts_profile))
        assert provider.profile.id == local.id
        assert provider.voice == voice_id("giong_mau_01") == DEFAULT_VOICE
        assert dict(provider.list_voices()) == VOICES
        assert loaded.tts_profiles[1:] == [remote]


@with_runtime
def test_resident_worker_switches_voices_and_exits(tmp_path):
    worker = PiperWorker()
    try:
        worker.preload()
        process = worker._session.process
        for voice in VOICES:
            path = worker.synthesize("Xin chào. Đây là câu thứ hai.", voice, 1.0, tmp_path / "test.wav")
            with wave.open(str(path)) as wav:
                assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (22050, 1, 2)
                assert wav.getnframes() > 5000
            assert worker._session.process is process
    finally:
        worker.shutdown()
    assert process.poll() == 0


@with_runtime
def test_worker_exits_when_owner_disappears():
    # Hold the real worker handle so exit can be verified without PID reuse.
    import _winapi

    code = ("from reviewtrans.core.piper import worker; import sys, os; "
            "worker.preload(); print(worker._session.process.pid, flush=True); "
            "sys.stdin.readline(); os._exit(23)")
    with subprocess.Popen([sys.executable, "-c", code], cwd=ROOT, stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as owner:
        handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, int(owner.stdout.readline()))
        try:
            owner.communicate("\n", timeout=10)
            assert owner.returncode == 23
            assert _winapi.WaitForSingleObject(handle, 5000) == 0
        finally:
            _winapi.CloseHandle(handle)
