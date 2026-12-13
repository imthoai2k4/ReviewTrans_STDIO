"""Piper CPU worker. stdin/stdout carry one UTF-8 JSON message per line."""
import base64
import io
import json
import os
import queue
import sys
import threading
import wave
from pathlib import Path

from piper import PiperVoice, SynthesisConfig


def receive(messages):
    # Monitor the parent's pipe even while ONNX is busy. The OS closes its
    # write handle on parent death, including Task Manager / forced exit.
    for line in sys.stdin:
        request = json.loads(line)
        messages.put(request)
        if request["command"] == "shutdown":
            return
    os._exit(0)


def synthesize(voice, text, speed, noise_scale=None, noise_w_scale=None):
    output = io.BytesIO()
    config = SynthesisConfig(
        length_scale=1 / max(0.25, min(4, speed)),
        noise_scale=noise_scale,
        noise_w_scale=noise_w_scale,
    )
    with wave.open(output, "wb") as wav:
        for i, chunk in enumerate(voice.synthesize(text, config)):
            if i == 0:
                wav.setparams((chunk.sample_channels, chunk.sample_width, chunk.sample_rate, 0, "NONE", ""))
            else:
                wav.writeframes(bytes(int(chunk.sample_rate * 0.12) * chunk.sample_width * chunk.sample_channels))
            wav.writeframes(chunk.audio_int16_bytes)
    return base64.b64encode(output.getvalue()).decode("ascii")


def main():
    messages = queue.Queue()
    threading.Thread(target=receive, args=(messages,), daemon=True).start()
    current = None
    voice = None
    for request in iter(messages.get, None):
        try:
            if request["command"] == "shutdown":
                return
            if request["command"] == "ping":
                print(json.dumps({"ok": True}), flush=True)
                continue
            name = request["voice"]
            folder = Path(request.get("models_dir") or Path(__file__).resolve().parent / "voices")
            key = (name, str(folder))
            if key != current:
                model = folder / (name + ".onnx")
                voice = PiperVoice.load(model, use_cuda=False)
                current = key
            reply = {"ok": True}
            if request["command"] == "synthesize":
                reply["wav"] = synthesize(voice, request["text"], request["speed"],
                                          request.get("noise_scale"), request.get("noise_w_scale"))
        except Exception as exc:
            reply = {"ok": False, "error": str(exc)}
        print(json.dumps(reply), flush=True)


if __name__ == "__main__":
    main()
